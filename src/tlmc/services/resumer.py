"""Resumer service: crash detection and automatic resumption (spec §8)."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Engine, or_, select

from tlmc.accounts.pool import AccountPool
from tlmc.config import Settings
from tlmc.db.models import Account, Task
from tlmc.db.repo import add_event, close_orphaned_runs, set_unprovable, transition
from tlmc.db.session import session_scope, utcnow
from tlmc.pause import effective_pause
from tlmc.redis_state import RedisState
from tlmc.services.common import ACTIVE_STATES, count_active, resumable_tasks
from tlmc.services.procs import pid_alive
from tlmc.states import Pause, UnprovableCategory
from tlmc.states import TaskState as S

log = logging.getLogger(__name__)
CRASH_GRACE = timedelta(minutes=3)
SPAWN_LOCK_TTL_S = 180


@dataclass
class ResumerDeps:
    engine: Engine
    settings_fn: Callable[[], Settings]
    redis_state: RedisState
    spawner: object
    account_pool: AccountPool
    clock: Callable[[], datetime] = utcnow
    alive_fn: Callable[..., bool] = pid_alive


class Resumer:
    def __init__(self, deps: ResumerDeps):
        self.d = deps

    def _alive(self, t: Task) -> bool:
        return self.d.redis_state.is_alive(str(t.id)) or self.d.alive_fn(t.pid, str(t.id))

    def _spawn(self, task_id: uuid.UUID) -> bool:
        if not self.d.redis_state.acquire_lock(f"spawn:{task_id}", "resumer", SPAWN_LOCK_TTL_S):
            return False
        pid = self.d.spawner.spawn_worker(str(task_id))
        with session_scope(self.d.engine) as s:
            s.get(Task, task_id).pid = pid
        return True

    def _detect_crashes(self, now: datetime, rep: dict[str, int]) -> None:
        with session_scope(self.d.engine) as s:
            stale = list(
                s.scalars(
                    select(Task).where(
                        Task.state.in_(ACTIVE_STATES),
                        Task.updated_at < now - CRASH_GRACE,
                    )
                )
            )
        for t in stale:
            if self._alive(t):
                continue
            stage = S.PROVING if t.state == S.QUEUED else S(t.state)
            with session_scope(self.d.engine) as s:
                orphaned = close_orphaned_runs(s, t.id, now=now, failure_code="worker_lost")
                transition(
                    s,
                    t.id,
                    S.CRASHED,
                    resume_stage=stage,
                    crash_count=t.crash_count + 1,
                    pause_reason="worker heartbeat lost",
                )
            for rid in orphaned:
                self.d.redis_state.archive_enqueue({"agent_run_id": rid})
            rep["crashed"] += 1

    def _fail_exhausted(self, settings: Settings, rep: dict[str, int]) -> None:
        with session_scope(self.d.engine) as s:
            over = s.scalars(
                select(Task).where(
                    Task.state == S.CRASHED,
                    Task.crash_count > settings.resumer.max_crash_retries,
                )
            ).all()
            for t in over:
                transition(s, t.id, S.FAILED_CRASH, pause_reason=f"crashed {t.crash_count} times")
                set_unprovable(s, t.problem_id, UnprovableCategory.other, None)
                rep["failed"] += 1

    def _check_explicit_pin(self, pinned_account_id: uuid.UUID, now: datetime) -> tuple[bool, str | None, datetime | None]:
        with session_scope(self.d.engine) as s:
            acct = s.get(Account, pinned_account_id)
            if acct is None:
                return False, f"pinned account {pinned_account_id} not found", None
            if acct.status in ("disabled", "needs_reauth"):
                return False, f"pinned account {acct.name} is {acct.status}", None
            if acct.cooldown_until is not None and acct.cooldown_until > now:
                return False, f"pinned account {acct.name} in cooldown", acct.cooldown_until
            max_conc = acct.max_concurrent
            acct_name = acct.name
        active = self.d.account_pool.leases.active_count(pinned_account_id, now.timestamp())
        if active >= max_conc:
            return False, f"pinned account {acct_name} at max_concurrent ({max_conc})", None
        return True, None, None

    def tick(self) -> dict[str, int]:
        d = self.d
        settings, now = d.settings_fn(), d.clock()
        rep = dict.fromkeys(("crashed", "failed", "resumed", "deferred", "submits"), 0)
        self._detect_crashes(now, rep)
        self._fail_exhausted(settings, rep)
        pause = effective_pause(settings.pause, d.redis_state.get_pause())
        if pause == Pause.stop:
            return rep
        with session_scope(d.engine) as s:
            limit = settings.max_parallel
            capacity = limit - count_active(s) - int(d.redis_state.lock_held("triage"))
            candidates = resumable_tasks(s, settings, pause, now)
        for t in candidates:
            if capacity <= 0:
                break
            if self._alive(t):
                continue
            if t.state == S.PAUSED_QUOTA:
                is_review = t.resume_stage == S.REVIEWING
                if is_review:
                    ok = (
                        d.account_pool.available_slots(
                            "reviewer",
                            last_prover_provider_id=t.last_prover_provider_id,
                            last_prover_model=t.last_prover_model,
                        )
                        > 0
                    )
                    reason, resume_after, prov_label = "no reviewer slots", None, "reviewer_pool"
                elif t.pinned_account_id is not None:
                    ok, reason, resume_after = self._check_explicit_pin(t.pinned_account_id, now)
                    prov_label = f"account:{t.pinned_account_id}"
                else:
                    ok = d.account_pool.available_slots("prover") > 0
                    reason, resume_after, prov_label = "no prover slots", None, "prover_pool"
                if not ok:
                    retry = resume_after or now + timedelta(minutes=settings.resumer.unknown_reset_probe_minutes)
                    with session_scope(d.engine) as s:
                        s.get(Task, t.id).resume_after = retry
                        add_event(
                            s,
                            "resume_deferred",
                            {"provider": prov_label, "reason": reason, "until": retry},
                            task_id=t.id,
                            problem_id=t.problem_id,
                        )
                    rep["deferred"] += 1
                    continue
            if self._spawn(t.id):
                capacity -= 1
                rep["resumed"] += 1
        if not settings.dry_run:
            with session_scope(d.engine) as s:
                parked = list(
                    s.scalars(
                        select(Task).where(
                            Task.state == S.READY_TO_SUBMIT,
                            or_(Task.resume_after.is_(None), Task.resume_after <= now),
                        )
                    )
                )
            for t in parked:
                if settings.submit.mode == "manual" and not t.submit_approved:
                    continue
                if not self._alive(t) and self._spawn(t.id):
                    rep["submits"] += 1
        return rep
