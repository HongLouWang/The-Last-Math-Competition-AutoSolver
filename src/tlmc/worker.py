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
from tlmc.db.models import AgentRun, Problem, Round, Task
from tlmc.db.repo import add_event, set_unprovable, transition
from tlmc.db.session import session_scope, utcnow
from tlmc.pause import effective_pause
from tlmc.prompts import prover_feedback_prompt, prover_initial_prompt, prover_resume_prompt, review_prompt
from tlmc.redis_state import RedisState
from tlmc.reviewer import parse_verdict
from tlmc.states import (COMPLETED_STATES, PAUSED_STATES, LocalStatus, Pause, TaskState as S,
                         UnprovableCategory, UpstreamStatus)
from tlmc.workspace import ContractError, create_review_sandbox, create_task_workspace, read_result

log = logging.getLogger(__name__)
QUOTA_RETRY = timedelta(minutes=15)
RATE_RETRY = timedelta(minutes=10)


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


class Worker:
    def __init__(self, task_id: uuid.UUID, deps: WorkerDeps):
        self.task_id = task_id
        self.deps = deps
        self.cancel = threading.Event()
        self._stop_bg = threading.Event()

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

    def _record_run(self, task: Task, role: str, req: AgentRequest, res: AgentResult) -> int:
        with session_scope(self.deps.engine) as s:
            run = AgentRun(task_id=task.id, round_n=task.round, agent=res.agent, role=role,
                           session_id=res.session_id, command=res.command, cwd=str(req.cwd),
                           exit_code=res.exit_code, timed_out=res.failure == FailureKind.timeout,
                           failure_kind=res.failure, failure_code=res.failure_code,
                           input_tokens=res.input_tokens, output_tokens=res.output_tokens,
                           started_at=res.started_at, ended_at=res.ended_at)
            s.add(run)
            s.flush()
            run_id = run.id
        self.deps.redis_state.archive_enqueue({"agent_run_id": run_id})
        return run_id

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
        with session_scope(self.deps.engine) as s:
            statement = s.get(Problem, task.problem_id).statement_md
        ws = create_task_workspace(self.deps.runs_base, task.problem_id, str(task.id), statement,
                                   self.deps.rules_md, self._settings(), self.deps.lean_template)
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
            if settings.adaptive_concurrency:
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
        if not self._gate("glm", S.PROVING):
            return
        ws = Path(task.workspace_path)
        if task.zcode_session_id is None:
            prompt = prover_initial_prompt(task.problem_id, settings.review.max_rounds)
        elif task.last_feedback:
            prompt = prover_feedback_prompt(task.round, settings.review.max_rounds, task.last_feedback)
        else:
            prompt = prover_resume_prompt(task.round)
        with session_scope(self.deps.engine) as s:
            self._round(s, task)
        (ws / "result.json").unlink(missing_ok=True)
        req = AgentRequest("prover", prompt, ws, settings.prover.timeout_hours * 3600,
                           resume_session=task.zcode_session_id, cancel=self.cancel, log_dir=ws / ".tlmc" / "logs")
        res = self.deps.prover.run(req)
        self._record_run(task, "prover", req, res)
        if res.session_id and res.session_id != task.zcode_session_id:
            with session_scope(self.deps.engine) as s:
                s.get(Task, task.id).zcode_session_id = res.session_id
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
        if not self._gate("gemini", S.REVIEWING):
            return
        ws = Path(task.workspace_path)
        prior = None
        if settings.review.mode == "layered_with_prior" and task.round > 1:
            candidate = ws / ".tlmc" / "reviews" / f"round-{task.round - 1}.json"
            prior = candidate if candidate.exists() else None
        sb = create_review_sandbox(self.deps.reviews_base, ws, str(task.id), task.round,
                                   self.deps.lean_template, prior)
        req = AgentRequest("reviewer", review_prompt(task.problem_id, prior is not None), sb,
                           settings.reviewer.timeout_hours * 3600, cancel=self.cancel, log_dir=sb.parent / f"logs-{task.round}")
        res = self.deps.reviewer.run(req)
        self._record_run(task, "reviewer", req, res)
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
            r.gemini_conversation_id, r.review_verdict, r.review_report_path = (
                res.session_id, verdict.model_dump(by_alias=True), str(report))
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
        if settings.submit.mode == "manual" and not task.submit_approved:
            return "wait"
        final = self.deps.submitter.submit(task.id)
        return "wait" if final == S.READY_TO_SUBMIT else None
