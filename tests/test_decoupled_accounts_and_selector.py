import uuid
from datetime import UTC, datetime

import pytest

from tlmc.accounts.adapters import resolve_adapter
from tlmc.accounts.adapters.claudecode import ClaudeCodeAdapter
from tlmc.accounts.adapters.codex import CodexAdapter
from tlmc.accounts.adapters.mcode import MCodeAdapter
from tlmc.accounts.adapters.open_api import (
    AnthropicCompatAdapter,
    GeminiApiAdapter,
    MeteredApiAdapter,
    OpenAICompatAdapter,
)
from tlmc.accounts.adapters.zcode import ZCodeAdapter
from tlmc.accounts.models import AccountRecord
from tlmc.accounts.onboarding import build_direct_credentials
from tlmc.accounts.selector import CandidateInput, rank_candidates
from tlmc.quota.base import QuotaReading
from tlmc.routing.cache import ProviderSnapshot


def _acct(
    name: str,
    provider_id: str,
    *,
    auth_method: str = "cli_oauth",
    metadata=None,
    max_concurrent=2,
) -> AccountRecord:
    return AccountRecord(
        id=uuid.uuid4(),
        name=name,
        provider_id=provider_id,
        auth_method=auth_method,  # type: ignore[arg-type]
        region=None,
        subject=name,
        priority=100,
        status="active",
        status_reason=None,
        cooldown_until=None,
        consecutive_rate_limits=0,
        max_concurrent=max_concurrent,
        weekly_min=None,
        five_hour_min=None,
        daily_token_limit=None,
        weekly_token_limit=None,
        daily_budget_usd=None,
        weekly_budget_usd=None,
        daily_request_limit=None,
        encrypted_credentials="",
        credentials_sha256="",
        credentials_version=1,
        token_expires_at=None,
        last_refreshed_at=None,
        last_quota_at=None,
        last_used_at=None,
        metadata_json=dict(metadata or {}),
        created_at=datetime.now(UTC),
    )


def test_direct_credentials_enforce_subscription_only_on_proprietary_providers():
    with pytest.raises(ValueError, match="OAuth"):
        build_direct_credentials("agy", api_key="sk-no")

    with pytest.raises(ValueError, match="OAuth"):
        build_direct_credentials("codex_sub", api_key="sk-openai-no")

    with pytest.raises(ValueError, match="subscription"):
        build_direct_credentials("claude_sub", api_key="sk-ant-no")

    auth_method, creds, _meta = build_direct_credentials("claude_sub", oauth_token="claude-sub-tok-123")
    assert auth_method == "cli_oauth"
    assert creds["oauth_token"] == "claude-sub-tok-123"

    oc_method, oc_creds, _oc_meta = build_direct_credentials(
        "deepseek",
        api_key="sk-ds-123",
        base_url="https://api.deepseek.com/v1",
    )
    assert oc_method == "api_key"
    assert oc_creds["api_key"] == "sk-ds-123"

    cp_method, cp_creds, cp_meta = build_direct_credentials("zai_sub", api_key="zai-cp-1", region="global")
    assert cp_method == "coding_plan_key"
    assert cp_creds["api_key"] == "zai-cp-1"
    assert cp_meta["region"] == "global"


def test_subscription_adapters_strip_api_keys_and_block_legacy_apikey_creds():
    cx = CodexAdapter()
    assert cx.provider == "codex_sub"
    assert cx.compatible_coding_agents({"auth_json": {"auth_mode": "apikey", "OPENAI_API_KEY": "sk-old"}}, {}) == frozenset()
    assert cx.compatible_coding_agents({"auth_json": {"auth_mode": "chatgpt", "tokens": {"access_token": "a"}}}, {}) == frozenset({"codex"})
    cx_env = cx.build_env(None, {"auth_json": {"auth_mode": "chatgpt"}}, {"OPENAI_API_KEY": "sk-leak", "PATH": "/bin"})
    assert "OPENAI_API_KEY" not in cx_env

    cc = ClaudeCodeAdapter()
    assert cc.provider == "claude_sub"
    assert cc.compatible_coding_agents({"api_key": "sk-ant-old"}, {}) == frozenset()
    assert cc.compatible_coding_agents({"oauth_token": "tok"}, {}) == frozenset({"claudecode"})
    cc_env = cc.build_env(
        None,
        {"oauth_token": "tok"},
        {"ANTHROPIC_API_KEY": "sk-ant-leak", "CLAUDE_CODE_USE_BEDROCK": "1", "PATH": "/bin"},
    )
    assert "ANTHROPIC_API_KEY" not in cc_env
    assert "CLAUDE_CODE_USE_BEDROCK" not in cc_env
    assert cc_env["CLAUDE_CODE_OAUTH_TOKEN"] == "tok"


