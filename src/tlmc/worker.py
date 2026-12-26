"""Per-task worker: drives one task through the state machine (spec §5, §6)."""

from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Protocol

from sqlalchemy import Engine, select

from tlmc.agents.base import AgentRequest, AgentResult, AgentRunner, FailureKind
from tlmc.checker import CheckResult
from tlmc.config import Settings
from tlmc.ctx import history as ctx_history
from tlmc.db.models import AgentRun, Problem, Round, Submission, Task
from tlmc.db.repo import add_event, close_orphaned_runs, set_unprovable, transition
from tlmc.db.session import session_scope, utcnow
from tlmc.isolation import build_isolation_spec
from tlmc.pause import effective_pause
from tlmc.prompts import (
    prover_feedback_prompt,
    prover_initial_prompt,
    prover_resume_prompt,
    prover_rework_prompt,
    review_prompt,
)
from tlmc.redis_state import RedisState
from tlmc.reviewer import parse_verdict
from tlmc.states import COMPLETED_STATES, PAUSED_STATES, LocalStatus, Pause, UnprovableCategory, UpstreamStatus
from tlmc.states import TaskState as S
from tlmc.workspace import (
    ContractError,
    create_review_sandbox,
    create_task_workspace,
    read_result,
    write_rework_files,
)

log = logging.getLogger(__name__)
QUOTA_RETRY = timedelta(minutes=15)
RATE_RETRY = timedelta(minutes=10)
_MAX_FAILURE_KIND_LEN = 24
_MAX_FAILURE_CODE_LEN = 64


def _clip_str(val: object, limit: int) -> str | None:
    if val is None:
        return None
    text = str(val)
    return text[:limit] if len(text) > limit else text


def _single_quota_provider(cli: str) -> str:
    if cli == "zcode":
        return "glm"
    if cli == "agy":
        return "gemini"
    return cli


class Submitter(Protocol):
    def submit(self, task_id: uuid.UUID) -> S: ...


@dataclass
class WorkerDeps:
    engine: Engine
    settings_fn: Callable[[], Settings]
    redis_state: RedisState
    prover: AgentRunner
    reviewer: AgentRunner
    quota: object
    checker: Callable[[Path, str], CheckResult]
    submitter: Submitter | None
    lean_template: Path
    runs_base: Path
    reviews_base: Path
    archive_base: Path
    rules_md: str
    heartbeat_s: float = 30.0
    account_pool: object | None = None
    runner_factory: Callable[..., AgentRunner] | None = None


