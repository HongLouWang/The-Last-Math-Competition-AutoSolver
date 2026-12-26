"""Summarize raw PR rejection feedback into structured category + action items."""

from __future__ import annotations

import inspect
import json
import logging
import re
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import Engine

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
from tlmc.db.models import AgentRun
from tlmc.db.session import session_scope
from tlmc.isolation import build_isolation_spec
from tlmc.redis_state import RedisState

log = logging.getLogger(__name__)

Category = Literal[
    "lean_error",
    "axioms",
    "statement_mismatch",
    "report_quality",
    "duplicate",
    "ci_failure",
    "style",
    "other",
    "unknown",
]

ALLOWED_CATEGORIES: tuple[str, ...] = (
    "lean_error",
    "axioms",
    "statement_mismatch",
    "report_quality",
    "duplicate",
    "ci_failure",
    "style",
    "other",
    "unknown",
)

_KEYWORD_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("lean_error", re.compile(r"\bsorry\b|error:|unknown constant|type mismatch", re.I)),
    ("axioms", re.compile(r"\baxiom\b|propext|classical\.choice|sorryax", re.I)),
    ("statement_mismatch", re.compile(r"\bstatement\b|does not match|different from|wrong theorem", re.I)),
    ("report_quality", re.compile(r"\breport\b|\blatex\b|\breadme\b|\bformat\b", re.I)),
    ("duplicate", re.compile(r"\bduplicate\b|already\s+(solved|proven)", re.I)),
)

_AGENT_INSTRUCTIONS = (
    "# PR Rejection Summarizer\n\n"
    "Read `feedback.json` in this directory and write `rejection.json` with schema:\n"
    '{"category": "<one of: lean_error, axioms, statement_mismatch, report_quality, duplicate, ci_failure, style, other, unknown>", '
    '"summary": "<concise summary of why the PR was rejected>", '
    '"action_items": ["<concrete fix 1>", "..."]}\n\n'
    'If there is no clear actionable rejection reason, set `"category": "unknown"` and `"action_items": []`.\n'
)

_AGENT_PROMPT = "Read feedback.json and write rejection.json according to AGENTS.md. Reply DONE when finished."


class SummarizerError(Exception):
    pass


@dataclass
class Summary:
    category: str
    summary: str
    action_items: list[str]
    known: bool


class Summarizer(Protocol):
    def summarize(self, raw: dict) -> Summary: ...


class _RejectionJson(BaseModel):
    category: Category
    summary: str = ""
    action_items: list[str] = Field(default_factory=list)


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
        kwargs["role"] = "rework"
    if has_var_kw or "timeout_hours" in sig.parameters:
        kwargs["timeout_hours"] = timeout_hours
    if has_var_kw or "extra_options" in sig.parameters:
        kwargs["extra_options"] = extra_options
    return factory(lease, **kwargs)


class HeuristicSummarizer:
    """Fast deterministic keyword-based fallback summarizer."""

    def summarize(self, raw: dict) -> Summary:
        snippets: list[str] = []
        for item in raw.get("comments") or []:
            body = str(item.get("body") or "").strip()
            if body:
                snippets.append(body)
        for item in raw.get("reviews") or []:
            body = str(item.get("body") or "").strip()
            if body:
                snippets.append(body)
        for item in raw.get("inline") or []:
            body = str(item.get("body") or "").strip()
            if body:
                path = item.get("path")
                snippets.append(f"{path}: {body}" if path else body)
        failed_checks = raw.get("failed_checks") or []
        for chk in failed_checks:
            log_text = str(chk.get("log") or "").strip()
            name = str(chk.get("name") or "check").strip()
            if log_text:
                snippets.append(f"[{name}] {log_text}")

        if not snippets and not failed_checks:
            return Summary(category="unknown", summary="", action_items=[], known=False)

        joined = "\n".join(snippets)
        category: str | None = None
        for cat, pattern in _KEYWORD_RULES:
            if pattern.search(joined):
                category = cat
                break
        if category is None:
            if failed_checks:
                category = "ci_failure"
            elif snippets:
                category = "other"
            else:
                return Summary(category="unknown", summary="", action_items=[], known=False)

        matching: list[str] = []
        rule_pat = dict(_KEYWORD_RULES).get(category)
        if rule_pat is not None:
            matching = [s for s in snippets if rule_pat.search(s)]
        ordered = matching or snippets
        summary_text = ordered[0][:600] if ordered else f"Failed CI check: {failed_checks[0].get('name') or 'unknown'}"

        action_items: list[str] = []
        seen: set[str] = set()
        for s in ordered:
            item = s.replace("\n", " ").strip()[:200]
            if item and item not in seen:
                seen.add(item)
                action_items.append(item)
            if len(action_items) >= 5:
                break
        if not action_items and failed_checks:
            for chk in failed_checks[:5]:
                action_items.append(f"Fix failing CI check: {chk.get('name') or 'unknown'}")

        return Summary(category=category, summary=summary_text, action_items=action_items, known=True)


