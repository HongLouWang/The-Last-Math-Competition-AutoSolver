"""Archive service: copies agent context into var/archive and indexes it (spec §9)."""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from sqlalchemy import Engine, delete, select

from tlmc.accounts.sandbox import resolve_sandbox_home
from tlmc.archiver.codex import codex_steps, copy_codex_run
from tlmc.archiver.extra_agents import (
    claudecode_steps,
    copy_claudecode_run,
    copy_mcode_run,
    copy_opencode_run,
    mcode_steps,
    opencode_steps,
)
from tlmc.archiver.sources import (
    copy_agy_conversation,
    copy_file,
    copy_zcode_extras,
    export_zcode_session,
    snapshot_workspace,
)
from tlmc.archiver.steps import Step, StepList, agy_steps, zcode_steps
from tlmc.db.models import AgentRun, AgentStep, Artifact, Round, Task
from tlmc.db.repo import add_event
from tlmc.db.session import session_scope, utcnow
from tlmc.redis_state import RedisState

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 3


@dataclass
class ArchiveRoots:
    archive: Path
    zcode_cli: Path
    agy_home: Path
    accounts_base: Path | None = None
    codex_home: Path | None = None
    opencode_data: Path | None = None
    mcode_home: Path | None = None
    claude_home: Path | None = None


def classify(rel: Path) -> str:
    top, name = rel.parts[0], rel.parts[-1]
    if top in ("messages.jsonl", "parts.jsonl"):
        return "transcript"
    if top == "brain":
        return "transcript" if name == "transcript_full.jsonl" else "agent_state"
    if top == "rollout":
        return "rollout"
    if top == "memory":
        return "memory"
    if top == "cli-logs":
        return "agent_log"
    return "agent_state"


def _collect(out: Path) -> list[tuple[Path, str]]:
    if not out.is_dir():
        return []
    return [(p, classify(p.relative_to(out))) for p in sorted(out.rglob("*")) if p.is_file()]


def _sha256(path: Path) -> tuple[str, int]:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest(), path.stat().st_size


def round_dir(roots: ArchiveRoots, run: AgentRun, problem_id: str | None) -> Path:
    if run.task_id is None or problem_id is None:
        return roots.archive / "triage" / f"run-{run.id}"
    return roots.archive / problem_id / str(run.task_id) / f"round-{run.round_n or 0}"


def _sum_calls(parts: list[int | None]) -> int | None:
    """Sum per-transcript LLM-call counts; None when no parser could determine a count."""
    known = [p for p in parts if p is not None]
    return sum(known) if known else None


