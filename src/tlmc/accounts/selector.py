"""Streamlined inference account admission filter, selection policies, and soft affinity boost."""

from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from tlmc.accounts.models import AccountRecord, ProviderKind
from tlmc.config import SelectionPolicy
from tlmc.quota.base import QuotaReading, evaluate


@dataclass(frozen=True)
class CandidateInput:
    account: AccountRecord
    provider_kind: ProviderKind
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
    *,
    default_weekly_min: float,
    default_five_hour_min: float,
    policy: SelectionPolicy,
    now: datetime,
    pinned_account_id: uuid.UUID | None = None,
    affinity_account_id: uuid.UUID | None = None,
    coding_agent: str | None = None,
    allowed_account_ids: Collection[uuid.UUID] | None = None,
) -> tuple[list[RankedCandidate], list[str], datetime | None]:
    """Filter inference account candidates and rank admitted accounts by ``policy``.

    When ``affinity_account_id`` is among the admitted candidates, it is placed first
    ahead of ``policy`` ordering to preserve soft CLI session continuity.
    """
    admitted: list[RankedCandidate] = []
    reasons: list[str] = []
    resumes: list[datetime] = []
    allow_set = set(allowed_account_ids or ())

    for cand in candidates:
        acct = cand.account
        if pinned_account_id is not None and acct.id != pinned_account_id:
            continue
        if acct.status in ("disabled", "needs_reauth"):
            reasons.append(f"{acct.name}: {acct.status}")
            continue
        if allow_set and pinned_account_id is None and acct.id not in allow_set:
            continue
        if (
            coding_agent is not None
            and cand.compatible_agents is not None
            and coding_agent not in cand.compatible_agents
        ):
            reasons.append(f"{acct.name}: credentials incompatible with coding_agent {coding_agent}")
            continue
        if acct.cooldown_until is not None and acct.cooldown_until > now:
            reasons.append(f"{acct.name}: cooldown until {acct.cooldown_until.isoformat()}")
            resumes.append(acct.cooldown_until)
            continue

        d_tok, w_tok, d_req = cand.usage
        d_cost, w_cost = cand.cost_usage
        local_headrooms: list[float] = []

        if acct.daily_request_limit is not None and acct.daily_request_limit > 0:
            if d_req >= acct.daily_request_limit:
                reasons.append(f"{acct.name}: daily request cap {acct.daily_request_limit} reached")
                resumes.append(_next_day_utc(now))
                continue

        if cand.provider_kind == "metered_api":
            if acct.daily_budget_usd is not None and acct.daily_budget_usd > 0:
                if d_cost >= acct.daily_budget_usd:
                    reasons.append(
                        f"{acct.name}: daily budget ${acct.daily_budget_usd:.2f} reached (${d_cost:.4f})"
                    )
                    resumes.append(_next_day_utc(now))
                    continue
                local_headrooms.append(1.0 - d_cost / acct.daily_budget_usd)
            if acct.weekly_budget_usd is not None and acct.weekly_budget_usd > 0:
                if w_cost >= acct.weekly_budget_usd:
                    reasons.append(
                        f"{acct.name}: weekly budget ${acct.weekly_budget_usd:.2f} reached (${w_cost:.4f})"
                    )
                    resumes.append(_next_week_utc(now))
                    continue
                local_headrooms.append(1.0 - w_cost / acct.weekly_budget_usd)
            headroom = min(local_headrooms) if local_headrooms else 1.0
            earliest_reset_h: float | None = None
        else:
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

            w_min = acct.weekly_min if acct.weekly_min is not None else default_weekly_min
            h_min = acct.five_hour_min if acct.five_hour_min is not None else default_five_hour_min
            if cand.readings is None:
                headroom = 0.5
                earliest_reset_h = None
            else:
                st = evaluate(acct.provider_id, cand.readings, w_min, h_min)
                if not st.ok:
                    reasons.append(f"{acct.name}: {st.reason}")
                    if st.resume_after is not None:
                        resumes.append(st.resume_after)
                    continue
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

        if cand.active_leases >= acct.max_concurrent:
            reasons.append(f"{acct.name}: at max_concurrent ({acct.max_concurrent})")
            continue

        if policy == "earliest_reset_balanced":
            urgency = (
                (1.0 + 6.0 / max(earliest_reset_h, 0.25))
                if (earliest_reset_h is not None and earliest_reset_h <= 24.0)
                else 1.0
            )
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

    if affinity_account_id is not None:
        for idx, cand in enumerate(admitted):
            if cand.account.id == affinity_account_id:
                if idx > 0:
                    admitted.insert(0, admitted.pop(idx))
                break

    earliest_resume = min(resumes) if resumes else None
    return admitted, reasons, earliest_resume
