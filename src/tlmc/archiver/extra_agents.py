"""Export and full-text step parsing for OpenCode, MiniMax Code (`mcode`), and Claude Code runs."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from tlmc.archiver.sources import copy_file
from tlmc.archiver.steps import Step, StepList, _dump, _finish, _parse_ts, count_assistant_blocks, zcode_steps

_STEP_FINISH = ("step_finish", "step-finish")


def _copy_cli_logs(
    log_dir: Path | None,
    prefix: str,
    out_dir: Path,
    since: datetime | None,
) -> list[Path]:
    outs: list[Path] = []
    if log_dir is None or not log_dir.is_dir():
        return outs
    cutoff = since.timestamp() - 5 if since else 0
    for f in sorted(log_dir.glob(f"{prefix}-*")):
        if f.stat().st_mtime >= cutoff:
            dst = out_dir / "cli-logs" / f.name
            if copy_file(f, dst) and f.suffix == ".out":
                outs.append(dst)
    return outs


# --------------------------------------------------------------------- OpenCode
def copy_opencode_run(
    opencode_data: Path | None,
    session_id: str | None,
    log_dir: Path | None,
    out_dir: Path,
    since: datetime | None = None,
) -> tuple[list[Path], list[dict]]:
    transcripts = _copy_cli_logs(log_dir, "opencode", out_dir, since)
    db_parts: list[dict] = []
    db_path = (opencode_data / "opencode.db") if opencode_data is not None else None
    if db_path is not None and db_path.is_file() and session_id:
        since_ms = int(since.timestamp() * 1000) - 5000 if since else 0
        try:
            with closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=30)) as c:
                msgs = c.execute(
                    "select id, time_created, data from message where session_id = ? and time_created >= ? "
                    "order by time_created, id",
                    (session_id, since_ms),
                ).fetchall()
                parts = c.execute(
                    "select id, message_id, time_created, data from part where session_id = ? and time_created >= ? "
                    "order by time_created, id",
                    (session_id, since_ms),
                ).fetchall()
            out_dir.mkdir(parents=True, exist_ok=True)
            roles: dict[str, str | None] = {}
            with (out_dir / "messages.jsonl").open("w", encoding="utf-8") as fh:
                for mid, ts, data in msgs:
                    d = json.loads(data)
                    roles[mid] = d.get("role")
                    fh.write(json.dumps({"id": mid, "time_created": ts, "data": d}, ensure_ascii=False) + "\n")
            with (out_dir / "parts.jsonl").open("w", encoding="utf-8") as fh:
                for pid, mid, ts, data in parts:
                    rec = {
                        "id": pid,
                        "message_id": mid,
                        "time_created": ts,
                        "role": roles.get(mid),
                        "data": json.loads(data),
                    }
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    db_parts.append(rec)
        except sqlite3.OperationalError:
            pass
    return transcripts, db_parts


def opencode_steps(jsonl_path: Path, db_parts: list[dict] | None = None) -> StepList:
    if db_parts:
        return zcode_steps(db_parts)
    steps: list[Step] = []
    turns = 0  # one LLM call per step_finish event
    for line in jsonl_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.lstrip().startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue
        typ = ev.get("type")
        part = ev.get("part") if isinstance(ev.get("part"), dict) else {}
        ptyp = part.get("type")
        if typ in _STEP_FINISH or ptyp in _STEP_FINISH:
            turns += 1
            continue
        if typ == "reasoning" or ptyp == "reasoning":
            steps.append(Step("thinking", _dump(part.get("text") or ev.get("text") or "")))
        elif typ == "text" or ptyp == "text":
            steps.append(Step("text", _dump(part.get("text") if part.get("text") is not None else ev.get("text") or "")))
        elif typ == "tool_use" or ptyp in ("tool", "tool_use"):
            tool = part.get("tool") or ev.get("tool") or "tool"
            state = part.get("state") if isinstance(part.get("state"), dict) else {}
            inp = state.get("input") if "input" in state else part.get("input")
            steps.append(Step("tool_call", f"{tool} {_dump(inp)}".strip()))
            if state.get("output") is not None:
                steps.append(Step("tool_result", _dump(state["output"])))
    return _finish(steps, turns)


# --------------------------------------------------------------------- MiniMax Code
def copy_mcode_run(
    mcode_home: Path | None,
    session_id: str | None,
    log_dir: Path | None,
    out_dir: Path,
    since: datetime | None = None,
) -> list[Path]:
    transcripts = _copy_cli_logs(log_dir, "mcode", out_dir, since)
    if mcode_home is not None and session_id and (mcode_home / "sessions").is_dir():
        for rf in sorted((mcode_home / "sessions").rglob(f"*{session_id}*")):
            if rf.is_file():
                copy_file(rf, out_dir / "rollout" / rf.name)
    return transcripts


def _with_block_count(steps: list[Step]) -> StepList:
    out = _finish(steps)
    out.llm_calls = count_assistant_blocks(out)
    return out


def mcode_steps(path: Path) -> StepList:
    raw = path.read_text(encoding="utf-8", errors="replace").strip()
    if not raw:
        return StepList()
    steps: list[Step] = []

    def _consume(ev: dict) -> None:
        typ = ev.get("type")
        if typ in ("reasoning", "thinking"):
            steps.append(Step("thinking", _dump(ev.get("text") or ev.get("content") or "")))
            return
        if typ in ("text", "agent_message", "assistant_message", "message"):
            steps.append(Step("text", _dump(ev.get("text") or ev.get("content") or ev.get("message") or "")))
            return
        if typ in ("tool_call", "tool_use", "command_execution"):
            name = ev.get("tool") or ev.get("name") or typ
            arg = ev.get("input") or ev.get("command") or ev.get("args") or ""
            steps.append(Step("tool_call", f"{name} {_dump(arg)}".strip()))
            out = ev.get("output") or ev.get("aggregated_output")
            if out:
                steps.append(Step("tool_result", _dump(out)))
            return
        if typ == "tool_result":
            steps.append(Step("tool_result", _dump(ev.get("output") or ev.get("content") or "")))
            return
        item = ev.get("item")
        if isinstance(item, dict):
            _consume(item)
            return
        for key in ("output", "result"):
            val = ev.get(key)
            if isinstance(val, str) and val:
                steps.append(Step("text", val))

    if raw.startswith("{"):
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                _consume(obj)
                return _with_block_count(steps)
        except json.JSONDecodeError:
            pass

    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(ev, dict):
            _consume(ev)
    return _with_block_count(steps)


# --------------------------------------------------------------------- Claude Code
def copy_claudecode_run(
    claude_home: Path | None,
    session_id: str | None,
    log_dir: Path | None,
    out_dir: Path,
    since: datetime | None = None,
) -> tuple[list[Path], list[Path]]:
    cli_outs = _copy_cli_logs(log_dir, "claudecode", out_dir, since)
    session_files: list[Path] = []
    if claude_home is not None and session_id and (claude_home / "projects").is_dir():
        for rf in sorted((claude_home / "projects").rglob(f"*{session_id}*.jsonl")):
            if rf.is_file():
                dst = out_dir / "rollout" / rf.name
                if copy_file(rf, dst):
                    session_files.append(dst)
    return session_files, cli_outs


def claudecode_steps(path: Path) -> StepList:
    raw = path.read_text(encoding="utf-8", errors="replace").strip()
    if not raw:
        return StepList()
    steps: list[Step] = []

    if raw.startswith("{"):
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict) and any(k in obj for k in ("result", "structured_output", "session_id")):
                if isinstance(obj.get("structured_output"), dict):
                    steps.append(Step("text", json.dumps(obj["structured_output"])))
                elif obj.get("result"):
                    steps.append(Step("text", _dump(obj["result"])))
                num = obj.get("num_turns")
                calls = num if isinstance(num, int) and not isinstance(num, bool) else None
                return _finish(steps, calls)
        except json.JSONDecodeError:
            pass

    # Claude Code splits one API response across several lines sharing message.id.
    ids: set[str] = set()
    anon = 0
    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue
        ts = _parse_ts(ev.get("timestamp"))
        typ = ev.get("type")
        msg = ev.get("message") if isinstance(ev.get("message"), dict) else None
        if msg is None:
            continue
        role = msg.get("role") or typ
        content = msg.get("content")
        if role == "assistant":
            mid = msg.get("id")
            if isinstance(mid, str) and mid:
                ids.add(mid)
            else:
                anon += 1
        if isinstance(content, str):
            prefix = "[user] " if role == "user" else ""
            steps.append(Step("text", prefix + content, ts))
            continue
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "thinking":
                steps.append(Step("thinking", _dump(block.get("thinking") or ""), ts))
            elif btype == "text":
                prefix = "[user] " if role == "user" else ""
                steps.append(Step("text", prefix + _dump(block.get("text") or ""), ts))
            elif btype == "tool_use":
                steps.append(Step("tool_call", f"{block.get('name')} {_dump(block.get('input'))}".strip(), ts))
            elif btype == "tool_result":
                steps.append(Step("tool_result", _dump(block.get("content") or ""), ts))
    return _finish(steps, len(ids) + anon)
