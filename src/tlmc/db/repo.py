"""Persistence operations shared by services."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tlmc.db.models import AgentRun, Event, Problem, Task
from tlmc.db.session import utcnow
from tlmc.states import COMPLETED_STATES, LocalStatus, TaskState, UpstreamStatus, can_transition


@dataclass
class ProblemSnapshot:
    id: str
    statement_md: str
    statement_sha256: str
    upstream_status: str
    first_solver: str | None
    foreign_open_prs: list[dict]


@dataclass
class UpsertCounts:
    new: int = 0
    newly_solved: int = 0
    statement_changed: int = 0
    foreign_pr: int = 0


class IllegalTransition(Exception):
    pass


def _json_safe(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def add_event(
    s: Session, type: str, payload: dict, task_id: uuid.UUID | None = None, problem_id: str | None = None
) -> None:
    s.add(Event(task_id=task_id, problem_id=problem_id, type=type,
                payload={k: _json_safe(v) for k, v in payload.items()}))


def upsert_problems(s: Session, snaps: Iterable[ProblemSnapshot], now: datetime) -> UpsertCounts:
    counts = UpsertCounts()
    existing = {p.id: p for p in s.scalars(select(Problem))}
    for sn in snaps:
        solved = sn.upstream_status != UpstreamStatus.open
        p = existing.get(sn.id)
        if p is None:
            p = Problem(
                id=sn.id,
                statement_md=sn.statement_md,
                statement_sha256=sn.statement_sha256,
                upstream_status=sn.upstream_status,
                first_solver=sn.first_solver,
                foreign_open_prs=sn.foreign_open_prs,
                local_status=LocalStatus.solved_upstream if solved else LocalStatus.available,
                last_synced_at=now,
            )
            s.add(p)
            counts.new += 1
        else:
            if p.upstream_status == UpstreamStatus.open and solved:
                counts.newly_solved += 1
                add_event(s, "upstream_solved", {"status": sn.upstream_status}, problem_id=p.id)
                if p.local_status == LocalStatus.available:
                    p.local_status = LocalStatus.solved_upstream
            if p.statement_sha256 != sn.statement_sha256:
                counts.statement_changed += 1
                add_event(s, "statement_changed", {"old": p.statement_sha256, "new": sn.statement_sha256},
                          problem_id=p.id)
            p.statement_md = sn.statement_md
            p.statement_sha256 = sn.statement_sha256
            p.upstream_status = sn.upstream_status
            p.first_solver = sn.first_solver
            p.foreign_open_prs = sn.foreign_open_prs
            p.last_synced_at = now
        if sn.foreign_open_prs:
            counts.foreign_pr += 1
    s.flush()
    return counts


def select_candidates(s: Session, limit: int, order: Literal["triage", "id"]) -> list[str]:
    q = select(Problem.id).where(
        Problem.upstream_status == UpstreamStatus.open,
        Problem.local_status == LocalStatus.available,
        func.jsonb_array_length(Problem.foreign_open_prs) == 0,
    )
    if order == "triage":
        q = q.where(Problem.triage_score.is_not(None)).order_by(Problem.triage_score.desc(), Problem.id)
    else:
        q = q.order_by(Problem.id)
    return list(s.scalars(q.limit(limit).with_for_update(skip_locked=True)))


def create_task(s: Session, problem_id: str) -> Task:
    p = s.get(Problem, problem_id, with_for_update=True)
    if p is None or p.local_status != LocalStatus.available:
        raise ValueError(f"problem {problem_id} is not available")
    p.local_status = LocalStatus.in_progress
    t = Task(id=uuid.uuid4(), problem_id=problem_id, state=TaskState.QUEUED, round=1)
    s.add(t)
    s.flush()
    add_event(s, "transition", {"from": None, "to": TaskState.QUEUED}, task_id=t.id, problem_id=problem_id)
    return t


def transition(s: Session, task_id: uuid.UUID, dst: TaskState, **fields: Any) -> Task:
    t = s.get(Task, task_id, with_for_update=True)
    if t is None:
        raise ValueError(f"task {task_id} not found")
    src = TaskState(t.state)
    if not can_transition(src, dst):
        raise IllegalTransition(f"{src} -> {dst}")
    for key, value in fields.items():
        setattr(t, key, value)
    t.state = dst
    if dst in COMPLETED_STATES:
        t.finished_at = utcnow()
    add_event(s, "transition", {"from": src, "to": dst, **fields}, task_id=t.id, problem_id=t.problem_id)
    s.flush()
    return t


def close_orphaned_runs(
    s: Session,
    task_id: uuid.UUID,
    *,
    now: datetime | None = None,
    failure_code: str = "worker_lost",
) -> list[int]:
    """Close any unfinished AgentRun rows left behind by a crashed worker."""
    ended = now or utcnow()
    orphans = list(
        s.scalars(
            select(AgentRun).where(
                AgentRun.task_id == task_id,
                AgentRun.ended_at.is_(None),
            )
        )
    )
    closed_ids: list[int] = []
    for run in orphans:
        if not run.failure_kind:
            run.failure_kind = "crash"
        if not run.failure_code:
            run.failure_code = failure_code[:64]
        run.ended_at = ended
        closed_ids.append(run.id)
    if closed_ids:
        s.flush()
    return closed_ids


def set_unprovable(s: Session, problem_id: str, category: str, report_path: str | None) -> None:
    p = s.get(Problem, problem_id, with_for_update=True)
    p.local_status = LocalStatus.unprovable
    p.unprovable_category = category
    p.unprovable_report_path = report_path
    add_event(s, "unprovable", {"category": category, "report": report_path}, problem_id=problem_id)


def reset_problem(s: Session, problem_id: str) -> None:
    p = s.get(Problem, problem_id, with_for_update=True)
    if p is None:
        raise ValueError(f"problem {problem_id} not found")
    p.local_status = LocalStatus.available if p.upstream_status == UpstreamStatus.open else LocalStatus.solved_upstream
    p.unprovable_category = None
    p.unprovable_report_path = None
    add_event(s, "problem_reset", {}, problem_id=problem_id)
