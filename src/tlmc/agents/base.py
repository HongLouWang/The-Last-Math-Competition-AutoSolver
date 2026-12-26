"""Agent runner protocol shared by ZCode, agy and the fake runner."""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from tlmc.isolation import IsolationSpec

_SHORT_TTL_LIMIT_S = 1800
_TTL_DURATION_RE = re.compile(
    r"^(\d+(?:\.\d+)?)\s*(s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days)?$",
    re.IGNORECASE,
)

_W30M_KEY_GROUPS: tuple[tuple[str, ...], ...] = (
    ("cache_write_30m_tokens", "cacheWrite30mTokens", "write_30m", "write30m"),
    ("ephemeral_30m_input_tokens", "ephemeral30mInputTokens"),
    ("ephemeral_5m_input_tokens", "ephemeral5mInputTokens"),
)
_W12H_KEY_GROUPS: tuple[tuple[str, ...], ...] = (
    ("cache_write_12h_tokens", "cacheWrite12hTokens", "write_12h", "write12h"),
    ("ephemeral_12h_input_tokens", "ephemeral12hInputTokens"),
    ("ephemeral_1h_input_tokens", "ephemeral1hInputTokens"),
)
_WTOTAL_KEYS: tuple[str, ...] = (
    "cache_creation_input_tokens",
    "cacheCreationInputTokens",
    "cache_write_tokens",
    "cacheWriteTokens",
)
_CACHE_WTOTAL_KEYS: tuple[str, ...] = (
    "write",
    "creation",
    "write_tokens",
    "writeTokens",
    "creation_tokens",
    "creationTokens",
)
_DETAILS_KEYS: tuple[str, ...] = (
    "input_tokens_details",
    "prompt_tokens_details",
    "inputTokensDetails",
    "promptTokensDetails",
    "cache_creation_details",
    "cacheCreationDetails",
)
_TTL_KEYS: tuple[str, ...] = ("ttl", "cache_ttl", "cacheTtl", "ttl_seconds", "ttlSeconds")
_TTL_COUNT_KEYS: tuple[str, ...] = (
    "tokens",
    "input_tokens",
    "inputTokens",
    "write_tokens",
    "writeTokens",
    "count",
)


class FailureKind(StrEnum):
    quota = "quota"
    rate_limit = "rate_limit"
    timeout = "timeout"
    interrupted = "interrupted"
    crash = "crash"


@dataclass
class AgentRequest:
    role: str
    prompt: str
    cwd: Path
    timeout_s: float
    resume_session: str | None = None
    cancel: threading.Event | None = None
    log_dir: Path | None = None
    env_overrides: dict[str, str] | None = None
    isolation: IsolationSpec | None = None


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_hit_tokens: int | None = None
    cache_miss_tokens: int | None = None
    cache_write_30m_tokens: int | None = None
    cache_write_12h_tokens: int | None = None


@dataclass(frozen=True)
class ModelPricing:
    """Six-rate per-1M-token USD pricing for a (provider, model) pair.

    Explicit ``0.0`` means ``$0.00 / 1M tokens`` (free); fallback resolution
    applies only when a rate field is ``None``.
    """

    input_per_1m_usd: float | None = None
    output_per_1m_usd: float | None = None
    cache_hit_per_1m_usd: float | None = None
    cache_miss_per_1m_usd: float | None = None
    cache_write_30m_per_1m_usd: float | None = None
    cache_write_12h_per_1m_usd: float | None = None


