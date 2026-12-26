"""Resumer service: crash detection and automatic resumption (spec §8)."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Engine, or_, select

from tlmc.config import Settings
from tlmc.db.models import Task
from tlmc.db.repo import add_event, close_orphaned_runs, set_unprovable, transition
from tlmc.db.session import session_scope, utcnow
from tlmc.pause import effective_pause
from tlmc.redis_state import RedisState
from tlmc.services.common import ACTIVE_STATES, concurrency_limit, count_active, resumable_tasks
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
    quota: object
    spawner: object
    clock: Callable[[], datetime] = utcnow
    alive_fn: Callable[..., bool] = pid_alive
    account_pool: object | None = None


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
            stale = list(s.scalars(select(Task).where(Task.state.in_(ACTIVE_STATES),
                                                      Task.updated_at < now - CRASH_GRACE)))
        for t in stale:
            if self._alive(t):
                continue
            stage = S.PROVING if t.state == S.QUEUED else S(t.state)
            with session_scope(self.d.engine) as s:
                orphaned = close_orphaned_runs(s, t.id, now=now, failure_code="worker_lost")
                transition(s, t.id, S.CRASHED, resume_stage=stage, crash_count=t.crash_count + 1,
                           pause_reason="worker heartbeat lost")
            for rid in orphaned:
                self.d.redis_state.archive_enqueue({"agent_run_id": rid})
            rep["crashed"] += 1

    def _fail_exhausted(self, settings: Settings, rep: dict[str, int]) -> None:
        with session_scope(self.d.engine) as s:
            over = s.scalars(select(Task).where(Task.state == S.CRASHED,
                                                Task.crash_count > settings.resumer.max_crash_retries)).all()
            for t in over:
                transition(s, t.id, S.FAILED_CRASH, pause_reason=f"crashed {t.crash_count} times")
                set_unprovable(s, t.problem_id, UnprovableCategory.other, None)
                rep["failed"] += 1

    def tick(self) -> dict[str, int]:
        d = self.d
        settings, now = d.settings_fn(), d.clock()
        rep = dict.fromkeys(("crashed", "failed", "resumed", "deferred", "submits"), 0)
        self._detect_crashes(now, rep)
        self._fail_exhausted(settings, rep)
        pause = effective_pause(settings.pause, d.redis_state.get_pause())
        if pause == Pause.stop:
            return rep
        managed = d.account_pool is not None and d.account_pool.has_agent_accounts()
        with session_scope(d.engine) as s:
            limit = settings.max_parallel if managed else concurrency_limit(settings, d.redis_state, now.timestamp())
            capacity = limit - count_active(s) - int(d.redis_state.lock_held("triage"))
            candidates = resumable_tasks(s, settings, pause, now)
        for t in candidates:
            if capacity <= 0:
                break
            if self._alive(t):
                continue
            if t.state == S.PAUSED_QUOTA:
                is_review = t.resume_stage == S.REVIEWING
                if managed:
                    if is_review:
                        prover_primary = settings.resolve_chain("prover")[0]
                        excl = (
                            (t.prover_provider or prover_primary.account_provider)
                            if settings.review.require_distinct_provider
                            else None
                        )
                        ok = d.account_pool.available_slots("reviewer", settings.resolve_chain("reviewer"), exclude_provider=excl) > 0
                        reason, resume_after, prov_label = "no reviewer slots", None, "reviewer_pool"
                    elif t.prover_account_id is not None:
                        ok, reason, resume_after = d.account_pool.check_pinned(
                            t.prover_account_id,
                            "prover",
                            coding_agent=t.prover_coding_agent,
                            model=t.prover_model,
                        )
                        prov_label = f"account:{t.prover_account_id}"
                    else:
                        ok = d.account_pool.available_slots("prover", settings.resolve_chain("prover")) > 0
                        reason, resume_after, prov_label = "no prover slots", None, "prover_pool"
                else:
                    from tlmc.wiring import single_account_quota_provider

                    cfg_cli = settings.reviewer.cli if is_review else (t.prover_provider or settings.prover.cli)
                    prov_label = single_account_quota_provider(cfg_cli)
                    role = "reviewer" if is_review else "prover"
                    st = d.quota.check(prov_label, role=role)
                    ok, reason, resume_after = st.ok, st.reason, st.resume_after
                if not ok:
                    retry = resume_after or now + timedelta(minutes=settings.resumer.unknown_reset_probe_minutes)
                    with session_scope(d.engine) as s:
                        s.get(Task, t.id).resume_after = retry
                        add_event(s, "resume_deferred", {"provider": prov_label, "reason": reason, "until": retry},
                                  task_id=t.id, problem_id=t.problem_id)
                    rep["deferred"] += 1
                    continue
            if self._spawn(t.id):
                capacity -= 1
                rep["resumed"] += 1
        if not settings.dry_run:
            with session_scope(d.engine) as s:
                parked = list(s.scalars(select(Task).where(
                    Task.state == S.READY_TO_SUBMIT, or_(Task.resume_after.is_(None), Task.resume_after <= now))))
            for t in parked:
                if settings.submit.mode == "manual" and not t.submit_approved:
                    continue
                if not self._alive(t) and self._spawn(t.id):
                    rep["submits"] += 1
        return rep
