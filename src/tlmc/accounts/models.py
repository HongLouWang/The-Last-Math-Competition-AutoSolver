"""Core DTOs and exceptions for the Account Manager."""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

ProviderId = Literal["zcode", "agy", "codex", "opencode", "mcode", "claudecode", "github"]
AccountRole = Literal["triage", "prover", "reviewer", "sync", "submit"]
AccountStatus = Literal["active", "cooldown", "needs_reauth", "disabled"]

AGENT_PROVIDERS: tuple[ProviderId, ...] = ("zcode", "agy", "codex", "opencode", "mcode", "claudecode")
ALL_PROVIDERS: tuple[ProviderId, ...] = (*AGENT_PROVIDERS, "github")
ALL_ROLES: tuple[AccountRole, ...] = ("triage", "prover", "reviewer", "sync", "submit")


class CredentialDecryptionError(Exception):
    """Raised when an encrypted credential envelope or bundle cannot be authenticated/decrypted."""


class AuthRevokedError(Exception):
    """Raised when a refresh token or PAT is permanently rejected (401 / invalid_grant)."""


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
        return cls(**data)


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
