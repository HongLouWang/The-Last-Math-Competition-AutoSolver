"""ZCode CLI runner (headless `zcode -p`)."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from tlmc.agents.base import AgentRequest, AgentResult, FailureKind, TokenUsage, TokenUsageAccumulator
from tlmc.config import ProverCfg
from tlmc.isolation import isolated_execution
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


def _is_real_user_message(m: dict) -> bool:
    if m.get("role") != "user":
        return False
    if bool(m.get("synthetic")):
        return False
    semantics = m.get("semantics")
    if isinstance(semantics, dict) and semantics.get("origin") is not None and semantics.get("origin") != "real_user":
        return False
    return True


def _extract_model_selection(m: dict) -> dict | None:
    raw = m.get("modelSelection")
    if not isinstance(raw, dict) or not raw:
        return None
    sel = dict(raw)
    if not (sel.get("options") or {}).get("reasoningLevel"):
        model_meta = m.get("model")
        if isinstance(model_meta, dict) and isinstance(model_meta.get("variant"), str) and model_meta["variant"]:
            opts = dict(sel.get("options") or {})
            opts["reasoningLevel"] = model_meta["variant"]
            sel["options"] = opts
    return sel


def read_model_selection(db: Path, session_id: str) -> dict | None:
    with _ro(db) as c:
        rows = c.execute("select data from message where session_id = ? order by time_created desc",
                         (session_id,)).fetchall()
    synthetic_fallback: dict | None = None
    for (data,) in rows:
        m = json.loads(data)
        if m.get("role") != "user":
            continue
        sel = _extract_model_selection(m)
        if sel is None:
            continue
        if _is_real_user_message(m):
            return sel
        if synthetic_fallback is None or (
            (sel.get("options") or {}).get("reasoningLevel")
            and not (synthetic_fallback.get("options") or {}).get("reasoningLevel")
        ):
            synthetic_fallback = sel
    return synthetic_fallback


def sum_token_usage(db: Path, session_id: str, since: datetime) -> TokenUsage:
    usage = TokenUsageAccumulator()
    with _ro(db) as c:
        for (data,) in c.execute("select data from part where session_id = ? and time_created >= ?",
                                 (session_id, _ms(since))):
            p = json.loads(data)
            if p.get("type") == "step-finish":
                usage.add(p.get("tokens"))
    res = usage.result()
    return TokenUsage(
        input_tokens=res.input_tokens or 0,
        output_tokens=res.output_tokens or 0,
        cache_hit_tokens=res.cache_hit_tokens,
        cache_miss_tokens=res.cache_miss_tokens,
    )


def sum_tokens(db: Path, session_id: str, since: datetime) -> tuple[int, int]:
    tok = sum_token_usage(db, session_id, since)
    return tok.input_tokens or 0, tok.output_tokens or 0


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

    def __init__(
        self,
        cfg: ProverCfg | None = None,
        runner: Runner = run_cmd,
        db_path: Path = ZCODE_DB,
        log_dir: Path = ZCODE_LOG_DIR,
        reasoning_level: str | None = None,
        *,
        model: str | None = None,
        session_db_per_task: bool = False,
    ):
        self.cfg = cfg or ProverCfg(
            cli="zcode",
            model=model or "GLM-5.4",
            reasoning_level=reasoning_level or "max",
            session_db_per_task=session_db_per_task,
        )
        self._run = runner
        self._db = db_path
        self._log_dir = log_dir
        self._level = reasoning_level or self.cfg.reasoning_level

    def db_for(self, cwd: Path) -> Path:
        return cwd / ".tlmc" / "zcode-db.sqlite" if self.cfg.session_db_per_task else self._db

    def build_command(self, req: AgentRequest) -> list[str]:
        args = ["zcode", "-p", req.prompt, "--cwd", str(req.cwd), "--mode", "yolo", "--json"]
        if req.resume_session and req.role != "reviewer":
            args += ["--resume", req.resume_session]
        return args

    def run(self, req: AgentRequest) -> AgentResult:
        overrides = dict(req.env_overrides or {})
        zcode_home = Path(overrides["ZCODE_HOME"]) if "ZCODE_HOME" in overrides else None
        active_db = (
            req.cwd / ".tlmc" / "zcode-db.sqlite"
            if self.cfg.session_db_per_task
            else ((zcode_home / "cli" / "db" / "db.sqlite") if zcode_home else self._db)
        )
        active_log_dir = (zcode_home / "cli" / "log") if zcode_home else self._log_dir
        if self.cfg.session_db_per_task:
            active_db.parent.mkdir(parents=True, exist_ok=True)
            overrides["ZCODE_SESSION_DB_PATH"] = str(active_db)
        args = self.build_command(req)
        log_dir = req.log_dir or (req.cwd / ".tlmc" / "logs")
        log_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
        with isolated_execution(
            args,
            req.cwd,
            os.environ,
            overrides,
            req.isolation,
            log_dir=log_dir,
        ) as (exec_args, exec_env, _):
            res = self._run(
                exec_args,
                cwd=req.cwd,
                env=exec_env,
                timeout_s=req.timeout_s,
                cancel=req.cancel,
                stdout_path=log_dir / f"zcode-{req.role}-{stamp}.out",
                stderr_path=log_dir / f"zcode-{req.role}-{stamp}.err",
            )
        parsed_out: dict = {}
        try:
            maybe_obj = json.loads(res.stdout) if res.stdout.lstrip().startswith("{") else {}
            if isinstance(maybe_obj, dict):
                parsed_out = maybe_obj
        except json.JSONDecodeError:
            parsed_out = {}
        session = req.resume_session or parsed_out.get("sessionId") or find_session_for_cwd(active_db, req.cwd, res.started_at)
        failures = scan_zcode_failures(active_log_dir, res.started_at - timedelta(seconds=5), session) if session else []
        kind, code, reset = classify_zcode(res, failures)
        tin = tout = chit = cmiss = None
        if session and active_db.exists():
            sel = read_model_selection(active_db, session) or {}
            level = (sel.get("options") or {}).get("reasoningLevel")
            if kind is None and (sel.get("modelId") != self.cfg.model or level != self._level):
                kind, code = FailureKind.crash, "model_mismatch"
            tok = sum_token_usage(active_db, session, res.started_at)
            tin, tout, chit, cmiss = tok.input_tokens, tok.output_tokens, tok.cache_hit_tokens, tok.cache_miss_tokens
        output_text = parsed_out["response"] if isinstance(parsed_out.get("response"), str) else res.stdout
        return AgentResult(self.name, args, res.returncode, session, kind, code, reset,
                           output_text, res.started_at, res.ended_at, tin, tout, chit, cmiss)
