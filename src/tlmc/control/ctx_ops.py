"""Read-only control handlers for `tlmc ctx` runs, steps, and search."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from tlmc import ctx as tlmc_ctx
from tlmc.agents.agy import AGY_HOME
from tlmc.agents.spec import CodingAgentId
from tlmc.agents.zcode import ZCODE_HOME
from tlmc.archiver.live import LiveTrace, read_live_trace
from tlmc.archiver.service import ArchiveRoots
from tlmc.control.registry import ControlError, register
from tlmc.db.models import Account, AgentRun, AgentStep, Task
from tlmc.db.session import session_scope
from tlmc.paths import accounts_dir, archive_dir

MAX_STEP_CHARS = 65_536
_SNIPPET_MAX_CHARS = 240
_SNIPPET_LEAD_CHARS = 80


class _StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CtxRunsBody(_StrictBody):
    task_id: str | None = None
    problem_id: str | None = None
    role: str | None = None
    agent: str | None = None
    limit: int = Field(50, ge=1, le=200)
    offset: int = Field(0, ge=0)


class CtxStepsBody(_StrictBody):
    run_id: int = Field(..., ge=1)
    kind: Literal["thinking", "text", "tool_call", "tool_result"] | None = None
    limit: int = Field(100, ge=1, le=200)
    offset: int = Field(0, ge=0)


class CtxSearchBody(_StrictBody):
    q: str = Field(..., min_length=1)
    problem_id: str | None = None
    task_id: str | None = None
    agent: CodingAgentId | None = None
    kind: Literal["thinking", "text", "tool_call", "tool_result"] | None = None
    limit: int = Field(30, ge=1, le=100)


def _iso(val: Any) -> Any:
    if isinstance(val, datetime):
        return val.isoformat()
    if isinstance(val, uuid.UUID):
        return str(val)
    return val


def _parse_task_uuid(raw: str) -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except ValueError as exc:
        raise ControlError(422, "invalid_body", "invalid task UUID") from exc


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _archive_roots(ctx: Any) -> ArchiveRoots:
    roots = getattr(ctx, "archive_roots", None)
    if isinstance(roots, ArchiveRoots):
        return roots
    return ArchiveRoots(
        archive=archive_dir(),
        zcode_cli=ZCODE_HOME / "cli",
        agy_home=AGY_HOME,
        accounts_base=accounts_dir(),
    )


def _serialize_run(
    run: AgentRun,
    account_name: str | None,
    problem_id: str | None,
    step_count: int,
    *,
    live: bool = False,
    live_trace: LiveTrace | None = None,
) -> dict[str, Any]:
    return {
        "id": run.id,
        "task_id": _iso(run.task_id),
        "problem_id": problem_id,
        "round_n": run.round_n,
        "account_id": _iso(run.account_id),
        "account_name": account_name,
        "account_provider": run.account_provider,
        "agent": run.agent,
        "agent_profile": run.agent_profile,
        "model": run.model,
        "thinking_effort": run.thinking_effort,
        "role": run.role,
        "session_id": run.session_id or (live_trace.session_id if live_trace is not None else None),
        "exit_code": run.exit_code,
        "timed_out": bool(run.timed_out),
        "failure_kind": run.failure_kind,
        "failure_code": run.failure_code,
        "input_tokens": run.input_tokens if run.input_tokens is not None else (live_trace.input_tokens if live_trace is not None else None),
        "output_tokens": run.output_tokens if run.output_tokens is not None else (live_trace.output_tokens if live_trace is not None else None),
        "cache_hit_tokens": run.cache_hit_tokens if run.cache_hit_tokens is not None else (live_trace.cache_hit_tokens if live_trace is not None else None),
        "cache_miss_tokens": run.cache_miss_tokens if run.cache_miss_tokens is not None else (live_trace.cache_miss_tokens if live_trace is not None else None),
        "started_at": _iso(run.started_at),
        "ended_at": _iso(run.ended_at),
        "archived": bool(run.archived),
        "running": run.ended_at is None,
        "live": bool(live),
        "step_count": step_count,
    }


def _highlight_snippet(content: str, tokens: list[str]) -> str:
    unique = sorted({t for t in tokens if t}, key=len, reverse=True)
    if not unique or not content:
        return content[:_SNIPPET_MAX_CHARS]
    pattern = re.compile("|".join(re.escape(t) for t in unique), re.IGNORECASE)
    first = pattern.search(content)
    if first is None:
        return content[:_SNIPPET_MAX_CHARS]
    start = max(0, first.start() - _SNIPPET_LEAD_CHARS)
    end = min(len(content), start + _SNIPPET_MAX_CHARS)
    if end - start < _SNIPPET_MAX_CHARS and start > 0:
        start = max(0, end - _SNIPPET_MAX_CHARS)
    window = content[start:end]
    highlighted = pattern.sub(lambda m: f"<<{m.group(0)}>>", window)
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(content) else ""
    return f"{prefix}{highlighted}{suffix}"


@register("ctx.runs", "read", CtxRunsBody)
def handle_ctx_runs(ctx: Any, body: CtxRunsBody, _actor: str) -> dict[str, Any]:
    """List archived or active AgentRun rows with account and problem metadata."""
    tid = _parse_task_uuid(body.task_id) if body.task_id is not None else None
    with session_scope(ctx.engine) as s:
        base = (
            select(AgentRun, Account.name, Task.problem_id)
            .outerjoin(Account, Account.id == AgentRun.account_id)
            .outerjoin(Task, Task.id == AgentRun.task_id)
        )
        if tid is not None:
            base = base.where(AgentRun.task_id == tid)
        if body.problem_id:
            base = base.where(Task.problem_id == body.problem_id)
        if body.role:
            base = base.where(AgentRun.role == body.role)
        if body.agent:
            base = base.where(AgentRun.agent == body.agent)

        total = s.scalar(select(func.count()).select_from(base.subquery())) or 0
        rows = s.execute(base.order_by(AgentRun.id.desc()).limit(body.limit).offset(body.offset)).all()
        run_ids = [row[0].id for row in rows]
        step_counts: dict[int, int] = {}
        if run_ids:
            step_counts = dict(
                s.execute(
                    select(AgentStep.agent_run_id, func.count())
                    .where(AgentStep.agent_run_id.in_(run_ids))
                    .group_by(AgentStep.agent_run_id)
                ).all()
            )
        roots = _archive_roots(ctx)
        items: list[dict[str, Any]] = []
        for run, acct_name, prob_id in rows:
            db_count = step_counts.get(run.id, 0)
            if not run.archived and db_count == 0 and run.ended_at is None:
                lt = read_live_trace(run, roots)
                items.append(_serialize_run(run, acct_name, prob_id, len(lt.steps), live=True, live_trace=lt))
            else:
                items.append(_serialize_run(run, acct_name, prob_id, db_count))
    return {"items": items, "total": total, "limit": body.limit, "offset": body.offset}


@register("ctx.steps", "read", CtxStepsBody)
def handle_ctx_steps(ctx: Any, body: CtxStepsBody, _actor: str) -> dict[str, Any]:
    """Paginate AgentStep records for a single AgentRun, falling back to live trace for active runs."""
    with session_scope(ctx.engine) as s:
        run_row = s.execute(
            select(AgentRun, Account.name, Task.problem_id)
            .outerjoin(Account, Account.id == AgentRun.account_id)
            .outerjoin(Task, Task.id == AgentRun.task_id)
            .where(AgentRun.id == body.run_id)
        ).first()
        if run_row is None:
            raise ControlError(404, "not_found", f"agent_run {body.run_id} not found")
        run, acct_name, prob_id = run_row
        run_step_count = (
            s.scalar(select(func.count()).select_from(AgentStep).where(AgentStep.agent_run_id == body.run_id)) or 0
        )

        if run_step_count == 0 and not run.archived:
            lt = read_live_trace(run, _archive_roots(ctx))
            if run.ended_at is None or lt.steps:
                indexed = list(enumerate(lt.steps))
                if body.kind:
                    indexed = [(idx, st) for idx, st in indexed if st.kind == body.kind]
                total = len(indexed)
                page = indexed[body.offset : body.offset + body.limit]
                items = []
                for idx, st in page:
                    raw = st.content or ""
                    truncated = len(raw) > MAX_STEP_CHARS
                    content = raw[:MAX_STEP_CHARS] if truncated else raw
                    items.append(
                        {
                            "id": idx + 1,
                            "step_idx": idx,
                            "kind": st.kind,
                            "content": content,
                            "truncated": truncated,
                            "ts": _iso(st.ts),
                            "duration_ms": st.duration_ms,
                            "input_tokens": st.input_tokens,
                            "output_tokens": st.output_tokens,
                            "cache_hit_tokens": st.cache_hit_tokens,
                            "cache_miss_tokens": st.cache_miss_tokens,
                        }
                    )
                run_payload = _serialize_run(run, acct_name, prob_id, len(lt.steps), live=True, live_trace=lt)
                return {"run": run_payload, "items": items, "total": total, "limit": body.limit, "offset": body.offset}

        step_q = select(AgentStep).where(AgentStep.agent_run_id == body.run_id)
        if body.kind:
            step_q = step_q.where(AgentStep.kind == body.kind)
        total = s.scalar(select(func.count()).select_from(step_q.subquery())) or 0
        steps = list(
            s.scalars(step_q.order_by(AgentStep.step_idx.asc(), AgentStep.id.asc()).limit(body.limit).offset(body.offset))
        )

        items: list[dict[str, Any]] = []
        for step in steps:
            raw = step.content or ""
            truncated = len(raw) > MAX_STEP_CHARS
            content = raw[:MAX_STEP_CHARS] if truncated else raw
            items.append(
                {
                    "id": step.id,
                    "step_idx": step.step_idx,
                    "kind": step.kind,
                    "content": content,
                    "truncated": truncated,
                    "ts": _iso(step.ts),
                    "duration_ms": step.duration_ms,
                    "input_tokens": step.input_tokens,
                    "output_tokens": step.output_tokens,
                    "cache_hit_tokens": step.cache_hit_tokens,
                    "cache_miss_tokens": step.cache_miss_tokens,
                }
            )
        run_payload = _serialize_run(run, acct_name, prob_id, run_step_count)
    return {"run": run_payload, "items": items, "total": total, "limit": body.limit, "offset": body.offset}


@register("ctx.search", "read", CtxSearchBody)
def handle_ctx_search(ctx: Any, body: CtxSearchBody, _actor: str) -> dict[str, Any]:
    """Search archived AgentStep contents (GIN FTS on PostgreSQL, token ILIKE fallback on SQLite)."""
    tid = _parse_task_uuid(body.task_id) if body.task_id is not None else None
    with session_scope(ctx.engine) as s:
        if s.get_bind().dialect.name == "postgresql":
            hits = tlmc_ctx.search(
                s,
                body.q,
                problem=body.problem_id,
                task=str(tid) if tid is not None else None,
                agent=body.agent,
                kind=body.kind,
                limit=body.limit,
            )
            return {
                "items": [
                    {
                        "run_id": h.run_id,
                        "step_idx": h.step_idx,
                        "kind": h.kind,
                        "agent": h.agent,
                        "role": h.role,
                        "problem_id": h.problem_id,
                        "task_id": h.task_id,
                        "round_n": h.round_n,
                        "snippet": h.snippet,
                    }
                    for h in hits
                ]
            }

        tokens = [tok for tok in body.q.split() if tok]
        if not tokens:
            return {"items": []}

        q = (
            select(
                AgentStep.agent_run_id,
                AgentStep.step_idx,
                AgentStep.kind,
                AgentRun.agent,
                AgentRun.role,
                Task.problem_id,
                AgentRun.task_id,
                AgentRun.round_n,
                AgentStep.content,
            )
            .join(AgentRun, AgentRun.id == AgentStep.agent_run_id)
            .outerjoin(Task, Task.id == AgentRun.task_id)
        )
        if body.problem_id:
            q = q.where(Task.problem_id == body.problem_id)
        if tid is not None:
            q = q.where(AgentRun.task_id == tid)
        if body.agent:
            q = q.where(AgentRun.agent == body.agent)
        if body.kind:
            q = q.where(AgentStep.kind == body.kind)
        for tok in tokens:
            pat = f"%{_escape_like(tok)}%"
            q = q.where(AgentStep.content.ilike(pat, escape="\\"))

        rows = s.execute(q.order_by(AgentStep.id.desc()).limit(body.limit)).all()
        items = [
            {
                "run_id": r[0],
                "step_idx": r[1],
                "kind": r[2],
                "agent": r[3],
                "role": r[4],
                "problem_id": r[5],
                "task_id": _iso(r[6]),
                "round_n": r[7],
                "snippet": _highlight_snippet(r[8] or "", tokens),
            }
            for r in rows
        ]
    return {"items": items}
