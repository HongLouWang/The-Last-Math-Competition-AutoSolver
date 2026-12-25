import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import fakeredis

from tlmc.config import load_settings, repo_root
from tlmc.proc import CmdResult
from tlmc.quota.base import QuotaReading, evaluate
from tlmc.quota.gate import QuotaGate
from tlmc.quota.gemini import GeminiQuotaProbe, parse_agy_usage
from tlmc.quota.glm import latest_quota_block, parse_glm_quota, parse_reset_time, scan_zcode_failures
from tlmc.redis_state import RedisState

FIX = Path(__file__).parent / "fixtures"

GLM_SAMPLE = {
    "code": 200, "success": True,
    "data": {"level": "max", "limits": [
        {"type": "TOKENS_LIMIT", "unit": 3, "number": 5, "percentage": 95, "nextResetTime": 1797903000000},
        {"type": "TOKENS_LIMIT", "unit": 6, "percentage": 40, "nextResetTime": 1798000000000},
        {"type": "TIME_LIMIT", "unit": 5, "percentage": 0, "nextResetTime": 1799000000000},
    ]},
}

AGY_SAMPLE = {"command": {"data": {"groups": [
    {"name": "Gemini Models", "buckets": [
        {"id": "gemini-weekly", "window": "weekly", "remaining_fraction": 0.17, "reset_time": "2026-12-24T09:47:01Z"},
        {"id": "gemini-5h", "window": "5h", "remaining_fraction": 0.91, "reset_time": "2026-12-22T04:47:01Z"}]},
    {"name": "Claude and GPT models", "buckets": []}]}}}


def test_parse_glm_quota_windows():
    r = {x.window: x for x in parse_glm_quota(GLM_SAMPLE)}
    assert abs(r["5h"].remaining - 0.05) < 1e-9 and abs(r["weekly"].remaining - 0.60) < 1e-9
    assert r["5h"].reset_at == datetime.fromtimestamp(1797903000, UTC)


def test_glm_fixture_from_spike_parses_if_present():
    p = FIX / "glm_quota.json"
    if p.exists():
        assert {x.window for x in parse_glm_quota(json.loads(p.read_text()))} == {"5h", "weekly"}


def test_evaluate_thresholds():
    rs = parse_glm_quota(GLM_SAMPLE)
    st = evaluate("glm", rs, 0.05, 0.10)
    assert not st.ok and "5h" in st.reason
    assert st.resume_after == datetime.fromtimestamp(1797903000, UTC)
    assert evaluate("glm", rs, 0.05, 0.04).ok
    assert not evaluate("glm", [], 0.05, 0.10).ok


def test_parse_reset_time_is_utc_plus_8():
    msg = "[1310][Weekly/Monthly Limit Exhausted. Your limit will reset at 2026-12-18 19:31:20][x]"
    assert parse_reset_time(msg) == datetime(2026, 12, 18, 11, 31, 20, tzinfo=UTC)
    assert parse_reset_time("nothing") is None


def test_scan_zcode_failures_and_block():
    since = datetime(2026, 12, 17, 0, 0, tzinfo=UTC)
    allf = scan_zcode_failures(FIX / "zcode_log", since)
    assert [e["sessionId"] for e in allf] == ["sess_00000001", "sess_other"]
    assert len(scan_zcode_failures(FIX / "zcode_log", since, session_id="sess_other")) == 1
    now = datetime(2026, 12, 18, 0, 0, tzinfo=UTC)
    assert latest_quota_block(FIX / "zcode_log", now) == datetime(2026, 12, 18, 11, 31, 20, tzinfo=UTC)
    assert latest_quota_block(FIX / "zcode_log", now + timedelta(days=1)) is None


def test_parse_agy_usage_and_probe():
    r = {x.window: x for x in parse_agy_usage(AGY_SAMPLE)}
    assert r["weekly"].remaining == 0.17 and r["5h"].remaining == 0.91

    def fake_runner(args, **kw):
        assert args == ["agy", "usage", "--json"]
        now = datetime.now(UTC)
        return CmdResult(args, 0, json.dumps(AGY_SAMPLE), "", False, False, now, now)

    assert len(GeminiQuotaProbe(runner=fake_runner).probe()) == 2


class CountingProbe:
    provider = "gemini"

    def __init__(self):
        self.calls = 0

    def probe(self):
        self.calls += 1
        return [QuotaReading("gemini", "weekly", 0.03, None), QuotaReading("gemini", "5h", 0.5, None)]


def test_gate_caches_and_blocks():
    probe = CountingProbe()
    settings = load_settings(repo_root() / "config.example.json")
    gate = QuotaGate({"gemini": probe}, lambda: settings, RedisState(fakeredis.FakeRedis()), engine=None)
    st1 = gate.check("gemini")
    st2 = gate.check("gemini")
    assert not st1.ok and not st2.ok and probe.calls == 1
    gate.invalidate("gemini")
    gate.check("gemini")
    assert probe.calls == 2


def test_gate_per_role_thresholds_share_provider_cache():
    class GlmProbe:
        provider = "glm"

        def __init__(self):
            self.calls = 0

        def probe(self):
            self.calls += 1
            return [QuotaReading("glm", "weekly", 0.12, None), QuotaReading("glm", "5h", 0.18, None)]

    base = load_settings(repo_root() / "config.example.json")
    quota_cfg = base.quota.model_copy(update={
        "triage": base.quota.triage.model_copy(update={"weekly_min": 0.20, "five_hour_min": 0.25}),
        "prover": base.quota.prover.model_copy(update={"weekly_min": 0.05, "five_hour_min": 0.10}),
        "reviewer": base.quota.reviewer.model_copy(update={"weekly_min": 0.02, "five_hour_min": 0.10}),
    })
    settings = base.model_copy(update={"quota": quota_cfg})
    glm_probe, gem_probe = GlmProbe(), CountingProbe()
    gate = QuotaGate({"glm": glm_probe, "gemini": gem_probe}, lambda: settings,
                     RedisState(fakeredis.FakeRedis()), engine=None)

    assert not gate.check("glm", role="triage").ok
    assert gate.check("glm", role="prover").ok
    assert glm_probe.calls == 1
    assert gate.check("gemini", role="reviewer").ok
    assert not gate.check("gemini").ok
    assert gem_probe.calls == 1
