from __future__ import annotations

import uuid

import fakeredis
import pytest
from sqlalchemy import create_engine, event, select

from tlmc.accounts.adapters import build_default_adapters, resolve_adapter
from tlmc.accounts.adapters.mcode import MCodeAdapter
from tlmc.accounts.adapters.open_api import MeteredApiAdapter
from tlmc.accounts.adapters.zcode import ZCodeAdapter
from tlmc.agents.base import ModelPricing
from tlmc.config import Settings
from tlmc.db.models import Account, Base, GitHubAccount, RoutingRevision
from tlmc.db.session import session_scope
from tlmc.redis_state import RedisState
from tlmc.routing.bundles import export_routing_bundle, import_routing_bundle
from tlmc.routing.cache import ProviderSnapshot, RoutingSnapshotCache
from tlmc.routing.presets import seed_builtin_routing
from tlmc.routing.repo import InUseError, RoutingRepository, RoutingValidationError


@pytest.fixture
def routing_env():
    eng = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})

    @event.listens_for(eng, "connect")
    def _fk(c, _):
        c.cursor().execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(eng)
    with session_scope(eng) as s:
        seed_builtin_routing(s)
    rs = RedisState(fakeredis.FakeRedis())
    cache = RoutingSnapshotCache(eng, rs)
    repo = RoutingRepository(eng, cache)
    return eng, rs, cache, repo


def test_repo_auto_registers_model_bumps_generation_and_blocks_in_use_deletes(routing_env):
    eng, _rs, cache, repo = routing_env
    snap0 = cache.get()
    assert snap0.generation == 0

    repo.create_provider(
        provider_id="openrouter",
        display_name="OpenRouter",
        protocol="openai_chat",
        base_url="https://openrouter.ai/api/v1",
        custom_headers={"X-Title": "TLMC"},
        actor="test",
    )
    repo.upsert_profile(
        name="or-deepseek-r1",
        coding_agent="opencode",
        provider_id="openrouter",
        model_id="deepseek/deepseek-r1",
        thinking_effort="high",
        allowed_account_names=[],
        actor="test",
    )
    snap1 = cache.get()
    assert snap1.generation > snap0.generation
    assert "deepseek/deepseek-r1" in snap1.models_by_provider["openrouter"]
    assert snap1.models_by_provider["openrouter"]["deepseek/deepseek-r1"].source == "auto_profile"

    repo.update_role_route(
        role="prover",
        steps=["or-deepseek-r1", "zcode-glm-max"],
        actor="test",
    )
    with pytest.raises(InUseError, match="prover"):
        repo.delete_profile("or-deepseek-r1", actor="test")
    with pytest.raises(InUseError, match="or-deepseek-r1"):
        repo.delete_provider("openrouter", actor="test")
    with pytest.raises(InUseError, match="or-deepseek-r1"):
        repo.delete_model("openrouter", "deepseek/deepseek-r1", actor="test")
    with pytest.raises(RoutingValidationError, match="built-in"):
        repo.delete_provider("zai_sub", actor="test")

    with session_scope(eng) as s:
        revs = list(s.scalars(select(RoutingRevision)))
        assert len(revs) >= 3
        assert all(r.actor == "test" for r in revs)


def test_upsert_model_preserves_explicit_zero_vs_none_and_snapshot_to_pricing(routing_env):
    _eng, _rs, cache, repo = routing_env
    repo.create_provider("deepseek", "DeepSeek", "openai_chat", "https://api.deepseek.com/v1", actor="test")
    repo.upsert_model(
        "deepseek",
        "deepseek-reasoner",
        display_name="DeepSeek Reasoner",
        input_per_1m_usd=0.55,
        output_per_1m_usd=2.19,
        cache_hit_per_1m_usd=0.0,
        cache_miss_per_1m_usd=None,
        cache_write_30m_per_1m_usd=0.0,
        cache_write_12h_per_1m_usd=None,
        actor="test",
    )
    snap = cache.get()
    model = snap.models_by_provider["deepseek"]["deepseek-reasoner"]
    assert model.input_per_1m_usd == 0.55
    assert model.output_per_1m_usd == 2.19
    assert model.cache_hit_per_1m_usd == 0.0
    assert model.cache_miss_per_1m_usd is None
    assert model.cache_write_30m_per_1m_usd == 0.0
    assert model.cache_write_12h_per_1m_usd is None

    pricing = model.to_pricing()
    assert pricing == ModelPricing(
        input_per_1m_usd=0.55,
        output_per_1m_usd=2.19,
        cache_hit_per_1m_usd=0.0,
        cache_miss_per_1m_usd=None,
        cache_write_30m_per_1m_usd=0.0,
        cache_write_12h_per_1m_usd=None,
    )


