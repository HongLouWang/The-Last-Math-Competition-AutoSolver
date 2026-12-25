"""Optional low-effort triage of open problems (spec §6.2)."""

from __future__ import annotations

import json
import logging
import shutil
import uuid
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import Engine, Select, func, select
from sqlalchemy.orm import Session

from tlmc.agents.base import AgentRequest, AgentRunner, FailureKind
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
TRIAGE_PROMPT = ("Triage every conjecture in problems/ as described in AGENTS.md and write triage.json in this "
                 "directory. Do not attempt full proofs. Reply DONE when finished.")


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


def run_triage_batch(
    engine: Engine,
    runner: AgentRunner,
    settings: Settings,
    redis_state: RedisState,
    base: Path,
    account_pool=None,
    runner_factory=None,
) -> int:
    with session_scope(engine) as s:
        ids = unscored_ids(s, settings.triage.batch_size)
        statements = {p.id: p.statement_md for p in s.scalars(select(Problem).where(Problem.id.in_(ids)))}
    if not ids:
        return 0
    managed = account_pool is not None and account_pool.has_agent_accounts()
    lease = None
    active_runner = runner
    if managed:
        lease, reason, _ = account_pool.acquire_agent(
            "triage", settings.resolve_chain("triage"), policy=settings.triage.selection_policy
        )
        if lease is None:
            log.info("skipping triage batch (no account available: %s)", reason)
            return 0
        if runner_factory is not None:
            active_runner = runner_factory(lease)
    ws = prepare_workspace(base, statements, settings=settings)
    req = AgentRequest(
        "triage", TRIAGE_PROMPT, ws, TRIAGE_TIMEOUT_S,
        log_dir=ws / ".tlmc" / "logs", env_overrides=lease.env_overrides if lease else None,
        isolation=build_isolation_spec(settings, "triage"),
    )
    res = None
    try:
        res = active_runner.run(req)
    finally:
        if lease is not None:
            toks = (res.input_tokens or 0) + (res.output_tokens or 0) if res else 0
            account_pool.release_agent(
                lease,
                failure=res.failure if res else FailureKind.crash,
                failure_code=res.failure_code if res else "exception",
                reset_at=res.reset_at if res else None,
                tokens_used=toks,
            )
    t_primary = settings.resolve_chain("triage")[0]
    with session_scope(engine) as s:
        run = AgentRun(
            task_id=None,
            round_n=None,
            account_id=lease.account.id if lease else None,
            account_provider=lease.provider if lease else t_primary.account_provider,
            agent=res.agent,
            agent_profile=lease.agent_profile if lease else t_primary.profile_name,
            model=lease.model if lease else t_primary.model,
            thinking_effort=lease.thinking_effort if lease else t_primary.thinking_effort,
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
            started_at=res.started_at,
            ended_at=res.ended_at,
        )
        s.add(run)
        s.flush()
        run_id = run.id
    redis_state.archive_enqueue({"agent_run_id": run_id})
    if not res.ok:
        if res.failure == FailureKind.rate_limit and settings.adaptive_concurrency and not managed:
            redis_state.on_rate_limited(settings.max_parallel, utcnow().timestamp())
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
