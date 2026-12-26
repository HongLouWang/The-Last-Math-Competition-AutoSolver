"""Shared task operations used by both the CLI and the Redis control channel."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select

from tlmc.config import load_settings
from tlmc.db.models import Account, AgentProfile, Task
from tlmc.db.repo import add_event
from tlmc.db.session import session_scope
from tlmc.states import TaskState

RESUMABLE_STATES = (TaskState.PAUSED_QUOTA, TaskState.PAUSED_MANUAL, TaskState.CRASHED)


class TaskRunningError(RuntimeError):
    """Raised when attempting a mutating operation on a task with an active worker heartbeat."""


def _current_settings(ctx):
    fn = getattr(ctx, "settings_fn", None)
    if callable(fn):
        return fn()
    cfg_path = getattr(ctx, "config_path", None)
    if cfg_path is not None:
        return load_settings(cfg_path)
    return ctx.settings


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

    settings = _current_settings(ctx)
    if settings.dry_run:
        return "dry_run"
    if ctx.redis_state.is_alive(str(task_id)):
        return "already_running"
    if spawner is not None:
        spawner.spawn_worker(str(task_id))
    return "started"


def resume_task(ctx, spawner, task_id: uuid.UUID) -> tuple[str, str]:
    """Resume a paused or crashed task and spawn its worker.

    Returns ``(state, "started")``.
    Raises ``LookupError`` if missing, ``ValueError`` if not resumable or worker is alive.
    """
    with session_scope(ctx.engine) as s:
        t = s.get(Task, task_id, with_for_update=True)
        if t is None:
            raise LookupError(f"task {task_id} not found")
        if TaskState(t.state) not in RESUMABLE_STATES:
            raise ValueError(f"task {task_id} is {t.state}, not resumable")
        if ctx.redis_state.is_alive(str(task_id)):
            raise ValueError(f"task {task_id} worker is already alive")
        t.resume_after = None
        state = str(t.state)

    if spawner is not None:
        pid = spawner.spawn_worker(str(task_id))
        if pid is not None:
            with session_scope(ctx.engine) as s:
                row = s.get(Task, task_id)
                if row is not None:
                    row.pid = pid
    return state, "started"


def pin_task(
    ctx,
    task_id: uuid.UUID,
    profile_name: str,
    account_name: str | None = None,
) -> dict[str, Any]:
    """Pin an unfinished, non-running task to a specific ``AgentProfile`` and optional ``Account``.

    Raises ``TaskRunningError`` if the worker is alive, ``LookupError`` if the task, profile, or
    account does not exist, and ``ValueError`` if the task is finished or the account's provider
    does not match the profile's ``provider_id``.
    """
    if ctx.redis_state.is_alive(str(task_id)):
        raise TaskRunningError(f"task {task_id} is currently running")

    clean_profile = profile_name.strip()
    clean_account = account_name.strip() if account_name else None

    with session_scope(ctx.engine) as s:
        t = s.get(Task, task_id, with_for_update=True)
        if t is None:
            raise LookupError(f"task {task_id} not found")
        if t.finished_at is not None:
            raise ValueError(f"task {task_id} is already finished")

        prof = s.get(AgentProfile, clean_profile)
        if prof is None:
            raise LookupError(f"profile {clean_profile!r} not found")

        acct_id: uuid.UUID | None = None
        acct_name_out: str | None = None
        if clean_account is not None:
            acct = s.scalar(select(Account).where(Account.name == clean_account))
            if acct is None:
                raise LookupError(f"account {clean_account!r} not found")
            if acct.provider_id != prof.provider_id:
                raise ValueError(
                    f"account {clean_account!r} belongs to provider {acct.provider_id!r}, "
                    f"not profile provider {prof.provider_id!r}"
                )
            acct_id = acct.id
            acct_name_out = acct.name

        t.pinned_profile_name = prof.name
        t.pinned_account_id = acct_id
        t.resume_after = None

        add_event(
            s,
            "task_pinned",
            {
                "pinned_profile_name": prof.name,
                "pinned_account_id": str(acct_id) if acct_id is not None else None,
                "pinned_account_name": acct_name_out,
            },
            task_id=t.id,
            problem_id=t.problem_id,
        )
        return {
            "task_id": str(t.id),
            "pinned_profile_name": prof.name,
            "pinned_account_id": str(acct_id) if acct_id is not None else None,
            "pinned_account_name": acct_name_out,
        }


def unpin_task(ctx, task_id: uuid.UUID) -> dict[str, Any]:
    """Clear operator debug pin on an unfinished, non-running task.

    Raises ``TaskRunningError`` if the worker is alive, ``LookupError`` if missing, and
    ``ValueError`` if already finished.
    """
    if ctx.redis_state.is_alive(str(task_id)):
        raise TaskRunningError(f"task {task_id} is currently running")

    with session_scope(ctx.engine) as s:
        t = s.get(Task, task_id, with_for_update=True)
        if t is None:
            raise LookupError(f"task {task_id} not found")
        if t.finished_at is not None:
            raise ValueError(f"task {task_id} is already finished")

        t.pinned_profile_name = None
        t.pinned_account_id = None
        t.resume_after = None

        add_event(
            s,
            "task_unpinned",
            {"pinned_profile_name": None, "pinned_account_id": None},
            task_id=t.id,
            problem_id=t.problem_id,
        )
        return {
            "task_id": str(t.id),
            "pinned_profile_name": None,
            "pinned_account_id": None,
        }
