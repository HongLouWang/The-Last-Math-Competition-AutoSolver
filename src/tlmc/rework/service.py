"""PR rework service: detect rejected PRs, summarize reasons, and spawn rework tasks."""

from __future__ import annotations

import logging
import os
import socket
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Engine, func, select
from sqlalchemy.exc import IntegrityError

from tlmc.config import Settings, load_settings
from tlmc.db.models import Problem, Rejection, Submission, Task
from tlmc.db.repo import add_event
from tlmc.db.session import session_scope, utcnow
from tlmc.gh import GhError
from tlmc.github_pool import GitHubAccountPool
from tlmc.pause import effective_pause
from tlmc.redis_state import RedisState
from tlmc.rework.collector import collect_raw
from tlmc.rework.policy import should_detect
from tlmc.rework.repo import create_rework_task, effective_limit, submission_count
from tlmc.rework.summarizer import ChainSummarizer, HeuristicSummarizer, ManagedAgentSummarizer, Summarizer
from tlmc.services.common import concurrency_limit, count_active
from tlmc.services.loop import run_loop
from tlmc.states import COMPLETED_STATES, LocalStatus, Pause, UpstreamStatus

log = logging.getLogger(__name__)
LOCK_TTL_S = 180


@dataclass
class ReworkDeps:
    engine: Engine
    settings_fn: Callable[[], Settings]
    redis_state: RedisState
    gh: object
    spawner: object
    summarizer: Summarizer
    clock: Callable[[], datetime] = utcnow
    github_pool: GitHubAccountPool | None = None


def _format_context(
    sub: Submission,
    kind: str,
    category: str | None,
    summary: str | None,
    action_items: list[str],
) -> str:
    lines = [
        f"Previous PR: {sub.pr_url or f'#{sub.pr_number}'}",
        f"Attempt: {sub.attempt_no}",
        f"Kind: {kind}",
        f"Category: {category or 'unknown'}",
        "",
        (summary or "").strip(),
    ]
    if action_items:
        lines.append("")
        lines.append("Action items:")
        for item in action_items:
            lines.append(f"- {item}")
    return "\n".join(lines).strip()


