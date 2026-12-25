"""Cached quota gate. Unknown quota (probe failure without a known block) is allowed and logged;
an actual exhaustion is then caught by the agent runner and turns into PAUSED_QUOTA."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime

from sqlalchemy import Engine

from tlmc.config import QuotaRole, Settings
from tlmc.db.models import QuotaSnapshot
from tlmc.db.session import session_scope
from tlmc.quota.base import QuotaProbe, QuotaProbeError, QuotaReading, QuotaStatus, evaluate
from tlmc.redis_state import RedisState

log = logging.getLogger(__name__)


def _dump(rs: list[QuotaReading]) -> dict:
    return {"readings": [{"provider": r.provider, "window": r.window, "remaining": r.remaining,
                          "reset_at": r.reset_at.isoformat() if r.reset_at else None} for r in rs]}


def _load(d: dict) -> list[QuotaReading]:
    return [QuotaReading(x["provider"], x["window"], x["remaining"],
                         datetime.fromisoformat(x["reset_at"]) if x["reset_at"] else None) for x in d["readings"]]


class QuotaGate:
    def __init__(self, probes: dict[str, QuotaProbe], settings_fn: Callable[[], Settings],
                 redis_state: RedisState, engine: Engine | None):
        self._probes = probes
        self._settings_fn = settings_fn
        self._rs = redis_state
        self._engine = engine

    def invalidate(self, provider: str) -> None:
        self._rs.r.delete(f"tlmc:cache:quota:{provider}")

    def check(self, provider: str, role: QuotaRole | None = None) -> QuotaStatus:
        if provider not in self._probes:
            return QuotaStatus(provider, True, [], None, None)
        cfg = self._settings_fn().quota
        cached = self._rs.cache_get(f"quota:{provider}")
        if cached is not None:
            readings = _load(cached)
        else:
            try:
                readings = self._probes[provider].probe()
            except QuotaProbeError as exc:
                log.warning("quota probe failed for %s: %s", provider, exc)
                return QuotaStatus(provider, True, [], f"unknown: {exc}", None)
            self._rs.cache_set(f"quota:{provider}", _dump(readings), cfg.cache_seconds)
            if self._engine is not None:
                with session_scope(self._engine) as s:
                    s.add_all(QuotaSnapshot(provider=r.provider, window=r.window,
                                            remaining_fraction=r.remaining, reset_at=r.reset_at) for r in readings)
        weekly_min, five_hour_min = cfg.thresholds_for(role)
        return evaluate(provider, readings, weekly_min, five_hour_min)
