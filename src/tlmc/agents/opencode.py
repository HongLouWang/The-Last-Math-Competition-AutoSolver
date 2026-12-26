"""OpenCode CLI runner (headless `opencode run --format json`)."""

from __future__ import annotations

import json
import os
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path

from tlmc.accounts.models import RuntimeProviderOverlay
from tlmc.accounts.sandbox import atomic_write_0600
from tlmc.agents.base import AgentRequest, AgentResult, FailureKind, TokenUsage, TokenUsageAccumulator
from tlmc.isolation import isolated_execution
from tlmc.proc import Runner, run_cmd
from tlmc.quota.base import QuotaProbeError

OPENCODE_QUOTA_RE = re.compile(
    r"usage_limit_reached|quota_exceeded|insufficient_quota|usage limit|quota|billing|credit balance",
    re.I,
)
OPENCODE_RATE_RE = re.compile(r"rate_limit|rate.?limit|429 Too Many Requests|\b429\b", re.I)


def _extract_tokens_dict(obj: dict) -> dict | None:
    tokens = obj.get("tokens")
    if not isinstance(tokens, dict):
        part = obj.get("part")
        if isinstance(part, dict):
            tokens = part.get("tokens") or part.get("usage")
    if not isinstance(tokens, dict):
        usage = obj.get("usage")
        if isinstance(usage, dict):
            tokens = usage
    return tokens if isinstance(tokens, dict) else None


def parse_opencode_output(stdout: str) -> tuple[str | None, TokenUsage, str, list[str]]:
    """Parse `opencode run --format json` JSONL (or single JSON) output."""
    session_id: str | None = None
    usage = TokenUsageAccumulator()
    step_chunks: list[str] = []
    last_text = ""
    fallback_text = ""
    errors: list[str] = []

    def _consume(ev: dict) -> None:
        nonlocal session_id, step_chunks, last_text, fallback_text
        sid = ev.get("sessionID") or ev.get("session_id") or ev.get("sessionId")
        if sid:
            session_id = str(sid)

        typ = ev.get("type")
        part = ev.get("part") if isinstance(ev.get("part"), dict) else {}
        ptyp = part.get("type")

        if typ in ("step_start", "step-start") or ptyp in ("step_start", "step-start"):
            if step_chunks:
                last_text = "".join(step_chunks)
                step_chunks = []

        if typ == "text" or ptyp == "text":
            chunk = part.get("text") if part.get("text") is not None else ev.get("text")
            if isinstance(chunk, str) and chunk:
                step_chunks.append(chunk)

        if typ in ("step_finish", "step-finish") or ptyp in ("step_finish", "step-finish") or "usage" in ev:
            usage.add(_extract_tokens_dict(ev))

        if typ == "error":
            err = ev.get("error")
            if isinstance(err, dict):
                msg = err.get("message") or json.dumps(err)
            else:
                msg = err or ev.get("message") or json.dumps(ev)
            errors.append(str(msg))

        for key in ("response", "result"):
            val = ev.get(key)
            if isinstance(val, str) and val:
                fallback_text = val

    text = stdout.strip()
    if text.startswith("{"):
        try:
            obj = json.loads(text)
            if isinstance(obj, dict):
                _consume(obj)
                if step_chunks:
                    last_text = "".join(step_chunks)
                return session_id, usage.result(), (last_text or fallback_text), errors
        except json.JSONDecodeError:
            pass

    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(ev, dict):
            _consume(ev)

    if step_chunks:
        last_text = "".join(step_chunks)
    return session_id, usage.result(), (last_text or fallback_text), errors


def parse_opencode_jsonl(stdout: str) -> tuple[str | None, int | None, int | None, str, list[str]]:
    session_id, tok, output, errors = parse_opencode_output(stdout)
    return session_id, tok.input_tokens, tok.output_tokens, output, errors


_OPENCODE_NPM_MAP: dict[str, str] = {
    "openai_chat": "@ai-sdk/openai-compatible",
    "openai_responses": "@ai-sdk/openai",
    "anthropic_messages": "@ai-sdk/anthropic",
    "gemini": "@ai-sdk/google",
}


