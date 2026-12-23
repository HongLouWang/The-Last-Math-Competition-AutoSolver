"""Shared task operations used by both the CLI and the Redis control channel."""

from __future__ import annotations

import uuid

from tlmc.db.models import Task
from tlmc.db.session import session_scope
from tlmc.states import TaskState


def approve_submission(ctx, spawner, task_id: uuid.UUID) -> str:
    """Approve a READY_TO_SUBMIT task and start its worker if appropriate.

    Returns one of ``"dry_run"``, ``"already_running"``, or ``"started"``.
    Raises ``LookupError`` if missing, ``ValueError`` if not in READY_TO_SUBMIT.
    """
    with session_scope(ctx.engine) as s:
        t = s.get(Task, task_id, with_for_update=True)
        if t is None:
            raise LookupError(f"task {task_id} not found")
        if t.state != TaskState.READY_TO_SUBMIT:
            raise ValueError(f"task {task_id} is {t.state}, not READY_TO_SUBMIT")
        t.submit_approved = True
        t.resume_after = None

    settings = ctx.settings
    if settings.dry_run:
        return "dry_run"
    if ctx.redis_state.is_alive(str(task_id)):
        return "already_running"
    if spawner is not None:
        spawner.spawn_worker(str(task_id))
    return "started"
