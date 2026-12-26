"""ZCode CLI runner (headless `zcode -p`)."""

from __future__ import annotations

import json
import os
import sqlite3
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from tlmc.accounts.models import RuntimeProviderOverlay
from tlmc.accounts.sandbox import atomic_write_0600
from tlmc.agents.base import (
    AgentRequest,
    AgentResult,
    FailureKind,
    TokenUsage,
    TokenUsageAccumulator,
    parse_usage_tokens,
)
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


def _has_session(db: Path, session_id: str) -> bool:
    if not db.exists():
        return False
    try:
        with _ro(db) as c:
            row = c.execute("select 1 from session where id = ? limit 1", (session_id,)).fetchone()
        return row is not None
    except sqlite3.Error:
        return False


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
        cache_write_30m_tokens=res.cache_write_30m_tokens,
        cache_write_12h_tokens=res.cache_write_12h_tokens,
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


_ZCODE_API_TYPE_MAP: dict[str, str] = {
    "openai_chat": "openai-chat-completions",
    "openai_responses": "openai-responses",
    "anthropic_messages": "anthropic-messages",
    "gemini": "google-generative-ai",
}


def _build_zcode_overlay_config(
    base_provider_cfg_path: Path | None,
    *,
    model: str,
    reasoning_level: str | None,
    runtime_overlay: RuntimeProviderOverlay | None,
) -> dict:
    base_doc: dict = {}
    if base_provider_cfg_path is not None and base_provider_cfg_path.is_file():
        try:
            loaded = json.loads(base_provider_cfg_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                base_doc = loaded
        except (OSError, json.JSONDecodeError):
            base_doc = {}
    cfg = dict(base_doc.get("config") or {})
    provider_rules = list((cfg.get("providerConfigRules") or {}).get("providerRules") or [])
    model_rules = dict(cfg.get("modelConfigRules") or {})
    model_rules.setdefault("providerModelRules", [])
    model_rules.setdefault("manualProviderModelRules", [])
    provider_order = list(cfg.get("providerOrder") or [])

    if runtime_overlay is not None:
        pid = runtime_overlay.provider_id
        provider_rules = [r for r in provider_rules if not (isinstance(r, dict) and r.get("providerId") == pid)]
        api_cfg: dict = {
            "type": _ZCODE_API_TYPE_MAP.get(runtime_overlay.protocol, "openai-chat-completions"),
            "baseUrl": runtime_overlay.base_url,
        }
        if runtime_overlay.headers:
            api_cfg["headers"] = dict(runtime_overlay.headers)
        provider_rules.append(
            {
                "providerId": pid,
                "config": {
                    "group": "standard-personal",
                    "access": {"type": "api-key", "apiKey": runtime_overlay.api_key},
                    "api": api_cfg,
                    "personalModelIds": [model],
                    "modelOrder": [model],
                },
            }
        )
        if pid not in provider_order:
            provider_order.insert(0, pid)
        selected_provider_id = pid
    else:
        existing_sel = cfg.get("defaultModelSelection") or {}
        selected_provider_id = str(existing_sel.get("providerId") or "account:zai-individual-coding-plan")

    default_sel: dict = {"providerId": selected_provider_id, "modelId": model}
    if reasoning_level:
        default_sel["options"] = {"reasoningLevel": reasoning_level}

    return {
        "schemaVersion": int(base_doc.get("schemaVersion") or 1),
        "config": {
            "providerOrder": provider_order,
            "providerConfigRules": {"providerRules": provider_rules},
            "modelConfigRules": model_rules,
            "defaultModelSelection": default_sel,
        },
    }


class ZCodeRunner:
    name = "zcode"

    def __init__(
        self,
        cfg: Any | None = None,
        runner: Runner = run_cmd,
        db_path: Path = ZCODE_DB,
        log_dir: Path = ZCODE_LOG_DIR,
        reasoning_level: str | None = None,
        *,
        model: str | None = None,
        thinking_effort: str | None = None,
        timeout_hours: float = 48.0,
        session_db_per_task: bool | None = None,
        runtime_overlay: RuntimeProviderOverlay | None = None,
    ):
        self.model = model if model is not None else (getattr(cfg, "model", None) or "GLM-5.4")
        if thinking_effort is not None:
            eff_level: str | None = thinking_effort
        elif reasoning_level is not None:
            eff_level = reasoning_level
        elif cfg is not None:
            cfg_te = getattr(cfg, "thinking_effort", None)
            eff_level = cfg_te if cfg_te is not None else getattr(cfg, "reasoning_level", None)
        else:
            eff_level = None
        self.thinking_effort = eff_level
        self.timeout_hours = float(getattr(cfg, "timeout_hours", timeout_hours) if cfg is not None else timeout_hours)
        self.session_db_per_task = bool(
            session_db_per_task if session_db_per_task is not None else getattr(cfg, "session_db_per_task", False)
        )
        self._run = runner
        self._db = db_path
        self._log_dir = log_dir
        self._level = eff_level
        self._runtime_overlay = runtime_overlay

    def db_for(self, cwd: Path) -> Path:
        return cwd / ".tlmc" / "zcode-db.sqlite" if self.session_db_per_task else self._db

    def build_command(self, req: AgentRequest) -> list[str]:
        args = ["zcode", "-p", req.prompt, "--cwd", str(req.cwd), "--mode", "yolo", "--json"]
        if req.resume_session and req.role != "reviewer":
            args += ["--resume", req.resume_session]
        return args

    def run(self, req: AgentRequest) -> AgentResult:
        overrides = dict(req.env_overrides or {})
        zcode_home = Path(overrides["ZCODE_HOME"]) if "ZCODE_HOME" in overrides else None
        per_task_db = req.cwd / ".tlmc" / "zcode-db.sqlite" if self.session_db_per_task else None
        if per_task_db is not None:
            per_task_db.parent.mkdir(parents=True, exist_ok=True)
            overrides["ZCODE_SESSION_DB_PATH"] = str(per_task_db)
        args = self.build_command(req)
        log_dir = req.log_dir or (req.cwd / ".tlmc" / "logs")
        log_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
        overlay_path: Path | None = None
        if self._runtime_overlay is not None or self.model:
            base_p = (zcode_home / "v2" / "provider_config.json") if zcode_home else (ZCODE_HOME / "v2" / "provider_config.json")
            overlay_doc = _build_zcode_overlay_config(
                base_p,
                model=self.model,
                reasoning_level=self._level,
                runtime_overlay=self._runtime_overlay,
            )
            overlay_path = log_dir / f".zcode-provider-overlay-{uuid.uuid4().hex[:12]}.json"
            atomic_write_0600(overlay_path, json.dumps(overlay_doc, indent=2) + "\n")
            overrides["ZCODE_PERSONAL_PROVIDER_CONFIG_FILE"] = str(overlay_path)
        try:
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
        finally:
            if overlay_path is not None:
                overlay_path.unlink(missing_ok=True)
        candidate_dbs: list[Path] = []
        if per_task_db is not None:
            candidate_dbs.append(per_task_db)
        else:
            if zcode_home is not None:
                candidate_dbs.append(zcode_home / "cli" / "db" / "db.sqlite")
            if self._db not in candidate_dbs:
                candidate_dbs.append(self._db)
        sandbox_log_dir = (zcode_home / "cli" / "log") if zcode_home else None
        active_log_dir = sandbox_log_dir if (sandbox_log_dir is not None and sandbox_log_dir.exists()) else self._log_dir

        parsed_out: dict = {}
        try:
            maybe_obj = json.loads(res.stdout) if res.stdout.lstrip().startswith("{") else {}
            if isinstance(maybe_obj, dict):
                parsed_out = maybe_obj
        except json.JSONDecodeError:
            parsed_out = {}
        session = req.resume_session or parsed_out.get("sessionId")
        active_db: Path | None = None
        if session:
            for cand in candidate_dbs:
                if _has_session(cand, session):
                    active_db = cand
                    break
        else:
            for cand in candidate_dbs:
                found = find_session_for_cwd(cand, req.cwd, res.started_at)
                if found:
                    session = found
                    active_db = cand
                    break
        if active_db is None:
            active_db = next((c for c in candidate_dbs if c.exists()), candidate_dbs[0])
        failures = scan_zcode_failures(active_log_dir, res.started_at - timedelta(seconds=5), session) if session else []
        kind, code, reset = classify_zcode(res, failures)
        stdout_tok = parse_usage_tokens(parsed_out.get("usage"))
        tin = stdout_tok.input_tokens
        tout = stdout_tok.output_tokens
        chit = stdout_tok.cache_hit_tokens
        cmiss = stdout_tok.cache_miss_tokens
        cw30m = stdout_tok.cache_write_30m_tokens
        cw12h = stdout_tok.cache_write_12h_tokens
        if session and active_db.exists():
            sel = read_model_selection(active_db, session) or {}
            level = (sel.get("options") or {}).get("reasoningLevel")
            model_bad = bool(self.model and sel.get("modelId") != self.model)
            level_bad = bool(
                self._level is not None
                and level != self._level
                and not (self._runtime_overlay is not None and level == "enabled")
            )
            if kind is None and (model_bad or level_bad):
                kind, code = FailureKind.crash, "model_mismatch"
            if tin is None and tout is None:
                tok = sum_token_usage(active_db, session, res.started_at)
                tin = tok.input_tokens
                tout = tok.output_tokens
                chit = tok.cache_hit_tokens
                cmiss = tok.cache_miss_tokens
                cw30m = tok.cache_write_30m_tokens
                cw12h = tok.cache_write_12h_tokens
        output_text = parsed_out["response"] if isinstance(parsed_out.get("response"), str) else res.stdout
        return AgentResult(
            self.name,
            args,
            res.returncode,
            session,
            kind,
            code,
            reset,
            output_text,
            res.started_at,
            res.ended_at,
            tin,
            tout,
            chit,
            cmiss,
            cw30m,
            cw12h,
        )
