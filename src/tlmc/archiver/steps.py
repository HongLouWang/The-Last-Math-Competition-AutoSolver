"""Turns exported transcripts into searchable steps (agent_steps)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from tlmc.agents.base import parse_usage_tokens

MAX_CHARS = 200_000  # keeps each tsvector far below PostgreSQL's 1 MB limit
_CREATED_AT_RE = re.compile(r"^Created At:\s*(\S+)", re.MULTILINE)
_COMPLETED_AT_RE = re.compile(r"^Completed At:\s*(\S+)", re.MULTILINE)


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
    cache_write_30m_tokens: int | None = None
    cache_write_12h_tokens: int | None = None


class StepList(list):
    """A list[Step] that also carries the parser's LLM-call (assistant turn) count; None means unknown."""

    def __init__(self, steps=(), llm_calls: int | None = None) -> None:
        super().__init__(steps)
        self.llm_calls = llm_calls


def count_assistant_blocks(steps: list[Step]) -> int:
    """Approximate assistant turns as maximal runs of thinking / tool_call / non-user text steps."""
    blocks = 0
    inside = False
    for st in steps:
        assistant = st.kind in ("thinking", "tool_call") or (st.kind == "text" and not st.content.startswith("[user] "))
        if assistant and not inside:
            blocks += 1
        inside = assistant
    return blocks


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


def _finish(steps: list[Step], llm_calls: int | None = None) -> StepList:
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
                    cache_write_30m_tokens=st.cache_write_30m_tokens,
                    cache_write_12h_tokens=st.cache_write_12h_tokens,
                )
            )
    return StepList(out, llm_calls)


def zcode_steps(parts: list[dict]) -> StepList:
    steps: list[Step] = []
    turns = 0  # one LLM call per step-finish part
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
            turns += 1
            if turn_llm_steps:
                target = next((s for s in turn_llm_steps if s.content.strip()), turn_llm_steps[0])
                tok = parse_usage_tokens(d.get("tokens"))
                if tok.input_tokens is not None or tok.output_tokens is not None:
                    target.input_tokens = tok.input_tokens
                    target.output_tokens = tok.output_tokens
                    target.cache_hit_tokens = tok.cache_hit_tokens
                    target.cache_miss_tokens = tok.cache_miss_tokens
                    target.cache_write_30m_tokens = tok.cache_write_30m_tokens
                    target.cache_write_12h_tokens = tok.cache_write_12h_tokens
                if target.duration_ms is None and turn_start_ms is not None and isinstance(tc, (int, float)) and tc >= turn_start_ms:
                    target.duration_ms = int(tc - turn_start_ms)
            turn_start_ms = None
            turn_llm_steps = []

    return _finish(steps, turns)


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _content_duration_ms(content: str) -> int | None:
    m_start = _CREATED_AT_RE.search(content)
    m_end = _COMPLETED_AT_RE.search(content)
    if not m_start or not m_end:
        return None
    t_start = _parse_ts(m_start.group(1))
    t_end = _parse_ts(m_end.group(1))
    if t_start is not None and t_end is not None and t_end >= t_start:
        return int((t_end - t_start).total_seconds() * 1000)
    return None


def agy_steps(transcript: Path) -> StepList:
    events: list[tuple[dict, datetime | None]] = []
    for line in transcript.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(d, dict):
            events.append((d, _parse_ts(d.get("created_at"))))

    steps: list[Step] = []
    turns = 0  # one LLM call per PLANNER_RESPONSE event
    for idx, (d, ts) in enumerate(events):
        typ = d.get("type")
        if typ == "USER_INPUT":
            steps.append(Step("text", "[user] " + _dump(d.get("content") or ""), ts))
        elif typ == "PLANNER_RESPONSE":
            turns += 1
            turn: list[Step] = [
                Step("thinking", _dump(d.get("thinking") or ""), ts),
                Step("text", _dump(d.get("content") or ""), ts),
            ]
            for call in d.get("tool_calls") or []:
                turn.append(Step("tool_call", f"{call.get('name')} {_dump(call.get('args'))}", ts))
            target = next((s for s in turn if s.content.strip()), None)
            if target is not None:
                if ts is not None:
                    for _, next_ts in events[idx + 1 :]:
                        if next_ts is not None and next_ts >= ts:
                            target.duration_ms = int((next_ts - ts).total_seconds() * 1000)
                            break
                tok = parse_usage_tokens(d, input_includes_cache=False)
                if tok.input_tokens is not None or tok.output_tokens is not None:
                    target.input_tokens = tok.input_tokens
                    target.output_tokens = tok.output_tokens
                    target.cache_hit_tokens = tok.cache_hit_tokens
                    target.cache_miss_tokens = tok.cache_miss_tokens
                    target.cache_write_30m_tokens = tok.cache_write_30m_tokens
                    target.cache_write_12h_tokens = tok.cache_write_12h_tokens
            steps.extend(turn)
        elif d.get("content"):
            text = _dump(d["content"])
            dur = _content_duration_ms(text)
            steps.append(Step("tool_result", text, ts, duration_ms=dur))
    return _finish(steps, turns)