def test_profile_rename_account_pinning_and_validation(routing_env):
    eng, _rs, cache, repo = routing_env
    repo.create_provider("deepseek", "DeepSeek", "openai_chat", "https://api.deepseek.com/v1", actor="test")

    acct_id = uuid.uuid4()
    with session_scope(eng) as s:
        s.add(
            Account(
                id=acct_id,
                name="ds-acc-1",
                provider_id="deepseek",
                auth_method="api_key",
                encrypted_credentials="enc",
                credentials_sha256="0" * 64,
            )
        )

    # Deleting provider referenced by an Account must raise InUseError
    with pytest.raises(InUseError, match="ds-acc-1"):
        repo.delete_provider("deepseek", actor="test")

    # Proprietary lock check
    with pytest.raises(RoutingValidationError, match="locked"):
        repo.upsert_profile(
            name="bad-agy",
            coding_agent="agy",
            provider_id="deepseek",
            model_id="deepseek-reasoner",
            thinking_effort=None,
            actor="test",
        )

    repo.upsert_profile(
        name="ds-r1",
        coding_agent="opencode",
        provider_id="deepseek",
        model_id="deepseek-reasoner",
        thinking_effort="high",
        allowed_account_names=["ds-acc-1"],
        description="Initial",
        actor="test",
    )
    snap1 = cache.get()
    assert snap1.profiles["ds-r1"].allowed_account_ids == (acct_id,)
    assert snap1.profiles["ds-r1"].allowed_account_names == ("ds-acc-1",)

    repo.update_role_route("prover", steps=["ds-r1"], actor="test")
    repo.upsert_profile(
        name="ds-r1",
        new_name="ds-r1-renamed",
        coding_agent="opencode",
        provider_id="deepseek",
        model_id="deepseek-reasoner",
        thinking_effort="medium",
        allowed_account_names=["ds-acc-1"],
        description="Renamed",
        actor="test",
    )
    snap2 = cache.get()
    assert "ds-r1" not in snap2.profiles
    assert "ds-r1-renamed" in snap2.profiles
    assert snap2.profiles["ds-r1-renamed"].thinking_effort == "medium"
    assert snap2.profiles["ds-r1-renamed"].allowed_account_ids == (acct_id,)
    _route, resolved_profiles = snap2.resolve_role("prover")
    assert [p.name for p in resolved_profiles] == ["ds-r1-renamed"]


def test_role_route_follow_resolution_and_validation(routing_env):
    _eng, _rs, cache, repo = routing_env
    snap = cache.get()
    rework_route, rework_profiles = snap.resolve_role("rework")
    assert rework_route.role == "rework"
    assert rework_route.follow_role == "triage"
    assert [p.name for p in rework_profiles] == ["zcode-glm-low"]

    # Cyclic follow_role rejected
    with pytest.raises(RoutingValidationError, match="cycle"):
        repo.update_role_route("triage", follow_role="rework", actor="test")

    with pytest.raises(RoutingValidationError, match="cycle"):
        repo.update_role_route("triage", follow_role="triage", actor="test")

    # Non-empty steps required when follow_role is None
    with pytest.raises(RoutingValidationError, match="step"):
        repo.update_role_route("prover", follow_role=None, steps=[], actor="test")


def test_zai_sub_coding_plan_key_unlocks_open_clis_and_keeps_subscription_quota():
    called = []

    class _FakeResp:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "success": True,
                "data": {
                    "limits": [
                        {
                            "type": "TOKENS_LIMIT",
                            "unit": 3,
                            "usage": 100,
                            "remaining": 75,
                            "nextResetTime": None,
                        }
                    ]
                },
            }

    class _FakeClient:
        def get(self, url, headers=None):
            called.append((url, headers))
            return _FakeResp()

    adapter = ZCodeAdapter(client=_FakeClient())
    assert adapter.provider == "zai_sub"

    # cli_oauth -> zcode only
    oauth_creds = {"credentials_json": {"project-key-location:x": "y"}, "monitor_api_key": "mon-key-1"}
    assert adapter.compatible_coding_agents(oauth_creds, {"auth_method": "cli_oauth"}) == frozenset({"zcode"})
    assert adapter.build_runtime_overlay(oauth_creds, {"auth_method": "cli_oauth"}) is None

    # coding_plan_key -> open CLIs + Coding Plan overlay
    creds = {"api_key": "cp-key-123", "region": "global"}
    compat = adapter.compatible_coding_agents(creds, {"auth_method": "coding_plan_key"})
    assert compat == frozenset({"zcode", "opencode", "mcode"})
    overlay = adapter.build_runtime_overlay(creds, {"auth_method": "coding_plan_key"})
    assert overlay is not None
    assert overlay.base_url == "https://api.z.ai/api/coding/paas/v4"

    # Always probes /api/monitor/usage/quota/limit (for both coding_plan_key and monitor_api_key)
    readings = adapter.probe_quota(None, None, creds)
    assert len(called) == 1
    assert called[0][0].endswith("/api/monitor/usage/quota/limit")
    assert readings[0].provider == "zai_sub"
    assert readings[0].remaining == pytest.approx(0.75)

    readings_mon = adapter.probe_quota(None, None, oauth_creds)
    assert len(called) == 2
    assert readings_mon[0].remaining == pytest.approx(0.75)