def compute_model_cost_usd(pricing: ModelPricing | None, usage: TokenUsage) -> float:
    """Compute exact USD cost for a TokenUsage under 6-rate ModelPricing."""
    if pricing is None:
        return 0.0
    p_in = pricing.input_per_1m_usd
    p_out = pricing.output_per_1m_usd
    p_hit = pricing.cache_hit_per_1m_usd
    p_miss = pricing.cache_miss_per_1m_usd
    p_w30m = pricing.cache_write_30m_per_1m_usd
    p_w12h = pricing.cache_write_12h_per_1m_usd
    if all(r is None for r in (p_in, p_out, p_hit, p_miss, p_w30m, p_w12h)):
        return 0.0

    eff_in = p_in if p_in is not None else 0.0
    eff_out = p_out if p_out is not None else 0.0
    eff_miss = p_miss if p_miss is not None else eff_in
    eff_hit = p_hit if p_hit is not None else eff_miss
    eff_w12h = p_w12h if p_w12h is not None else eff_miss
    eff_w30m = p_w30m if p_w30m is not None else eff_w12h

    has_cache_breakdown = any(
        v is not None
        for v in (
            usage.cache_hit_tokens,
            usage.cache_miss_tokens,
            usage.cache_write_30m_tokens,
            usage.cache_write_12h_tokens,
        )
    )
    t_out = max(0, usage.output_tokens or 0)
    if has_cache_breakdown:
        t_miss = max(0, usage.cache_miss_tokens or 0)
        t_hit = max(0, usage.cache_hit_tokens or 0)
        t_w30m = max(0, usage.cache_write_30m_tokens or 0)
        t_w12h = max(0, usage.cache_write_12h_tokens or 0)
        cost = (
            t_miss * eff_miss
            + t_hit * eff_hit
            + t_w30m * eff_w30m
            + t_w12h * eff_w12h
            + t_out * eff_out
        ) / 1_000_000.0
    else:
        t_in = max(0, usage.input_tokens or 0)
        cost = (t_in * eff_in + t_out * eff_out) / 1_000_000.0
    return max(0.0, cost)


def _first_int(obj: dict, keys: tuple[str, ...]) -> int | None:
    for key in keys:
        val = obj.get(key)
        if val is not None and not isinstance(val, bool):
            return int(val)
    return None


