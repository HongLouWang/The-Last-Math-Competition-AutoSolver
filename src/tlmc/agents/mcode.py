"""MiniMax Code CLI runner (headless `mcode exec --output-format stream-json`)."""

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

MCODE_QUOTA_RE = re.compile(
    r"usage_limit_reached|quota_exceeded|insufficient_quota|usage limit|quota|billing|credit balance",
    re.I,
)
MCODE_RATE_RE = re.compile(r"rate_limit|rate.?limit|429 Too Many Requests|\b429\b", re.I)


def _extract_mcode_usage(obj: dict) -> tuple[int, int, bool]:
    u = obj.get("usage")
    if not isinstance(u, dict):
        u = obj.get("tokens")
    if not isinstance(u, dict):
        part = obj.get("part")
        if isinstance(part, dict):
            u = part.get("usage") or part.get("tokens")
    if not isinstance(u, dict):
        return 0, 0, False
    tin = int(u.get("inputTokens") or u.get("input_tokens") or u.get("input") or 0)
    tout = int(u.get("outputTokens") or u.get("output_tokens") or u.get("output") or 0)
    return tin, tout, True


def parse_mcode_output(stdout: str) -> tuple[str | None, int | None, int | None, str, list[str], bool]:
    """Parse `mcode exec` single JSON envelope or `stream-json` JSONL stream."""
    session_id: str | None = None
    tin = 0
    tout = 0
    has_usage = False
    last_text = ""
    errors: list[str] = []
    failed = False

    def _consume(ev: dict) -> None:
        nonlocal session_id, tin, tout, has_usage, last_text, failed
        sid = ev.get("sessionId") or ev.get("session_id") or ev.get("sessionID")
        if sid:
            session_id = str(sid)

        it, ot, found = _extract_mcode_usage(ev)
        if found:
            has_usage = True
            tin += it
            tout += ot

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
                return session_id, (tin if has_usage else None), (tout if has_usage else None), last_text, errors, failed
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

    return session_id, (tin if has_usage else None), (tout if has_usage else None), last_text, errors, failed


class MCodeRunner:
    name = "mcode"

    def __init__(
        self,
        model: str | None = None,
        *,
        reasoning_level: str | None = None,
        effort: str | None = None,
        permission: str = "full",
        schema_path: Path | None = None,
        runner: Runner = run_cmd,
        quota_probe=None,
    ):
        self.model = model
        self.reasoning_level = reasoning_level
        self.effort = effort
        self.permission = permission
        self._schema = schema_path
        self._run = runner
        self._probe = quota_probe

    def build_command(self, req: AgentRequest) -> list[str]:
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
        with isolated_execution(
            args,
            req.cwd,
            os.environ,
            req.env_overrides,
            req.isolation,
            log_dir=log_dir,
        ) as (exec_args, exec_env, _):
            env = exec_env if (req.env_overrides or req.isolation is not None) else None
            res = self._run(
                exec_args,
                cwd=req.cwd,
                env=env,
                timeout_s=req.timeout_s,
                cancel=req.cancel,
                stdout_path=log_dir / f"mcode-{req.role}-{stamp}.out",
                stderr_path=log_dir / f"mcode-{req.role}-{stamp}.err",
            )
        session_id, tin, tout, output, errors, failed = parse_mcode_output(res.stdout)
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
            tin,
            tout,
        )
