import uuid
from datetime import UTC, datetime, timedelta

from tlmc.accounts.models import AccountRecord
from tlmc.accounts.selector import CandidateInput, rank_candidates
from tlmc.quota.base import QuotaReading


def _acct(name: str, provider_id: str = "zai_sub", priority: int = 100, **kw) -> AccountRecord:
    defaults = dict(
        id=uuid.uuid4(),
        name=name,
        provider_id=provider_id,
        auth_method="cli_oauth",
        region=None,
        subject=name,
        priority=priority,
        status="active",
        status_reason=None,
        cooldown_until=None,
        consecutive_rate_limits=0,
        max_concurrent=2,
        weekly_min=None,
        five_hour_min=None,
        daily_token_limit=None,
        weekly_token_limit=None,
        daily_budget_usd=None,
        weekly_budget_usd=None,
        daily_request_limit=None,
        encrypted_credentials="v1:default:a:b",
        credentials_sha256="0" * 64,
        credentials_version=1,
        token_expires_at=None,
        last_refreshed_at=None,
        last_quota_at=None,
        last_used_at=None,
        created_at=datetime(2026, 12, 22, tzinfo=UTC),
    )
    defaults.update(kw)
    return AccountRecord(**defaults)


def test_six_layer_filter_enforces_cooldown_local_caps_and_floors():
    now = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)
    cooling = _acct("agy-cool", provider_id="agy", cooldown_until=now + timedelta(minutes=10))
    over_tok = _acct("agy-tok", provider_id="agy", daily_token_limit=10_000)
    under_floor = _acct("agy-floor", provider_id="agy", weekly_min=0.30)
    good = _acct("agy-good", provider_id="agy")

    ok_readings = [
        QuotaReading("agy", "5h", 0.80, now + timedelta(hours=4)),
        QuotaReading("agy", "weekly", 0.25, now + timedelta(days=3)),
    ]
    good_readings = [
        QuotaReading("agy", "5h", 0.80, now + timedelta(hours=4)),
        QuotaReading("agy", "weekly", 0.50, now + timedelta(days=3)),
    ]
    inputs = [
        CandidateInput(cooling, "subscription", good_readings, active_leases=0, usage=(0, 0, 0)),
        CandidateInput(over_tok, "subscription", good_readings, active_leases=0, usage=(10_000, 10_000, 5)),
        CandidateInput(under_floor, "subscription", ok_readings, active_leases=0, usage=(0, 0, 0)),
        CandidateInput(good, "subscription", good_readings, active_leases=0, usage=(500, 500, 1)),
    ]
    ranked, _reasons, resume_at = rank_candidates(
        inputs,
        default_weekly_min=0.05,
        default_five_hour_min=0.10,
        policy="most_headroom",
        now=now,
    )
    assert [c.account.name for c in ranked] == ["agy-good"]
    assert resume_at == now + timedelta(minutes=10)


def test_all_three_selection_policies_order_deterministically():
    now = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)
    a1 = _acct("a1", priority=50)
    a2 = _acct("a2", priority=20)
    a3 = _acct("a3", priority=10)

    inputs = [
        CandidateInput(
            a1,
            "subscription",
            [
                QuotaReading("zai_sub", "5h", 0.35, now + timedelta(hours=1)),
                QuotaReading("zai_sub", "weekly", 0.40, now + timedelta(days=2)),
            ],
            0,
            (0, 0, 0),
        ),
        CandidateInput(
            a2,
            "subscription",
            [
                QuotaReading("zai_sub", "5h", 0.90, now + timedelta(days=5)),
                QuotaReading("zai_sub", "weekly", 0.90, now + timedelta(days=5)),
            ],
            0,
            (0, 0, 0),
        ),
        CandidateInput(
            a3,
            "subscription",
            [
                QuotaReading("zai_sub", "5h", 0.60, now + timedelta(days=5)),
                QuotaReading("zai_sub", "weekly", 0.60, now + timedelta(days=5)),
            ],
            0,
            (0, 0, 0),
        ),
    ]

    r_reset, _, _ = rank_candidates(
        inputs,
        default_weekly_min=0.05,
        default_five_hour_min=0.10,
        policy="earliest_reset_balanced",
        now=now,
    )
    assert r_reset[0].account.name == "a1"

    r_headroom, _, _ = rank_candidates(
        inputs,
        default_weekly_min=0.05,
        default_five_hour_min=0.10,
        policy="most_headroom",
        now=now,
    )
    assert [x.account.name for x in r_headroom] == ["a2", "a3", "a1"]

    r_prio, _, _ = rank_candidates(
        inputs,
        default_weekly_min=0.05,
        default_five_hour_min=0.10,
        policy="priority_drain",
        now=now,
    )
    assert [x.account.name for x in r_prio] == ["a3", "a2", "a1"]
