import fakeredis
import pytest
from sqlalchemy import create_engine, event

from tlmc.agents.spec import (
    NATIVE_THINKING_EFFORTS,
    agy_model_has_tier_suffix,
    validate_profile_compatibility,
)
from tlmc.db.models import Base
from tlmc.db.session import session_scope
from tlmc.redis_state import RedisState
from tlmc.routing.cache import RoutingSnapshotCache
from tlmc.routing.presets import seed_builtin_routing
from tlmc.routing.repo import RoutingRepository, RoutingValidationError


def test_proprietary_agents_lock_account_provider():
    assert validate_profile_compatibility(
        coding_agent="codex", provider_id="codex_sub", provider_kind="subscription",
        model_id="gpt-5.4", thinking_effort="xhigh",
    ) is None
    assert validate_profile_compatibility(
        coding_agent="claudecode", provider_id="claude_sub", provider_kind="subscription",
        model_id="claude-opus-4-6", thinking_effort="max",
    ) is None
    assert validate_profile_compatibility(
        coding_agent="agy", provider_id="agy", provider_kind="subscription",
        model_id="gemini-pro-orchestrator", thinking_effort="high",
    ) is None

    err = validate_profile_compatibility(
        coding_agent="codex", provider_id="openai", provider_kind="metered_api",
        model_id="gpt-5.4", thinking_effort=None,
    )
    assert err is not None and "codex_sub" in err

    err = validate_profile_compatibility(
        coding_agent="claudecode", provider_id="anthropic", provider_kind="metered_api",
        model_id="claude-sonnet-4-6", thinking_effort=None,
    )
    assert err is not None and "claude_sub" in err

    err = validate_profile_compatibility(
        coding_agent="agy", provider_id="gemini", provider_kind="metered_api",
        model_id="gemini-4-carbon-high", thinking_effort=None,
    )
    assert err is not None and "agy" in err

    err = validate_profile_compatibility(
        coding_agent="zcode", provider_id="codex_sub", provider_kind="subscription",
        model_id="gpt-5.4", thinking_effort=None,
    )
    assert err is not None


def test_native_thinking_effort_strict_per_cli():
    assert "ultra_high" in NATIVE_THINKING_EFFORTS["zcode"]
    assert "off" in NATIVE_THINKING_EFFORTS["mcode"]
    assert "xhigh" in NATIVE_THINKING_EFFORTS["codex"]

    assert validate_profile_compatibility(
        coding_agent="claudecode", provider_id="claude_sub", provider_kind="subscription",
        model_id="opus", thinking_effort="minimal",
    ) is not None
    assert validate_profile_compatibility(
        coding_agent="codex", provider_id="codex_sub", provider_kind="subscription",
        model_id="gpt-5.4", thinking_effort="max",
    ) is not None
    assert validate_profile_compatibility(
        coding_agent="agy", provider_id="agy", provider_kind="subscription",
        model_id="gemini-pro-orchestrator", thinking_effort="minimal",
    ) is not None


def test_agy_tier_suffix_guard():
    assert agy_model_has_tier_suffix("gemini-4-carbon-high") is True
    assert agy_model_has_tier_suffix("gemini-4-neon-xhigh") is True
    assert agy_model_has_tier_suffix("gemini-pro-orchestrator") is False

    assert validate_profile_compatibility(
        coding_agent="agy", provider_id="agy", provider_kind="subscription",
        model_id="gemini-4-carbon-high", thinking_effort=None,
    ) is None
    err = validate_profile_compatibility(
        coding_agent="agy", provider_id="agy", provider_kind="subscription",
        model_id="gemini-4-carbon-high", thinking_effort="high",
    )
    assert err is not None and "tier suffix" in err


def test_same_coding_agent_different_models_and_role_resolution():
    eng = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})

    @event.listens_for(eng, "connect")
    def _fk(conn, _):
        conn.cursor().execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(eng)
    with session_scope(eng) as s:
        seed_builtin_routing(s)
    rs = RedisState(fakeredis.FakeRedis())
    cache = RoutingSnapshotCache(eng, rs)
    repo = RoutingRepository(eng, cache)

    repo.create_provider("deepseek", "DeepSeek", "openai_chat", "https://api.deepseek.com/v1")
    repo.upsert_profile("zcode-fast", "zcode", "zai_sub", "GLM-5.4-Air", thinking_effort="low")
    repo.upsert_profile("zcode-deep", "zcode", "deepseek", "deepseek-reasoner", thinking_effort="max")
    repo.update_role_route("triage", steps=["zcode-fast"])
    repo.update_role_route("prover", steps=["zcode-deep", "zcode-fast"])

    snap = cache.get()
    _, triage_steps = snap.resolve_role("triage")
    _, prover_steps = snap.resolve_role("prover")
    assert len(triage_steps) == 1
    assert triage_steps[0].name == "zcode-fast"
    assert triage_steps[0].thinking_effort == "low"
    assert [p.name for p in prover_steps] == ["zcode-deep", "zcode-fast"]
    assert prover_steps[0].provider_id == "deepseek"

    with pytest.raises(RoutingValidationError, match="unknown profile"):
        repo.update_role_route("prover", steps=["does-not-exist"])
