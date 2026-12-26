import json
from datetime import UTC, datetime
from pathlib import Path

from tlmc.agents.base import AgentRequest, FailureKind
from tlmc.agents.opencode import OpenCodeRunner, parse_opencode_jsonl
from tlmc.proc import CmdResult


def test_opencode_runner_commands_and_jsonl_parsing(tmp_path: Path):
    now = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)
    seen = []

    def fake_run(args, cwd=None, env=None, stdout_path=None, **kw):
        seen.append((args, cwd, env))
        jsonl = "\n".join([
            json.dumps({"type": "step_start", "sessionID": "ses_oc1"}),
            json.dumps({"type": "text", "sessionID": "ses_oc1", "part": {"type": "text", "text": "Intermediate note"}}),
            json.dumps({"type": "step_finish", "sessionID": "ses_oc1", "part": {"tokens": {"input": 500, "output": 100}}}),
            json.dumps({"type": "step_start", "sessionID": "ses_oc1"}),
            json.dumps({"type": "text", "sessionID": "ses_oc1", "part": {"type": "text", "text": '{"pass": true}'}}),
            json.dumps({"type": "step_finish", "sessionID": "ses_oc1", "part": {"tokens": {"input": 200, "output": 50}}}),
        ])
        if stdout_path:
            stdout_path.write_text(jsonl, encoding="utf-8")
        return CmdResult(args, 0, jsonl, "", False, False, now, now)

    runner = OpenCodeRunner(model="anthropic/claude-sonnet-4", runner=fake_run)

    rev_req = AgentRequest(
        "reviewer",
        "Audit proof",
        tmp_path,
        3600,
        resume_session="ses_old",
        env_overrides={"OPENCODE_DATA_DIR": "/sbx/opencode"},
    )
    rev_res = runner.run(rev_req)
    assert rev_res.ok
    assert rev_res.session_id == "ses_old"
    assert rev_res.output_text == '{"pass": true}'
    assert (rev_res.input_tokens, rev_res.output_tokens) == (700, 150)
    assert "--session" not in seen[0][0]
    assert seen[0][0][:4] == ["opencode", "run", "--format", "json"]
    assert seen[0][2]["OPENCODE_PERMISSION"] == '{"*":"allow"}'
    assert seen[0][2]["OPENCODE_DATA_DIR"] == "/sbx/opencode"

    prv_req = AgentRequest("prover", "Fix lemma", tmp_path, 3600, resume_session="ses_oc1")
    prv_res = runner.run(prv_req)
    assert prv_res.ok
    assert "--session" in seen[1][0]
    assert seen[1][0][seen[1][0].index("--session") + 1] == "ses_oc1"

    tri_req = AgentRequest("triage", "Score problems", tmp_path, 1200)
    tri_res = runner.run(tri_req)
    assert tri_res.ok
    assert tri_res.session_id == "ses_oc1"


def test_opencode_runner_classifies_failures(tmp_path: Path):
    now = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)

    def quota_run(args, **kw):
        err = json.dumps({"type": "error", "error": {"message": "insufficient_quota reached"}})
        return CmdResult(args, 1, err, "", False, False, now, now)

    res_q = OpenCodeRunner(runner=quota_run).run(AgentRequest("prover", "hi", tmp_path, 60))
    assert res_q.failure == FailureKind.quota and res_q.failure_code == "opencode_quota"

    def rate_run(args, **kw):
        return CmdResult(args, 1, "", "HTTP 429 rate_limit", False, False, now, now)

    res_r = OpenCodeRunner(runner=rate_run).run(AgentRequest("prover", "hi", tmp_path, 60))
    assert res_r.failure == FailureKind.rate_limit and res_r.failure_code == "opencode_429"

    def crash_run(args, **kw):
        return CmdResult(args, 2, "", "boom", False, False, now, now)

    res_c = OpenCodeRunner(runner=crash_run).run(AgentRequest("prover", "hi", tmp_path, 60))
    assert res_c.failure == FailureKind.crash and res_c.failure_code == "exit_2"

    sid, tin, tout, txt, errs = parse_opencode_jsonl("not json\n")
    assert (sid, tin, tout, txt, errs) == (None, None, None, "", [])


def test_opencode_runner_records_cache_hit_and_miss_tokens(tmp_path: Path):
    now = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)
    jsonl = "\n".join([
        json.dumps({"type": "step_start", "sessionID": "ses_oc_cache"}),
        json.dumps({
            "type": "step_finish",
            "sessionID": "ses_oc_cache",
            "part": {
                "tokens": {
                    "total": 1100,
                    "input": 1000,
                    "output": 100,
                    "cache": {"read": 800, "write": 0},
                }
            },
        }),
        json.dumps({
            "type": "step_finish",
            "sessionID": "ses_oc_cache",
            "part": {
                "tokens": {
                    "total": 2650,
                    "input": 50,
                    "output": 100,
                    "cache": {"read": 2000, "write": 500},
                }
            },
        }),
    ])
    res = OpenCodeRunner(
        runner=lambda args, **kw: CmdResult(args, 0, jsonl, "", False, False, now, now)
    ).run(AgentRequest("prover", "prove", tmp_path, 60))
    assert res.ok
    assert (
        res.input_tokens,
        res.output_tokens,
        res.cache_hit_tokens,
        res.cache_miss_tokens,
        res.cache_write_30m_tokens,
        res.cache_write_12h_tokens,
    ) == (
        3550,
        200,
        2800,
        250,
        0,
        500,
    )
