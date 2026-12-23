"""Database helpers for PR rework tracking and submission limits."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tlmc.config import Settings
from tlmc.db.models import Problem, Rejection, Submission, Task
from tlmc.db.repo import add_event
from tlmc.states import LocalStatus, TaskState

CREATABLE_FROM = frozenset({LocalStatus.pr_closed, LocalStatus.submitted})


def submission_count(s: Session, problem_id: str) -> int:
    """Return total submission attempts recorded for ``problem_id``."""
    return s.scalar(select(func.count()).select_from(Submission).where(Submission.problem_id == problem_id)) or 0


def effective_limit(settings: Settings, problem: Problem) -> int:
    """Return the effective max submission limit for ``problem``."""
    return problem.rework_max_submissions or settings.rework.max_submissions_per_problem


def create_rework_task(s: Session, problem_id: str, prev_submission_id: int, context: str) -> Task:
    """Create a new QUEUED rework task for ``problem_id`` referencing ``prev_submission_id``."""
    p = s.get(Problem, problem_id, with_for_update=True)
    if p is None or p.local_status not in CREATABLE_FROM:
        raise ValueError(f"problem {problem_id} is not reworkable")
    p.local_status = LocalStatus.in_progress
    t = Task(
        id=uuid.uuid4(),
        problem_id=problem_id,
        state=TaskState.QUEUED,
        round=1,
        rework_of_submission_id=prev_submission_id,
        rework_context=context,
    )
    s.add(t)
    s.flush()
    add_event(s, "rework_task_created", {"prev_submission": prev_submission_id}, task_id=t.id, problem_id=problem_id)
    return t


def unlock(s: Session, problem_id: str, new_limit: int | None = None) -> int:
    """Unlock an exhausted problem by setting or bumping its per-problem submission limit."""
    p = s.get(Problem, problem_id, with_for_update=True)
    if p is None:
        raise ValueError(f"problem {problem_id} not found")
    count = submission_count(s, problem_id)
    if new_limit is not None and new_limit < 1:
        raise ValueError("limit must be >= 1")
    p.rework_max_submissions = new_limit if new_limit is not None else count + 1
    if p.local_status == LocalStatus.resubmit_exhausted:
        p.local_status = LocalStatus.pr_closed
    for r in s.scalars(select(Rejection).where(Rejection.problem_id == problem_id, Rejection.status == "exhausted")):
        r.status = "pending"
    add_event(s, "rework_unlocked", {"limit": p.rework_max_submissions}, problem_id=problem_id)
    return p.rework_max_submissions