def _parse_ttl_seconds(raw: object) -> int | None:
    """Parse a cache TTL value (numeric seconds or duration string) into seconds."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return int(raw) if raw >= 0 else None
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return None
        match = _TTL_DURATION_RE.match(s)
        if not match:
            return None
        value = float(match.group(1))
        unit = (match.group(2) or "s").lower()
        if unit.startswith("m"):
            mult = 60
        elif unit.startswith("h"):
            mult = 3600
        elif unit.startswith("d"):
            mult = 86400
        else:
            mult = 1
        return int(value * mult)
    return None


def _extract_ttl_entry(entry: dict) -> tuple[int, int, bool]:
    """Extract (w_30m, w_12h, matched) from a single TTL-tagged dict entry."""
    ttl_raw: object = None
    for key in _TTL_KEYS:
        if key in entry and entry[key] is not None:
            ttl_raw = entry[key]
            break
    ttl_s = _parse_ttl_seconds(ttl_raw)
    if ttl_s is None:
        return 0, 0, False
    count = _first_int(entry, _TTL_COUNT_KEYS)
    if count is None:
        return 0, 0, False
    if ttl_s <= _SHORT_TTL_LIMIT_S:
        return count, 0, True
    return 0, count, True


def _extract_explicit_writes(container: object) -> tuple[int, int, bool]:
    """Extract explicit (w_30m, w_12h, found) from a dict or list of TTL-tagged entries."""
    w30m = 0
    w12h = 0
    found = False
    if isinstance(container, list):
        for item in container:
            if isinstance(item, dict):
                e30, e12, ok = _extract_ttl_entry(item)
                if ok:
                    w30m += e30
                    w12h += e12
                    found = True
        return w30m, w12h, found
    if not isinstance(container, dict):
        return 0, 0, False

    e30, e12, ok = _extract_ttl_entry(container)
    if ok:
        w30m += e30
        w12h += e12
        found = True

    for group in _W30M_KEY_GROUPS:
        val = _first_int(container, group)
        if val is not None:
            w30m += val
            found = True
    for group in _W12H_KEY_GROUPS:
        val = _first_int(container, group)
        if val is not None:
            w12h += val
            found = True
    return w30m, w12h, found


def _extract_cache_writes(usage: dict) -> tuple[int, int, bool]:
    """Extract (w_30m, w_12h, has_write_info) with default-to-12h reconciliation."""
    w30m = 0
    w12h = 0
    has_write = False

    containers: list[object] = [usage]
    for key in ("cache", "cache_creation", "cacheCreation", *_DETAILS_KEYS):
        sub = usage.get(key)
        if isinstance(sub, (dict, list)):
            containers.append(sub)

    for container in containers:
        c30, c12, found = _extract_explicit_writes(container)
        if found:
            w30m += c30
            w12h += c12
            has_write = True

    w_total = _first_int(usage, _WTOTAL_KEYS)
    if w_total is None:
        cache_obj = usage.get("cache")
        if isinstance(cache_obj, dict):
            w_total = _first_int(cache_obj, _CACHE_WTOTAL_KEYS)
    if w_total is None:
        for details_key in _DETAILS_KEYS:
            details = usage.get(details_key)
            if isinstance(details, dict):
                w_total = _first_int(details, _WTOTAL_KEYS + _CACHE_WTOTAL_KEYS)
                if w_total is not None:
                    break

    if w_total is not None:
        has_write = True
        if w_total > w30m + w12h:
            w12h += w_total - (w30m + w12h)

    return w30m, w12h, has_write


def parse_usage_tokens(usage: dict | None, *, input_includes_cache: bool | None = None) -> TokenUsage:
    """Normalize provider usage dicts into 6-bucket TokenUsage counts."""
    if not isinstance(usage, dict):
        return TokenUsage()

    tin = _first_int(usage, ("input_tokens", "inputTokens", "input", "prompt_tokens", "promptTokens"))
    tout = _first_int(usage, ("output_tokens", "outputTokens", "output", "completion_tokens", "completionTokens"))
    total = _first_int(usage, ("total_tokens", "totalTokens", "total"))

    w30m, w12h, has_write = _extract_cache_writes(usage)
    w_sum = w30m + w12h

    explicit_hit = _first_int(usage, ("cache_hit_tokens", "cacheHitTokens"))
    explicit_miss = _first_int(usage, ("cache_miss_tokens", "cacheMissTokens"))
    if explicit_hit is not None or explicit_miss is not None:
        hit = explicit_hit
        miss = explicit_miss
        if miss is None and hit is not None and tin is not None:
            miss = max(0, tin - hit - w_sum)
        if hit is None and miss is not None and tin is not None:
            hit = max(0, tin - miss - w_sum)
        return TokenUsage(tin, tout, hit, miss, w30m, w12h)

    anth_read = _first_int(usage, ("cache_read_input_tokens", "cacheReadInputTokens"))
    anth_write = _first_int(usage, ("cache_creation_input_tokens", "cacheCreationInputTokens"))

    cache_obj = usage.get("cache")
    c_read = _first_int(cache_obj, ("read", "hit", "read_tokens", "readTokens")) if isinstance(cache_obj, dict) else None

    raw_hit: int | None = anth_read if anth_read is not None else c_read
    if raw_hit is None:
        raw_hit = _first_int(
            usage,
            (
                "cache_read_tokens",
                "cacheReadTokens",
                "cached_input_tokens",
                "cachedInputTokens",
                "cached_tokens",
                "cachedTokens",
                "cached_content_token_count",
                "cachedContentTokenCount",
            ),
        )
    if raw_hit is None:
        for details_key in _DETAILS_KEYS:
            details = usage.get(details_key)
            if isinstance(details, dict):
                raw_hit = _first_int(details, ("cached_tokens", "cachedTokens", "cache_read_tokens", "cacheReadTokens"))
                if raw_hit is not None:
                    break

    if raw_hit is not None or has_write:
        hit = raw_hit or 0
        cache_non_miss = hit + w_sum
        is_anth_style = anth_read is not None or anth_write is not None
        if input_includes_cache is False:
            miss = tin if tin is not None else 0
            total_in = miss + cache_non_miss
            return TokenUsage(total_in, tout, hit, miss, w30m, w12h)
        if input_includes_cache is True:
            miss = max(0, tin - cache_non_miss) if tin is not None else None
            return TokenUsage(tin, tout, hit, miss, w30m, w12h)
        # Auto-detect whether `tin` already includes cache hits + cache writes
        if is_anth_style:
            miss = tin if tin is not None else 0
            total_in = miss + cache_non_miss
            return TokenUsage(total_in, tout, hit, miss, w30m, w12h)
        if tin is None:
            total_in = cache_non_miss if cache_non_miss > 0 else None
            return TokenUsage(total_in, tout, hit, None, w30m, w12h)
        if tin < cache_non_miss or (
            total is not None
            and tout is not None
            and cache_non_miss > 0
            and total >= tin + tout + cache_non_miss
        ):
            miss = tin
            total_in = tin + cache_non_miss
            return TokenUsage(total_in, tout, hit, miss, w30m, w12h)
        miss = max(0, tin - cache_non_miss)
        return TokenUsage(tin, tout, hit, miss, w30m, w12h)

    return TokenUsage(tin, tout, None, None, None, None)


class TokenUsageAccumulator:
    """Accumulates token and cache usage across multi-step / multi-turn agent streams."""

    def __init__(self) -> None:
        self._tin = 0
        self._tout = 0
        self._chit = 0
        self._cmiss = 0
        self._cw30m = 0
        self._cw12h = 0
        self._fallback_miss = 0
        self._has_usage = False
        self._has_cache = False

    def add(self, usage: dict | None, *, input_includes_cache: bool | None = None) -> bool:
        parsed = parse_usage_tokens(usage, input_includes_cache=input_includes_cache)
        if (
            parsed.input_tokens is None
            and parsed.output_tokens is None
            and parsed.cache_hit_tokens is None
            and parsed.cache_miss_tokens is None
            and parsed.cache_write_30m_tokens is None
            and parsed.cache_write_12h_tokens is None
        ):
            return False
        if parsed.input_tokens is not None or parsed.output_tokens is not None:
            self._has_usage = True
            self._tin += parsed.input_tokens or 0
            self._tout += parsed.output_tokens or 0
        if (
            parsed.cache_hit_tokens is not None
            or parsed.cache_miss_tokens is not None
            or parsed.cache_write_30m_tokens is not None
            or parsed.cache_write_12h_tokens is not None
        ):
            self._has_cache = True
            self._chit += parsed.cache_hit_tokens or 0
            self._cmiss += parsed.cache_miss_tokens or 0
            self._cw30m += parsed.cache_write_30m_tokens or 0
            self._cw12h += parsed.cache_write_12h_tokens or 0
        elif parsed.input_tokens is not None:
            self._fallback_miss += parsed.input_tokens
        return True

    def result(self) -> TokenUsage:
        return TokenUsage(
            input_tokens=self._tin if self._has_usage else None,
            output_tokens=self._tout if self._has_usage else None,
            cache_hit_tokens=self._chit if self._has_cache else None,
            cache_miss_tokens=(self._cmiss + self._fallback_miss) if self._has_cache else None,
            cache_write_30m_tokens=self._cw30m if self._has_cache else None,
            cache_write_12h_tokens=self._cw12h if self._has_cache else None,
        )


@dataclass
class AgentResult:
    agent: str
    command: list[str]
    exit_code: int
    session_id: str | None
    failure: FailureKind | None
    failure_code: str | None
    reset_at: datetime | None
    output_text: str
    started_at: datetime
    ended_at: datetime
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_hit_tokens: int | None = None
    cache_miss_tokens: int | None = None
    cache_write_30m_tokens: int | None = None
    cache_write_12h_tokens: int | None = None

    @property
    def ok(self) -> bool:
        return self.failure is None


class AgentRunner(Protocol):
    name: str

    def run(self, req: AgentRequest) -> AgentResult: ...