class AgentSummarizer:
    """Direct AI-backed summarizer using a caller-supplied runner (primarily for tests)."""

    def __init__(self, runner: AgentRunner, settings: Settings, workdir_base: Path | None = None):
        self._runner = runner
        self._settings = settings
        self._workdir_base = workdir_base

    def summarize(self, raw: dict) -> Summary:
        raw_text = json.dumps(raw, ensure_ascii=False, indent=2)
        if len(raw_text) > 30_000:
            raw_text = raw_text[:30_000]
        base = str(self._workdir_base) if self._workdir_base else None
        if self._workdir_base:
            self._workdir_base.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="tlmc-rework-sum-", dir=base) as td:
            tmp = Path(td)
            (tmp / ".tlmc" / "logs").mkdir(parents=True, exist_ok=True)
            (tmp / "AGENTS.md").write_text(_AGENT_INSTRUCTIONS, encoding="utf-8")
            (tmp / "feedback.json").write_text(raw_text, encoding="utf-8")
            req = AgentRequest(
                "rework",
                _AGENT_PROMPT,
                tmp,
                900,
                log_dir=tmp / ".tlmc" / "logs",
                isolation=build_isolation_spec(self._settings, "triage"),
            )
            res = self._runner.run(req)
            if not res.ok:
                raise SummarizerError(f"summarizer agent failed (exit={res.exit_code}, failure={res.failure})")
            out_path = tmp / "rejection.json"
            if not out_path.is_file():
                raise SummarizerError("summarizer agent did not produce rejection.json")
            try:
                parsed = _RejectionJson.model_validate(json.loads(out_path.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError, ValidationError) as exc:
                raise SummarizerError(f"invalid rejection.json: {exc}") from exc
            known = parsed.category != "unknown" and bool(parsed.summary.strip() or parsed.action_items)
            return Summary(
                category=parsed.category,
                summary=parsed.summary.strip()[:1000],
                action_items=[x.strip()[:200] for x in parsed.action_items if x.strip()][:5],
                known=known,
            )


class ManagedAgentSummarizer:
    """AI-backed summarizer that leases a managed ``rework`` account and persists ``AgentRun`` + ``cost_usd``."""

    def __init__(
        self,
        account_pool: AccountPool,
        runner_factory: Callable[..., AgentRunner],
        settings_fn: Callable[[], Settings],
        engine: Engine,
        redis_state: RedisState,
        workdir_base: Path | None = None,
    ):
        self._account_pool = account_pool
        self._runner_factory = runner_factory
        self._settings_fn = settings_fn
        self._engine = engine
        self._redis_state = redis_state
        self._workdir_base = workdir_base

    def summarize(self, raw: dict) -> Summary:
        snap = self._account_pool.routing_cache.get()
        role_route, _ = snap.resolve_role("rework")
        if not role_route.enabled:
            raise SummarizerError("rework role is disabled")

        lease, reason, _ = self._account_pool.acquire_agent("rework")
        if lease is None:
            raise SummarizerError(f"no rework account available: {reason}")

        settings = self._settings_fn()
        timeout_s = max(60.0, role_route.timeout_hours * 3600) if role_route.timeout_hours > 0 else 900.0
        runner = _invoke_runner_factory(
            self._runner_factory,
            lease,
            timeout_hours=role_route.timeout_hours,
            extra_options=role_route.extra_options,
        )

        raw_text = json.dumps(raw, ensure_ascii=False, indent=2)
        if len(raw_text) > 30_000:
            raw_text = raw_text[:30_000]
        base = str(self._workdir_base) if self._workdir_base else None
        if self._workdir_base:
            self._workdir_base.mkdir(parents=True, exist_ok=True)

        res: AgentResult | None = None
        out_data: dict | None = None
        cwd_str = ""
        try:
            with tempfile.TemporaryDirectory(prefix="tlmc-rework-sum-", dir=base) as td:
                tmp = Path(td)
                cwd_str = str(tmp)
                (tmp / ".tlmc" / "logs").mkdir(parents=True, exist_ok=True)
                (tmp / "AGENTS.md").write_text(_AGENT_INSTRUCTIONS, encoding="utf-8")
                (tmp / "feedback.json").write_text(raw_text, encoding="utf-8")
                req = AgentRequest(
                    "rework",
                    _AGENT_PROMPT,
                    tmp,
                    timeout_s,
                    log_dir=tmp / ".tlmc" / "logs",
                    env_overrides=lease.env_overrides,
                    isolation=build_isolation_spec(settings, "triage"),
                )
                res = runner.run(req)
                out_path = tmp / "rejection.json"
                if res.ok and out_path.is_file():
                    try:
                        out_data = json.loads(out_path.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError) as exc:
                        raise SummarizerError(f"invalid rejection.json: {exc}") from exc
        finally:
            toks = (res.input_tokens or 0) + (res.output_tokens or 0) if res else 0
            self._account_pool.release_agent(
                lease,
                failure=res.failure if res else FailureKind.crash,
                failure_code=res.failure_code if res else "exception",
                reset_at=res.reset_at if res else None,
                tokens_used=toks,
            )
            if res is not None:
                tok = TokenUsage(
                    input_tokens=res.input_tokens,
                    output_tokens=res.output_tokens,
                    cache_hit_tokens=res.cache_hit_tokens,
                    cache_miss_tokens=res.cache_miss_tokens,
                    cache_write_30m_tokens=res.cache_write_30m_tokens,
                    cache_write_12h_tokens=res.cache_write_12h_tokens,
                )
                cost_usd = compute_model_cost_usd(lease.model_pricing, tok)
                with session_scope(self._engine) as s:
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
                        role="rework",
                        session_id=res.session_id,
                        command=res.command,
                        cwd=cwd_str,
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
                self._redis_state.archive_enqueue({"agent_run_id": run_id})

        if res is None or not res.ok:
            exit_code = res.exit_code if res else -1
            failure = res.failure if res else FailureKind.crash
            raise SummarizerError(f"summarizer agent failed (exit={exit_code}, failure={failure})")
        if out_data is None:
            raise SummarizerError("summarizer agent did not produce rejection.json")
        try:
            parsed = _RejectionJson.model_validate(out_data)
        except ValidationError as exc:
            raise SummarizerError(f"invalid rejection.json: {exc}") from exc
        known = parsed.category != "unknown" and bool(parsed.summary.strip() or parsed.action_items)
        return Summary(
            category=parsed.category,
            summary=parsed.summary.strip()[:1000],
            action_items=[x.strip()[:200] for x in parsed.action_items if x.strip()][:5],
            known=known,
        )


class ChainSummarizer:
    """Try summarizers in order, returning the first known result."""

    def __init__(self, summarizers: list[Summarizer]):
        self._summarizers = list(summarizers)

    def summarize(self, raw: dict) -> Summary:
        last = Summary(category="unknown", summary="", action_items=[], known=False)
        for s in self._summarizers:
            try:
                res = s.summarize(raw)
            except Exception as exc:  # noqa: BLE001 - fallback to next summarizer
                log.warning("summarizer %s failed: %s", type(s).__name__, exc)
                continue
            last = res
            if res.known:
                return res
        return last
