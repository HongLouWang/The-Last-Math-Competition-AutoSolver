"""Claude Code CLI runner (headless `claude -p --output-format json`)."""

from __future__ import annotations

import json
import os
import re
import shutil
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from tlmc.agents.base import AgentRequest, AgentResult, FailureKind, parse_usage_tokens
from tlmc.agents.spec import STRIPPED_SUBSCRIPTION_ENV_KEYS
from tlmc.isolation import isolated_execution
from tlmc.paths import templates_dir
from tlmc.proc import Runner, run_cmd
from tlmc.quota.base import QuotaProbeError

CLAUDE_QUOTA_RE = re.compile(
    r"hit your limit|usage.?limit|quota|credit balance is too low|insufficient_quota|billing",
    re.I,
)
CLAUDE_RATE_RE = re.compile(r"rate.?limit|\b429\b|overloaded_error|\b529\b", re.I)


def resolve_claude_binary(
    explicit: str | None = None,
    which_fn: Callable[[str], str | None] = shutil.which,
) -> str:
    if explicit:
        return explicit
    if which_fn("claude"):
        return "claude"
    if which_fn("claudecode"):
        return "claudecode"
    return "claude"


def parse_claude_result(stdout: str) -> dict | None:
    text = stdout.strip()
    candidates = [text] + [ln for ln in reversed(text.splitlines()) if ln.lstrip().startswith("{")]
    for c in candidates:
        if not c:
            continue
        try:
            obj = json.loads(c)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and any(
            k in obj for k in ("result", "structured_output", "is_error", "session_id")
        ):
            return obj
    return None


def claude_response_text(parsed: dict) -> str:
    if isinstance(parsed.get("structured_output"), dict):
        return json.dumps(parsed["structured_output"])
    r = parsed.get("result")
    if r is None:
        return ""
    return r if isinstance(r, str) else json.dumps(r)


class ClaudeCodeRunner:
    name = "claudecode"

    def __init__(
        self,
        model: str | None = None,
        *,
        effort: str | None = None,
        schema_path: Path | None = None,
        binary: str | None = None,
        runner: Runner = run_cmd,
        quota_probe=None,
    ):
        self.model = model
        self.effort = effort
        self._schema = schema_path
        self.binary = resolve_claude_binary(binary)
        self._run = runner
        self._probe = quota_probe

    def _inline_schema(self, schema_path: Path | None = None) -> str | None:
        candidates = [p for p in (schema_path, self._schema, templates_dir() / "review.schema.json") if p is not None]
        for p in candidates:
            if not p.is_file():
                continue
            try:
                obj = json.loads(p.read_text(encoding="utf-8"))
                return json.dumps(obj, separators=(",", ":"))
            except (OSError, json.JSONDecodeError):
                continue
        return None

    def build_command(self, req: AgentRequest, schema_path: Path | None = None) -> list[str]:
        args = [
            self.binary,
            "-p",
            req.prompt,
            "--output-format",
            "json",
            "--dangerously-skip-permissions",
        ]
        if self.model:
            args += ["--model", self.model]
        if self.effort:
            args += ["--effort", self.effort]
        if req.resume_session and req.role != "reviewer":
            args += ["--resume", req.resume_session]
        if req.role == "reviewer":
            inline = self._inline_schema(schema_path)
            if inline is not None:
                args += ["--json-schema", inline]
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
        log_dir = req.log_dir or (req.cwd / ".tlmc" / "logs")
        log_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
        args = self.build_command(req)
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
        ) as (exec_args, exec_env, _):
            res = self._run(
                exec_args,
                cwd=req.cwd,
                env=exec_env,
                timeout_s=req.timeout_s,
                cancel=req.cancel,
                stdout_path=log_dir / f"claudecode-{req.role}-{stamp}.out",
                stderr_path=log_dir / f"claudecode-{req.role}-{stamp}.err",
            )
        parsed = parse_claude_result(res.stdout)
        session = req.resume_session or (str(parsed["session_id"]) if parsed and parsed.get("session_id") else None)
        tok = parse_usage_tokens((parsed or {}).get("usage"), input_includes_cache=False)
        kind = code = reset = None
        if res.interrupted:
            kind = FailureKind.interrupted
        elif res.timed_out:
            kind = FailureKind.timeout
        elif res.returncode != 0 or parsed is None or parsed.get("is_error"):
            blob = "\n".join([
                res.stdout,
                res.stderr,
                claude_response_text(parsed) if parsed else "",
            ])
            if CLAUDE_QUOTA_RE.search(blob):
                kind, code, reset = FailureKind.quota, "claude_quota", self._reset_from_probe()
            elif CLAUDE_RATE_RE.search(blob):
                kind, code = FailureKind.rate_limit, "claude_429"
            else:
                kind = FailureKind.crash
                code = f"exit_{res.returncode}" if res.returncode != 0 else "claude_err"
        return AgentResult(
            self.name,
            args,
            res.returncode,
            session,
            kind,
            code,
            reset,
            claude_response_text(parsed) if parsed else "",
            res.started_at,
            res.ended_at,
            tok.input_tokens,
            tok.output_tokens,
            tok.cache_hit_tokens,
            tok.cache_miss_tokens,
            tok.cache_write_30m_tokens,
            tok.cache_write_12h_tokens,
        )
