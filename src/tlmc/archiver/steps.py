"""Turns exported transcripts into searchable steps (agent_steps)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from tlmc.agents.base import parse_usage_tokens

MAX_CHARS = 200_000  # keeps each tsvector far below PostgreSQL's 1 MB limit


@dataclass
class Step:
    kind: str  # thinking | text | tool_call | tool_result
    content: str
    ts: datetime | None = None
    duration_ms: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_hit_tokens: int | None = None
    cache_miss_tokens: int | None = None


def _dump(value) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _time_duration_ms(time_obj: object) -> int | None:
    if not isinstance(time_obj, dict):
        return None
    start = time_obj.get("start")
    end = time_obj.get("end")
    if isinstance(start, (int, float)) and isinstance(end, (int, float)) and end >= start:
        return int(end - start)
    return None


def _finish(steps: list[Step]) -> list[Step]:
    out: list[Step] = []
    for st in steps:
        text = st.content.replace("\x00", "")[:MAX_CHARS]
        if text.strip():
            out.append(
                Step(
                    st.kind,
                    text,
                    st.ts,
                    duration_ms=st.duration_ms,
                    input_tokens=st.input_tokens,
                    output_tokens=st.output_tokens,
                    cache_hit_tokens=st.cache_hit_tokens,
                    cache_miss_tokens=st.cache_miss_tokens,
                )
            )
    return out


def zcode_steps(parts: list[dict]) -> list[Step]:
    steps: list[Step] = []
    turn_start_ms: int | None = None
    turn_llm_steps: list[Step] = []

    for rec in parts:
        d = rec.get("data") or {}
        tc = rec.get("time_created")
        ts = datetime.fromtimestamp(tc / 1000, UTC) if tc else None
        kind = d.get("type")

        if kind == "step-start":
            turn_start_ms = int(tc) if isinstance(tc, (int, float)) else None
            turn_llm_steps = []
        elif kind == "reasoning":
            st = Step("thinking", d.get("text") or "", ts, duration_ms=_time_duration_ms(d.get("time")))
            steps.append(st)
            turn_llm_steps.append(st)
        elif kind == "text":
            is_user = rec.get("role") == "user"
            prefix = "[user] " if is_user else ""
            st = Step("text", prefix + (d.get("text") or ""), ts, duration_ms=_time_duration_ms(d.get("time")))
            steps.append(st)
            if not is_user:
                turn_llm_steps.append(st)
        elif kind == "tool":
            state = d.get("state") or {}
            call_dur = (
                int(tc - turn_start_ms)
                if (turn_start_ms is not None and isinstance(tc, (int, float)) and tc >= turn_start_ms and not turn_llm_steps)
                else None
            )
            call_st = Step("tool_call", f"{d.get('tool')} {_dump(state.get('input'))}", ts, duration_ms=call_dur)
            steps.append(call_st)
            turn_llm_steps.append(call_st)
            if state.get("output") is not None:
                steps.append(Step("tool_result", _dump(state["output"]), ts, duration_ms=_time_duration_ms(state.get("time"))))
        elif kind == "step-finish":
            if turn_llm_steps:
                target = next((s for s in turn_llm_steps if s.content.strip()), turn_llm_steps[0])
                tok = parse_usage_tokens(d.get("tokens"))
                if tok.input_tokens is not None or tok.output_tokens is not None:
                    target.input_tokens = tok.input_tokens
                    target.output_tokens = tok.output_tokens
                    target.cache_hit_tokens = tok.cache_hit_tokens
                    target.cache_miss_tokens = tok.cache_miss_tokens
                if target.duration_ms is None and turn_start_ms is not None and isinstance(tc, (int, float)) and tc >= turn_start_ms:
                    target.duration_ms = int(tc - turn_start_ms)
            turn_start_ms = None
            turn_llm_steps = []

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
            turn: list[Step] = [
                Step("thinking", _dump(d.get("thinking") or ""), ts),
                Step("text", _dump(d.get("content") or ""), ts),
            ]
            for call in d.get("tool_calls") or []:
                turn.append(Step("tool_call", f"{call.get('name')} {_dump(call.get('args'))}", ts))
            in_tok = d.get("input_tokens") if isinstance(d.get("input_tokens"), int) else None
            out_tok = d.get("output_tokens") if isinstance(d.get("output_tokens"), int) else None
            hit_tok = d.get("cache_read_tokens") if isinstance(d.get("cache_read_tokens"), int) else None
            if in_tok is not None or out_tok is not None:
                target = next((s for s in turn if s.content.strip()), None)
                if target is not None:
                    target.input_tokens = (in_tok + hit_tok) if (in_tok is not None and hit_tok is not None) else in_tok
                    target.output_tokens = out_tok
                    target.cache_hit_tokens = hit_tok
                    target.cache_miss_tokens = in_tok if hit_tok is not None else None
            steps.extend(turn)
        elif d.get("content"):
            steps.append(Step("tool_result", _dump(d["content"]), ts))
    return _finish(steps)
