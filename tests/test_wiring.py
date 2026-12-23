import fakeredis

from tlmc.config import load_settings, repo_root
from tlmc.context import AppContext
from tlmc.redis_state import RedisState
from tlmc.wiring import build_quota_gate


def test_build_quota_gate_has_both_providers():
    ctx = AppContext(load_settings(repo_root() / "config.example.json"), None, None,
                     RedisState(fakeredis.FakeRedis()), None, None)
    gate = build_quota_gate(ctx)
    assert set(gate._probes) == {"glm", "gemini"}
