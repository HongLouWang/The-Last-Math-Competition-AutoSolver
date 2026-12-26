"""Shared task operations used by both the CLI and the Redis control channel."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select

from tlmc.config import load_settings
from tlmc.db.models import Account, Task
from tlmc.db.repo import add_event
from tlmc.db.session import session_scope
from tlmc.states import TaskState

RESUMABLE_STATES = (TaskState.PAUSED_QUOTA, TaskState.PAUSED_MANUAL, TaskState.CRASHED)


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


def rebind_task_account(
    ctx,
    task_id: uuid.UUID,
    account: str | None = None,
    auto: bool = False,
) -> dict[str, Any]:
    """Rebind a non-running, unfinished task to a named prover account or auto-routing.

    Clears CLI session IDs and ``resume_after`` while preserving workspace files.
    Raises ``LookupError`` if task or account is missing, ``ValueError`` on invalid arguments or illegal state.
    """
    if bool(account) == bool(auto):
        raise ValueError("specify exactly one of account or auto")

    with session_scope(ctx.engine) as s:
        t = s.get(Task, task_id, with_for_update=True)
        if t is None:
            raise LookupError(f"task {task_id} not found")
        if t.finished_at is not None:
            raise ValueError(f"task {task_id} is already finished")
        if ctx.redis_state.is_alive(str(task_id)):
            raise ValueError(f"task {task_id} is currently running")

        prev_provider = t.prover_provider
        if auto:
            t.prover_account_id = None
            t.prover_agent_profile = None
            t.prover_coding_agent = None
            t.prover_provider = None
            t.prover_model = None
            t.prover_thinking_effort = None
        else:
            acct = s.scalar(select(Account).where(Account.name == account))
            if acct is None:
                raise LookupError(f"account {account!r} not found")
            t.prover_account_id = acct.id
            t.prover_provider = acct.provider
            if acct.provider != prev_provider:
                t.prover_model = None
                t.prover_agent_profile = None

        t.prover_session_id = None
        t.zcode_session_id = None
        t.resume_after = None
        target_label = account or "auto"
        add_event(
            s,
            "task_account_rebound",
            {"account": target_label, "prover_provider": t.prover_provider},
            task_id=t.id,
            problem_id=t.problem_id,
        )
        return {"task_id": str(t.id), "account": target_label, "prover_provider": t.prover_provider}


_PINNED_PROVER_ATTRS = (
    "prover_account_id",
    "prover_agent_profile",
    "prover_coding_agent",
    "prover_provider",
    "prover_model",
    "prover_thinking_effort",
    "prover_session_id",
    "zcode_session_id",
)


def sync_tasks_policy(ctx) -> dict[str, Any]:
    """Clear pinned prover account/profile/model bindings on all unfinished, non-running tasks.

    Preserves workspace files, clears CLI session IDs and ``resume_after`` so tasks pick up
    the current Models & Review Policy on their next run. Running tasks are skipped.
    """
    synced_ids: list[str] = []
    already_auto = 0
    skipped_running = 0

    with session_scope(ctx.engine) as s:
        tasks = list(
            s.scalars(select(Task).where(Task.finished_at.is_(None)).with_for_update())
        )
        for t in tasks:
            if ctx.redis_state.is_alive(str(t.id)):
                skipped_running += 1
                continue
            had_pin = any(getattr(t, attr) is not None for attr in _PINNED_PROVER_ATTRS)
            if had_pin:
                for attr in _PINNED_PROVER_ATTRS:
                    setattr(t, attr, None)
                t.resume_after = None
                synced_ids.append(str(t.id))
                add_event(
                    s,
                    "task_account_rebound",
                    {"account": "auto", "prover_provider": None, "reason": "sync_policy"},
                    task_id=t.id,
                    problem_id=t.problem_id,
                )
            else:
                if t.resume_after is not None:
                    t.resume_after = None
                already_auto += 1

    return {
        "synced": len(synced_ids),
        "already_auto": already_auto,
        "skipped_running": skipped_running,
        "task_ids": synced_ids,
    }
