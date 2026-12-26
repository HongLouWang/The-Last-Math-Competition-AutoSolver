"""Core DTOs and exceptions for the Account Manager."""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from tlmc.agents.base import ModelPricing
from tlmc.agents.spec import (
    CodingAgentId,
    normalize_legacy_account_provider,
)

ProviderId = str
ProviderKind = Literal["subscription", "metered_api"]
AuthMethod = Literal["cli_oauth", "coding_plan_key", "api_key"]
AccountRole = Literal["triage", "prover", "reviewer", "rework"]
AccountStatus = Literal["active", "cooldown", "needs_reauth", "disabled"]
RuntimeProtocol = Literal["openai_chat", "openai_responses", "anthropic_messages", "gemini"]

ALL_ROLES: tuple[AccountRole, ...] = ("triage", "prover", "reviewer", "rework")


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
    """In-memory snapshot of a ``tlmc.accounts`` inference credential record."""

    id: uuid.UUID
    name: str
    provider_id: str
    auth_method: AuthMethod
    region: str | None
    subject: str | None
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
    daily_budget_usd: float | None
    weekly_budget_usd: float | None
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

    @property
    def provider(self) -> str:
        """Alias for ``provider_id`` used by sandbox and adapter helpers."""
        return self.provider_id


@dataclass
class RefreshOutcome:
    refreshed: bool
    credentials: dict[str, Any]
    token_expires_at: datetime | None
    subject: str | None = None


@dataclass
class BundleAccountEntry:
    """Portable inference account entry for onboarding and encrypted bundle I/O."""

    name: str
    provider_id: str
    auth_method: AuthMethod
    region: str | None = None
    subject: str | None = None
    priority: int = 100
    max_concurrent: int = 2
    weekly_min: float | None = None
    five_hour_min: float | None = None
    daily_token_limit: int | None = None
    weekly_token_limit: int | None = None
    daily_budget_usd: float | None = None
    weekly_budget_usd: float | None = None
    daily_request_limit: int | None = None
    metadata_json: dict[str, Any] = field(default_factory=dict)
    credentials: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BundleAccountEntry:
        norm = dict(data)
        if "provider_id" not in norm and isinstance(norm.get("provider"), str):
            norm["provider_id"] = normalize_legacy_account_provider(norm.pop("provider"))
        elif isinstance(norm.get("provider_id"), str):
            norm["provider_id"] = normalize_legacy_account_provider(norm["provider_id"])
        norm.pop("roles", None)
        if "auth_method" not in norm:
            meta = norm.get("metadata_json") if isinstance(norm.get("metadata_json"), dict) else {}
            if norm.get("provider_id") in ("zai_sub", "minimax_sub") and meta.get("auth_mode") == "api_key":
                norm["auth_method"] = "coding_plan_key"
            elif norm.get("provider_id") in ("agy", "claude_sub", "codex_sub", "zai_sub", "minimax_sub"):
                norm["auth_method"] = "cli_oauth"
            else:
                norm["auth_method"] = "api_key"
        return cls(**norm)


@dataclass
class AccountLease:
    """Active inference account lease acquired from :class:`AccountPool`."""

    lease_id: str
    account: AccountRecord
    provider_id: str
    provider_kind: ProviderKind
    coding_agent: CodingAgentId
    agent_profile: str
    model: str
    thinking_effort: str | None
    sandbox_home: Path | None
    env_overrides: dict[str, str]
    credentials: dict[str, Any]
    resume_session: str | None = None
    model_pricing: ModelPricing | None = None
    runtime_overlay: RuntimeProviderOverlay | None = None

    @property
    def provider(self) -> str:
        """Alias for ``provider_id``."""
        return self.provider_id
