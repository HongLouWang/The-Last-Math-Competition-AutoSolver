"""Export and full-text step parsing for Codex CLI runs."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from tlmc.archiver.sources import copy_file
from tlmc.archiver.steps import Step, StepList, _dump, _finish


def copy_codex_run(
    codex_home: Path | None,
    session_id: str | None,
    log_dir: Path | None,
    out_dir: Path,
    since: datetime | None = None,
) -> list[Path]:
    transcripts: list[Path] = []
    if log_dir is not None and log_dir.is_dir():
        cutoff = since.timestamp() - 5 if since else 0
        for f in sorted(log_dir.glob("codex-*")):
            if f.stat().st_mtime >= cutoff:
                dst = out_dir / "cli-logs" / f.name
                if copy_file(f, dst) and f.suffix == ".out":
                    transcripts.append(dst)
    if codex_home is not None and session_id and (codex_home / "sessions").is_dir():
        for rf in sorted((codex_home / "sessions").rglob(f"*{session_id}*")):
            if rf.is_file():
                copy_file(rf, out_dir / "rollout" / rf.name)
    return transcripts


def codex_steps(jsonl_path: Path) -> StepList:
    steps: list[Step] = []
    turns = 0  # one LLM call per turn.completed event
    for line in jsonl_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.lstrip().startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("type") == "turn.completed":
            turns += 1
            continue
        if ev.get("type") != "item.completed" or not isinstance(ev.get("item"), dict):
            continue
        item = ev["item"]
        itype = item.get("type")
        if itype == "reasoning":
            steps.append(Step("thinking", _dump(item.get("text") or item.get("summary") or "")))
        elif itype == "agent_message":
            steps.append(Step("text", _dump(item.get("text") or "")))
        elif itype == "command_execution":
            steps.append(Step("tool_call", f"command_execution {item.get('command') or ''}".strip()))
            if item.get("aggregated_output"):
                steps.append(Step("tool_result", _dump(item["aggregated_output"])))
        elif itype in ("mcp_tool_call", "file_change", "web_search"):
            steps.append(Step("tool_call", f"{itype} {_dump(item)}"))
    return _finish(steps, turns)