def test_minimax_sub_metered_api_adapter_and_resolve_adapter():
    mcode = MCodeAdapter()
    assert mcode.provider == "minimax_sub"
    assert mcode.compatible_coding_agents({"auth_json": {"token": "x"}}, {"auth_method": "cli_oauth"}) == frozenset(
        {"mcode"}
    )
    assert mcode.compatible_coding_agents({"api_key": "mm-key"}, {"auth_method": "coding_plan_key"}) == frozenset(
        {"mcode", "zcode", "opencode"}
    )
    mm_overlay = mcode.build_runtime_overlay({"api_key": "mm-key", "region": "cn"}, {"auth_method": "coding_plan_key"})
    assert mm_overlay is not None
    assert mm_overlay.base_url == "https://api.minimaxi.com/anthropic"

    metered = MeteredApiAdapter(
        provider_id="openrouter",
        protocol="openai_chat",
        base_url="https://openrouter.ai/api/v1/chat/completions",
        custom_headers={"X-Title": "TLMC", "HTTP-Referer": "https://example.org"},
    )
    overlay = metered.build_runtime_overlay({"api_key": "or-key", "headers": {"X-Title": "Override"}})
    assert overlay is not None
    assert overlay.base_url == "https://openrouter.ai/api/v1"
    assert overlay.protocol == "openai_chat"
    assert overlay.headers == {"X-Title": "Override", "HTTP-Referer": "https://example.org"}

    settings = Settings(
        upstream_repo="RSI-Labs/The-Last-Math-Competition",
        lean={"toolchain": "leanprover/lean4:v4.37.1", "mathlib_tag": "v4.37.1"},
    )
    defaults = build_default_adapters(settings)
    assert {"agy", "claude_sub", "codex_sub", "zai_sub", "minimax_sub"}.issubset(defaults.keys())

    prov_snap = ProviderSnapshot(
        id="deepseek",
        display_name="DeepSeek",
        kind="metered_api",
        is_builtin=False,
        protocol="openai_chat",
        base_url="https://api.deepseek.com/v1",
        custom_headers={"X-Custom": "1"},
        enabled=True,
    )
    resolved = resolve_adapter(prov_snap)
    assert isinstance(resolved, MeteredApiAdapter)
    assert resolved.provider == "deepseek"
    assert isinstance(resolve_adapter("zai_sub"), ZCodeAdapter)
    assert isinstance(resolve_adapter("minimax_sub"), MCodeAdapter)


def test_redacted_and_encrypted_routing_bundle_roundtrip(routing_env):
    eng, _rs, cache, repo = routing_env
    repo.create_provider("deepseek", "DeepSeek", "openai_chat", "https://api.deepseek.com/v1", actor="test")
    repo.upsert_model(
        "deepseek",
        "deepseek-reasoner",
        input_per_1m_usd=0.55,
        output_per_1m_usd=2.19,
        cache_write_30m_per_1m_usd=0.0,
        cache_write_12h_per_1m_usd=0.55,
        actor="test",
    )
    with session_scope(eng) as s:
        s.add(
            Account(
                id=uuid.uuid4(),
                name="ds-secret-1",
                provider_id="deepseek",
                auth_method="api_key",
                encrypted_credentials="aes-gcm-envelope-1",
                credentials_sha256="a" * 64,
            )
        )
        s.add(
            GitHubAccount(
                id=uuid.uuid4(),
                name="gh-main",
                github_id="alice",
                fork_repo="alice/The-Last-Math-Competition",
                can_sync=True,
                can_submit=True,
                encrypted_token="aes-gcm-gh-token",
                token_sha256="b" * 64,
            )
        )

    bundle = export_routing_bundle(eng, include_encrypted_secrets=False)
    assert bundle["version"] == 2
    assert "accounts" not in bundle
    assert "github_accounts" not in bundle
    summary = import_routing_bundle(eng, cache, bundle, overwrite=True, actor="test")
    assert summary["providers"] >= 6

    full_bundle = export_routing_bundle(eng, include_encrypted_secrets=True)
    assert len(full_bundle["accounts"]) == 1
    assert len(full_bundle["github_accounts"]) == 1

    # Import into a fresh DB
    eng2 = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})

    @event.listens_for(eng2, "connect")
    def _fk2(c, _):
        c.cursor().execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(eng2)
    rs2 = RedisState(fakeredis.FakeRedis())
    cache2 = RoutingSnapshotCache(eng2, rs2)

    # Without allow_secrets=True, secrets are not imported
    s_no_sec = import_routing_bundle(eng2, cache2, full_bundle, overwrite=True, allow_secrets=False, actor="test")
    assert s_no_sec.get("accounts", 0) == 0
    assert s_no_sec.get("github_accounts", 0) == 0

    # With allow_secrets=True, accounts and github_accounts are imported
    s_with_sec = import_routing_bundle(eng2, cache2, full_bundle, overwrite=True, allow_secrets=True, actor="test")
    assert s_with_sec["accounts"] == 1
    assert s_with_sec["github_accounts"] == 1

    snap2 = cache2.get()
    ds_model = snap2.models_by_provider["deepseek"]["deepseek-reasoner"]
    assert ds_model.cache_write_30m_per_1m_usd == 0.0
    assert ds_model.cache_write_12h_per_1m_usd == 0.55
