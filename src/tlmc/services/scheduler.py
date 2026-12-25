"""Scheduler service: sync, gate, claim and dispatch (spec §3, §6.1)."""

from __future__ import annotations

import logging
import os
import socket
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import Engine

from tlmc.config import Settings
from tlmc.db.models import Task
from tlmc.db.repo import add_event, create_task, select_candidates
from tlmc.db.session import session_scope, utcnow
from tlmc.pause import effective_pause
from tlmc.redis_state import RedisState
from tlmc.services.common import concurrency_limit, count_active, resumable_tasks
from tlmc.services.loop import run_loop
from tlmc.states import Pause
from tlmc.triage import has_scored, has_unscored

log = logging.getLogger(__name__)
LOOP_S = 60
LOCK_TTL_S = 300
SYNC_REFRESH = timedelta(minutes=30)


@dataclass
class SchedulerDeps:
    engine: Engine
    settings_fn: Callable[[], Settings]
    redis_state: RedisState
    quota: object
    sync_fn: Callable[[], object]
    spawner: object
    clock: Callable[[], datetime] = utcnow
    account_pool: object | None = None


@dataclass
class TickReport:
    skipped: str | None = None
    synced: bool = False
    triage_spawned: bool = False
    dispatched: list[str] = field(default_factory=list)


class Scheduler:
    def __init__(self, deps: SchedulerDeps):
        self.d = deps
        self._last_sync: datetime | None = None

    def _sync(self, rep: TickReport) -> bool:
        try:
            self.d.sync_fn()
        except Exception as exc:  # noqa: BLE001 - a failed sync must never crash the loop
            log.warning("sync failed: %s", exc)
            with session_scope(self.d.engine) as s:
                add_event(s, "sync_failed", {"error": str(exc)[:500]})
            return False
        self._last_sync = self.d.clock()
        rep.synced = True
        return True

    def _skip(self, rep: TickReport, reason: str) -> TickReport:
        """Skip dispatching, but keep upstream state fresh so running tasks see new solutions."""
        if self._last_sync is None or self.d.clock() - self._last_sync >= SYNC_REFRESH:
            self._sync(rep)
        rep.skipped = reason
        return rep

    def tick(self) -> TickReport:
        d, rep = self.d, TickReport()
        settings, now = d.settings_fn(), d.clock()
        pause = effective_pause(settings.pause, d.redis_state.get_pause())
        if pause != Pause.none:
            return self._skip(rep, f"pause {pause}")

        managed = d.account_pool is not None and d.account_pool.has_agent_accounts()
        if managed:
            prover_slots = d.account_pool.available_slots("prover", settings.prover.chain())
            triage_slots = d.account_pool.available_slots("triage", settings.triage.chain()) if settings.triage.enabled else 0
            prover_ok = prover_slots > 0
            triage_ok = triage_slots > 0
            prover_reason = "no healthy prover account slots"
        else:
            from tlmc.wiring import single_account_quota_provider

            prover_qprov = single_account_quota_provider(settings.prover.cli)
            triage_qprov = single_account_quota_provider(settings.triage.cli)
            prover_st = d.quota.check(prover_qprov, role="prover")
            triage_st = d.quota.check(triage_qprov, role="triage") if settings.triage.enabled else None
            prover_ok = prover_st.ok
            triage_ok = bool(triage_st and triage_st.ok)
            prover_slots = settings.max_parallel
            prover_reason = f"{prover_qprov} quota: {prover_st.reason}"

        if not prover_ok and not triage_ok:
            return self._skip(rep, prover_reason)
        triage_running = d.redis_state.lock_held("triage")
        with session_scope(d.engine) as s:
            active = count_active(s)
            reserved = len(resumable_tasks(s, settings, pause, now))
            scored_ready = not settings.triage.enabled or has_scored(s)
        limit = settings.max_parallel if managed else concurrency_limit(settings, d.redis_state, now.timestamp())
        capacity = limit - active - reserved - int(triage_running)
        if capacity <= 0:
            return self._skip(rep, "no capacity")
        if triage_running and not scored_ready:
            return self._skip(rep, "waiting for triage")
        if not self._sync(rep):
            rep.skipped = "sync failed"
            return rep
        if settings.triage.enabled and not triage_running and triage_ok:
            with session_scope(d.engine) as s:
                pending = has_unscored(s)
            if pending:
                d.spawner.spawn_triage()
                rep.triage_spawned = True
                capacity -= 1
        if capacity <= 0:
            return rep
        if not prover_ok:
            if not rep.triage_spawned:
                rep.skipped = prover_reason
            return rep
        dispatch_cap = min(capacity, prover_slots) if managed else capacity
        if dispatch_cap <= 0:
            return rep
        order = "triage" if settings.triage.enabled else "id"
        with session_scope(d.engine) as s:
            task_ids = [create_task(s, pid).id for pid in select_candidates(s, dispatch_cap, order)]
        for tid in task_ids:
            pid = d.spawner.spawn_worker(str(tid))
            with session_scope(d.engine) as s:
                s.get(Task, tid).pid = pid
            rep.dispatched.append(str(tid))
        return rep


def run_scheduler(
    scheduler: Scheduler,
    stop: threading.Event,
    heartbeat_fn: Callable[[], None] | None = None,
) -> None:
    rs = scheduler.d.redis_state
    owner = f"{socket.gethostname()}:{os.getpid()}"
    hb = heartbeat_fn or (lambda: rs.service_heartbeat("scheduler"))

    def tick() -> None:
        if not rs.acquire_lock("scheduler", owner, LOCK_TTL_S):
            log.info("scheduler lock is held by another instance")
            return
        rep = scheduler.tick()
        log.info("scheduler tick: %s", rep)
        scheduler.d.spawner.reap()

    try:
        run_loop("scheduler", tick, lambda: LOOP_S, stop, heartbeat_fn=hb)
    finally:
        rs.release_lock("scheduler", owner)
