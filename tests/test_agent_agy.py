import json
from datetime import UTC, datetime
from pathlib import Path

from tlmc.agents.agy import AgyRunner, parse_print_result, response_text
from tlmc.agents.base import AgentRequest, FailureKind
from tlmc.config import ReviewerCfg
from tlmc.proc import CmdResult
from tlmc.quota.base import QuotaReading

NOW = datetime(2026, 12, 22, tzinfo=UTC)
OK = {"conversation_id": "c-1", "status": "SUCCESS", "response": "{\"pass\": true}",
      "usage": {"input_tokens": 10, "output_tokens": 3}}


def fake(stdout, rc=0, stderr=""):
    def run(args, **kw):
        run.args = args
        return CmdResult(args, rc, stdout, stderr, False, False, NOW, NOW)
    return run


def test_parse_print_result_variants():
    assert parse_print_result(json.dumps(OK))["conversation_id"] == "c-1"
    assert parse_print_result("noise\n" + json.dumps(OK))["status"] == "SUCCESS"
    assert parse_print_result("garbage") is None
    assert response_text({"response": {"pass": True}}) == "{\"pass\": true}"


def test_success_and_command(tmp_path: Path):
    run = fake(json.dumps(OK))
    r = AgyRunner(ReviewerCfg(isolated_project=True), tmp_path / "schema.json", runner=run)
    res = r.run(AgentRequest("reviewer", "review", tmp_path, 3600))
    assert res.ok and res.session_id == "c-1" and res.output_text == "{\"pass\": true}"
    assert (res.input_tokens, res.output_tokens) == (10, 3)
    assert (res.cache_hit_tokens, res.cache_miss_tokens) == (None, None)
    a = run.args
    assert a[a.index("--model") + 1] == "gemini-4-carbon-high" and "--effort" not in a
    assert a[a.index("--print-timeout") + 1] == "3600s" and "--project" in a


def test_agy_records_cache_hit_and_miss_tokens(tmp_path: Path):
    payload = {
        "conversation_id": "c-2",
        "status": "SUCCESS",
        "response": "{\"pass\": true}",
        "usage": {
            "input_tokens": 12993,
            "output_tokens": 121,
            "cache_read_tokens": 10000,
            "total_tokens": 13114,
        },
    }
    res = AgyRunner(ReviewerCfg(), tmp_path / "schema.json", runner=fake(json.dumps(payload))).run(
        AgentRequest("reviewer", "review", tmp_path, 3600)
    )
    assert (res.input_tokens, res.output_tokens, res.cache_hit_tokens, res.cache_miss_tokens) == (
        22993,
        121,
        10000,
        12993,
    )


class Probe:
    def probe(self):
        return [QuotaReading("gemini", "weekly", 0.0, datetime(2026, 12, 24, tzinfo=UTC)),
                QuotaReading("gemini", "5h", 0.5, datetime(2026, 12, 22, 5, tzinfo=UTC))]


def test_quota_failure_uses_probe_reset(tmp_path: Path):
    run = fake("", rc=1, stderr="Error: RESOURCE_EXHAUSTED: quota exceeded")
    res = AgyRunner(ReviewerCfg(), tmp_path / "s.json", runner=run, quota_probe=Probe()).run(
        AgentRequest("reviewer", "r", tmp_path, 60))
    assert res.failure == FailureKind.quota and res.reset_at == datetime(2026, 12, 24, tzinfo=UTC)


def test_other_failure_is_crash(tmp_path: Path):
    res = AgyRunner(ReviewerCfg(), tmp_path / "s.json", runner=fake("", rc=1, stderr="boom")).run(
        AgentRequest("reviewer", "r", tmp_path, 60))
    assert res.failure == FailureKind.crash


def test_agy_runner_managed_prover_uses_no_server_and_omits_review_schema(tmp_path: Path):
    now = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)
    captured = {}

    def fake_run(args, env=None, **kw):
        captured["args"] = args
        captured["env"] = env
        return CmdResult(args, 0, '{"status":"SUCCESS","conversation_id":"conv_2","response":"done"}', "", False, False, now, now)

    runner = AgyRunner(ReviewerCfg(), tmp_path / "review.schema.json", runner=fake_run)
    req = AgentRequest(
        "prover", "Continue proof", tmp_path, 600, resume_session="conv_1",
        env_overrides={"HOME": "/sbx/home", "TLMC_AGY_MANAGED": "1"},
    )
    res = runner.run(req)
    assert res.ok
    assert "--no-server" in captured["args"]
    assert "--resume" in captured["args"]
    assert "--json-schema" not in captured["args"]
    assert "--project" not in captured["args"]
    assert captured["env"]["HOME"] == "/sbx/home"
