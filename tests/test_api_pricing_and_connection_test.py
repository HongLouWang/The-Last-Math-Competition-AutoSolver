"""Tests for API-key USD pricing, budget enforcement, and live connection probing."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import httpx
import pytest

from tlmc.accounts.connection_test import probe_api_connection
from tlmc.accounts.models import AccountRecord
from tlmc.accounts.selector import CandidateInput, rank_candidates


def _make_api_account(
    *,
    pricing: dict[str, float] | None = None,
    daily_budget_usd: float | None = None,
    weekly_budget_usd: float | None = None,
) -> AccountRecord:
    meta: dict = {"auth_mode": "api_key", "base_url": "https://api.example.com/v1"}
    if pricing is not None:
        meta["pricing"] = pricing
    if daily_budget_usd is not None:
        meta["daily_budget_usd"] = daily_budget_usd
    if weekly_budget_usd is not None:
        meta["weekly_budget_usd"] = weekly_budget_usd
    return AccountRecord(
        id=uuid.uuid4(),
        name="oai-1",
        provider="openai_compat",
        subject="api.example.com",
        roles=["prover", "reviewer"],
        priority=100,
        status="active",
        status_reason=None,
        cooldown_until=None,
        consecutive_rate_limits=0,
        max_concurrent=2,
        weekly_min=None,
        five_hour_min=None,
        daily_token_limit=100,  # ignored for API-key accounts
        weekly_token_limit=200,
        daily_request_limit=None,
        encrypted_credentials="",
        credentials_sha256="",
        credentials_version=1,
        token_expires_at=None,
        last_refreshed_at=None,
        last_quota_at=None,
        last_used_at=None,
        metadata_json=meta,
    )


def test_compute_cost_usd_with_cache_hit_and_miss() -> None:
    acct = _make_api_account(
        pricing={
            "input_per_1m_usd": 2.0,
            "output_per_1m_usd": 8.0,
            "cache_hit_per_1m_usd": 0.2,
            "cache_miss_per_1m_usd": 2.5,
        }
    )
    assert acct.is_api_key_account() is True
    # Without cache tokens: 500k in ($1.0) + 250k out ($2.0) = $3.0
    assert acct.compute_cost_usd(500_000, 250_000) == pytest.approx(3.0)
    # With cache hit (400k @ $0.2 = $0.08) + cache miss (100k @ $2.5 = $0.25) + 100k out ($0.80) = $1.13
    assert acct.compute_cost_usd(500_000, 100_000, cache_hit_tokens=400_000, cache_miss_tokens=100_000) == pytest.approx(1.13)


def test_selector_enforces_usd_budget_and_skips_percentage_and_token_caps() -> None:
    now = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
    acct = _make_api_account(daily_budget_usd=5.0, weekly_budget_usd=20.0)

    # Under USD budget (even though tokens > daily_token_limit=100 and readings=[]): admitted!
    ranked, reasons, _ = rank_candidates(
        [
            CandidateInput(
                account=acct,
                readings=[],
                active_leases=0,
                usage=(999_999, 999_999, 5),
                compatible_agents=frozenset({"zcode", "opencode", "mcode"}),
                cost_usage=(2.5, 4.0),
            )
        ],
        role="prover",
        default_weekly_min=0.2,
        default_five_hour_min=0.2,
        github_min=0.1,
        policy="most_headroom",
        now=now,
        coding_agent="zcode",
    )
    assert len(ranked) == 1
    assert ranked[0].headroom == pytest.approx(0.5)

    # Over daily USD budget: rejected with next-day resume
    ranked2, reasons2, resume_at = rank_candidates(
        [
            CandidateInput(
                account=acct,
                readings=[],
                active_leases=0,
                usage=(10, 10, 1),
                compatible_agents=frozenset({"zcode"}),
                cost_usage=(5.01, 5.01),
            )
        ],
        role="prover",
        default_weekly_min=0.2,
        default_five_hour_min=0.2,
        github_min=0.1,
        policy="most_headroom",
        now=now,
        coding_agent="zcode",
    )
    assert ranked2 == []
    assert any("daily budget $5.00 reached" in r for r in reasons2)
    assert resume_at is not None


def test_connection_probe_handles_full_chat_completions_url_and_scrubs_key(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}

    class DummyResp:
        status_code = 200
        text = '{"id":"cmpl-1"}'

        def json(self):
            return {"id": "cmpl-1"}

    class DummyClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, headers=None, json=None):
            captured["url"] = url
            captured["headers"] = headers
            captured["json"] = json
            return DummyResp()

    monkeypatch.setattr(httpx, "Client", DummyClient)
    res = probe_api_connection(
        "openai_compat",
        "dummy-probe-token-value",
        base_url="https://api.openlux.ai/v1/chat/completions",
        wire_api="chat_completions",
        models=["gpt-6.3-astra"],
    )
    assert res["ok"] is True
    assert captured["url"] == "https://api.openlux.ai/v1/chat/completions"
    assert captured["json"]["model"] == "gpt-6.3-astra"
    assert captured["json"]["max_tokens"] == 16
    assert "dummy-probe-token-value" not in str(res)


def test_zero_pricing_and_zero_budgets_are_unlimited() -> None:
    from tlmc.control.accounts_ops import PricingBody

    # All-zero pricing clears to empty dict (unmetered / unlimited)
    assert PricingBody(
        input_per_1m_usd=0.0,
        output_per_1m_usd=0.0,
        cache_hit_per_1m_usd=0.0,
        cache_miss_per_1m_usd=0.0,
    ).to_clean_dict() == {}

    # Mixed positive + zero preserves explicit 0.0 (e.g., free cache hits)
    mixed = PricingBody(input_per_1m_usd=2.0, cache_hit_per_1m_usd=0.0).to_clean_dict()
    assert mixed == {"input_per_1m_usd": 2.0, "cache_hit_per_1m_usd": 0.0}

    # Zero budgets & all-zero pricing impose no limit in selector
    now = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
    acct = _make_api_account(
        pricing={"input_per_1m_usd": 0.0, "output_per_1m_usd": 0.0},
        daily_budget_usd=0.0,
        weekly_budget_usd=0.0,
    )
    assert acct.has_nonzero_pricing() is False
    assert acct.daily_budget_usd() is None
    assert acct.weekly_budget_usd() is None
    assert acct.compute_cost_usd(1_000_000, 1_000_000) == 0.0

    ranked, reasons, resume_at = rank_candidates(
        [
            CandidateInput(
                account=acct,
                readings=[],
                active_leases=0,
                usage=(999_999, 999_999, 5),
                compatible_agents=frozenset({"zcode"}),
                cost_usage=(999.0, 999.0),
            )
        ],
        role="prover",
        default_weekly_min=0.2,
        default_five_hour_min=0.2,
        github_min=0.1,
        policy="most_headroom",
        now=now,
        coding_agent="zcode",
    )
    assert len(ranked) == 1
    assert ranked[0].headroom == pytest.approx(1.0)
    assert reasons == []
    assert resume_at is None
