"""MiniMax Code CLI runner (headless `mcode exec --output-format stream-json`)."""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime
from pathlib import Path

from tlmc.accounts.models import RuntimeProviderOverlay
from tlmc.accounts.sandbox import atomic_write_0600
from tlmc.agents.base import AgentRequest, AgentResult, FailureKind, TokenUsage, TokenUsageAccumulator
from tlmc.isolation import isolated_execution
from tlmc.proc import Runner, run_cmd
from tlmc.quota.base import QuotaProbeError

MCODE_QUOTA_RE = re.compile(
    r"usage_limit_reached|quota_exceeded|insufficient_quota|usage limit|quota|billing|credit balance",
    re.I,
)
MCODE_RATE_RE = re.compile(r"rate_limit|rate.?limit|429 Too Many Requests|\b429\b", re.I)


def _extract_mcode_usage_dict(obj: dict) -> dict | None:
    u = obj.get("usage")
    if not isinstance(u, dict):
        u = obj.get("tokens")
    if not isinstance(u, dict):
        part = obj.get("part")
        if isinstance(part, dict):
            u = part.get("usage") or part.get("tokens")
    return u if isinstance(u, dict) else None


def parse_mcode_stream(stdout: str) -> tuple[str | None, TokenUsage, str, list[str], bool]:
    """Parse `mcode exec` single JSON envelope or `stream-json` JSONL stream."""
    session_id: str | None = None
    usage = TokenUsageAccumulator()
    last_text = ""
    errors: list[str] = []
    failed = False

    def _consume(ev: dict) -> None:
        nonlocal session_id, last_text, failed
        sid = ev.get("sessionId") or ev.get("session_id") or ev.get("sessionID")
        if sid:
            session_id = str(sid)

        usage.add(_extract_mcode_usage_dict(ev))

        status = ev.get("status")
        if status == "failed":
            failed = True

        typ = ev.get("type")
        if typ in ("error", "turn.failed"):
            failed = True
            err = ev.get("error")
            msg = err.get("message") if isinstance(err, dict) else (err or ev.get("message") or json.dumps(ev))
            errors.append(str(msg))
        elif ev.get("error") and status == "failed":
            err = ev["error"]
            msg = err.get("message") if isinstance(err, dict) else str(err)
            errors.append(msg)

        for key in ("output", "result", "text", "message"):
            val = ev.get(key)
            if isinstance(val, str) and val and typ not in ("error", "turn.failed"):
                last_text = val

        item = ev.get("item")
        if isinstance(item, dict) and item.get("type") in ("agent_message", "assistant_message", "message", "text"):
            txt = item.get("text") or item.get("content")
            if isinstance(txt, str) and txt:
                last_text = txt

        part = ev.get("part")
        if isinstance(part, dict) and part.get("type") == "text":
            txt = part.get("text")
            if isinstance(txt, str) and txt:
                last_text = txt

    stripped = stdout.strip()
    if stripped.startswith("{"):
        try:
            obj = json.loads(stripped)
            if isinstance(obj, dict):
                _consume(obj)
                return session_id, usage.result(), last_text, errors, failed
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

    return session_id, usage.result(), last_text, errors, failed


def parse_mcode_output(stdout: str) -> tuple[str | None, int | None, int | None, str, list[str], bool]:
    session_id, tok, last_text, errors, failed = parse_mcode_stream(stdout)
    return session_id, tok.input_tokens, tok.output_tokens, last_text, errors, failed


_MCODE_FORMAT_MAP: dict[str, str] = {
    "openai_chat": "openai-completions",
    "openai_responses": "openai-responses",
    "anthropic_messages": "anthropic-messages",
    "gemini": "google-generative-ai",
}


class MCodeRunner:
    name = "mcode"

    def __init__(
        self,
        model: str | None = None,
        *,
        reasoning_level: str | None = None,
        effort: str | None = None,
        thinking_effort: str | None = None,
        permission: str = "full",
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
        self.permission = permission
        self._schema = schema_path
        self._run = runner
        self._probe = quota_probe
        self._runtime_overlay = runtime_overlay

    def _effective_model_arg(self) -> str | None:
        if not self.model:
            return None
        if self._runtime_overlay is not None and "/" not in self.model:
            return f"{self._runtime_overlay.provider_id}/{self.model}"
        return self.model

    def build_command(self, req: AgentRequest, *, config_path: Path | None = None) -> list[str]:
        args = [
            "mcode",
            "exec",
            "--cwd",
            str(req.cwd),
            "--permission",
            self.permission,
            "--output-format",
            "stream-json",
        ]
        if config_path is not None:
            args += ["--config", str(config_path)]
        model_arg = self._effective_model_arg()
        if model_arg:
            args += ["--model", model_arg]
        if self.thinking_effort:
            args += ["--effort", self.thinking_effort]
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
        overrides = dict(req.env_overrides or {})
        overlay_cfg: Path | None = None
        if self._runtime_overlay is not None:
            overlay_cfg = log_dir / f".mcode-overlay-{uuid.uuid4().hex[:12]}.yaml"
            raw_model_id = (self.model or "default").split("/", 1)[-1]
            api_fmt = _MCODE_FORMAT_MAP.get(self._runtime_overlay.protocol, "anthropic-messages")
            cfg_obj = {
                "providers": {
                    self._runtime_overlay.provider_id: {
                        "name": self._runtime_overlay.provider_id,
                        "baseUrl": self._runtime_overlay.base_url,
                        "apiFormat": api_fmt,
                        "apiKeyEnv": "TLMC_MCODE_RUNTIME_API_KEY",
                        "models": [{"id": raw_model_id}],
                    }
                }
            }
            atomic_write_0600(overlay_cfg, json.dumps(cfg_obj, indent=2) + "\n")
            overrides["TLMC_MCODE_RUNTIME_API_KEY"] = self._runtime_overlay.api_key
        args = self.build_command(req, config_path=overlay_cfg)
        try:
            with isolated_execution(
                args,
                req.cwd,
                os.environ,
                overrides or None,
                req.isolation,
                log_dir=log_dir,
            ) as (exec_args, exec_env, _):
                env = exec_env if (overrides or req.isolation is not None) else None
                res = self._run(
                    exec_args,
                    cwd=req.cwd,
                    env=env,
                    timeout_s=req.timeout_s,
                    cancel=req.cancel,
                    stdout_path=log_dir / f"mcode-{req.role}-{stamp}.out",
                    stderr_path=log_dir / f"mcode-{req.role}-{stamp}.err",
                )
        finally:
            if overlay_cfg is not None:
                overlay_cfg.unlink(missing_ok=True)
        session_id, tok, output, errors, failed = parse_mcode_stream(res.stdout)
        session = req.resume_session or session_id
        kind = code = reset = None
        if res.interrupted:
            kind = FailureKind.interrupted
        elif res.timed_out:
            kind = FailureKind.timeout
        elif res.returncode != 0 or failed or errors:
            blob = "\n".join([res.stdout, res.stderr, *errors])
            if MCODE_QUOTA_RE.search(blob):
                kind, code, reset = FailureKind.quota, "mcode_quota", self._reset_from_probe()
            elif MCODE_RATE_RE.search(blob):
                kind, code = FailureKind.rate_limit, "mcode_429"
            else:
                kind = FailureKind.crash
                code = f"exit_{res.returncode}" if res.returncode != 0 else "mcode_failed"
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
