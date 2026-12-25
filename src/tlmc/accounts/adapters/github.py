"""GitHub PAT / OAuth token adapter (in-memory only, zero disk token files)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from tlmc.accounts.models import AccountRecord, AuthRevokedError, ProviderId, RefreshOutcome
from tlmc.quota.base import QuotaProbeError, QuotaReading


def _parse_gh_expiration(header_val: str | None) -> datetime | None:
    if not header_val:
        return None
    text = header_val.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S UTC", "%Y-%m-%d %H:%M:%S %z"):
        try:
            dt = datetime.strptime(text, fmt)
            return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


class GitHubAdapter:
    provider: ProviderId = "github"

    def __init__(self, api_base_url: str = "https://api.github.com", client: httpx.Client | None = None):
        self._base = api_base_url.rstrip("/")
        self._client = client or httpx.Client(timeout=20)

    def watched_files(self, home: Path) -> dict[str, Path]:
        return {}

    def materialize(self, home: Path, creds: dict[str, Any]) -> dict[str, Path]:
        return {}

    def extract_from_sandbox(self, home: Path, prior_creds: dict[str, Any]) -> dict[str, Any] | None:
        return None

    def compatible_coding_agents(self, creds: dict[str, Any], metadata: dict[str, Any] | None = None):
        return frozenset()

    def build_runtime_overlay(self, creds: dict[str, Any], metadata: dict[str, Any] | None = None):
        return None

    def build_env(self, home: Path | None, creds: dict[str, Any], base_env: dict[str, str]) -> dict[str, str]:
        env = dict(base_env)
        if creds.get("token"):
            env["GH_TOKEN"] = str(creds["token"])
        return env

    def infer_expiry(self, creds: dict[str, Any]) -> datetime | None:
        return _parse_gh_expiration(creds.get("token_expiration"))

    def infer_subject(self, creds: dict[str, Any]) -> str | None:
        return creds.get("github_id")

    def _fetch_rate_limit(self, token: str) -> httpx.Response:
        resp = self._client.get(
            f"{self._base}/rate_limit",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        if resp.status_code == 401:
            raise AuthRevokedError("GitHub token rejected with HTTP 401")
        resp.raise_for_status()
        return resp

    def refresh_if_needed(
        self,
        account: AccountRecord,
        home: Path | None,
        creds: dict[str, Any],
        now: datetime,
        lead_s: int = 900,
        force: bool = False,
    ) -> RefreshOutcome:
        if not force and account.last_refreshed_at is not None:
            return RefreshOutcome(False, creds, self.infer_expiry(creds), self.infer_subject(creds))
        token = str(creds.get("token") or "").strip()
        if not token:
            raise AuthRevokedError("GitHub account missing token")
        resp = self._fetch_rate_limit(token)
        exp_hdr = resp.headers.get("github-authentication-token-expiration")
        exp = _parse_gh_expiration(exp_hdr)
        updated = {**creds, "token_expiration": exp_hdr} if exp_hdr and exp_hdr != creds.get("token_expiration") else creds
        return RefreshOutcome(updated != creds, updated, exp, self.infer_subject(updated))

    def probe_quota(self, account: AccountRecord, home: Path | None, creds: dict[str, Any]) -> list[QuotaReading]:
        token = str(creds.get("token") or "").strip()
        if not token:
            raise QuotaProbeError("GitHub account missing token")
        try:
            resp = self._fetch_rate_limit(token)
            resources = resp.json()["resources"]
            out: list[QuotaReading] = []
            for key, win in (("core", "1h_core"), ("graphql", "1h_graphql")):
                b = resources.get(key)
                if not isinstance(b, dict) or not b.get("limit"):
                    continue
                rem = max(0.0, min(1.0, float(b["remaining"]) / float(b["limit"])))
                rst = datetime.fromtimestamp(float(b["reset"]), UTC) if b.get("reset") else None
                out.append(QuotaReading("github", win, rem, rst))
            return out
        except AuthRevokedError:
            raise
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            raise QuotaProbeError(f"GitHub rate_limit probe failed: {type(exc).__name__}") from exc
