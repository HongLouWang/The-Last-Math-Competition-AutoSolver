"""Read-only live trace extraction for running or unarchived AgentRun rows."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from tlmc.accounts.sandbox import resolve_sandbox_home
from tlmc.agents.base import TokenUsage, TokenUsageAccumulator
from tlmc.archiver.codex import codex_steps
from tlmc.archiver.extra_agents import claudecode_steps, mcode_steps, opencode_steps
from tlmc.archiver.service import ArchiveRoots
from tlmc.archiver.sources import find_agy_conversation
from tlmc.archiver.steps import Step, agy_steps, zcode_steps
from tlmc.db.models import AgentRun

SQLITE_RO_TIMEOUT_S = 2.0


@dataclass
class LiveTrace:
    steps: list[Step] = field(default_factory=list)
    session_id: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_hit_tokens: int | None = None
    cache_miss_tokens: int | None = None
    cache_write_30m_tokens: int | None = None
    cache_write_12h_tokens: int | None = None


def _since_ms(since: datetime | None) -> int:
    return max(0, int(since.timestamp() * 1000) - 5_000) if since is not None else 0


def _until_ms(until: datetime | None) -> int | None:
    return int(until.timestamp() * 1000) + 5_000 if until is not None else None


def _read_sqlite_session(
    db: Path,
    session_id: str | None,
    cwd: Path | None,
    since: datetime | None,
    *,
    exclude_session_ids: set[str] | None = None,
    until: datetime | None = None,
) -> tuple[str | None, list[Step], TokenUsage]:
    if not db.is_file():
        return session_id, [], TokenUsage()
    since_ms = _since_ms(since)
    until_ms = _until_ms(until)
    excluded = exclude_session_ids or set()
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=SQLITE_RO_TIMEOUT_S)) as conn:
        sid = session_id
        if not sid and cwd is not None:
            if until_ms is not None:
                rows = conn.execute(
                    "select id from session where directory = ? and time_updated >= ? and time_updated <= ? "
                    "order by time_updated desc",
                    (str(cwd), max(0, since_ms - 60_000), until_ms),
                ).fetchall()
            else:
                rows = conn.execute(
                    "select id from session where directory = ? and time_updated >= ? "
                    "order by time_updated desc",
                    (str(cwd), max(0, since_ms - 60_000)),
                ).fetchall()
            for row in rows:
                cand = str(row[0])
                if cand not in excluded:
                    sid = cand
                    break
        if not sid:
            return None, [], TokenUsage()
        if until_ms is not None:
            msgs = conn.execute(
                "select id, time_created, data from message where session_id = ? and time_created >= ? and time_created <= ? "
                "order by time_created, id",
                (sid, since_ms, until_ms),
            ).fetchall()
            parts = conn.execute(
                "select id, message_id, time_created, data from part where session_id = ? and time_created >= ? and time_created <= ? "
                "order by time_created, id",
                (sid, since_ms, until_ms),
            ).fetchall()
        else:
            msgs = conn.execute(
                "select id, time_created, data from message where session_id = ? and time_created >= ? "
                "order by time_created, id",
                (sid, since_ms),
            ).fetchall()
            parts = conn.execute(
                "select id, message_id, time_created, data from part where session_id = ? and time_created >= ? "
                "order by time_created, id",
                (sid, since_ms),
            ).fetchall()

    roles: dict[str, str | None] = {}
    for mid, _ts, data in msgs:
        try:
            d = json.loads(data)
        except json.JSONDecodeError:
            continue
        if isinstance(d, dict):
            roles[mid] = d.get("role")

    records: list[dict] = []
    usage = TokenUsageAccumulator()
    for pid, mid, ts, data in parts:
        try:
            p = json.loads(data)
        except json.JSONDecodeError:
            continue
        if not isinstance(p, dict):
            continue
        if p.get("type") == "step-finish":
            usage.add(p.get("tokens"))
        records.append({"id": pid, "message_id": mid, "time_created": ts, "role": roles.get(mid), "data": p})
    return sid, zcode_steps(records), usage.result()


def _matching_cli_outs(log_dir: Path | None, prefix: str, since: datetime | None) -> list[Path]:
    if log_dir is None or not log_dir.is_dir():
        return []
    cutoff = since.timestamp() - 5 if since is not None else 0.0
    outs: list[Path] = []
    for path in sorted(log_dir.glob(f"{prefix}-*.out")):
        try:
            if path.is_file() and path.stat().st_mtime >= cutoff:
                outs.append(path)
        except OSError:
            continue
    return outs


def _resolve_log_dir(run: AgentRun, cwd: Path | None) -> Path | None:
    if cwd is None:
        return None
    if run.role == "reviewer":
        return cwd.parent / f"logs-{run.round_n}"
    return cwd / ".tlmc" / "logs"


def read_live_trace(
    run: AgentRun,
    roots: ArchiveRoots,
    *,
    exclude_session_ids: set[str] | None = None,
    until: datetime | None = None,
) -> LiveTrace:
    """Best-effort, read-only extraction of steps for an active or unarchived AgentRun."""
    cwd = Path(run.cwd) if run.cwd else None
    sbx_home = (
        resolve_sandbox_home(roots.accounts_base, run.provider_id, run.account_id, run.agent)
        if (run.account_id and roots.accounts_base)
        else None
    )
    log_dir = _resolve_log_dir(run, cwd)

    try:
        if run.agent == "zcode":
            candidates: list[Path] = []
            if cwd is not None:
                candidates.append(cwd / ".tlmc" / "zcode-db.sqlite")
            if sbx_home is not None:
                candidates.append(sbx_home / ".zcode" / "cli" / "db" / "db.sqlite")
            candidates.append(roots.zcode_cli / "db" / "db.sqlite")
            for db in candidates:
                if not db.is_file():
                    continue
                sid, steps, tok = _read_sqlite_session(
                    db,
                    run.session_id,
                    cwd,
                    run.started_at,
                    exclude_session_ids=exclude_session_ids,
                    until=until,
                )
                if sid or steps:
                    return LiveTrace(
                        steps=steps,
                        session_id=sid,
                        input_tokens=tok.input_tokens,
                        output_tokens=tok.output_tokens,
                        cache_hit_tokens=tok.cache_hit_tokens,
                        cache_miss_tokens=tok.cache_miss_tokens,
                        cache_write_30m_tokens=tok.cache_write_30m_tokens,
                        cache_write_12h_tokens=tok.cache_write_12h_tokens,
                    )
            return LiveTrace(session_id=run.session_id)

        if run.agent == "opencode":
            oc_data = (
                (sbx_home / ".local" / "share" / "opencode")
                if (sbx_home is not None and (sbx_home / ".local" / "share" / "opencode").is_dir())
                else (roots.opencode_data or (Path.home() / ".local" / "share" / "opencode"))
            )
            db = oc_data / "opencode.db"
            if db.is_file():
                sid, steps, tok = _read_sqlite_session(
                    db,
                    run.session_id,
                    cwd,
                    run.started_at,
                    exclude_session_ids=exclude_session_ids,
                    until=until,
                )
                if steps:
                    return LiveTrace(
                        steps=steps,
                        session_id=sid,
                        input_tokens=tok.input_tokens,
                        output_tokens=tok.output_tokens,
                        cache_hit_tokens=tok.cache_hit_tokens,
                        cache_miss_tokens=tok.cache_miss_tokens,
                        cache_write_30m_tokens=tok.cache_write_30m_tokens,
                        cache_write_12h_tokens=tok.cache_write_12h_tokens,
                    )
            steps = []
            for path in _matching_cli_outs(log_dir, "opencode", run.started_at):
                steps.extend(opencode_steps(path))
            return LiveTrace(steps=steps, session_id=run.session_id)

        if run.agent == "codex":
            steps = []
            for path in _matching_cli_outs(log_dir, "codex", run.started_at):
                steps.extend(codex_steps(path))
            return LiveTrace(steps=steps, session_id=run.session_id)

        if run.agent == "mcode":
            steps = []
            for path in _matching_cli_outs(log_dir, "mcode", run.started_at):
                steps.extend(mcode_steps(path))
            return LiveTrace(steps=steps, session_id=run.session_id)

        if run.agent == "claudecode":
            cc_home = (
                (sbx_home / ".claude")
                if (sbx_home is not None and (sbx_home / ".claude").is_dir())
                else (roots.claude_home or (Path.home() / ".claude"))
            )
            steps = []
            if run.session_id and (cc_home / "projects").is_dir():
                for rf in sorted((cc_home / "projects").rglob(f"*{run.session_id}*.jsonl")):
                    if rf.is_file():
                        steps.extend(claudecode_steps(rf))
            if not steps:
                for path in _matching_cli_outs(log_dir, "claudecode", run.started_at):
                    steps.extend(claudecode_steps(path))
            return LiveTrace(steps=steps, session_id=run.session_id)

        if run.agent == "agy" and run.session_id:
            a_home = (
                (sbx_home / ".gemini")
                if (sbx_home is not None and (sbx_home / ".gemini").is_dir())
                else roots.agy_home
            )
            found = find_agy_conversation(a_home, run.session_id)
            if found is not None:
                brain, _db = found
                transcript = brain / ".system_generated" / "logs" / "transcript_full.jsonl"
                if transcript.is_file():
                    return LiveTrace(steps=agy_steps(transcript), session_id=run.session_id)
    except (OSError, sqlite3.Error, json.JSONDecodeError, ValueError):
        return LiveTrace(session_id=run.session_id)

    return LiveTrace(session_id=run.session_id)
