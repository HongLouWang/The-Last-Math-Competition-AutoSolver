import json
from datetime import UTC, datetime
from pathlib import Path

from tlmc.agents.base import AgentRequest, FailureKind
from tlmc.agents.claudecode import ClaudeCodeRunner, resolve_claude_binary
from tlmc.proc import CmdResult


def test_resolve_claude_binary():
    assert resolve_claude_binary("custom-claude") == "custom-claude"
    assert resolve_claude_binary(None, which_fn=lambda name: "/usr/bin/claude" if name == "claude" else None) == "claude"
    assert resolve_claude_binary(None, which_fn=lambda name: "/usr/bin/claudecode" if name == "claudecode" else None) == "claudecode"
    assert resolve_claude_binary(None, which_fn=lambda _name: None) == "claude"


def test_claudecode_runner_reviewer_schema_and_prover_resume(tmp_path: Path):
    schema = tmp_path / "review.schema.json"
    schema.write_text('{"type": "object", "properties": {"pass": {"type": "boolean"}}}', encoding="utf-8")
    now = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)
    seen = []

    def fake_run(args, cwd=None, env=None, stdout_path=None, **kw):
        seen.append((args, cwd, env))
        payload = {
            "session_id": "cc_sess_1",
            "is_error": False,
            "result": "ignored when structured_output present" if "--json-schema" in args else "DONE",
            "structured_output": {"pass": True} if "--json-schema" in args else None,
            "usage": {"input_tokens": 900, "output_tokens": 120},
        }
        out = json.dumps(payload)
        if stdout_path:
            stdout_path.write_text(out, encoding="utf-8")
        return CmdResult(args, 0, out, "", False, False, now, now)

    runner = ClaudeCodeRunner(model="claude-opus-4-6", effort="high", schema_path=schema, binary="claude", runner=fake_run)

    rev_res = runner.run(
        AgentRequest("reviewer", "Audit", tmp_path, 3600, resume_session="cc_old", env_overrides={"CLAUDE_CONFIG_DIR": "/sbx/.claude"})
    )
    assert rev_res.ok
    assert rev_res.session_id == "cc_old"
    assert rev_res.output_text == '{"pass": true}'
    assert (rev_res.input_tokens, rev_res.output_tokens) == (900, 120)
    assert "--json-schema" in seen[0][0]
    assert json.loads(seen[0][0][seen[0][0].index("--json-schema") + 1])["type"] == "object"
    assert "--resume" not in seen[0][0]
    assert "--effort" in seen[0][0]
    assert seen[0][2]["CLAUDE_CONFIG_DIR"] == "/sbx/.claude"

    prv_res = runner.run(AgentRequest("prover", "Fix", tmp_path, 3600, resume_session="cc_sess_1"))
    assert prv_res.ok
    assert "--resume" in seen[1][0]
    assert seen[1][0][seen[1][0].index("--resume") + 1] == "cc_sess_1"
    assert "--json-schema" not in seen[1][0]
    assert prv_res.output_text == "DONE"


def test_claudecode_runner_classifies_is_error_quota_rate_and_crash(tmp_path: Path):
    now = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)

    res_q = ClaudeCodeRunner(
        binary="claude",
        runner=lambda args, **kw: CmdResult(
            args,
            0,
            json.dumps({"session_id": "cc_1", "is_error": True, "result": "You have hit your limit for today"}),
            "",
            False,
            False,
            now,
            now,
        ),
    ).run(AgentRequest("prover", "p", tmp_path, 60))
    assert res_q.failure == FailureKind.quota and res_q.failure_code == "claude_quota"

    res_r = ClaudeCodeRunner(
        binary="claude",
        runner=lambda args, **kw: CmdResult(args, 1, "", "HTTP 429 rate_limit_error", False, False, now, now),
    ).run(AgentRequest("prover", "p", tmp_path, 60))
    assert res_r.failure == FailureKind.rate_limit and res_r.failure_code == "claude_429"

    res_c = ClaudeCodeRunner(
        binary="claude",
        runner=lambda args, **kw: CmdResult(
            args,
            0,
            json.dumps({"session_id": "cc_2", "is_error": True, "result": "unexpected failure"}),
            "",
            False,
            False,
            now,
            now,
        ),
    ).run(AgentRequest("prover", "p", tmp_path, 60))
    assert res_c.failure == FailureKind.crash and res_c.failure_code == "claude_err"


def test_claudecode_runner_records_anthropic_cache_hit_and_miss_tokens(tmp_path: Path):
    now = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)
    payload = {
        "session_id": "cc_cache",
        "is_error": False,
        "result": "DONE",
        "usage": {
            "input_tokens": 25,
            "cache_creation_input_tokens": 1200,
            "cache_read_input_tokens": 5000,
            "output_tokens": 180,
        },
    }
    res = ClaudeCodeRunner(
        binary="claude",
        runner=lambda args, **kw: CmdResult(args, 0, json.dumps(payload), "", False, False, now, now),
    ).run(AgentRequest("prover", "p", tmp_path, 60))
    assert res.ok
    assert (
        res.input_tokens,
        res.output_tokens,
        res.cache_hit_tokens,
        res.cache_miss_tokens,
        res.cache_write_30m_tokens,
        res.cache_write_12h_tokens,
    ) == (
        6225,
        180,
        5000,
        25,
        0,
        1200,
    )
