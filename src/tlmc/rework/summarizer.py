"""Summarize raw PR rejection feedback into structured category + action items."""

from __future__ import annotations

import json
import logging
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, Field, ValidationError

from tlmc.agents.base import AgentRequest, AgentRunner
from tlmc.config import Settings
from tlmc.isolation import build_isolation_spec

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
    """AI-backed summarizer reusing the configured triage agent role."""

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
                "triage",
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
