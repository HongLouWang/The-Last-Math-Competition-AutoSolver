"""OpenCode CLI runner (headless `opencode run --format json`)."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path

from tlmc.agents.base import AgentRequest, AgentResult, FailureKind
from tlmc.isolation import isolated_execution
from tlmc.proc import Runner, run_cmd
from tlmc.quota.base import QuotaProbeError

OPENCODE_QUOTA_RE = re.compile(
    r"usage_limit_reached|quota_exceeded|insufficient_quota|usage limit|quota|billing|credit balance",
    re.I,
)
OPENCODE_RATE_RE = re.compile(r"rate_limit|rate.?limit|429 Too Many Requests|\b429\b", re.I)


def _extract_tokens(obj: dict) -> tuple[int, int, bool]:
    tokens = obj.get("tokens")
    if not isinstance(tokens, dict):
        part = obj.get("part")
        if isinstance(part, dict):
            tokens = part.get("tokens")
    if not isinstance(tokens, dict):
        usage = obj.get("usage")
        if isinstance(usage, dict):
            tokens = usage
    if not isinstance(tokens, dict):
        return 0, 0, False
    tin = int(tokens.get("input") or tokens.get("input_tokens") or 0)
    tout = int(tokens.get("output") or tokens.get("output_tokens") or 0)
    return tin, tout, True


def parse_opencode_jsonl(stdout: str) -> tuple[str | None, int | None, int | None, str, list[str]]:
    """Parse `opencode run --format json` JSONL (or single JSON) output."""
    session_id: str | None = None
    tin = 0
    tout = 0
    has_usage = False
    step_chunks: list[str] = []
    last_text = ""
    fallback_text = ""
    errors: list[str] = []

    def _consume(ev: dict) -> None:
        nonlocal session_id, tin, tout, has_usage, step_chunks, last_text, fallback_text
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
            it, ot, found = _extract_tokens(ev)
            if found:
                has_usage = True
                tin += it
                tout += ot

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
                return session_id, (tin if has_usage else None), (tout if has_usage else None), (last_text or fallback_text), errors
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
    return session_id, (tin if has_usage else None), (tout if has_usage else None), (last_text or fallback_text), errors


class OpenCodeRunner:
    name = "opencode"

    def __init__(
        self,
        model: str | None = None,
        *,
        reasoning_level: str | None = None,
        effort: str | None = None,
        schema_path: Path | None = None,
        runner: Runner = run_cmd,
        quota_probe=None,
    ):
        self.model = model
        self.reasoning_level = reasoning_level
        self.effort = effort
        self._schema = schema_path
        self._run = runner
        self._probe = quota_probe

    def build_command(self, req: AgentRequest) -> list[str]:
        args = ["opencode", "run", "--format", "json"]
        if self.model:
            args += ["--model", self.model]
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
        session_id, tin, tout, output, errors = parse_opencode_jsonl(res.stdout)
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
            tin,
            tout,
        )
