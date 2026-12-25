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
