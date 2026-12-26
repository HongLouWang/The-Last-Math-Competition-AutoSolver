"""Antigravity CLI runner (headless `agy -p`, JSON output)."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from tlmc.agents.base import AgentRequest, AgentResult, FailureKind, parse_usage_tokens
from tlmc.agents.spec import STRIPPED_SUBSCRIPTION_ENV_KEYS
from tlmc.isolation import isolated_execution
from tlmc.proc import Runner, run_cmd
from tlmc.quota.base import QuotaProbeError

AGY_HOME = Path(os.environ.get("TLMC_AGY_HOME", str(Path.home() / ".gemini")))
QUOTA_RE = re.compile(r"RESOURCE_EXHAUSTED|quota|limit (?:reached|exceeded|exhausted)|rate.?limit", re.I)


def parse_print_result(stdout: str) -> dict | None:
    text = stdout.strip()
    candidates = [text] + [ln for ln in reversed(text.splitlines()) if ln.lstrip().startswith("{")]
    for c in candidates:
        try:
            obj = json.loads(c)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and "status" in obj:
            return obj
    return None


def response_text(parsed: dict) -> str:
    if isinstance(parsed.get("structured_output"), dict):  # spike S4: preferred, already parsed
        return json.dumps(parsed["structured_output"])
    r = parsed.get("response")
    return r if isinstance(r, str) else json.dumps(r)


def transcript_path(conversation_id: str) -> Path | None:
    for base in ("antigravity", "antigravity-cli"):
        p = AGY_HOME / base / "brain" / conversation_id / ".system_generated" / "logs" / "transcript_full.jsonl"
        if p.exists():
            return p
    return None


class AgyRunner:
    name = "agy"

    def __init__(
        self,
        cfg: Any | None = None,
        schema_path: Path | None = None,
        runner: Runner = run_cmd,
        quota_probe=None,
        *,
        model: str | None = None,
        thinking_effort: str | None = None,
        timeout_hours: float = 6.0,
        isolated_project: bool | None = None,
    ):
        if isinstance(cfg, Path) and schema_path is None:
            schema_path, cfg = cfg, None
        self.model = model if model is not None else (getattr(cfg, "model", None) or "gemini-4-carbon-high")
        if thinking_effort is not None:
            self.thinking_effort: str | None = thinking_effort
        elif cfg is not None:
            cfg_te = getattr(cfg, "thinking_effort", None)
            self.thinking_effort = cfg_te if cfg_te is not None else getattr(cfg, "effort", None)
        else:
            self.thinking_effort = None
        self.timeout_hours = float(getattr(cfg, "timeout_hours", timeout_hours) if cfg is not None else timeout_hours)
        self.isolated_project = bool(
            isolated_project if isolated_project is not None else getattr(cfg, "isolated_project", True)
        )
        self._schema = schema_path
        self._run = runner
        self._probe = quota_probe

    def build_command(self, req: AgentRequest, schema_path: Path | None = None) -> list[str]:
        args = ["agy", "-p", req.prompt, "--model", self.model]
        if self.thinking_effort:  # spike S4: never combine --effort with a tier-suffixed model id
            args += ["--effort", self.thinking_effort]
        if req.env_overrides and req.env_overrides.get("TLMC_AGY_MANAGED") == "1":
            args += ["--no-server"]
        if req.resume_session and req.role != "reviewer":
            args += ["--resume", req.resume_session]
        args += ["--output-format", "json", "--print-timeout", f"{int(req.timeout_s)}s",
                 "--dangerously-skip-permissions"]
        if req.role == "reviewer":
            args += ["--json-schema", str(schema_path or self._schema)]
            if self.isolated_project:
                args += ["--project", "tlmc-review"]
        return args

    def _reset_from_probe(self) -> datetime | None:
        if self._probe is None:
            return None
        try:
            readings = self._probe.probe()
        except QuotaProbeError:
            return None
        exhausted = [r.reset_at for r in readings if r.remaining <= 0.01 and r.reset_at]
        return max(exhausted) if exhausted else None

    def run(self, req: AgentRequest) -> AgentResult:
        args = self.build_command(req)
        log_dir = req.log_dir or (req.cwd / ".tlmc-logs")
        log_dir.mkdir(parents=True, exist_ok=True)
        schema_arg = self._schema if req.role == "reviewer" else None
        base_env = {k: v for k, v in os.environ.items() if k not in STRIPPED_SUBSCRIPTION_ENV_KEYS}
        clean_overrides = (
            {k: v for k, v in req.env_overrides.items() if k not in STRIPPED_SUBSCRIPTION_ENV_KEYS}
            if req.env_overrides
            else None
        )
        with isolated_execution(
            args,
            req.cwd,
            base_env,
            clean_overrides,
            req.isolation,
            log_dir=log_dir,
            schema_path=schema_arg,
        ) as (exec_args, exec_env, _):
            res = self._run(
                exec_args,
                cwd=req.cwd,
                env=exec_env,
                timeout_s=req.timeout_s + 300,
                cancel=req.cancel,
                stdout_path=log_dir / "agy.out",
                stderr_path=log_dir / "agy.err",
            )
        parsed = parse_print_result(res.stdout)
        session = parsed.get("conversation_id") if parsed else None
        tok = parse_usage_tokens((parsed or {}).get("usage"), input_includes_cache=False)
        kind = code = reset = None
        if res.interrupted:
            kind = FailureKind.interrupted
        elif res.timed_out:
            kind = FailureKind.timeout
        elif not (parsed and parsed.get("status") == "SUCCESS" and res.returncode == 0):
            blob = f"{res.stdout}\n{res.stderr}"
            if QUOTA_RE.search(blob):
                kind, code, reset = FailureKind.quota, "gemini_quota", self._reset_from_probe()
            else:
                kind, code = FailureKind.crash, f"exit_{res.returncode}"
        return AgentResult(
            self.name,
            args,
            res.returncode,
            session,
            kind,
            code,
            reset,
            response_text(parsed) if parsed else "",
            res.started_at,
            res.ended_at,
            tok.input_tokens,
            tok.output_tokens,
            tok.cache_hit_tokens,
            tok.cache_miss_tokens,
            tok.cache_write_30m_tokens,
            tok.cache_write_12h_tokens,
        )
