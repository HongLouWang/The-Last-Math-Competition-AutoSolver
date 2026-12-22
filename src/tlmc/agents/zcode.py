"""ZCode CLI runner (headless `zcode -p`)."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from tlmc.agents.base import AgentRequest, AgentResult, FailureKind
from tlmc.config import ProverCfg
from tlmc.proc import CmdResult, Runner, run_cmd
from tlmc.quota.glm import QUOTA_CODES, RATE_CODES, failure_code, failure_message, parse_reset_time, scan_zcode_failures

ZCODE_HOME = Path(os.environ.get("ZCODE_HOME", str(Path.home() / ".zcode")))
ZCODE_DB = ZCODE_HOME / "cli" / "db" / "db.sqlite"
ZCODE_LOG_DIR = ZCODE_HOME / "cli" / "log"


def _ro(db: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)


def _ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def find_session_for_cwd(db: Path, cwd: Path, since: datetime) -> str | None:
    if not db.exists():
        return None
    with _ro(db) as c:
        row = c.execute(
            "select id from session where directory = ? and time_updated >= ? order by time_updated desc limit 1",
            (str(cwd), _ms(since) - 60_000),
        ).fetchone()
    return row[0] if row else None


def read_model_selection(db: Path, session_id: str) -> dict | None:
    with _ro(db) as c:
        rows = c.execute("select data from message where session_id = ? order by time_created desc",
                         (session_id,)).fetchall()
    for (data,) in rows:
        m = json.loads(data)
        if m.get("role") == "user" and m.get("modelSelection"):
            return m["modelSelection"]
    return None


def sum_tokens(db: Path, session_id: str, since: datetime) -> tuple[int, int]:
    tin = tout = 0
    with _ro(db) as c:
        for (data,) in c.execute("select data from part where session_id = ? and time_created >= ?",
                                 (session_id, _ms(since))):
            p = json.loads(data)
            if p.get("type") == "step-finish":
                tok = p.get("tokens") or {}
                tin += int(tok.get("input") or 0)
                tout += int(tok.get("output") or 0)
    return tin, tout


def classify_zcode(res: CmdResult, failures: list[dict]) -> tuple[FailureKind | None, str | None, datetime | None]:
    if res.interrupted:
        return FailureKind.interrupted, None, None
    if res.timed_out:
        return FailureKind.timeout, None, None
    for ev in reversed(failures):
        code = failure_code(ev)
        if code in QUOTA_CODES:
            return FailureKind.quota, code, parse_reset_time(failure_message(ev))
        if code in RATE_CODES:
            return FailureKind.rate_limit, code, None
    if failures:
        return FailureKind.crash, failure_code(failures[-1]) or "turn_failed", None
    if res.returncode != 0:
        return FailureKind.crash, f"exit_{res.returncode}", None
    return None, None, None


class ZCodeRunner:
    name = "zcode"

    def __init__(self, cfg: ProverCfg, runner: Runner = run_cmd, db_path: Path = ZCODE_DB,
                 log_dir: Path = ZCODE_LOG_DIR, reasoning_level: str | None = None):
        self.cfg = cfg
        self._run = runner
        self._db = db_path
        self._log_dir = log_dir
        self._level = reasoning_level or cfg.reasoning_level

    def db_for(self, cwd: Path) -> Path:
        return cwd / ".tlmc" / "zcode-db.sqlite" if self.cfg.session_db_per_task else self._db

    def build_command(self, req: AgentRequest) -> list[str]:
        args = ["zcode", "-p", req.prompt, "--cwd", str(req.cwd), "--mode", "yolo", "--json"]
        if req.resume_session:
            args += ["--resume", req.resume_session]
        return args

    def run(self, req: AgentRequest) -> AgentResult:
        env = os.environ.copy()
        db = self.db_for(req.cwd)
        if self.cfg.session_db_per_task:
            db.parent.mkdir(parents=True, exist_ok=True)
            env["ZCODE_SESSION_DB_PATH"] = str(db)
        args = self.build_command(req)
        log_dir = req.log_dir or (req.cwd / ".tlmc" / "logs")
        log_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
        res = self._run(args, cwd=req.cwd, env=env, timeout_s=req.timeout_s, cancel=req.cancel,
                        stdout_path=log_dir / f"zcode-{req.role}-{stamp}.out",
                        stderr_path=log_dir / f"zcode-{req.role}-{stamp}.err")
        session = req.resume_session or find_session_for_cwd(db, req.cwd, res.started_at)
        failures = scan_zcode_failures(self._log_dir, res.started_at - timedelta(seconds=5), session) if session else []
        kind, code, reset = classify_zcode(res, failures)
        tin = tout = None
        if session and db.exists():
            sel = read_model_selection(db, session) or {}
            level = (sel.get("options") or {}).get("reasoningLevel")
            if kind is None and (sel.get("modelId") != self.cfg.model or level != self._level):
                kind, code = FailureKind.crash, "model_mismatch"
            tin, tout = sum_tokens(db, session, res.started_at)
        return AgentResult(self.name, args, res.returncode, session, kind, code, reset,
                           res.stdout, res.started_at, res.ended_at, tin, tout)
