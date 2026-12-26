"""Read-only action handlers for the Redis control channel."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select

from tlmc import config_store
from tlmc.config import load_settings
from tlmc.control.registry import ControlError, register
from tlmc.db.models import ConfigRevision, Event, Problem, Rejection, Round, Submission, Task
from tlmc.db.session import session_scope
from tlmc.pause import effective_pause
from tlmc.rework.repo import effective_limit

MAX_STATEMENT_CHARS = 100_000


class _StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EmptyBody(_StrictBody):
    pass


class ProblemsListBody(_StrictBody):
    local_status: str | None = None
    upstream_status: str | None = None
    triaged: bool | None = None
    min_triage: float | None = Field(None, ge=0, le=1)
    max_triage: float | None = Field(None, ge=0, le=1)
    q: str | None = None
    limit: int = Field(50, ge=1, le=200)
    offset: int = Field(0, ge=0)


class ProblemGetBody(_StrictBody):
    id: str = Field(..., min_length=1, max_length=11)


class TasksListBody(_StrictBody):
    state: str | None = None
    problem_id: str | None = None
    limit: int = Field(50, ge=1, le=200)
    offset: int = Field(0, ge=0)


class TaskGetBody(_StrictBody):
    id: str


class PrsListBody(_StrictBody):
    state: str | None = None
    problem_id: str | None = None
    has_rejection: bool | None = None
    limit: int = Field(50, ge=1, le=200)
    offset: int = Field(0, ge=0)


class PrGetBody(_StrictBody):
    id: int = Field(..., ge=1)


class EventsListBody(_StrictBody):
    after_id: int = Field(0, ge=0)
    limit: int = Field(100, ge=1, le=200)


class RevisionsListBody(_StrictBody):
    limit: int = Field(50, ge=1, le=200)


def _iso(val: Any) -> Any:
    if isinstance(val, datetime):
        return val.isoformat()
    if isinstance(val, uuid.UUID):
        return str(val)
    return val


def _row(obj: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    return {f: _iso(getattr(obj, f)) for f in fields}


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _settings_for(ctx: Any):
    fn = getattr(ctx, "settings_fn", None)
    if callable(fn):
        return fn()
    try:
        return load_settings()
    except FileNotFoundError:
        return ctx.settings


def status_data(ctx: Any) -> dict[str, Any]:
    settings = _settings_for(ctx)
    with session_scope(ctx.engine) as s:
        local = s.execute(select(Problem.local_status, func.count()).group_by(Problem.local_status)).all()
        tasks = s.execute(select(Task.state, func.count()).group_by(Task.state)).all()
        running = s.execute(
            select(Task.id, Task.problem_id, Task.state, Task.round, Task.pause_reason)
            .where(Task.finished_at.is_(None))
            .order_by(Task.created_at)
        ).all()
    eff_pause = effective_pause(settings.pause, ctx.redis_state.get_pause())
    return {
        "effective_pause": str(eff_pause),
        "config_pause": str(settings.pause),
        "redis_pause": str(ctx.redis_state.get_pause()),
        "dry_run": bool(settings.dry_run),
        "problems": {k: v for k, v in sorted(local)},
        "tasks": {k: v for k, v in sorted(tasks)},
        "running": [
            {
                "id": str(tid),
                "problem_id": pid,
                "state": state,
                "round": rnd,
                "pause_reason": reason,
                "alive": ctx.redis_state.is_alive(str(tid)),
            }
            for tid, pid, state, rnd, reason in running
        ],
    }


@register("status", "read", EmptyBody)
def handle_status(ctx: Any, _body: EmptyBody, _actor: str) -> dict[str, Any]:
    return status_data(ctx)


@register("quota", "read", EmptyBody)
def handle_quota(ctx: Any, _body: EmptyBody, _actor: str) -> dict[str, Any]:
    from tlmc.accounts.pool import row_to_record
    from tlmc.db.models import Account
    from tlmc.db.session import utcnow
    from tlmc.wiring import build_account_pool, build_quota_gate, single_account_quota_provider

    settings = _settings_for(ctx)
    pool = build_account_pool(ctx)
    if not pool.is_managed_mode():
        gate = build_quota_gate(ctx)
        roles: dict[str, Any] = {}
        for role in ("triage", "prover", "reviewer"):
            provider = single_account_quota_provider(getattr(settings, role).cli)
            try:
                st = gate.check(provider, role=role)
                w_min, h_min = settings.quota.thresholds_for(role)
                roles[role] = {
                    "provider": provider,
                    "ok": st.ok,
                    "reason": st.reason,
                    "weekly_min": w_min,
                    "five_hour_min": h_min,
                    "readings": [
                        {"window": r.window, "remaining": r.remaining, "reset_at": _iso(r.reset_at)}
                        for r in st.readings
                    ],
                }
            except Exception as exc:  # noqa: BLE001 - isolate probe failures per role
                roles[role] = {"provider": provider, "ok": False, "error": type(exc).__name__}
        return {"mode": "single_account", "roles": roles}

    now = utcnow()
    with session_scope(ctx.engine) as s:
        recs = [row_to_record(r) for r in s.scalars(select(Account).order_by(Account.priority, Account.name))]
    accounts_out: list[dict[str, Any]] = []
    for a in recs:
        active = pool.leases.active_count(a.id, now.timestamp())
        d_tok, w_tok, _ = pool.leases.get_usage(a.id, now)
        try:
            readings = pool.get_quota_readings(a, force=False) if a.status == "active" else []
        except Exception:  # noqa: BLE001
            readings = []
        accounts_out.append(
            {
                "name": a.name,
                "provider": a.provider,
                "status": a.status,
                "roles": list(a.roles),
                "active_leases": active,
                "max_concurrent": a.max_concurrent,
                "day_tokens": d_tok,
                "daily_token_limit": a.daily_token_limit,
                "week_tokens": w_tok,
                "weekly_token_limit": a.weekly_token_limit,
                "readings": [
                    {"window": r.window, "remaining": r.remaining, "reset_at": _iso(r.reset_at)}
                    for r in (readings or [])
                ],
            }
        )
    slots = {
        "triage": pool.available_slots("triage", settings.resolve_chain("triage")),
        "prover": pool.available_slots("prover", settings.resolve_chain("prover")),
        "reviewer": pool.available_slots("reviewer", settings.resolve_chain("reviewer")),
        "sync": pool.available_slots("sync"),
        "submit": pool.available_slots("submit"),
    }
    return {"mode": "managed", "accounts": accounts_out, "slots": slots}


@register("problems.list", "read", ProblemsListBody)
def handle_problems_list(ctx: Any, body: ProblemsListBody, _actor: str) -> dict[str, Any]:
    with session_scope(ctx.engine) as s:
        q = select(Problem)
        if body.local_status:
            q = q.where(Problem.local_status == body.local_status)
        if body.upstream_status:
            q = q.where(Problem.upstream_status == body.upstream_status)
        if body.triaged is True:
            q = q.where(Problem.triage_score.is_not(None))
        elif body.triaged is False:
            q = q.where(Problem.triage_score.is_(None))
        if body.min_triage is not None:
            q = q.where(Problem.triage_score >= body.min_triage)
        if body.max_triage is not None:
            q = q.where(Problem.triage_score <= body.max_triage)
        if body.q:
            pat = f"%{_escape_like(body.q)}%"
            q = q.where(or_(Problem.id.ilike(pat, escape="\\"), Problem.statement_md.ilike(pat, escape="\\")))

        total = s.scalar(select(func.count()).select_from(q.subquery())) or 0
        rows = list(s.scalars(q.order_by(Problem.triage_score.desc().nullslast(), Problem.id).limit(body.limit).offset(body.offset)))
        pids = [p.id for p in rows]
        sub_counts: dict[str, int] = {}
        if pids:
            sub_counts = dict(
                s.execute(
                    select(Submission.problem_id, func.count())
                    .where(Submission.problem_id.in_(pids))
                    .group_by(Submission.problem_id)
                ).all()
            )
        items = [
            {
                **_row(
                    p,
                    (
                        "id",
                        "local_status",
                        "upstream_status",
                        "first_solver",
                        "triage_score",
                        "triage_notes",
                        "unprovable_category",
                        "rework_max_submissions",
                        "last_synced_at",
                    ),
                ),
                "submissions": sub_counts.get(p.id, 0),
                "foreign_open_prs": list(p.foreign_open_prs or []),
            }
            for p in rows
        ]
    return {"items": items, "total": total, "limit": body.limit, "offset": body.offset}


@register("problems.get", "read", ProblemGetBody)
def handle_problems_get(ctx: Any, body: ProblemGetBody, _actor: str) -> dict[str, Any]:
    settings = _settings_for(ctx)
    with session_scope(ctx.engine) as s:
        p = s.get(Problem, body.id)
        if p is None:
            raise ControlError(404, "not_found", f"problem {body.id} not found")
        stmt = p.statement_md or ""
        truncated = len(stmt) > MAX_STATEMENT_CHARS
        if truncated:
            stmt = stmt[:MAX_STATEMENT_CHARS]
        tasks = list(s.scalars(select(Task).where(Task.problem_id == p.id).order_by(Task.created_at.desc()).limit(50)))
        subs = list(s.scalars(select(Submission).where(Submission.problem_id == p.id).order_by(Submission.attempt_no.desc(), Submission.id.desc()).limit(50)))
        rejs = list(s.scalars(select(Rejection).where(Rejection.problem_id == p.id).order_by(Rejection.detected_at.desc()).limit(50)))
        return {
            **_row(
                p,
                (
                    "id",
                    "local_status",
                    "upstream_status",
                    "first_solver",
                    "triage_score",
                    "triage_notes",
                    "unprovable_category",
                    "rework_max_submissions",
                    "last_synced_at",
                    "created_at",
                    "updated_at",
                ),
            ),
            "statement_md": stmt,
            "statement_truncated": truncated,
            "foreign_open_prs": list(p.foreign_open_prs or []),
            "effective_rework_limit": effective_limit(settings, p),
            "tasks": [
                _row(t, ("id", "state", "outcome", "round", "prover_model", "submit_approved", "rework_of_submission_id", "pause_reason", "created_at", "finished_at"))
                for t in tasks
            ],
            "submissions": [
                _row(sub, ("id", "task_id", "branch", "pr_number", "pr_url", "pr_state", "attempt_no", "rework_of_submission_id", "merged_at", "closed_at", "created_at"))
                for sub in subs
            ],
            "rejections": [
                _row(r, ("id", "submission_id", "kind", "category", "summary", "action_items", "status", "detected_at"))
                for r in rejs
            ],
        }


@register("tasks.list", "read", TasksListBody)
def handle_tasks_list(ctx: Any, body: TasksListBody, _actor: str) -> dict[str, Any]:
    with session_scope(ctx.engine) as s:
        q = select(Task)
        if body.state:
            q = q.where(Task.state == body.state)
        if body.problem_id:
            q = q.where(Task.problem_id == body.problem_id)
        total = s.scalar(select(func.count()).select_from(q.subquery())) or 0
        rows = list(s.scalars(q.order_by(Task.created_at.desc()).limit(body.limit).offset(body.offset)))
        items = [
            {
                **_row(
                    t,
                    (
                        "id",
                        "problem_id",
                        "state",
                        "outcome",
                        "round",
                        "prover_agent_profile",
                        "prover_coding_agent",
                        "prover_provider",
                        "prover_model",
                        "prover_thinking_effort",
                        "submit_approved",
                        "rework_of_submission_id",
                        "pause_reason",
                        "crash_count",
                        "created_at",
                        "updated_at",
                        "finished_at",
                    ),
                ),
                "alive": ctx.redis_state.is_alive(str(t.id)),
            }
            for t in rows
        ]
    return {"items": items, "total": total, "limit": body.limit, "offset": body.offset}


@register("tasks.get", "read", TaskGetBody)
def handle_tasks_get(ctx: Any, body: TaskGetBody, _actor: str) -> dict[str, Any]:
    try:
        tid = uuid.UUID(body.id)
    except ValueError as exc:
        raise ControlError(422, "invalid_body", "invalid task UUID") from exc
    with session_scope(ctx.engine) as s:
        t = s.get(Task, tid)
        if t is None:
            raise ControlError(404, "not_found", f"task {body.id} not found")
        rounds = list(s.scalars(select(Round).where(Round.task_id == tid).order_by(Round.n)))
        events = list(s.scalars(select(Event).where(Event.task_id == tid).order_by(Event.id.desc()).limit(50)))
        sub = s.scalar(select(Submission).where(Submission.task_id == tid))
        return {
            **_row(
                t,
                (
                    "id",
                    "problem_id",
                    "state",
                    "resume_stage",
                    "outcome",
                    "round",
                    "prover_agent_profile",
                    "prover_coding_agent",
                    "prover_provider",
                    "prover_model",
                    "prover_thinking_effort",
                    "crash_count",
                    "pause_reason",
                    "resume_after",
                    "submit_approved",
                    "rework_of_submission_id",
                    "rework_context",
                    "created_at",
                    "updated_at",
                    "finished_at",
                ),
            ),
            "alive": ctx.redis_state.is_alive(str(t.id)),
            "rounds": [
                _row(
                    r,
                    (
                        "id",
                        "n",
                        "status",
                        "check_result",
                        "reviewer_agent_profile",
                        "reviewer_coding_agent",
                        "reviewer_provider",
                        "reviewer_model",
                        "reviewer_thinking_effort",
                        "review_verdict",
                        "started_at",
                        "finished_at",
                    ),
                )
                for r in rounds
            ],
            "submission": _row(sub, ("id", "pr_number", "pr_url", "pr_state", "attempt_no", "branch")) if sub else None,
            "events": [_row(e, ("id", "type", "payload", "ts")) for e in reversed(events)],
        }


@register("prs.list", "read", PrsListBody)
def handle_prs_list(ctx: Any, body: PrsListBody, _actor: str) -> dict[str, Any]:
    with session_scope(ctx.engine) as s:
        q = select(Submission)
        if body.state:
            q = q.where(Submission.pr_state == body.state)
        if body.problem_id:
            q = q.where(Submission.problem_id == body.problem_id)
        if body.has_rejection is True:
            q = q.where(Submission.id.in_(select(Rejection.submission_id)))
        elif body.has_rejection is False:
            q = q.where(~Submission.id.in_(select(Rejection.submission_id)))
        total = s.scalar(select(func.count()).select_from(q.subquery())) or 0
        rows = list(s.scalars(q.order_by(Submission.id.desc()).limit(body.limit).offset(body.offset)))
        sub_ids = [r.id for r in rows]
        rejs: dict[int, Rejection] = {}
        if sub_ids:
            rejs = {
                r.submission_id: r
                for r in s.scalars(select(Rejection).where(Rejection.submission_id.in_(sub_ids)))
            }
        items = []
        for sub in rows:
            rej = rejs.get(sub.id)
            items.append(
                {
                    **_row(
                        sub,
                        (
                            "id",
                            "task_id",
                            "problem_id",
                            "branch",
                            "pr_number",
                            "pr_url",
                            "pr_state",
                            "attempt_no",
                            "rework_of_submission_id",
                            "last_polled_at",
                            "merged_at",
                            "closed_at",
                            "created_at",
                        ),
                    ),
                    "comments_count": len(sub.pr_comments or []),
                    "rejection": (
                        _row(rej, ("id", "kind", "category", "summary", "action_items", "status", "detected_at"))
                        if rej
                        else None
                    ),
                }
            )
    return {"items": items, "total": total, "limit": body.limit, "offset": body.offset}


@register("prs.get", "read", PrGetBody)
def handle_prs_get(ctx: Any, body: PrGetBody, _actor: str) -> dict[str, Any]:
    with session_scope(ctx.engine) as s:
        sub = s.get(Submission, body.id)
        if sub is None:
            raise ControlError(404, "not_found", f"submission {body.id} not found")
        rej = s.scalar(select(Rejection).where(Rejection.submission_id == sub.id))
        history = list(
            s.scalars(
                select(Submission)
                .where(Submission.problem_id == sub.problem_id)
                .order_by(Submission.attempt_no, Submission.id)
            )
        )
        return {
            **_row(
                sub,
                (
                    "id",
                    "task_id",
                    "problem_id",
                    "branch",
                    "submission_dir",
                    "commit_sha",
                    "pr_number",
                    "pr_url",
                    "pr_state",
                    "attempt_no",
                    "rework_of_submission_id",
                    "last_polled_at",
                    "merged_at",
                    "closed_at",
                    "created_at",
                ),
            ),
            "pr_comments": list(sub.pr_comments or []),
            "rejection": (
                _row(rej, ("id", "kind", "category", "summary", "action_items", "status", "detected_at"))
                if rej
                else None
            ),
            "history": [
                _row(h, ("id", "task_id", "pr_number", "pr_url", "pr_state", "attempt_no", "created_at"))
                for h in history
            ],
        }


@register("events.list", "read", EventsListBody)
def handle_events_list(ctx: Any, body: EventsListBody, _actor: str) -> dict[str, Any]:
    with session_scope(ctx.engine) as s:
        rows = list(
            s.scalars(
                select(Event).where(Event.id > body.after_id).order_by(Event.id.asc()).limit(body.limit)
            )
        )
        items = [_row(e, ("id", "task_id", "problem_id", "type", "payload", "ts")) for e in rows]
    next_after = items[-1]["id"] if items else body.after_id
    return {"items": items, "next_after_id": next_after}


@register("config.get", "read", EmptyBody)
def handle_config_get(ctx: Any, _body: EmptyBody, _actor: str) -> dict[str, Any]:
    path = getattr(ctx, "config_path", None)
    return config_store.read(path)


@register("config.schema", "read", EmptyBody)
def handle_config_schema(_ctx: Any, _body: EmptyBody, _actor: str) -> dict[str, Any]:
    return config_store.schema()


@register("config.revisions", "read", RevisionsListBody)
def handle_config_revisions(ctx: Any, body: RevisionsListBody, _actor: str) -> dict[str, Any]:
    with session_scope(ctx.engine) as s:
        rows = list(s.scalars(select(ConfigRevision).order_by(ConfigRevision.id.desc()).limit(body.limit)))
        items = [_row(r, ("id", "ts", "actor", "diff")) for r in rows]
    return {"items": items}


@register("rework.settings", "read", EmptyBody)
def handle_rework_settings(ctx: Any, _body: EmptyBody, _actor: str) -> dict[str, Any]:
    settings = _settings_for(ctx)
    with session_scope(ctx.engine) as s:
        counts = dict(s.execute(select(Rejection.status, func.count()).group_by(Rejection.status)).all())
    return {"settings": settings.rework.model_dump(mode="json"), "rejections": counts}
