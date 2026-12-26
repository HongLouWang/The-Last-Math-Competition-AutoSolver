"""Audited write action handlers for the Redis control channel."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from tlmc import config_store
from tlmc.control.registry import ControlError, register
from tlmc.db.models import Problem
from tlmc.db.repo import add_event, reset_problem
from tlmc.db.session import session_scope
from tlmc.rework.repo import unlock
from tlmc.states import Pause
from tlmc.task_ops import approve_submission, rebind_task_account, resume_task, sync_tasks_policy


class _StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ConfigPatchBody(_StrictBody):
    patch: dict[str, Any]
    confirm: bool = False
    reason: str = ""


class PauseSetBody(_StrictBody):
    level: Literal["none", "drain", "stop"]


class ProblemResetBody(_StrictBody):
    id: str = Field(..., min_length=1, max_length=11)


class SubmissionApproveBody(_StrictBody):
    task_id: str


class ReworkUnlockBody(_StrictBody):
    problem_id: str = Field(..., min_length=1, max_length=11)
    limit: int | None = Field(None, ge=1)


class ReworkSetLimitBody(_StrictBody):
    problem_id: str = Field(..., min_length=1, max_length=11)
    limit: int | None = Field(None, ge=1)


class TaskResumeBody(_StrictBody):
    task_id: str


class TaskRebindAccountBody(_StrictBody):
    task_id: str
    account: str | None = Field(None, min_length=1, max_length=64)
    auto: bool = False


class TasksSyncPolicyBody(_StrictBody):
    pass


@register("config.patch", "write", ConfigPatchBody)
def handle_config_patch(ctx: Any, body: ConfigPatchBody, actor: str) -> dict[str, Any]:
    path = getattr(ctx, "config_path", None)
    try:
        return config_store.apply_patch(
            ctx.engine,
            body.patch,
            actor,
            confirm=body.confirm,
            reason=body.reason,
            path=path,
        )
    except config_store.ConfigError as exc:
        status = 422 if exc.code == "invalid" else 400
        raise ControlError(status, exc.code, exc.detail) from exc


@register("pause.set", "write", PauseSetBody)
def handle_pause_set(ctx: Any, body: PauseSetBody, actor: str) -> dict[str, Any]:
    level = Pause(body.level)
    ctx.redis_state.set_pause(level)
    if ctx.engine is not None:
        with session_scope(ctx.engine) as s:
            add_event(s, "ctl_pause_set", {"actor": actor, "level": level.value})
    return {"level": level.value}


@register("problems.reset", "write", ProblemResetBody)
def handle_problems_reset(ctx: Any, body: ProblemResetBody, actor: str) -> dict[str, Any]:
    with session_scope(ctx.engine) as s:
        try:
            reset_problem(s, body.id)
        except ValueError as exc:
            raise ControlError(404, "not_found", str(exc)) from exc
        add_event(s, "ctl_problems_reset", {"actor": actor}, problem_id=body.id)
    return {"id": body.id}


@register("submissions.approve", "write", SubmissionApproveBody)
def handle_submissions_approve(ctx: Any, body: SubmissionApproveBody, actor: str) -> dict[str, Any]:
    try:
        tid = uuid.UUID(body.task_id)
    except ValueError as exc:
        raise ControlError(422, "invalid_body", "invalid task UUID") from exc
    spawner = getattr(ctx, "spawner", None)
    if spawner is None:
        from tlmc.services.runtime import build_spawner

        spawner = build_spawner()
    try:
        res = approve_submission(ctx, spawner, tid)
    except LookupError as exc:
        raise ControlError(404, "not_found", str(exc)) from exc
    except ValueError as exc:
        raise ControlError(409, "illegal_state", str(exc)) from exc
    with session_scope(ctx.engine) as s:
        add_event(s, "ctl_submissions_approve", {"actor": actor, "result": res}, task_id=tid)
    return {"result": res}


@register("rework.unlock", "write", ReworkUnlockBody)
def handle_rework_unlock(ctx: Any, body: ReworkUnlockBody, actor: str) -> dict[str, Any]:
    with session_scope(ctx.engine) as s:
        try:
            new_limit = unlock(s, body.problem_id, new_limit=body.limit)
        except ValueError as exc:
            msg = str(exc)
            status = 404 if "not found" in msg else 422
            code = "not_found" if status == 404 else "invalid_body"
            raise ControlError(status, code, msg) from exc
        add_event(s, "ctl_rework_unlock", {"actor": actor, "limit": new_limit}, problem_id=body.problem_id)
    return {"problem_id": body.problem_id, "limit": new_limit}


@register("rework.set_limit", "write", ReworkSetLimitBody)
def handle_rework_set_limit(ctx: Any, body: ReworkSetLimitBody, actor: str) -> dict[str, Any]:
    with session_scope(ctx.engine) as s:
        p = s.get(Problem, body.problem_id, with_for_update=True)
        if p is None:
            raise ControlError(404, "not_found", f"problem {body.problem_id} not found")
        p.rework_max_submissions = body.limit
        add_event(s, "ctl_rework_set_limit", {"actor": actor, "limit": body.limit}, problem_id=body.problem_id)
    return {"problem_id": body.problem_id, "limit": body.limit}


@register("tasks.resume", "write", TaskResumeBody)
def handle_tasks_resume(ctx: Any, body: TaskResumeBody, actor: str) -> dict[str, Any]:
    try:
        tid = uuid.UUID(body.task_id)
    except ValueError as exc:
        raise ControlError(422, "invalid_body", "invalid task UUID") from exc
    spawner = getattr(ctx, "spawner", None)
    if spawner is None:
        from tlmc.services.runtime import build_spawner

        spawner = build_spawner()
    try:
        state, res = resume_task(ctx, spawner, tid)
    except LookupError as exc:
        raise ControlError(404, "not_found", str(exc)) from exc
    except ValueError as exc:
        raise ControlError(409, "illegal_state", str(exc)) from exc
    with session_scope(ctx.engine) as s:
        add_event(s, "ctl_tasks_resume", {"actor": actor, "state": state, "result": res}, task_id=tid)
    return {"task_id": str(tid), "state": state, "result": res}


@register("tasks.rebind_account", "write", TaskRebindAccountBody)
def handle_tasks_rebind_account(ctx: Any, body: TaskRebindAccountBody, actor: str) -> dict[str, Any]:
    try:
        tid = uuid.UUID(body.task_id)
    except ValueError as exc:
        raise ControlError(422, "invalid_body", "invalid task UUID") from exc
    if bool(body.account) == bool(body.auto):
        raise ControlError(422, "invalid_body", "specify exactly one of account or auto=true")
    try:
        out = rebind_task_account(ctx, tid, account=body.account, auto=body.auto)
    except LookupError as exc:
        raise ControlError(404, "not_found", str(exc)) from exc
    except ValueError as exc:
        raise ControlError(409, "illegal_state", str(exc)) from exc
    with session_scope(ctx.engine) as s:
        add_event(
            s,
            "ctl_tasks_rebind_account",
            {"actor": actor, "account": out["account"], "prover_provider": out["prover_provider"]},
            task_id=tid,
        )
    return out


@register("tasks.sync_policy", "write", TasksSyncPolicyBody)
def handle_tasks_sync_policy(ctx: Any, body: TasksSyncPolicyBody, actor: str) -> dict[str, Any]:
    out = sync_tasks_policy(ctx)
    with session_scope(ctx.engine) as s:
        add_event(
            s,
            "ctl_tasks_sync_policy",
            {
                "actor": actor,
                "synced": out["synced"],
                "already_auto": out["already_auto"],
                "skipped_running": out["skipped_running"],
            },
        )
    return out
