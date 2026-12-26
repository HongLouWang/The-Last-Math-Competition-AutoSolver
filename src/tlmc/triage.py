"""Optional low-effort triage of open problems (spec §6.2)."""

from __future__ import annotations

import inspect
import json
import logging
import shutil
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import Engine, Select, func, select
from sqlalchemy.orm import Session

from tlmc.accounts.models import AccountLease
from tlmc.accounts.pool import AccountPool
from tlmc.agents.base import (
    AgentRequest,
    AgentResult,
    AgentRunner,
    FailureKind,
    TokenUsage,
    compute_model_cost_usd,
)
from tlmc.config import Settings
from tlmc.db.models import AgentRun, Problem
from tlmc.db.repo import add_event
from tlmc.db.session import session_scope, utcnow
from tlmc.isolation import build_isolation_spec
from tlmc.paths import templates_dir
from tlmc.redis_state import RedisState
from tlmc.states import LocalStatus, UpstreamStatus

log = logging.getLogger(__name__)
TRIAGE_TIMEOUT_S = 4 * 3600
TRIAGE_PROMPT = (
    "Triage every conjecture in problems/ as described in AGENTS.md and write triage.json in this "
    "directory. Do not attempt full proofs. Reply DONE when finished."
)


class TriageItem(BaseModel):
    id: str
    well_defined: bool
    likely_false: bool
    small_counterexample_hint: str = ""
    est_difficulty: Literal["easy", "medium", "hard", "very_hard"]
    score: float = Field(ge=0, le=1)


def _eligible() -> Select:
    return select(Problem.id).where(
        Problem.upstream_status == UpstreamStatus.open,
        Problem.local_status == LocalStatus.available,
        func.jsonb_array_length(Problem.foreign_open_prs) == 0,
    )


def _unscored() -> Select:
    return _eligible().where(Problem.triage_score.is_(None))


def unscored_ids(s: Session, limit: int) -> list[str]:
    return list(s.scalars(_unscored().order_by(Problem.id).limit(limit)))


def has_unscored(s: Session) -> bool:
    return s.scalar(_unscored().limit(1)) is not None


def has_scored(s: Session) -> bool:
    return s.scalar(_eligible().where(Problem.triage_score.is_not(None)).limit(1)) is not None


def parse_triage(path: Path, ids: list[str]) -> dict[str, TriageItem]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, list):
        return {}
    wanted, out = set(ids), {}
    for raw in data:
        try:
            item = TriageItem.model_validate(raw)
        except ValidationError:
            continue
        if item.id in wanted and item.id not in out:
            out[item.id] = item
    return out


TRIAGE_ISOLATION_SECTION = (
    "\n\n## Isolation boundaries\n\n"
    "- Work strictly inside this directory; parent/host repository files and local mirrors are blocked.\n"
    "- Do not access blocked competition or solver repositories on disk or over the network.\n"
)


def prepare_workspace(base: Path, statements: dict[str, str], settings: Settings | None = None) -> Path:
    ws = base / f"batch-{utcnow():%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:8]}"
    (ws / "problems").mkdir(parents=True)
    for pid, md in statements.items():
        (ws / "problems" / f"{pid}.md").write_text(md, encoding="utf-8")
    agents_md = (templates_dir() / "AGENTS.triage.md").read_text(encoding="utf-8")
    if settings is not None and settings.isolation.stage_active("triage"):
        agents_md = agents_md.rstrip() + TRIAGE_ISOLATION_SECTION
    (ws / "AGENTS.md").write_text(agents_md, encoding="utf-8")
    zcode_cfg = templates_dir() / "zcode.triage.json"
    if zcode_cfg.exists():
        (ws / ".zcode").mkdir()
        shutil.copy2(zcode_cfg, ws / ".zcode" / "config.json")
    return ws


def _invoke_runner_factory(
    factory: Callable[..., AgentRunner],
    lease: AccountLease,
    *,
    timeout_hours: float,
    extra_options: dict[str, Any],
) -> AgentRunner:
    sig = inspect.signature(factory)
    kwargs: dict[str, Any] = {}
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    if has_var_kw or "role" in sig.parameters:
        kwargs["role"] = "triage"
    if has_var_kw or "timeout_hours" in sig.parameters:
        kwargs["timeout_hours"] = timeout_hours
    if has_var_kw or "extra_options" in sig.parameters:
        kwargs["extra_options"] = extra_options
    return factory(lease, **kwargs)


