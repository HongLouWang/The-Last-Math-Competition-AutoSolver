"""Codex CLI runner (`codex exec` / `codex exec resume`, JSONL output)."""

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

CODEX_QUOTA_RE = re.compile(
    r"usage_limit_reached|quota_exceeded|insufficient_quota|usage limit|billing hard limit",
    re.I,
)
CODEX_RATE_RE = re.compile(r"rate_limit_exceeded|429 Too Many Requests|rate limit", re.I)


def parse_codex_jsonl(stdout: str) -> tuple[str | None, int | None, int | None, str, list[str]]:
    thread_id: str | None = None
    tin = 0
    tout = 0
    has_usage = False
    last_msg = ""
    errors: list[str] = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        typ = ev.get("type")
        if typ == "thread.started" and ev.get("thread_id"):
            thread_id = str(ev["thread_id"])
        elif typ == "turn.completed" and isinstance(ev.get("usage"), dict):
            has_usage = True
            tin += int(ev["usage"].get("input_tokens") or 0)
            tout += int(ev["usage"].get("output_tokens") or 0)
        elif typ == "item.completed" and isinstance(ev.get("item"), dict):
            item = ev["item"]
            if item.get("type") == "agent_message" and item.get("text"):
                last_msg = str(item["text"])
        elif typ in ("error", "turn.failed"):
            msg = ev.get("message") or (ev.get("error") or {}).get("message") or json.dumps(ev)
            errors.append(str(msg))
    return thread_id, (tin if has_usage else None), (tout if has_usage else None), last_msg, errors


class CodexRunner:
    name = "codex"

    def __init__(
        self,
        model: str = "gpt-5.4",
        effort: str | None = "high",
        schema_path: Path | None = None,
        runner: Runner = run_cmd,
        quota_probe=None,
    ):
        self.model = model
        self.effort = effort
        self._schema = schema_path
        self._run = runner
        self._probe = quota_probe

    def build_command(self, req: AgentRequest, last_msg_path: Path, schema_path: Path | None = None) -> list[str]:
        common = [
            "--dangerously-bypass-approvals-and-sandbox",
            "--skip-git-repo-check",
            "--json",
            "-o",
            str(last_msg_path),
        ]
        if self.model:
            common += ["-m", self.model]
        if self.effort:
            common += ["-c", f'model_reasoning_effort="{self.effort}"']
        if req.resume_session and req.role != "reviewer":
            return ["codex", "exec", "resume", *common, req.resume_session, req.prompt]
        args = ["codex", "exec", "--cd", str(req.cwd), *common]
        active_schema = schema_path if schema_path is not None else self._schema
        if req.role == "reviewer" and active_schema is not None:
            args += ["--output-schema", str(active_schema)]
        args.append(req.prompt)
        return args

    def _reset_from_probe(self) -> datetime | None:
        if self._probe is None:
            return None
        try:
            readings = self._probe()
        except QuotaProbeError:
            return None
        exhausted = [r.reset_at for r in readings if r.remaining <= 0.01 and r.reset_at]
        return max(exhausted) if exhausted else None

    def run(self, req: AgentRequest) -> AgentResult:
        log_dir = req.log_dir or (req.cwd / ".tlmc" / "logs")
        log_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
        last_msg_path = log_dir / f"codex-{req.role}-{stamp}.last.txt"
        args = self.build_command(req, last_msg_path)
        schema_arg = self._schema if req.role == "reviewer" else None
        with isolated_execution(
            args,
            req.cwd,
            os.environ,
            req.env_overrides,
            req.isolation,
            log_dir=log_dir,
            schema_path=schema_arg,
        ) as (exec_args, exec_env, _):
            env = exec_env if (req.env_overrides or req.isolation is not None) else None
            res = self._run(
                exec_args,
                cwd=req.cwd,
                env=env,
                timeout_s=req.timeout_s,
                cancel=req.cancel,
                stdout_path=log_dir / f"codex-{req.role}-{stamp}.out",
                stderr_path=log_dir / f"codex-{req.role}-{stamp}.err",
            )
        thread_id, tin, tout, parsed_msg, errors = parse_codex_jsonl(res.stdout)
        session = req.resume_session or thread_id
        output = last_msg_path.read_text(encoding="utf-8") if last_msg_path.is_file() else parsed_msg
        kind = code = reset = None
        if res.interrupted:
            kind = FailureKind.interrupted
        elif res.timed_out:
            kind = FailureKind.timeout
        elif res.returncode != 0 or errors:
            blob = "\n".join([res.stdout, res.stderr, *errors])
            if CODEX_QUOTA_RE.search(blob):
                kind, code, reset = FailureKind.quota, "codex_quota", self._reset_from_probe()
            elif CODEX_RATE_RE.search(blob):
                kind, code = FailureKind.rate_limit, "codex_rate_limit"
            elif res.returncode != 0:
                kind, code = FailureKind.crash, f"exit_{res.returncode}"
        return AgentResult(self.name, args, res.returncode, session, kind, code, reset,
                           output, res.started_at, res.ended_at, tin, tout)
