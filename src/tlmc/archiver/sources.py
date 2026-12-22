"""Read-only export of agent context from ZCode and agy storage (spec §9.1)."""

from __future__ import annotations

import json
import shutil
import sqlite3
import tarfile
from contextlib import closing
from datetime import datetime
from pathlib import Path

import zstandard

SNAPSHOT_SKIP = {".lake", "zcode-db.sqlite", "zcode-db.sqlite-wal", "zcode-db.sqlite-shm"}


def copy_file(src: Path, dst: Path) -> bool:
    if not src.is_file():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return True


def copy_tree(src: Path, dst: Path) -> bool:
    if not src.is_dir():
        return False
    shutil.copytree(src, dst, dirs_exist_ok=True, symlinks=True)
    return True


def export_zcode_session(db: Path, session_id: str, since: datetime | None, out_dir: Path) -> list[dict]:
    """Export the message/part rows written since `since` (one agent run) as JSONL."""
    since_ms = int(since.timestamp() * 1000) - 5000 if since else 0
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)) as c:
        msgs = c.execute(
            "select id, time_created, data from message where session_id = ? and time_created >= ? "
            "order by time_created, id", (session_id, since_ms)).fetchall()
        parts = c.execute(
            "select id, message_id, time_created, data from part where session_id = ? and time_created >= ? "
            "order by time_created, id", (session_id, since_ms)).fetchall()
    out_dir.mkdir(parents=True, exist_ok=True)
    roles: dict[str, str | None] = {}
    with (out_dir / "messages.jsonl").open("w", encoding="utf-8") as fh:
        for mid, ts, data in msgs:
            d = json.loads(data)
            roles[mid] = d.get("role")
            fh.write(json.dumps({"id": mid, "time_created": ts, "data": d}, ensure_ascii=False) + "\n")
    records: list[dict] = []
    with (out_dir / "parts.jsonl").open("w", encoding="utf-8") as fh:
        for pid, mid, ts, data in parts:
            rec = {"id": pid, "message_id": mid, "time_created": ts, "role": roles.get(mid), "data": json.loads(data)}
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            records.append(rec)
    return records


def copy_zcode_extras(zcode_cli: Path, session_id: str, workspace: Path | None, out_dir: Path,
                      since: datetime | None) -> None:
    """Copy the rollout file, sub-agent/artifact dirs, project memory and CLI logs of one run."""
    name = f"model-io-{session_id}.jsonl"
    copy_file(zcode_cli / "rollout" / name, out_dir / "rollout" / name)
    for sub in ("agents", "artifacts"):
        copy_tree(zcode_cli / sub / session_id, out_dir / sub / session_id)
    if workspace is None:
        return
    projects = zcode_cli / "memories" / "projects"
    if projects.is_dir():
        for d in sorted(projects.iterdir()):
            if d.is_dir() and d.name.startswith(workspace.name):
                copy_tree(d, out_dir / "memory" / d.name)
    logs = workspace / ".tlmc" / "logs"
    if logs.is_dir():
        cutoff = since.timestamp() - 5 if since else 0
        for f in sorted(logs.glob("zcode-*")):
            if f.stat().st_mtime >= cutoff:
                copy_file(f, out_dir / "cli-logs" / f.name)


def find_agy_conversation(agy_home: Path, conversation_id: str) -> tuple[Path, Path] | None:
    for base in ("antigravity", "antigravity-cli"):
        brain = agy_home / base / "brain" / conversation_id
        if brain.is_dir():
            return brain, agy_home / base / "conversations" / f"{conversation_id}.db"
    return None


def copy_agy_conversation(agy_home: Path, conversation_id: str, out_dir: Path) -> Path | None:
    """Copy the brain dir and conversation DB; return the archived transcript path."""
    found = find_agy_conversation(agy_home, conversation_id)
    if found is None:
        return None
    brain, db = found
    copy_tree(brain, out_dir / "brain")
    copy_file(db, out_dir / "conversations" / db.name)
    transcript = out_dir / "brain" / ".system_generated" / "logs" / "transcript_full.jsonl"
    return transcript if transcript.exists() else None


def _snapshot_filter(ti: tarfile.TarInfo) -> tarfile.TarInfo | None:
    return None if SNAPSHOT_SKIP.intersection(Path(ti.name).parts) else ti


def snapshot_workspace(ws: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    with open(dst, "wb") as fh:
        with zstandard.ZstdCompressor(level=10).stream_writer(fh, closefd=False) as zw:
            with tarfile.open(fileobj=zw, mode="w|") as tar:
                tar.add(ws, arcname=ws.name, filter=_snapshot_filter)