def run_triage_batch(
    engine: Engine,
    settings: Settings,
    redis_state: RedisState,
    base: Path,
    *,
    account_pool: AccountPool,
    runner_factory: Callable[..., AgentRunner],
) -> int:
    role_route, _ = account_pool.routing_cache.get().resolve_role("triage")
    if not role_route.enabled:
        log.info("skipping triage batch (triage role is disabled)")
        return 0

    with session_scope(engine) as s:
        ids = unscored_ids(s, settings.triage.batch_size)
        statements = {p.id: p.statement_md for p in s.scalars(select(Problem).where(Problem.id.in_(ids)))}
    if not ids:
        return 0

    lease, reason, _ = account_pool.acquire_agent("triage")
    if lease is None:
        log.info("skipping triage batch (no account available: %s)", reason)
        return 0

    timeout_s = max(60.0, role_route.timeout_hours * 3600) if role_route.timeout_hours > 0 else TRIAGE_TIMEOUT_S
    active_runner = _invoke_runner_factory(
        runner_factory,
        lease,
        timeout_hours=role_route.timeout_hours,
        extra_options=role_route.extra_options,
    )
    ws = prepare_workspace(base, statements, settings=settings)
    req = AgentRequest(
        "triage",
        TRIAGE_PROMPT,
        ws,
        timeout_s,
        log_dir=ws / ".tlmc" / "logs",
        env_overrides=lease.env_overrides,
        isolation=build_isolation_spec(settings, "triage"),
    )
    res: AgentResult | None = None
    try:
        res = active_runner.run(req)
    finally:
        toks = (res.input_tokens or 0) + (res.output_tokens or 0) if res else 0
        account_pool.release_agent(
            lease,
            failure=res.failure if res else FailureKind.crash,
            failure_code=res.failure_code if res else "exception",
            reset_at=res.reset_at if res else None,
            tokens_used=toks,
        )

    assert res is not None
    tok = TokenUsage(
        input_tokens=res.input_tokens,
        output_tokens=res.output_tokens,
        cache_hit_tokens=res.cache_hit_tokens,
        cache_miss_tokens=res.cache_miss_tokens,
        cache_write_30m_tokens=res.cache_write_30m_tokens,
        cache_write_12h_tokens=res.cache_write_12h_tokens,
    )
    cost_usd = compute_model_cost_usd(lease.model_pricing, tok)

    with session_scope(engine) as s:
        run = AgentRun(
            task_id=None,
            round_n=None,
            account_id=lease.account.id,
            account_name_snapshot=lease.account.name,
            provider_id=lease.provider_id,
            agent=res.agent,
            agent_profile=lease.agent_profile,
            model=lease.model,
            thinking_effort=lease.thinking_effort,
            role="triage",
            session_id=res.session_id,
            command=res.command,
            cwd=str(ws),
            exit_code=res.exit_code,
            timed_out=res.failure == FailureKind.timeout,
            failure_kind=res.failure,
            failure_code=res.failure_code,
            input_tokens=res.input_tokens,
            output_tokens=res.output_tokens,
            cache_hit_tokens=res.cache_hit_tokens,
            cache_miss_tokens=res.cache_miss_tokens,
            cache_write_30m_tokens=res.cache_write_30m_tokens,
            cache_write_12h_tokens=res.cache_write_12h_tokens,
            cost_usd=cost_usd,
            started_at=res.started_at,
            ended_at=res.ended_at,
        )
        s.add(run)
        s.flush()
        run_id = run.id
    redis_state.archive_enqueue({"agent_run_id": run_id})

    if not res.ok:
        with session_scope(engine) as s:
            add_event(s, "triage_failed", {"agent_run_id": run_id, "failure": res.failure, "code": res.failure_code})
        return 0
    items = parse_triage(ws / "triage.json", ids)
    if not items:
        with session_scope(engine) as s:
            add_event(s, "triage_unparseable", {"agent_run_id": run_id})
        return 0
    with session_scope(engine) as s:
        for pid in ids:
            p = s.get(Problem, pid)
            item = items.get(pid)
            if item is not None:
                p.triage_score = item.score
                p.triage_notes = {**item.model_dump(), "agent_run_id": run_id}
            else:
                p.triage_score = 0.0
                p.triage_notes = {"missing": True, "agent_run_id": run_id}
        add_event(s, "triage_batch", {"agent_run_id": run_id, "problems": len(ids), "scored": len(items)})
    log.info("triage batch scored %d of %d problems", len(items), len(ids))
    return len(items)