class Worker:
    def __init__(self, task_id: uuid.UUID, deps: WorkerDeps):
        self.task_id = task_id
        self.deps = deps
        self.cancel = threading.Event()
        self._stop_bg = threading.Event()
        self._active_lease = None

    def _managed(self) -> bool:
        pool = self.deps.account_pool
        return pool is not None and pool.has_agent_accounts()

    # ---------------------------------------------------------------- helpers
    def _settings(self) -> Settings:
        return self.deps.settings_fn()

    def _task(self) -> Task:
        with session_scope(self.deps.engine) as s:
            return s.get(Task, self.task_id)

    def _move(self, dst: S, local_status: str | None = None, **fields) -> None:
        with session_scope(self.deps.engine) as s:
            t = transition(s, self.task_id, dst, **fields)
            if local_status:
                s.get(Problem, t.problem_id).local_status = local_status

    def _pause_level(self) -> Pause:
        return effective_pause(self._settings().pause, self.deps.redis_state.get_pause())

    def _background(self) -> None:
        rs, tid = self.deps.redis_state, str(self.task_id)
        while not self._stop_bg.is_set():
            rs.heartbeat(tid, ttl=max(90, int(self.deps.heartbeat_s * 3)))
            lease = self._active_lease
            if lease is not None and self.deps.account_pool is not None:
                self.deps.account_pool.renew_lease(lease)
            if self._pause_level() == Pause.stop:
                self.cancel.set()
            self._stop_bg.wait(self.deps.heartbeat_s)

    def _round(self, s, task: Task) -> Round:
        r = s.scalar(select(Round).where(Round.task_id == task.id, Round.n == task.round))
        if r is None:
            r = Round(task_id=task.id, n=task.round, status="proving")
            s.add(r)
            s.flush()
        return r

    def _begin_run(
        self,
        task: Task,
        role: str,
        agent: str,
        req: AgentRequest,
        account_id: uuid.UUID | None = None,
        *,
        account_provider: str | None = None,
        agent_profile: str | None = None,
        model: str | None = None,
        thinking_effort: str | None = None,
    ) -> int:
        orphaned: list[int] = []
        with session_scope(self.deps.engine) as s:
            orphaned = close_orphaned_runs(s, task.id, failure_code="worker_lost")
            run = AgentRun(
                task_id=task.id,
                round_n=task.round,
                account_id=account_id,
                account_provider=account_provider,
                agent=agent,
                agent_profile=agent_profile,
                model=model,
                thinking_effort=thinking_effort,
                role=role,
                session_id=req.resume_session,
                command=[],
                cwd=str(req.cwd),
                exit_code=None,
                timed_out=False,
                started_at=utcnow(),
                ended_at=None,
                archived=False,
            )
            s.add(run)
            s.flush()
            run_id = run.id
        for old_id in orphaned:
            self.deps.redis_state.archive_enqueue({"agent_run_id": old_id})
        return run_id

    def _finish_run(self, run_id: int, res: AgentResult) -> int:
        with session_scope(self.deps.engine) as s:
            run = s.get(AgentRun, run_id)
            if run is not None:
                run.agent = res.agent
                run.session_id = res.session_id or run.session_id
                run.command = res.command
                run.exit_code = res.exit_code
                run.timed_out = res.failure == FailureKind.timeout
                run.failure_kind = _clip_str(res.failure, _MAX_FAILURE_KIND_LEN)
                run.failure_code = _clip_str(res.failure_code, _MAX_FAILURE_CODE_LEN)
                run.input_tokens = res.input_tokens
                run.output_tokens = res.output_tokens
                run.cache_hit_tokens = res.cache_hit_tokens
                run.cache_miss_tokens = res.cache_miss_tokens
                run.started_at = res.started_at
                run.ended_at = res.ended_at
        self.deps.redis_state.archive_enqueue({"agent_run_id": run_id})
        return run_id

    def _abort_run(self, run_id: int, failure_code: str = "exception") -> None:
        with session_scope(self.deps.engine) as s:
            run = s.get(AgentRun, run_id)
            if run is not None and run.ended_at is None:
                run.failure_kind = FailureKind.crash
                run.failure_code = _clip_str(failure_code, _MAX_FAILURE_CODE_LEN)
                run.ended_at = utcnow()
        self.deps.redis_state.archive_enqueue({"agent_run_id": run_id})

    def _record_run(
        self,
        task: Task,
        role: str,
        req: AgentRequest,
        res: AgentResult,
        account_id: uuid.UUID | None = None,
        *,
        account_provider: str | None = None,
        agent_profile: str | None = None,
        model: str | None = None,
        thinking_effort: str | None = None,
    ) -> int:
        run_id = self._begin_run(
            task,
            role,
            res.agent,
            req,
            account_id=account_id,
            account_provider=account_provider,
            agent_profile=agent_profile,
            model=model,
            thinking_effort=thinking_effort,
        )
        return self._finish_run(run_id, res)

    # ---------------------------------------------------------------- main loop
    def run(self) -> S:
        with session_scope(self.deps.engine) as s:
            s.get(Task, self.task_id).pid = os.getpid()
        bg = threading.Thread(target=self._background, daemon=True)
        bg.start()
        try:
            while True:
                task = self._task()
                state = S(task.state)
                if state in COMPLETED_STATES:
                    return state
                if state in PAUSED_STATES:
                    if getattr(self, "_entered", False):
                        return state
                    if state == S.PAUSED_MANUAL and self._pause_level() != Pause.none:
                        return state
                    self._move(S(task.resume_stage or S.PROVING), pause_reason=None, resume_after=None)
                    continue
                self._entered = True
                if self._pause_level() == Pause.stop:
                    self._move(S.PAUSED_MANUAL, resume_stage=S.PROVING if state == S.QUEUED else state,
                               pause_reason="global stop")
                    continue
                if self._upstream_solved(task):
                    self._move(S.ABORTED, local_status=LocalStatus.solved_upstream, pause_reason="solved upstream")
                    continue
                handler = {S.QUEUED: self._start, S.PROVING: self._prove, S.CHECKING: self._check,
                           S.REVIEWING: self._review, S.READY_TO_SUBMIT: self._submit}[state]
                if handler(task) == "wait":
                    return state
        finally:
            self._stop_bg.set()
            self.deps.redis_state.clear_heartbeat(str(self.task_id))

    def _upstream_solved(self, task: Task) -> bool:
        with session_scope(self.deps.engine) as s:
            return s.get(Problem, task.problem_id).upstream_status != UpstreamStatus.open

    # ---------------------------------------------------------------- stages
    def _start(self, task: Task) -> None:
        prev_sub_dir: Path | None = None
        with session_scope(self.deps.engine) as s:
            statement = s.get(Problem, task.problem_id).statement_md
            if task.rework_of_submission_id is not None:
                prev_sub = s.get(Submission, task.rework_of_submission_id)
                if prev_sub is not None:
                    prev_task = s.get(Task, prev_sub.task_id)
                    if prev_task is not None and prev_task.workspace_path:
                        cand = Path(prev_task.workspace_path) / "submission"
                        if cand.is_dir():
                            prev_sub_dir = cand
        ws = create_task_workspace(self.deps.runs_base, task.problem_id, str(task.id), statement,
                                   self.deps.rules_md, self._settings(), self.deps.lean_template)
        if task.rework_context:
            write_rework_files(ws, task.rework_context, prev_sub_dir)
        self._move(S.PROVING, workspace_path=str(ws))

    def _gate(self, provider: str, stage: S) -> bool:
        role = "reviewer" if stage == S.REVIEWING else "prover"
        st = self.deps.quota.check(provider, role=role)
        if st.ok:
            return True
        self._move(S.PAUSED_QUOTA, resume_stage=stage, pause_reason=f"{provider} quota: {st.reason}",
                   resume_after=st.resume_after or utcnow() + QUOTA_RETRY)
        return False

    def _failure(self, res: AgentResult, stage: S, task: Task) -> None:
        settings = self._settings()
        reason = f"{res.agent} {res.failure} {res.failure_code or ''}".strip()
        if res.failure == FailureKind.quota:
            self._move(S.PAUSED_QUOTA, resume_stage=stage, pause_reason=reason,
                       resume_after=res.reset_at or utcnow() + QUOTA_RETRY)
        elif res.failure == FailureKind.rate_limit:
            if settings.adaptive_concurrency and not self._managed():
                self.deps.redis_state.on_rate_limited(settings.max_parallel, utcnow().timestamp())
            self._move(S.PAUSED_QUOTA, resume_stage=stage, pause_reason=reason, resume_after=utcnow() + RATE_RETRY)
        elif res.failure == FailureKind.interrupted:
            self._move(S.PAUSED_MANUAL, resume_stage=stage, pause_reason=reason)
        elif res.failure == FailureKind.timeout and stage == S.PROVING:
            self._budget_exhausted(task, f"prover timeout after {settings.prover.timeout_hours} h")
        else:
            self._move(S.CRASHED, resume_stage=stage, pause_reason=reason, crash_count=task.crash_count + 1)

    def _budget_exhausted(self, task: Task, why: str) -> None:
        with session_scope(self.deps.engine) as s:
            transition(s, task.id, S.FAILED_BUDGET, pause_reason=why)
            set_unprovable(s, task.problem_id, UnprovableCategory.beyond_budget, None)

    def _send_back(self, task: Task, source: str, feedback: str) -> None:
        if task.round + 1 > self._settings().review.max_rounds:
            self._budget_exhausted(task, f"round budget exhausted after {source} rejection")
            return
        with session_scope(self.deps.engine) as s:
            r = self._round(s, task)
            r.status, r.finished_at = f"rejected_{source}", utcnow()
            transition(s, task.id, S.PROVING, round=task.round + 1, last_feedback=f"[{source}]\n{feedback}")

    def _prove(self, task: Task) -> None:
        settings = self._settings()
        ws = Path(task.workspace_path)
        resume_sid = task.prover_session_id or task.zcode_session_id
        lease = None
        runner = self.deps.prover
        if self._managed():
            pool = self.deps.account_pool
            lease, block_reason, resume_at = pool.acquire_agent(
                "prover",
                settings.resolve_chain("prover"),
                pinned_account_id=task.prover_account_id,
                pinned_coding_agent=task.prover_coding_agent,
                pinned_model=task.prover_model,
                pinned_thinking_effort=task.prover_thinking_effort,
                pinned_profile=task.prover_agent_profile,
                policy=settings.prover.selection_policy,
            )
            if lease is None:
                self._move(S.PAUSED_QUOTA, resume_stage=S.PROVING,
                           pause_reason=f"prover account unavailable: {block_reason}",
                           resume_after=resume_at or utcnow() + QUOTA_RETRY)
                return
            with session_scope(self.deps.engine) as s:
                t = s.get(Task, task.id)
                t.prover_account_id = lease.account.id
                t.prover_agent_profile = lease.agent_profile
                t.prover_coding_agent = lease.coding_agent or settings.prover.cli
                t.prover_provider = lease.provider
                t.prover_model = lease.model or settings.prover.model
                t.prover_thinking_effort = lease.thinking_effort
            runner = self.deps.runner_factory(lease) if self.deps.runner_factory else self.deps.prover
        elif not self._gate(_single_quota_provider(settings.prover.cli), S.PROVING):
            return

        fs_isolated = settings.isolation.filesystem_active("prover")
        if resume_sid is None:
            if task.rework_context:
                prompt = prover_rework_prompt(settings.review.max_rounds, task.rework_context)
            else:
                prompt = prover_initial_prompt(task.problem_id, settings.review.max_rounds, isolated=fs_isolated)
        elif task.last_feedback:
            prompt = prover_feedback_prompt(task.round, settings.review.max_rounds, task.last_feedback)
        else:
            prompt = prover_resume_prompt(task.round)
        with session_scope(self.deps.engine) as s:
            self._round(s, task)
            if fs_isolated:
                (ws / "problem").mkdir(parents=True, exist_ok=True)
                (ws / "problem" / "HISTORY.md").write_text(
                    ctx_history(s, task.problem_id, redact_external=True),
                    encoding="utf-8",
                )
        (ws / "result.json").unlink(missing_ok=True)
        req = AgentRequest(
            "prover", prompt, ws, settings.prover.timeout_hours * 3600,
            resume_session=resume_sid, cancel=self.cancel, log_dir=ws / ".tlmc" / "logs",
            env_overrides=lease.env_overrides if lease else None,
            isolation=build_isolation_spec(settings, "prover", lean_tpl=self.deps.lean_template),
        )
        p_primary = settings.resolve_chain("prover")[0]
        run_id = self._begin_run(
            task,
            "prover",
            getattr(runner, "name", None) or (lease.coding_agent if lease else p_primary.coding_agent) or settings.prover.cli,
            req,
            account_id=lease.account.id if lease else None,
            account_provider=lease.provider if lease else p_primary.account_provider,
            agent_profile=lease.agent_profile if lease else p_primary.profile_name,
            model=(lease.model if lease else p_primary.model),
            thinking_effort=(lease.thinking_effort if lease else p_primary.thinking_effort),
        )
        res = None
        self._active_lease = lease
        try:
            res = runner.run(req)
        finally:
            self._active_lease = None
            if lease is not None:
                toks = (res.input_tokens or 0) + (res.output_tokens or 0) if res else 0
                self.deps.account_pool.release_agent(
                    lease,
                    failure=res.failure if res else FailureKind.crash,
                    failure_code=res.failure_code if res else "exception",
                    reset_at=res.reset_at if res else None,
                    tokens_used=toks,
                )
            if res is not None:
                self._finish_run(run_id, res)
            else:
                self._abort_run(run_id)
        if res.session_id and res.session_id != resume_sid:
            with session_scope(self.deps.engine) as s:
                t = s.get(Task, task.id)
                t.prover_session_id = res.session_id
                if res.agent == "zcode" or (lease is not None and lease.coding_agent == "zcode"):
                    t.zcode_session_id = res.session_id
        if not res.ok:
            self._failure(res, S.PROVING, self._task())
            return
        task = self._task()
        try:
            result = read_result(ws)
        except ContractError as exc:
            self._send_back(task, "contract", str(exc))
            return
        if result.verdict == "unprovable":
            dst = self.deps.archive_base / task.problem_id / str(task.id) / "UNPROVABLE.md"
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ws / "UNPROVABLE.md", dst)
            with session_scope(self.deps.engine) as s:
                transition(s, task.id, S.UNPROVABLE, outcome="unprovable", last_feedback=None)
                set_unprovable(s, task.problem_id, result.unprovable_category, str(dst))
            return
        nxt = S.REVIEWING if settings.review.mode == "gemini_only" else S.CHECKING
        self._move(nxt, outcome=result.verdict, last_feedback=None)

    def _check(self, task: Task) -> None:
        ws = Path(task.workspace_path)
        result = self.deps.checker(ws, read_result(ws).main_theorem)
        with session_scope(self.deps.engine) as s:
            self._round(s, task).check_result = result.to_dict()
        if result.ok:
            self._move(S.REVIEWING)
        else:
            self._send_back(task, "check", result.feedback())

    def _review(self, task: Task) -> None:
        settings = self._settings()
        ws = Path(task.workspace_path)
        prior = None
        if settings.review.mode == "layered_with_prior" and task.round > 1:
            candidate = ws / ".tlmc" / "reviews" / f"round-{task.round - 1}.json"
            prior = candidate if candidate.exists() else None

        rev_isolation = build_isolation_spec(settings, "reviewer", lean_tpl=self.deps.lean_template)
        r_primary = settings.resolve_chain("reviewer")[0]
        if not self._managed():
            if not self._gate(_single_quota_provider(settings.reviewer.cli), S.REVIEWING):
                return
            sb = create_review_sandbox(self.deps.reviews_base, ws, str(task.id), task.round,
                                       self.deps.lean_template, prior, settings=settings)
            req = AgentRequest("reviewer", review_prompt(task.problem_id, prior is not None), sb,
                               settings.reviewer.timeout_hours * 3600, cancel=self.cancel,
                               log_dir=sb.parent / f"logs-{task.round}",
                               isolation=rev_isolation)
            run_id = self._begin_run(
                task,
                "reviewer",
                getattr(self.deps.reviewer, "name", None) or r_primary.coding_agent or settings.reviewer.cli,
                req,
                account_provider=r_primary.account_provider,
                agent_profile=r_primary.profile_name,
                model=r_primary.model,
                thinking_effort=r_primary.thinking_effort,
            )
            res = None
            try:
                res = self.deps.reviewer.run(req)
            finally:
                if res is not None:
                    self._finish_run(run_id, res)
                else:
                    self._abort_run(run_id)
            lease = None
        else:
            pool = self.deps.account_pool
            prover_chain_primary = settings.resolve_chain("prover")[0]
            excl = (
                (task.prover_provider or prover_chain_primary.account_provider)
                if settings.review.require_distinct_provider
                else None
            )
            res = None
            lease = None
            for attempt in range(2):
                lease, block_reason, resume_at = pool.acquire_agent(
                    "reviewer",
                    settings.resolve_chain("reviewer"),
                    exclude_provider=excl,
                    policy=settings.reviewer.selection_policy,
                )
                if lease is None:
                    if res is not None:
                        self._failure(res, S.REVIEWING, self._task())
                    else:
                        self._move(S.PAUSED_QUOTA, resume_stage=S.REVIEWING,
                                   pause_reason=f"reviewer account unavailable: {block_reason}",
                                   resume_after=resume_at or utcnow() + QUOTA_RETRY)
                    return
                sb = create_review_sandbox(self.deps.reviews_base, ws, str(task.id), task.round,
                                           self.deps.lean_template, prior, settings=settings)
                req = AgentRequest(
                    "reviewer", review_prompt(task.problem_id, prior is not None), sb,
                    settings.reviewer.timeout_hours * 3600, cancel=self.cancel,
                    log_dir=sb.parent / f"logs-{task.round}", env_overrides=lease.env_overrides,
                    isolation=rev_isolation,
                )
                runner = self.deps.runner_factory(lease) if self.deps.runner_factory else self.deps.reviewer
                run_id = self._begin_run(
                    task,
                    "reviewer",
                    getattr(runner, "name", None) or lease.coding_agent or r_primary.coding_agent or settings.reviewer.cli,
                    req,
                    account_id=lease.account.id,
                    account_provider=lease.provider,
                    agent_profile=lease.agent_profile,
                    model=lease.model or r_primary.model,
                    thinking_effort=lease.thinking_effort,
                )
                self._active_lease = lease
                res = None
                try:
                    res = runner.run(req)
                finally:
                    self._active_lease = None
                    toks = (res.input_tokens or 0) + (res.output_tokens or 0) if res else 0
                    pool.release_agent(
                        lease,
                        failure=res.failure if res else FailureKind.crash,
                        failure_code=res.failure_code if res else "exception",
                        reset_at=res.reset_at if res else None,
                        tokens_used=toks,
                    )
                    if res is not None:
                        self._finish_run(run_id, res)
                    else:
                        self._abort_run(run_id)
                if res.ok or res.failure not in (FailureKind.rate_limit, FailureKind.quota) or attempt == 1:
                    break

        if not res.ok:
            self._failure(res, S.REVIEWING, self._task())
            return
        try:
            verdict = parse_verdict(res.output_text)
        except ValueError as exc:
            with session_scope(self.deps.engine) as s:
                add_event(s, "review_unparseable", {"error": str(exc)[:500]}, task_id=task.id)
            self._move(S.CRASHED, resume_stage=S.REVIEWING, pause_reason="unparseable review",
                       crash_count=task.crash_count + 1)
            return
        report = ws / ".tlmc" / "reviews" / f"round-{task.round}.json"
        report.write_text(json.dumps(verdict.model_dump(by_alias=True), indent=2), encoding="utf-8")
        with session_scope(self.deps.engine) as s:
            r = self._round(s, task)
            r.review_verdict, r.review_report_path = verdict.model_dump(by_alias=True), str(report)
            r.reviewer_session_id = res.session_id
            if lease is not None:
                r.reviewer_account_id = lease.account.id
                r.reviewer_agent_profile = lease.agent_profile
                r.reviewer_coding_agent = lease.coding_agent or res.agent
                r.reviewer_provider = lease.provider
                r.reviewer_model = lease.model or settings.reviewer.model
                r.reviewer_thinking_effort = lease.thinking_effort
                if (lease.coding_agent or res.agent) == "agy":
                    r.gemini_conversation_id = res.session_id
            else:
                r.reviewer_agent_profile = r_primary.profile_name
                r.reviewer_coding_agent = res.agent
                r.reviewer_provider = r_primary.account_provider
                r.reviewer_model = r_primary.model
                r.reviewer_thinking_effort = r_primary.thinking_effort
                if res.agent == "agy":
                    r.gemini_conversation_id = res.session_id
        if verdict.accepted:
            with session_scope(self.deps.engine) as s:
                r = self._round(s, task)
                r.status, r.finished_at = "accepted", utcnow()
            self._move(S.READY_TO_SUBMIT, local_status=LocalStatus.ready_to_submit)
        else:
            self._send_back(task, "review", report.read_text(encoding="utf-8"))

    def _submit(self, task: Task) -> str | None:
        settings = self._settings()
        if settings.dry_run or self.deps.submitter is None:
            return "wait"
        mode = (
            settings.rework.effective_mode(settings.submit.mode)
            if task.rework_of_submission_id is not None
            else settings.submit.mode
        )
        if mode == "manual" and not task.submit_approved:
            return "wait"
        final = self.deps.submitter.submit(task.id)
        return "wait" if final == S.READY_TO_SUBMIT else None
