import json
from datetime import UTC, datetime
from pathlib import Path

from tlmc.agents.base import AgentRequest, FailureKind
from tlmc.agents.mcode import MCodeRunner
from tlmc.proc import CmdResult


def test_mcode_runner_commands_and_stream_json_and_envelope(tmp_path: Path):
    now = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)
    seen = []

    def stream_run(args, cwd=None, env=None, stdout_path=None, **kw):
        seen.append((args, cwd, env))
        jsonl = "\n".join([
            json.dumps({"type": "thread.started", "sessionId": "mc_sess_1"}),
            json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": '{"pass": true}'}}),
            json.dumps({"type": "turn.completed", "usage": {"inputTokens": 400, "outputTokens": 80}}),
        ])
        if stdout_path:
            stdout_path.write_text(jsonl, encoding="utf-8")
        return CmdResult(args, 0, jsonl, "", False, False, now, now)

    runner = MCodeRunner(model="minimax/MiniMax-M2", runner=stream_run)
    rev_res = runner.run(
        AgentRequest("reviewer", "Audit", tmp_path, 1800, resume_session="mc_old", env_overrides={"MINIMAX_DATA_DIR": "/sbx/.minimax"})
    )
    assert rev_res.ok
    assert rev_res.session_id == "mc_old"
    assert rev_res.output_text == '{"pass": true}'
    assert (rev_res.input_tokens, rev_res.output_tokens) == (400, 80)
    assert seen[0][0][:4] == ["mcode", "exec", "--cwd", str(tmp_path)]
    assert "--permission" in seen[0][0]
    assert "--session" not in seen[0][0]
    assert seen[0][2]["MINIMAX_DATA_DIR"] == "/sbx/.minimax"

    prv_res = runner.run(AgentRequest("prover", "Fix", tmp_path, 1800, resume_session="mc_sess_1"))
    assert prv_res.ok
    assert "--session" in seen[1][0]
    assert seen[1][0][seen[1][0].index("--session") + 1] == "mc_sess_1"

    def json_run(args, **kw):
        env_json = json.dumps({
            "status": "succeeded",
            "sessionId": "mc_env_2",
            "output": "DONE",
            "usage": {"inputTokens": 50, "outputTokens": 10},
        })
        return CmdResult(args, 0, env_json, "", False, False, now, now)

    tri_res = MCodeRunner(model="minimax/MiniMax-M2", runner=json_run).run(AgentRequest("triage", "Triage", tmp_path, 600))
    assert tri_res.ok
    assert tri_res.session_id == "mc_env_2"
    assert tri_res.output_text == "DONE"
    assert (tri_res.input_tokens, tri_res.output_tokens) == (50, 10)


def test_mcode_runner_classifies_failures(tmp_path: Path):
    now = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)

    res_q = MCodeRunner(
        runner=lambda args, **kw: CmdResult(args, 1, '{"status":"failed","error":"quota_exceeded"}', "", False, False, now, now)
    ).run(AgentRequest("prover", "p", tmp_path, 60))
    assert res_q.failure == FailureKind.quota and res_q.failure_code == "mcode_quota"

    res_r = MCodeRunner(
        runner=lambda args, **kw: CmdResult(args, 1, "", "429 rate_limit_exceeded", False, False, now, now)
    ).run(AgentRequest("prover", "p", tmp_path, 60))
    assert res_r.failure == FailureKind.rate_limit and res_r.failure_code == "mcode_429"

    res_f = MCodeRunner(
        runner=lambda args, **kw: CmdResult(args, 0, '{"status":"failed","error":"internal crash"}', "", False, False, now, now)
    ).run(AgentRequest("prover", "p", tmp_path, 60))
    assert res_f.failure == FailureKind.crash and res_f.failure_code == "mcode_failed"


def test_mcode_runner_records_cache_hit_and_miss_tokens(tmp_path: Path):
    now = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)
    jsonl = "\n".join([
        json.dumps({"type": "thread.started", "sessionId": "mc_cache"}),
        json.dumps({
            "type": "turn.completed",
            "usage": {"inputTokens": 600, "outputTokens": 90, "cacheReadTokens": 450},
        }),
    ])
    res = MCodeRunner(
        runner=lambda args, **kw: CmdResult(args, 0, jsonl, "", False, False, now, now)
    ).run(AgentRequest("prover", "p", tmp_path, 60))
    assert res.ok
    assert (res.input_tokens, res.output_tokens, res.cache_hit_tokens, res.cache_miss_tokens) == (
        600,
        90,
        450,
        150,
    )
