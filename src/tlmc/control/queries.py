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
from tlmc.db.models import AgentRun, ConfigRevision, Event, Problem, Rejection, Round, Submission, Task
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


def _to_dt(val: Any) -> datetime | None:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val
    if isinstance(val, str):
        try:
            return datetime.fromisoformat(val.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _max_dt(*vals: Any) -> datetime | None:
    dts = [dt for v in vals if (dt := _to_dt(v)) is not None]
    if not dts:
        return None
    # Guard against mixed naive/aware datetimes in SQLite tests
    has_aware = any(d.tzinfo is not None for d in dts)
    if has_aware:
        from datetime import timezone

        dts = [d if d.tzinfo is not None else d.replace(tzinfo=timezone.utc) for d in dts]
    return max(dts)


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
    from pathlib import Path

    from tlmc.accounts.pool import AccountPool, row_to_record
    from tlmc.db.models import Account
    from tlmc.db.session import utcnow
    from tlmc.paths import accounts_dir
    from tlmc.routing.cache import RoutingSnapshotCache
    from tlmc.wiring import build_keyring

    settings_fn = getattr(ctx, "settings_fn", None)
    if not callable(settings_fn):
        def settings_fn():
            return _settings_for(ctx)
    cache = getattr(ctx, "routing_cache", None) or RoutingSnapshotCache(ctx.engine, ctx.redis_state)
    pool = AccountPool(
        engine=ctx.engine,
        settings_fn=settings_fn,
        redis_state=ctx.redis_state,
        keyring=build_keyring(ctx),
        sandboxes_dir=Path(getattr(ctx, "sandboxes_dir", None) or accounts_dir()),
        routing_cache=cache,
    )

    now = utcnow()
    snap = cache.get()
    with session_scope(ctx.engine) as s:
        recs = [row_to_record(r) for r in s.scalars(select(Account).order_by(Account.priority, Account.name))]

    accounts_out: list[dict[str, Any]] = []
    for a in recs:
        prov_snap = snap.providers.get(a.provider_id)
        prov_kind = prov_snap.kind if prov_snap is not None else "metered_api"
        active = pool.leases.active_count(a.id, now.timestamp())
        d_tok, w_tok, _ = pool.leases.get_usage(a.id, now)
        day_cost, week_cost = pool.hydrate_cost_usd(a.id, now)
        readings = []
        if prov_kind != "metered_api" and a.status == "active" and pool.keyring is not None:
            try:
                readings = pool.get_quota_readings(a, force=False, provider_snap=prov_snap) or []
            except Exception:  # noqa: BLE001
                readings = []
        elif prov_kind != "metered_api" and a.status in ("active", "cooldown"):
            readings = pool.get_cached_or_snapshot_readings(a.id) or []
        accounts_out.append(
            {
                "name": a.name,
                "provider_id": a.provider_id,
                "provider_kind": prov_kind,
                "auth_method": a.auth_method,
                "status": a.status,
                "active_leases": active,
                "max_concurrent": a.max_concurrent,
                "day_tokens": d_tok,
                "daily_token_limit": a.daily_token_limit,
                "week_tokens": w_tok,
                "weekly_token_limit": a.weekly_token_limit,
                "day_cost_usd": day_cost,
                "week_cost_usd": week_cost,
                "daily_budget_usd": a.daily_budget_usd,
                "weekly_budget_usd": a.weekly_budget_usd,
                "readings": [
                    {"window": r.window, "remaining": r.remaining, "reset_at": _iso(r.reset_at)}
                    for r in readings
                ],
            }
        )

    slots: dict[str, int] = {}
    for role in ("triage", "prover", "reviewer", "rework"):
        try:
            slots[role] = int(pool.available_slots(role))  # type: ignore[arg-type]
        except Exception:  # noqa: BLE001
            slots[role] = 0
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
        last_sub_at: dict[str, Any] = {}
        first_task_at: dict[str, Any] = {}
        last_task_at: dict[str, Any] = {}
        first_prover_at: dict[str, Any] = {}
        last_run_at: dict[str, Any] = {}
        triage_run_times: dict[int, Any] = {}
        if pids:
            for pid, cnt, max_sub_created in s.execute(
                select(Submission.problem_id, func.count(), func.max(Submission.created_at))
                .where(Submission.problem_id.in_(pids))
                .group_by(Submission.problem_id)
            ).all():
                sub_counts[pid] = cnt
                last_sub_at[pid] = max_sub_created

            for pid, min_created, max_created, max_updated, max_finished in s.execute(
                select(
                    Task.problem_id,
                    func.min(Task.created_at),
                    func.max(Task.created_at),
                    func.max(Task.updated_at),
                    func.max(Task.finished_at),
                )
                .where(Task.problem_id.in_(pids))
                .group_by(Task.problem_id)
            ).all():
                first_task_at[pid] = min_created
                last_task_at[pid] = _max_dt(max_created, max_updated, max_finished)

            for pid, min_prover_start in s.execute(
                select(Task.problem_id, func.min(AgentRun.started_at))
                .join(Task, AgentRun.task_id == Task.id)
                .where(Task.problem_id.in_(pids), AgentRun.role == "prover")
                .group_by(Task.problem_id)
            ).all():
                first_prover_at[pid] = min_prover_start

            for pid, max_run_ts in s.execute(
                select(Task.problem_id, func.max(func.coalesce(AgentRun.ended_at, AgentRun.started_at)))
                .join(Task, AgentRun.task_id == Task.id)
                .where(Task.problem_id.in_(pids))
                .group_by(Task.problem_id)
            ).all():
                last_run_at[pid] = max_run_ts

            triage_run_ids = sorted(
                {
                    rid
                    for p in rows
                    if isinstance(p.triage_notes, dict)
                    for rid in (p.triage_notes.get("agent_run_id"),)
                    if isinstance(rid, int) and not isinstance(rid, bool)
                }
            )
            if triage_run_ids:
                triage_run_times = dict(
                    s.execute(
                        select(AgentRun.id, func.coalesce(AgentRun.ended_at, AgentRun.started_at))
                        .where(AgentRun.id.in_(triage_run_ids))
                    ).all()
                )

        items = []
        for p in rows:
            triage_run_id = (
                p.triage_notes.get("agent_run_id")
                if isinstance(p.triage_notes, dict)
                else None
            )
            triaged_at = (
                triage_run_times.get(triage_run_id)
                if isinstance(triage_run_id, int) and not isinstance(triage_run_id, bool)
                else None
            )
            first_proved_at = first_prover_at.get(p.id) or first_task_at.get(p.id)
            last_activity_at = _max_dt(
                last_task_at.get(p.id),
                last_run_at.get(p.id),
                last_sub_at.get(p.id),
            )
            items.append(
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
                    "triaged_at": _iso(triaged_at),
                    "first_proved_at": _iso(first_proved_at),
                    "last_activity_at": _iso(last_activity_at),
                }
            )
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
                _row(t, ("id", "state", "outcome", "round", "last_prover_model", "pinned_profile_name", "submit_approved", "rework_of_submission_id", "pause_reason", "created_at", "finished_at"))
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
                        "affinity_account_id",
                        "affinity_provider_id",
                        "affinity_coding_agent",
                        "affinity_session_id",
                        "pinned_profile_name",
                        "pinned_account_id",
                        "last_prover_provider_id",
                        "last_prover_coding_agent",
                        "last_prover_model",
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
                    "affinity_account_id",
                    "affinity_provider_id",
                    "affinity_coding_agent",
                    "affinity_session_id",
                    "pinned_profile_name",
                    "pinned_account_id",
                    "last_prover_provider_id",
                    "last_prover_coding_agent",
                    "last_prover_model",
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
