"""Quota readings and threshold evaluation (spec §7)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol


class QuotaProbeError(Exception):
    pass


QuotaWindow = Literal["5h", "weekly", "1h_core", "1h_graphql"]


@dataclass(frozen=True)
class QuotaReading:
    provider: str
    window: QuotaWindow
    remaining: float
    reset_at: datetime | None


@dataclass
class QuotaStatus:
    provider: str
    ok: bool
    readings: list[QuotaReading]
    reason: str | None
    resume_after: datetime | None


class QuotaProbe(Protocol):
    provider: str

    def probe(self) -> list[QuotaReading]: ...


def evaluate(provider: str, readings: list[QuotaReading], weekly_min: float, five_hour_min: float) -> QuotaStatus:
    windows = {r.window: r for r in readings}
    missing = {"5h", "weekly"} - set(windows)
    if missing:
        return QuotaStatus(provider, False, readings, f"missing windows: {sorted(missing)}", None)
    failing = [r for r in readings if r.remaining < (weekly_min if r.window == "weekly" else five_hour_min)]
    if not failing:
        return QuotaStatus(provider, True, readings, None, None)
    reason = ", ".join(f"{r.window} remaining {r.remaining:.1%}" for r in failing)
    resets = [r.reset_at for r in failing]
    resume = max(resets) if all(resets) else None
    return QuotaStatus(provider, False, readings, reason, resume)


def evaluate_provider_quota(
    provider: str,
    readings: list[QuotaReading],
    weekly_min: float,
    five_hour_min: float,
    github_min: float = 0.05,
) -> QuotaStatus:
    if provider == "github":
        windows = {r.window: r for r in readings}
        if "1h_core" not in windows:
            return QuotaStatus(provider, False, readings, "missing windows: ['1h_core']", None)
        failing = [r for r in readings if r.window in ("1h_core", "1h_graphql") and r.remaining < github_min]
        if not failing:
            return QuotaStatus(provider, True, readings, None, None)
        reason = ", ".join(f"{r.window} remaining {r.remaining:.1%}" for r in failing)
        resets = [r.reset_at for r in failing]
        resume = max(resets) if all(resets) else None
        return QuotaStatus(provider, False, readings, reason, resume)
    return evaluate(provider, readings, weekly_min, five_hour_min)
