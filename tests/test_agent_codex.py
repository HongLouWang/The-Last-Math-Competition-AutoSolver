import json
from datetime import UTC, datetime
from pathlib import Path

from tlmc.agents.base import AgentRequest, FailureKind
from tlmc.agents.codex import CodexRunner
from tlmc.proc import CmdResult


def test_codex_runner_fresh_reviewer_and_resumed_prover_commands(tmp_path: Path):
    schema = tmp_path / "review.schema.json"
    schema.write_text("{}", encoding="utf-8")
    now = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)
    seen = []

    def fake_run(args, cwd=None, env=None, stdout_path=None, **kw):
        seen.append((args, cwd, env))
        if "-o" in args:
            out_file = Path(args[args.index("-o") + 1])
            out_file.parent.mkdir(parents=True, exist_ok=True)
            out_file.write_text('{"pass": true}', encoding="utf-8")
        jsonl = "\n".join([
            json.dumps({"type": "thread.started", "thread_id": "thr_123"}),
            json.dumps({"type": "turn.completed", "usage": {"input_tokens": 1200, "output_tokens": 340}}),
        ])
        if stdout_path:
            stdout_path.write_text(jsonl, encoding="utf-8")
        return CmdResult(args, 0, jsonl, "", False, False, now, now)

    runner = CodexRunner(model="gpt-5.4", effort="high", schema_path=schema, runner=fake_run)

    rev_req = AgentRequest("reviewer", "Audit proof", tmp_path, 3600, env_overrides={"CODEX_HOME": "/sbx/.codex"})
    rev_res = runner.run(rev_req)
    assert rev_res.ok
    assert rev_res.session_id == "thr_123"
    assert rev_res.output_text == '{"pass": true}'
    assert (rev_res.input_tokens, rev_res.output_tokens) == (1200, 340)
    assert "--output-schema" in seen[0][0]
    assert "--cd" in seen[0][0]
    assert seen[0][2]["CODEX_HOME"] == "/sbx/.codex"

    prv_req = AgentRequest("prover", "Fix lemma", tmp_path, 3600, resume_session="thr_123")
    prv_res = runner.run(prv_req)
    assert prv_res.ok
    assert seen[1][0][:3] == ["codex", "exec", "resume"]
    assert "--cd" not in seen[1][0]
    assert "--output-schema" not in seen[1][0]
    assert seen[1][0][-2:] == ["thr_123", "Fix lemma"]


def test_codex_runner_classifies_quota_and_rate_limit(tmp_path: Path):
    now = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)

    def quota_run(args, **kw):
        err = json.dumps({"type": "error", "message": "You have hit your usage_limit_reached for this window"})
        return CmdResult(args, 1, err, "", False, False, now, now)

    res = CodexRunner(runner=quota_run).run(AgentRequest("prover", "hi", tmp_path, 60))
    assert res.failure == FailureKind.quota

    def rl_run(args, **kw):
        return CmdResult(args, 1, "", "HTTP 429 Too Many Requests: rate_limit_exceeded", False, False, now, now)

    res2 = CodexRunner(runner=rl_run).run(AgentRequest("prover", "hi", tmp_path, 60))
    assert res2.failure == FailureKind.rate_limit


def test_codex_runner_accumulates_cache_hit_and_miss_tokens(tmp_path: Path):
    now = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)

    def multi_turn(args, **kw):
        jsonl = "\n".join([
            json.dumps({"type": "thread.started", "thread_id": "thr_cache"}),
            json.dumps({"type": "turn.completed", "usage": {"input_tokens": 1000, "output_tokens": 100}}),
            json.dumps({
                "type": "turn.completed",
                "usage": {"input_tokens": 1500, "cached_input_tokens": 900, "output_tokens": 200},
            }),
            json.dumps({
                "type": "turn.completed",
                "usage": {
                    "input_tokens": 2000,
                    "input_tokens_details": {"cached_tokens": 1700},
                    "output_tokens": 50,
                },
            }),
        ])
        return CmdResult(args, 0, jsonl, "", False, False, now, now)

    res = CodexRunner(runner=multi_turn).run(AgentRequest("prover", "prove", tmp_path, 60))
    assert res.ok
    assert (res.input_tokens, res.output_tokens, res.cache_hit_tokens, res.cache_miss_tokens) == (
        4500,
        350,
        2600,
        1900,
    )
