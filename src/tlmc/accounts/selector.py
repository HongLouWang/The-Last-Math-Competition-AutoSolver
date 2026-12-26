"""Seven-layer account admission filter and three configurable selection policies."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from tlmc.accounts.models import AccountRecord
from tlmc.config import SelectionPolicy
from tlmc.quota.base import QuotaReading, evaluate_provider_quota


@dataclass(frozen=True)
class CandidateInput:
    account: AccountRecord
    readings: list[QuotaReading] | None  # None => transient probe unknown -> allow with headroom 0.5
    active_leases: int
    usage: tuple[int, int, int]  # (daily_tokens, weekly_tokens, daily_requests)
    compatible_agents: frozenset[str] | None = None
    cost_usage: tuple[float, float] = (0.0, 0.0)  # (daily_cost_usd, weekly_cost_usd)


@dataclass(frozen=True)
class RankedCandidate:
    account: AccountRecord
    score: float
    headroom: float
    active_leases: int


def _next_day_utc(now: datetime) -> datetime:
    d = now.astimezone(UTC).date() + timedelta(days=1)
    return datetime(d.year, d.month, d.day, tzinfo=UTC)


def _next_week_utc(now: datetime) -> datetime:
    u = now.astimezone(UTC)
    days_ahead = 7 - u.weekday()
    d = u.date() + timedelta(days=days_ahead)
    return datetime(d.year, d.month, d.day, tzinfo=UTC)


def rank_candidates(
    candidates: list[CandidateInput],
    role: str,
    default_weekly_min: float,
    default_five_hour_min: float,
    github_min: float,
    policy: SelectionPolicy,
    now: datetime,
    pinned_account_id=None,
    exclude_provider: str | None = None,
    coding_agent: str | None = None,
    model: str | None = None,
    allowed_accounts: tuple[str, ...] | list[str] | None = None,
) -> tuple[list[RankedCandidate], list[str], datetime | None]:
    """Filter through Layers 1-7 (and concurrency pre-check) and sort by `policy`."""
    admitted: list[RankedCandidate] = []
    reasons: list[str] = []
    resumes: list[datetime] = []
    allow_set = {a.strip() for a in (allowed_accounts or ()) if a and a.strip()}

    for cand in candidates:
        acct = cand.account
        if pinned_account_id is not None and acct.id != pinned_account_id:
            continue
        # Layer 1: Status & Role
        if role not in acct.roles:
            continue
        if acct.status in ("disabled", "needs_reauth"):
            reasons.append(f"{acct.name}: {acct.status}")
            continue
        # Layer 2: Profile account allowlist, CodingAgent compatibility, and Account model allowlist
        if allow_set and pinned_account_id is None and acct.name not in allow_set:
            continue
        if coding_agent is not None and cand.compatible_agents is not None and coding_agent not in cand.compatible_agents:
            reasons.append(f"{acct.name}: credentials incompatible with coding_agent {coding_agent}")
            continue
        if model:
            supported = acct.supported_models()
            if supported and model not in supported:
                reasons.append(f"{acct.name}: model {model} not in account allowlist")
                continue
        # Layer 3: Distinct-provider review independence
        if exclude_provider and acct.provider == exclude_provider:
            reasons.append(f"{acct.name}: excluded same provider {exclude_provider}")
            continue
        # Layer 4: Per-account cooldown
        if acct.cooldown_until is not None and acct.cooldown_until > now:
            reasons.append(f"{acct.name}: cooldown until {acct.cooldown_until.isoformat()}")
            resumes.append(acct.cooldown_until)
            continue
        # Layer 5: Local daily/weekly budget (USD for API-key accounts), token, & request caps
        d_tok, w_tok, d_req = cand.usage
        d_cost, w_cost = cand.cost_usage
        local_headrooms: list[float] = []
        d_budget = acct.daily_budget_usd()
        w_budget = acct.weekly_budget_usd()
        if d_budget is not None and d_budget > 0:
            if d_cost >= d_budget:
                reasons.append(f"{acct.name}: daily budget ${d_budget:.2f} reached (${d_cost:.4f})")
                resumes.append(_next_day_utc(now))
                continue
            local_headrooms.append(1.0 - d_cost / d_budget)
        if w_budget is not None and w_budget > 0:
            if w_cost >= w_budget:
                reasons.append(f"{acct.name}: weekly budget ${w_budget:.2f} reached (${w_cost:.4f})")
                resumes.append(_next_week_utc(now))
                continue
            local_headrooms.append(1.0 - w_cost / w_budget)
        if not acct.is_api_key_account():
            if acct.daily_token_limit is not None and acct.daily_token_limit > 0:
                if d_tok >= acct.daily_token_limit:
                    reasons.append(f"{acct.name}: daily token cap {acct.daily_token_limit} reached")
                    resumes.append(_next_day_utc(now))
                    continue
                local_headrooms.append(1.0 - d_tok / max(1, acct.daily_token_limit))
            if acct.weekly_token_limit is not None and acct.weekly_token_limit > 0:
                if w_tok >= acct.weekly_token_limit:
                    reasons.append(f"{acct.name}: weekly token cap {acct.weekly_token_limit} reached")
                    resumes.append(_next_week_utc(now))
                    continue
                local_headrooms.append(1.0 - w_tok / max(1, acct.weekly_token_limit))
        if acct.daily_request_limit is not None and acct.daily_request_limit > 0:
            if d_req >= acct.daily_request_limit:
                reasons.append(f"{acct.name}: daily request cap {acct.daily_request_limit} reached")
                resumes.append(_next_day_utc(now))
                continue
        # Layer 6: Remote quota floors (skipped for API-key accounts, which use USD budgets)
        w_min = acct.weekly_min if acct.weekly_min is not None else default_weekly_min
        h_min = acct.five_hour_min if acct.five_hour_min is not None else default_five_hour_min
        gh_min = acct.five_hour_min if acct.five_hour_min is not None else github_min
        if acct.is_api_key_account():
            headroom = min(local_headrooms) if local_headrooms else 1.0
            earliest_reset_h: float | None = None
        elif cand.readings is None:
            headroom = 0.5
            earliest_reset_h = None
        else:
            st = evaluate_provider_quota(acct.provider, cand.readings, w_min, h_min, gh_min)
            if not st.ok:
                reasons.append(f"{acct.name}: {st.reason}")
                if st.resume_after is not None:
                    resumes.append(st.resume_after)
                continue
            if acct.provider == "github":
                headroom = min(r.remaining - gh_min for r in cand.readings)
            else:
                headroom = min(
                    r.remaining - (w_min if r.window == "weekly" else h_min)
                    for r in cand.readings
                    if r.window in ("5h", "weekly")
                )
            active_resets = [
                (r.reset_at - now).total_seconds() / 3600.0
                for r in cand.readings
                if r.reset_at is not None and r.remaining < 0.99 and r.reset_at > now
            ]
            earliest_reset_h = min(active_resets) if active_resets else None

        if local_headrooms:
            headroom = min(headroom, *local_headrooms)
        # Layer 7: Pre-filter active concurrency before Lua acquire
        if cand.active_leases >= acct.max_concurrent:
            reasons.append(f"{acct.name}: at max_concurrent ({acct.max_concurrent})")
            continue

        if policy == "earliest_reset_balanced":
            urgency = (1.0 + 6.0 / max(earliest_reset_h, 0.25)) if (earliest_reset_h is not None and earliest_reset_h <= 24.0) else 1.0
            score = ((headroom + 0.02) * urgency) / (cand.active_leases + 1)
        elif policy == "most_headroom":
            score = headroom / (cand.active_leases + 1)
        else:  # priority_drain
            score = float(-acct.priority)
        admitted.append(RankedCandidate(acct, score, headroom, cand.active_leases))

    if policy == "priority_drain":
        admitted.sort(key=lambda c: (c.account.priority, c.account.created_at or now, str(c.account.id)))
    else:
        admitted.sort(key=lambda c: (-c.score, c.account.priority, str(c.account.id)))

    earliest_resume = min(resumes) if resumes else None
    return admitted, reasons, earliest_resume
