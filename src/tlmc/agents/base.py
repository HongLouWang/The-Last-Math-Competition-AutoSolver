"""Agent runner protocol shared by ZCode, agy and the fake runner."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from tlmc.isolation import IsolationSpec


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


def _first_int(obj: dict, keys: tuple[str, ...]) -> int | None:
    for key in keys:
        val = obj.get(key)
        if val is not None and not isinstance(val, bool):
            return int(val)
    return None


def parse_usage_tokens(usage: dict | None, *, input_includes_cache: bool | None = None) -> TokenUsage:
    """Normalize provider usage dicts into (input, output, cache_hit, cache_miss) token counts."""
    if not isinstance(usage, dict):
        return TokenUsage()

    tin = _first_int(usage, ("input_tokens", "inputTokens", "input", "prompt_tokens", "promptTokens"))
    tout = _first_int(usage, ("output_tokens", "outputTokens", "output", "completion_tokens", "completionTokens"))
    total = _first_int(usage, ("total_tokens", "totalTokens", "total"))

    explicit_hit = _first_int(usage, ("cache_hit_tokens", "cacheHitTokens"))
    explicit_miss = _first_int(usage, ("cache_miss_tokens", "cacheMissTokens"))
    if explicit_hit is not None or explicit_miss is not None:
        hit = explicit_hit
        miss = explicit_miss
        if miss is None and hit is not None and tin is not None:
            miss = max(0, tin - hit)
        if hit is None and miss is not None and tin is not None:
            hit = max(0, tin - miss)
        return TokenUsage(tin, tout, hit, miss)

    anth_read = _first_int(usage, ("cache_read_input_tokens", "cacheReadInputTokens"))
    anth_write = _first_int(usage, ("cache_creation_input_tokens", "cacheCreationInputTokens"))
    if anth_read is not None or anth_write is not None:
        hit = anth_read or 0
        if input_includes_cache is True:
            miss = max(0, tin - hit) if tin is not None else None
        else:
            miss = (tin or 0) + (anth_write or 0)
        return TokenUsage(tin, tout, hit, miss)

    cache_obj = usage.get("cache")
    if isinstance(cache_obj, dict):
        c_read = _first_int(cache_obj, ("read", "hit", "read_tokens", "readTokens"))
        c_write = _first_int(cache_obj, ("write", "creation", "write_tokens", "writeTokens"))
        if c_read is not None or c_write is not None:
            hit = c_read or 0
            write = c_write or 0
            if input_includes_cache is True:
                miss = max(0, tin - hit) if tin is not None else None
            elif input_includes_cache is False:
                miss = (tin or 0) + write
            elif tin is None:
                miss = write if c_write is not None else None
            elif tin < hit or (
                total is not None
                and tout is not None
                and (hit > 0 or write > 0)
                and total >= tin + tout + hit + write
            ):
                miss = tin + write
            else:
                miss = max(0, tin - hit)
            return TokenUsage(tin, tout, hit, miss)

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
        for details_key in ("input_tokens_details", "prompt_tokens_details", "inputTokensDetails", "promptTokensDetails"):
            details = usage.get(details_key)
            if isinstance(details, dict):
                raw_hit = _first_int(details, ("cached_tokens", "cachedTokens", "cache_read_tokens", "cacheReadTokens"))
                if raw_hit is not None:
                    break

    if raw_hit is not None:
        hit = raw_hit
        if input_includes_cache is False or (input_includes_cache is None and tin is not None and tin < hit):
            miss = tin
            total_in = (tin + hit) if tin is not None else hit
            return TokenUsage(total_in, tout, hit, miss)
        miss = max(0, tin - hit) if tin is not None else None
        return TokenUsage(tin, tout, hit, miss)

    return TokenUsage(tin, tout, None, None)


class TokenUsageAccumulator:
    """Accumulates token and cache usage across multi-step / multi-turn agent streams."""

    def __init__(self) -> None:
        self._tin = 0
        self._tout = 0
        self._chit = 0
        self._cmiss = 0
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
        ):
            return False
        if parsed.input_tokens is not None or parsed.output_tokens is not None:
            self._has_usage = True
            self._tin += parsed.input_tokens or 0
            self._tout += parsed.output_tokens or 0
        if parsed.cache_hit_tokens is not None or parsed.cache_miss_tokens is not None:
            self._has_cache = True
            self._chit += parsed.cache_hit_tokens or 0
            self._cmiss += parsed.cache_miss_tokens or 0
        elif parsed.input_tokens is not None:
            self._fallback_miss += parsed.input_tokens
        return True

    def result(self) -> TokenUsage:
        return TokenUsage(
            input_tokens=self._tin if self._has_usage else None,
            output_tokens=self._tout if self._has_usage else None,
            cache_hit_tokens=self._chit if self._has_cache else None,
            cache_miss_tokens=(self._cmiss + self._fallback_miss) if self._has_cache else None,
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

    @property
    def ok(self) -> bool:
        return self.failure is None


class AgentRunner(Protocol):
    name: str

    def run(self, req: AgentRequest) -> AgentResult: ...