class OpenCodeRunner:
    name = "opencode"

    def __init__(
        self,
        model: str | None = None,
        *,
        reasoning_level: str | None = None,
        effort: str | None = None,
        thinking_effort: str | None = None,
        schema_path: Path | None = None,
        runner: Runner = run_cmd,
        quota_probe=None,
        runtime_overlay: RuntimeProviderOverlay | None = None,
    ):
        self.model = model
        eff = thinking_effort if thinking_effort is not None else (effort if effort is not None else reasoning_level)
        self.reasoning_level = eff
        self.effort = eff
        self.thinking_effort = eff
        self._schema = schema_path
        self._run = runner
        self._probe = quota_probe
        self._runtime_overlay = runtime_overlay

    def _effective_model_arg(self) -> str | None:
        if not self.model:
            return None
        m = self.model
        if self._runtime_overlay is not None and "/" not in m:
            m = f"{self._runtime_overlay.provider_id}/{m}"
        if self.thinking_effort and "#" not in m:
            m = f"{m}#{self.thinking_effort}"
        return m

    def build_command(self, req: AgentRequest) -> list[str]:
        args = ["opencode", "run", "--format", "json"]
        model_arg = self._effective_model_arg()
        if model_arg:
            args += ["--model", model_arg]
        if req.resume_session and req.role != "reviewer":
            args += ["--session", req.resume_session]
        args.append(req.prompt)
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
        overrides = dict(req.env_overrides or {})
        overrides.setdefault("OPENCODE_PERMISSION", '{"*":"allow"}')
        overlay_dir: Path | None = None
        if self._runtime_overlay is not None:
            overlay_dir = log_dir / f".opencode-overlay-{uuid.uuid4().hex[:12]}"
            raw_model_id = (self.model or "default").split("/", 1)[-1].split("#", 1)[0]
            provider_cfg: dict = {
                "npm": _OPENCODE_NPM_MAP.get(self._runtime_overlay.protocol, "@ai-sdk/openai-compatible"),
                "options": {
                    "baseURL": self._runtime_overlay.base_url,
                    "apiKey": self._runtime_overlay.api_key,
                },
                "models": {raw_model_id: {}},
            }
            if self._runtime_overlay.headers:
                provider_cfg["options"]["headers"] = dict(self._runtime_overlay.headers)
            cfg_doc = {
                "$schema": "https://opencode.ai/config.json",
                "provider": {self._runtime_overlay.provider_id: provider_cfg},
            }
            atomic_write_0600(
                overlay_dir / "opencode" / "opencode.json",
                json.dumps(cfg_doc, indent=2) + "\n",
            )
            os.chmod(overlay_dir, 0o700)
            overrides["XDG_CONFIG_HOME"] = str(overlay_dir)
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
                    stdout_path=log_dir / f"opencode-{req.role}-{stamp}.out",
                    stderr_path=log_dir / f"opencode-{req.role}-{stamp}.err",
                )
        finally:
            if overlay_dir is not None:
                shutil.rmtree(overlay_dir, ignore_errors=True)
        session_id, tok, output, errors = parse_opencode_output(res.stdout)
        session = req.resume_session or session_id
        kind = code = reset = None
        if res.interrupted:
            kind = FailureKind.interrupted
        elif res.timed_out:
            kind = FailureKind.timeout
        elif res.returncode != 0 or errors:
            blob = "\n".join([res.stdout, res.stderr, *errors])
            if OPENCODE_QUOTA_RE.search(blob):
                kind, code, reset = FailureKind.quota, "opencode_quota", self._reset_from_probe()
            elif OPENCODE_RATE_RE.search(blob):
                kind, code = FailureKind.rate_limit, "opencode_429"
            else:
                kind = FailureKind.crash
                code = f"exit_{res.returncode}" if res.returncode != 0 else "opencode_err"
        return AgentResult(
            self.name,
            args,
            res.returncode,
            session,
            kind,
            code,
            reset,
            output,
            res.started_at,
            res.ended_at,
            tok.input_tokens,
            tok.output_tokens,
            tok.cache_hit_tokens,
            tok.cache_miss_tokens,
            tok.cache_write_30m_tokens,
            tok.cache_write_12h_tokens,
        )