def test_open_provider_compatibility_and_runtime_overlays():
    zai = ZCodeAdapter()
    assert zai.provider == "zai_sub"
    assert zai.compatible_coding_agents({"credentials_json": {"k": "v"}}, {}) == frozenset({"zcode"})
    assert zai.compatible_coding_agents({"api_key": "zk"}, {}) == frozenset({"zcode", "opencode", "mcode"})
    assert zai.build_runtime_overlay({"api_key": "zk"}, {"region": "global"}) is not None

    mm = MCodeAdapter()
    assert mm.provider == "minimax_sub"
    assert mm.compatible_coding_agents({"auth_json": {"access_token": "t"}}, {}) == frozenset({"mcode"})
    assert mm.compatible_coding_agents({"api_key": "mk"}, {}) == frozenset({"mcode", "zcode", "opencode"})

    oa = OpenAICompatAdapter()
    ac = AnthropicCompatAdapter()
    gm = GeminiApiAdapter()
    assert oa.compatible_coding_agents({"api_key": "k", "base_url": "https://api.deepseek.com/v1"}, {}) == frozenset({"zcode", "opencode", "mcode"})
    ov_chat = oa.build_runtime_overlay({"api_key": "k", "base_url": "https://api.openlux.ai/v1/chat/completions/"}, {})
    assert ov_chat is not None and ov_chat.base_url == "https://api.openlux.ai/v1"
    ov_resp = oa.build_runtime_overlay({"api_key": "k", "base_url": "https://api.openlux.ai/v1/responses"}, {"wire_api": "responses"})
    assert ov_resp is not None and ov_resp.base_url == "https://api.openlux.ai/v1"
    assert ac.compatible_coding_agents({"api_key": "k"}, {}) == frozenset({"zcode", "opencode", "mcode"})
    assert gm.compatible_coding_agents({"api_key": "k"}, {}) == frozenset({"zcode", "opencode", "mcode"})

    psnap = ProviderSnapshot(
        id="deepseek",
        display_name="DeepSeek",
        kind="metered_api",
        is_builtin=False,
        protocol="openai_chat",
        base_url="https://api.deepseek.com/v1",
    )
    assert isinstance(resolve_adapter(psnap), MeteredApiAdapter)


def test_selector_filters_by_allowed_accounts_and_coding_agent():
    now = datetime.now(UTC)
    ds = _acct("ds-1", "deepseek", auth_method="api_key")
    router = _acct("or-1", "deepseek", auth_method="api_key")
    zai_oauth = _acct("zai-oauth", "zai_sub", auth_method="cli_oauth")

    readings = [QuotaReading("deepseek", "5h", 1.0, None), QuotaReading("deepseek", "weekly", 1.0, None)]
    ranked, _reasons, _ = rank_candidates(
        [
            CandidateInput(ds, "metered_api", readings, 0, (0, 0, 0), compatible_agents=frozenset({"zcode", "opencode", "mcode"})),
            CandidateInput(router, "metered_api", readings, 0, (0, 0, 0), compatible_agents=frozenset({"zcode", "opencode", "mcode"})),
        ],
        default_weekly_min=0.05,
        default_five_hour_min=0.10,
        policy="most_headroom",
        now=now,
        coding_agent="zcode",
        allowed_account_ids=[ds.id],
    )
    assert [c.account.name for c in ranked] == ["ds-1"]

    # OAuth-only zai account cannot be leased by opencode
    ranked2, reasons2, _ = rank_candidates(
        [CandidateInput(zai_oauth, "subscription", readings, 0, (0, 0, 0), compatible_agents=frozenset({"zcode"}))],
        default_weekly_min=0.05,
        default_five_hour_min=0.10,
        policy="most_headroom",
        now=now,
        coding_agent="opencode",
    )
    assert ranked2 == []
    assert any("opencode" in r for r in reasons2)
