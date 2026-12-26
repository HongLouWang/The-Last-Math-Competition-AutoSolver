"""Core DTOs and exceptions for the Account Manager."""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from tlmc.agents.spec import (
    AGENT_ACCOUNT_PROVIDERS,
    ALL_ACCOUNT_PROVIDERS,
    AccountProviderId,
    CodingAgentId,
    normalize_legacy_account_provider,
)

ProviderId = AccountProviderId
AccountRole = Literal["triage", "prover", "reviewer", "sync", "submit"]
AccountStatus = Literal["active", "cooldown", "needs_reauth", "disabled"]
RuntimeProtocol = Literal["openai_chat", "openai_responses", "anthropic_messages", "gemini"]

AGENT_PROVIDERS: tuple[str, ...] = AGENT_ACCOUNT_PROVIDERS
ALL_PROVIDERS: tuple[str, ...] = ALL_ACCOUNT_PROVIDERS
ALL_ROLES: tuple[AccountRole, ...] = ("triage", "prover", "reviewer", "sync", "submit")


class CredentialDecryptionError(Exception):
    """Raised when an encrypted credential envelope or bundle cannot be authenticated/decrypted."""


class AuthRevokedError(Exception):
    """Raised when a refresh token or PAT is permanently rejected (401 / invalid_grant)."""


@dataclass(frozen=True)
class RuntimeProviderOverlay:
    """Ephemeral per-invocation API provider settings materialized to 0600 temp files for open CLIs."""

    provider_id: str
    protocol: RuntimeProtocol
    base_url: str
    api_key: str
    headers: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class AccountRecord:
    id: uuid.UUID
    name: str
    provider: ProviderId
    subject: str | None
    roles: list[str]
    priority: int
    status: AccountStatus
    status_reason: str | None
    cooldown_until: datetime | None
    consecutive_rate_limits: int
    max_concurrent: int
    weekly_min: float | None
    five_hour_min: float | None
    daily_token_limit: int | None
    weekly_token_limit: int | None
    daily_request_limit: int | None
    encrypted_credentials: str
    credentials_sha256: str
    credentials_version: int
    token_expires_at: datetime | None
    last_refreshed_at: datetime | None
    last_quota_at: datetime | None
    last_used_at: datetime | None
    metadata_json: dict[str, Any] = field(default_factory=dict)
    created_at: datetime | None = None

    def supported_models(self) -> list[str]:
        raw = (self.metadata_json or {}).get("models")
        if not isinstance(raw, list):
            return []
        return [str(m).strip() for m in raw if isinstance(m, str) and m.strip()]

    def is_api_key_account(self) -> bool:
        if self.provider in ("openai_compat", "anthropic_compat", "gemini_api"):
            return True
        return (self.metadata_json or {}).get("auth_mode") == "api_key"

    def pricing(self) -> dict[str, float]:
        raw = (self.metadata_json or {}).get("pricing")
        if not isinstance(raw, dict):
            return {}
        out: dict[str, float] = {}
        for k in ("input_per_1m_usd", "output_per_1m_usd", "cache_hit_per_1m_usd", "cache_miss_per_1m_usd"):
            v = raw.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
                out[k] = float(v)
        return out

    def has_nonzero_pricing(self) -> bool:
        return any(v > 0 for v in self.pricing().values())

    def daily_budget_usd(self) -> float | None:
        v = (self.metadata_json or {}).get("daily_budget_usd")
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            return float(v)
        return None

    def weekly_budget_usd(self) -> float | None:
        v = (self.metadata_json or {}).get("weekly_budget_usd")
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            return float(v)
        return None

    def compute_cost_usd(
        self,
        input_tokens: int | None,
        output_tokens: int | None,
        cache_hit_tokens: int | None = None,
        cache_miss_tokens: int | None = None,
    ) -> float:
        p = self.pricing()
        if not p or not any(v > 0 for v in p.values()):
            return 0.0
        in_rate = p.get("input_per_1m_usd", 0.0)
        out_rate = p.get("output_per_1m_usd", 0.0)
        hit_rate = p.get("cache_hit_per_1m_usd")
        miss_rate = p.get("cache_miss_per_1m_usd")

        t_in = max(0, int(input_tokens or 0))
        t_out = max(0, int(output_tokens or 0))
        has_cache_usage = cache_hit_tokens is not None or cache_miss_tokens is not None
        has_cache_pricing = hit_rate is not None or miss_rate is not None

        if has_cache_usage and has_cache_pricing:
            t_hit = max(0, int(cache_hit_tokens or 0))
            t_miss = (
                max(0, int(cache_miss_tokens))
                if cache_miss_tokens is not None
                else max(0, t_in - t_hit)
            )
            eff_hit = hit_rate if hit_rate is not None else in_rate
            eff_miss = miss_rate if miss_rate is not None else in_rate
            total = t_hit * eff_hit + t_miss * eff_miss + t_out * out_rate
        else:
            eff_in = in_rate if in_rate > 0 or miss_rate is None else miss_rate
            total = t_in * eff_in + t_out * out_rate
        return total / 1_000_000.0


@dataclass
class RefreshOutcome:
    refreshed: bool
    credentials: dict[str, Any]
    token_expires_at: datetime | None
    subject: str | None = None


@dataclass
class BundleAccountEntry:
    name: str
    provider: ProviderId
    subject: str | None
    roles: list[str]
    priority: int
    max_concurrent: int
    weekly_min: float | None
    five_hour_min: float | None
    daily_token_limit: int | None
    weekly_token_limit: int | None
    daily_request_limit: int | None
    metadata_json: dict[str, Any]
    credentials: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BundleAccountEntry:
        norm = dict(data)
        if isinstance(norm.get("provider"), str):
            norm["provider"] = normalize_legacy_account_provider(norm["provider"])
        return cls(**norm)


@dataclass
class AccountLease:
    lease_id: str
    account: AccountRecord
    provider: ProviderId
    model: str | None
    reasoning_level: str | None
    effort: str | None
    sandbox_home: Path | None
    env_overrides: dict[str, str]
    credentials: dict[str, Any]
    coding_agent: CodingAgentId | None = None
    agent_profile: str | None = None
    thinking_effort: str | None = None
    runtime_overlay: RuntimeProviderOverlay | None = None

    def __post_init__(self) -> None:
        if self.thinking_effort is None:
            self.thinking_effort = self.effort if self.effort is not None else self.reasoning_level
        if self.effort is None and self.thinking_effort is not None:
            self.effort = self.thinking_effort
        if self.reasoning_level is None and self.thinking_effort is not None:
            self.reasoning_level = self.thinking_effort
