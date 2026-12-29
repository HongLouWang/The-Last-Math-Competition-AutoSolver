"""Control action `stats`: statistics page payload with a short Redis cache."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from tlmc.control.registry import ControlError, register
from tlmc.db.session import session_scope
from tlmc.stats import StatsParamError, StatsParams, compute_stats

CACHE_TTL_S = 60


class StatsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    range: Literal["all", "24h", "7d", "30d", "custom"] = "all"
    since: datetime | None = None
    until: datetime | None = None
    tz: str = Field(default="UTC", min_length=1, max_length=64)
    fresh: bool = False


def _cache_key(body: StatsBody) -> str:
    norm = json.dumps(
        {
            "range": body.range,
            "since": body.since.isoformat() if body.since else None,
            "until": body.until.isoformat() if body.until else None,
            "tz": body.tz,
        },
        sort_keys=True,
    )
    return "stats:" + hashlib.sha256(norm.encode("utf-8")).hexdigest()


@register("stats", "read", StatsBody)
def handle_stats(ctx: Any, body: StatsBody, _actor: str) -> dict[str, Any]:
    key = _cache_key(body)
    if not body.fresh:
        hit = ctx.redis_state.cache_get(key)
        if hit is not None:
            return {**hit, "cached": True}
    params = StatsParams(range=body.range, since=body.since, until=body.until, tz=body.tz)
    try:
        with session_scope(ctx.engine) as s:
            payload = compute_stats(s, params)
    except StatsParamError as exc:
        raise ControlError(400, exc.code, exc.detail) from exc
    # fresh=true skips the cache read but still refreshes the cached copy.
    ctx.redis_state.cache_set(key, payload, CACHE_TTL_S)
    return payload