class ReworkService:
    def __init__(self, deps: ReworkDeps):
        self.d = deps

    def tick(self) -> dict[str, int]:
        settings = self.d.settings_fn()
        rep = dict.fromkeys(("detected", "queued", "exhausted", "unknown", "finished"), 0)
        self._finish(rep)
        self._detect(settings, rep)
        pause = effective_pause(settings.pause, self.d.redis_state.get_pause())
        if pause == Pause.none:
            self._dispatch(settings, rep)
        return rep

    def _finish(self, rep: dict[str, int]) -> None:
        with session_scope(self.d.engine) as s:
            active_rejs = list(s.scalars(select(Rejection).where(Rejection.status == "reworking")))
            for rej in active_rejs:
                task = s.scalar(
                    select(Task)
                    .where(Task.rework_of_submission_id == rej.submission_id)
                    .order_by(Task.created_at.desc())
                    .limit(1)
                )
                if task is None or task.state not in COMPLETED_STATES:
                    continue
                new_sub = s.scalar(
                    select(Submission)
                    .where(Submission.rework_of_submission_id == rej.submission_id)
                    .limit(1)
                )
                rej.status = "done" if new_sub is not None else "failed"
                add_event(
                    s,
                    "rework_finished",
                    {"rejection_id": rej.id, "status": rej.status, "task_state": task.state},
                    task_id=task.id,
                    problem_id=rej.problem_id,
                )
                rep["finished"] += 1

    def _detect(self, settings: Settings, rep: dict[str, int]) -> None:
        from tlmc.gh import GhClient

        cfg = settings.rework
        with session_scope(self.d.engine) as s:
            max_attempt_sq = (
                select(Submission.problem_id, func.max(Submission.attempt_no).label("max_attempt"))
                .group_by(Submission.problem_id)
                .subquery()
            )
            existing_rej_sq = select(Rejection.submission_id).subquery()
            rows = list(
                s.scalars(
                    select(Submission)
                    .join(
                        max_attempt_sq,
                        (Submission.problem_id == max_attempt_sq.c.problem_id)
                        & (Submission.attempt_no == max_attempt_sq.c.max_attempt),
                    )
                    .where(
                        Submission.pr_state.in_(("open", "closed")),
                        Submission.pr_number.is_not(None),
                        Submission.id.not_in(select(existing_rej_sq.c.submission_id)),
                    )
                    .order_by(Submission.id)
                )
            )
            candidates = [
                (sub.id, sub.problem_id, sub.pr_number, sub.pr_state, list(sub.pr_comments or []))
                for sub in rows
            ]

        lease = None
        active_gh = self.d.gh
        gh_pool = self.d.github_pool
        if gh_pool is not None and gh_pool.has_accounts("sync"):
            lease, _, _ = gh_pool.acquire("sync")
            if lease is not None:
                active_gh = GhClient(lease.token)
        try:
            for sub_id, pid, pr_number, pr_state, pr_comments in candidates:
                kind = should_detect(cfg.detect, pr_state, pr_comments)
                if kind is None:
                    continue
                try:
                    raw = collect_raw(active_gh, settings.upstream_repo, pr_number)
                except GhError as exc:
                    log.warning("collect_raw failed for PR #%s: %s", pr_number, exc)
                    continue
                summ = self.d.summarizer.summarize(raw)
                status = "pending" if summ.known else "reason_unknown"
                with session_scope(self.d.engine) as s:
                    if s.scalar(select(Rejection.id).where(Rejection.submission_id == sub_id)) is not None:
                        continue
                    s.add(
                        Rejection(
                            submission_id=sub_id,
                            problem_id=pid,
                            kind=kind,
                            raw=raw,
                            category=summ.category,
                            summary=summ.summary,
                            action_items=summ.action_items,
                            status=status,
                        )
                    )
                    ev = "rework_rejection_detected" if summ.known else "rework_reason_unknown"
                    add_event(
                        s,
                        ev,
                        {"submission_id": sub_id, "pr_number": pr_number, "kind": kind, "category": summ.category},
                        problem_id=pid,
                    )
                rep["detected"] += 1
                if not summ.known:
                    rep["unknown"] += 1
        finally:
            if lease is not None and gh_pool is not None:
                gh_pool.release(lease)

    def _dispatch(self, settings: Settings, rep: dict[str, int]) -> None:
        now = self.d.clock()
        limit = concurrency_limit(settings, self.d.redis_state, now.timestamp())
        to_spawn: list[tuple[int, str]] = []

        with session_scope(self.d.engine) as s:
            active = count_active(s)
            pending = list(
                s.scalars(select(Rejection).where(Rejection.status == "pending").order_by(Rejection.detected_at, Rejection.id))
            )
            for rej in pending:
                prob = s.get(Problem, rej.problem_id, with_for_update=True)
                if prob is None or prob.upstream_status != UpstreamStatus.open:
                    rej.status = "abandoned"
                    continue
                if submission_count(s, prob.id) >= effective_limit(settings, prob):
                    prob.local_status = LocalStatus.resubmit_exhausted
                    rej.status = "exhausted"
                    add_event(
                        s,
                        "rework_exhausted",
                        {"submission_id": rej.submission_id, "limit": effective_limit(settings, prob)},
                        problem_id=prob.id,
                    )
                    rep["exhausted"] += 1
                    continue
                if active + len(to_spawn) >= limit:
                    break
                sub = s.get(Submission, rej.submission_id)
                if sub is None:
                    rej.status = "abandoned"
                    continue
                ctx_text = _format_context(sub, rej.kind, rej.category, rej.summary, list(rej.action_items or []))
                try:
                    with s.begin_nested():
                        task = create_rework_task(s, prob.id, sub.id, ctx_text)
                        rej.status = "reworking"
                except (ValueError, IntegrityError):
                    continue
                to_spawn.append((rej.id, str(task.id)))

        for _rej_id, tid in to_spawn:
            pid = self.d.spawner.spawn_worker(tid)
            with session_scope(self.d.engine) as s:
                t = s.get(Task, tid)
                if t is not None:
                    t.pid = pid
            rep["queued"] += 1


def build_service(ctx, spawner) -> ReworkService:
    from tlmc.paths import var_dir
    from tlmc.wiring import build_account_pool, build_github_pool, runner_for_lease

    pool = build_account_pool(ctx)
    gh_pool = build_github_pool(ctx)
    summarizers: list[Summarizer] = [
        ManagedAgentSummarizer(
            account_pool=pool,
            runner_factory=lambda lease, *, role="rework", timeout_hours=None, extra_options=None: runner_for_lease(
                load_settings(),
                lease,
                role=role,
                timeout_hours=timeout_hours,
                extra_options=extra_options,
            ),
            settings_fn=load_settings,
            engine=ctx.engine,
            redis_state=ctx.redis_state,
            workdir_base=var_dir() / "tmp",
        ),
        HeuristicSummarizer(),
    ]
    return ReworkService(
        ReworkDeps(
            engine=ctx.engine,
            settings_fn=load_settings,
            redis_state=ctx.redis_state,
            gh=ctx.gh,
            spawner=spawner,
            summarizer=ChainSummarizer(summarizers),
            github_pool=gh_pool,
        )
    )


def run_pr_rework(
    service: ReworkService,
    stop: threading.Event,
    heartbeat_fn: Callable[[], None] | None = None,
) -> None:
    rs = service.d.redis_state
    owner = f"{socket.gethostname()}:{os.getpid()}"
    hb = heartbeat_fn or (lambda: rs.service_heartbeat("pr-rework"))

    def tick() -> None:
        if not rs.acquire_lock("pr-rework", owner, LOCK_TTL_S):
            log.info("pr-rework lock is held by another instance")
            return
        rep = service.tick()
        if any(rep.values()):
            log.info("pr-rework tick: %s", rep)
        service.d.spawner.reap()

    try:
        run_loop("pr-rework", tick, lambda: load_settings().rework.poll_minutes * 60, stop, heartbeat_fn=hb)
    finally:
        rs.release_lock("pr-rework", owner)
