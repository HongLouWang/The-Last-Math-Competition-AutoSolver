"""Common ProviderAdapter protocol and token timestamp helpers."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from tlmc.accounts.models import AccountRecord, ProviderId, RefreshOutcome, RuntimeProviderOverlay
from tlmc.agents.spec import CodingAgentId
from tlmc.quota.base import QuotaReading


def jwt_exp_utc(token: str | None) -> datetime | None:
    """Decode an unverified JWT `exp` claim into a UTC datetime, or return `None`."""
    if not token or token.count(".") != 2:
        return None
    payload_b64 = token.split(".")[1]
    padded = payload_b64 + "=" * (-len(payload_b64) % 4)
    try:
        claims = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        exp = claims.get("exp")
        return datetime.fromtimestamp(float(exp), UTC) if exp is not None else None
    except Exception:  # noqa: BLE001
        return None


def parse_iso_utc(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


class ProviderAdapter(Protocol):
    provider: ProviderId

    def watched_files(self, home: Path) -> dict[str, Path]: ...
    def materialize(self, home: Path, creds: dict[str, Any]) -> dict[str, Path]: ...
    def extract_from_sandbox(self, home: Path, prior_creds: dict[str, Any]) -> dict[str, Any] | None: ...
    def build_env(self, home: Path | None, creds: dict[str, Any], base_env: dict[str, str]) -> dict[str, str]: ...
    def compatible_coding_agents(
        self,
        creds: dict[str, Any],
        metadata: dict[str, Any] | None = None,
    ) -> frozenset[CodingAgentId]: ...
    def build_runtime_overlay(
        self,
        creds: dict[str, Any],
        metadata: dict[str, Any] | None = None,
    ) -> RuntimeProviderOverlay | None: ...
    def infer_expiry(self, creds: dict[str, Any]) -> datetime | None: ...
    def infer_subject(self, creds: dict[str, Any]) -> str | None: ...
    def refresh_if_needed(
        self,
        account: AccountRecord,
        home: Path | None,
        creds: dict[str, Any],
        now: datetime,
        lead_s: int = 900,
        force: bool = False,
    ) -> RefreshOutcome: ...
    def probe_quota(self, account: AccountRecord, home: Path | None, creds: dict[str, Any]) -> list[QuotaReading]: ...