def archive_run(engine: Engine, run_id: int, roots: ArchiveRoots) -> int:
    with session_scope(engine) as s:
        run = s.get(AgentRun, run_id)
        if run is None:
            return 0
        acct_id = run.account_id
        task = s.get(Task, run.task_id) if run.task_id else None
        rnd = (s.scalar(select(Round).where(Round.task_id == run.task_id, Round.n == run.round_n))
               if task is not None else None)
        round_info = ({"n": rnd.n, "status": rnd.status, "check_result": rnd.check_result,
                       "review_verdict": rnd.review_verdict, "review_report_path": rnd.review_report_path,
                       "gemini_conversation_id": rnd.gemini_conversation_id,
                       "reviewer_provider": rnd.reviewer_provider, "reviewer_model": rnd.reviewer_model,
                       "reviewer_session_id": rnd.reviewer_session_id} if rnd is not None else None)
    base = round_dir(roots, run, task.problem_id if task else None)
    tag = f"run-{run.id}"
    cwd = Path(run.cwd) if run.cwd else None
    sbx_home = (
        resolve_sandbox_home(roots.accounts_base, run.provider_id, acct_id, run.agent)
        if (acct_id and roots.accounts_base)
        else None
    )
    files: list[tuple[Path, str]] = []
    steps: list[Step] = []
    call_parts: list[int | None] = []

    def _take(parsed: StepList) -> None:
        steps.extend(parsed)
        call_parts.append(parsed.llm_calls)

    if run.agent == "zcode" and run.session_id:
        out = base / "zcode" / tag
        z_cli = (sbx_home / ".zcode" / "cli") if (sbx_home and (sbx_home / ".zcode" / "cli").is_dir()) else roots.zcode_cli
        task_db = cwd / ".tlmc" / "zcode-db.sqlite" if cwd else None
        db = task_db if task_db is not None and task_db.exists() else z_cli / "db" / "db.sqlite"
        if db.exists():
            _take(zcode_steps(export_zcode_session(db, run.session_id, run.started_at, out)))
        copy_zcode_extras(z_cli, run.session_id, cwd, out, run.started_at)
        files += _collect(out)
    elif run.agent == "agy" and run.session_id:
        out = base / "agy" / tag
        a_home = (sbx_home / ".gemini") if (sbx_home and (sbx_home / ".gemini").is_dir()) else roots.agy_home
        transcript = copy_agy_conversation(a_home, run.session_id, out)
        if transcript is not None:
            _take(agy_steps(transcript))
        logs = (cwd.parent / f"logs-{run.round_n}") if (cwd and run.role == "reviewer") else (cwd / ".tlmc" / "logs" if cwd else None)
        if logs is not None and logs.is_dir():
            for f in sorted(logs.iterdir()):
                copy_file(f, out / "cli-logs" / f.name)
        files += _collect(out)
    elif run.agent == "codex":
        out = base / "codex" / tag
        c_home = (
            (sbx_home / ".codex")
            if (sbx_home and (sbx_home / ".codex").is_dir())
            else (roots.codex_home or (Path.home() / ".codex"))
        )
        logs = (cwd.parent / f"logs-{run.round_n}") if (cwd and run.role == "reviewer") else (cwd / ".tlmc" / "logs" if cwd else None)
        for tr in copy_codex_run(c_home, run.session_id, logs, out, since=run.started_at):
            _take(codex_steps(tr))
        files += _collect(out)
    elif run.agent == "opencode":
        out = base / "opencode" / tag
        oc_data = (
            (sbx_home / ".local" / "share" / "opencode")
            if (sbx_home and (sbx_home / ".local" / "share" / "opencode").is_dir())
            else (roots.opencode_data or (Path.home() / ".local" / "share" / "opencode"))
        )
        logs = (cwd.parent / f"logs-{run.round_n}") if (cwd and run.role == "reviewer") else (cwd / ".tlmc" / "logs" if cwd else None)
        transcripts, db_parts = copy_opencode_run(oc_data, run.session_id, logs, out, since=run.started_at)
        if db_parts:
            _take(opencode_steps(out / "parts.jsonl", db_parts=db_parts))
        else:
            for tr in transcripts:
                _take(opencode_steps(tr))
        files += _collect(out)
    elif run.agent == "mcode":
        out = base / "mcode" / tag
        m_home = (
            (sbx_home / ".minimax")
            if (sbx_home and (sbx_home / ".minimax").is_dir())
            else (roots.mcode_home or (Path.home() / ".minimax"))
        )
        logs = (cwd.parent / f"logs-{run.round_n}") if (cwd and run.role == "reviewer") else (cwd / ".tlmc" / "logs" if cwd else None)
        for tr in copy_mcode_run(m_home, run.session_id, logs, out, since=run.started_at):
            _take(mcode_steps(tr))
        files += _collect(out)
    elif run.agent == "claudecode":
        out = base / "claudecode" / tag
        cc_home = (
            (sbx_home / ".claude")
            if (sbx_home and (sbx_home / ".claude").is_dir())
            else (roots.claude_home or (Path.home() / ".claude"))
        )
        logs = (cwd.parent / f"logs-{run.round_n}") if (cwd and run.role == "reviewer") else (cwd / ".tlmc" / "logs" if cwd else None)
        sess_files, cli_outs = copy_claudecode_run(cc_home, run.session_id, logs, out, since=run.started_at)
        for tr in (sess_files or cli_outs):
            _take(claudecode_steps(tr))
        files += _collect(out)
    if task is not None and run.role == "prover" and task.workspace_path and Path(task.workspace_path).is_dir():
        snap = base / "workspace" / f"{tag}.tar.zst"
        snapshot_workspace(Path(task.workspace_path), snap)
        files.append((snap, "workspace_snapshot"))
    if round_info is not None:
        chk = base / "checks" / tag / "round.json"
        chk.parent.mkdir(parents=True, exist_ok=True)
        chk.write_text(json.dumps(round_info, indent=2, default=str), encoding="utf-8")
        files.append((chk, "review"))
    with session_scope(engine) as s:
        s.execute(delete(Artifact).where(Artifact.agent_run_id == run_id))
        s.execute(delete(AgentStep).where(AgentStep.agent_run_id == run_id))
        for path, kind in files:
            digest, size = _sha256(path)
            s.add(Artifact(task_id=run.task_id, agent_run_id=run_id, kind=kind, path=str(path),
                           sha256=digest, bytes=size))
        s.add_all(
            AgentStep(
                agent_run_id=run_id,
                step_idx=i,
                kind=st.kind,
                content=st.content,
                ts=st.ts,
                duration_ms=st.duration_ms,
                input_tokens=st.input_tokens,
                output_tokens=st.output_tokens,
                cache_hit_tokens=st.cache_hit_tokens,
                cache_miss_tokens=st.cache_miss_tokens,
                cache_write_30m_tokens=st.cache_write_30m_tokens,
                cache_write_12h_tokens=st.cache_write_12h_tokens,
            )
            for i, st in enumerate(steps)
        )
        r = s.get(AgentRun, run_id)
        r.archived, r.archive_path = True, str(base)
        # Same transaction as agent_steps; re-archiving overwrites both values.
        r.llm_calls = _sum_calls(call_parts)
        r.tool_calls = sum(1 for st in steps if st.kind == "tool_call") if call_parts else None
    return len(files)


def backfill(engine: Engine, rs: RedisState, older_than: timedelta = timedelta(minutes=10)) -> int:
    """Enqueue finished runs that were never archived (e.g. archiver was down)."""
    cutoff = utcnow() - older_than
    with session_scope(engine) as s:
        ids = list(s.scalars(select(AgentRun.id).where(
            AgentRun.archived.is_(False), AgentRun.ended_at.is_not(None), AgentRun.ended_at < cutoff)))
    for run_id in ids:
        rs.archive_enqueue({"agent_run_id": run_id})
    return len(ids)


def archiver_tick(engine: Engine, rs: RedisState, roots: ArchiveRoots, timeout: int = 5) -> bool:
    job = rs.archive_pop(timeout)
    if job is None:
        return False
    run_id = int(job["agent_run_id"])
    try:
        n = archive_run(engine, run_id, roots)
        log.info("archived agent run %s (%d files)", run_id, n)
    except Exception as exc:  # noqa: BLE001 - one bad run must not stop the archiver
        attempts = int(job.get("attempts", 0)) + 1
        log.exception("archiving agent run %s failed (attempt %d)", run_id, attempts)
        with session_scope(engine) as s:
            add_event(s, "archive_failed", {"agent_run_id": run_id, "attempt": attempts, "error": str(exc)[:500]})
        if attempts < MAX_ATTEMPTS:
            rs.archive_enqueue({"agent_run_id": run_id, "attempts": attempts})
    return True
