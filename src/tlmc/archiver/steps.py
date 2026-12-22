"""Turns exported transcripts into searchable steps (agent_steps)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

MAX_CHARS = 200_000  # keeps each tsvector far below PostgreSQL's 1 MB limit


@dataclass
class Step:
    kind: str  # thinking | text | tool_call | tool_result
    content: str
    ts: datetime | None = None


def _dump(value) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _finish(steps: list[Step]) -> list[Step]:
    out: list[Step] = []
    for st in steps:
        text = st.content.replace("\x00", "")[:MAX_CHARS]
        if text.strip():
            out.append(Step(st.kind, text, st.ts))
    return out


def zcode_steps(parts: list[dict]) -> list[Step]:
    steps: list[Step] = []
    for rec in parts:
        d = rec.get("data") or {}
        ts = datetime.fromtimestamp(rec["time_created"] / 1000, UTC) if rec.get("time_created") else None
        kind = d.get("type")
        if kind == "reasoning":
            steps.append(Step("thinking", d.get("text") or "", ts))
        elif kind == "text":
            prefix = "[user] " if rec.get("role") == "user" else ""
            steps.append(Step("text", prefix + (d.get("text") or ""), ts))
        elif kind == "tool":
            state = d.get("state") or {}
            steps.append(Step("tool_call", f"{d.get('tool')} {_dump(state.get('input'))}", ts))
            if state.get("output") is not None:
                steps.append(Step("tool_result", _dump(state["output"]), ts))
    return _finish(steps)


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def agy_steps(transcript: Path) -> list[Step]:
    steps: list[Step] = []
    for line in transcript.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        ts = _parse_ts(d.get("created_at"))
        typ = d.get("type")
        if typ == "USER_INPUT":
            steps.append(Step("text", "[user] " + _dump(d.get("content") or ""), ts))
        elif typ == "PLANNER_RESPONSE":
            steps.append(Step("thinking", _dump(d.get("thinking") or ""), ts))
            steps.append(Step("text", _dump(d.get("content") or ""), ts))
            for call in d.get("tool_calls") or []:
                steps.append(Step("tool_call", f"{call.get('name')} {_dump(call.get('args'))}", ts))
        elif d.get("content"):
            steps.append(Step("tool_result", _dump(d["content"]), ts))
    return _finish(steps)
