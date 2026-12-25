"""Codex CLI (`codex_sub`) ChatGPT OAuth subscription-only account adapter."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from tlmc.accounts.adapters.base import jwt_exp_utc, parse_iso_utc
from tlmc.accounts.models import AccountRecord, AuthRevokedError, ProviderId, RefreshOutcome, RuntimeProviderOverlay
from tlmc.accounts.sandbox import atomic_write_0600
from tlmc.agents.spec import STRIPPED_SUBSCRIPTION_ENV_KEYS, CodingAgentId
from tlmc.quota.base import QuotaProbeError, QuotaReading

DEFAULT_OPENAI_ISSUER = "https://auth.openai.com"
DEFAULT_CODEX_CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"


class CodexAdapter:
    provider: ProviderId = "codex_sub"

    def __init__(
        self,
        wham_usage_url: str = "https://chatgpt.com/backend-api/wham/usage",
        client: httpx.Client | None = None,
    ):
        self._usage_url = wham_usage_url
        self._client = client or httpx.Client(timeout=20)

    def watched_files(self, home: Path) -> dict[str, Path]:
        return {"auth.json": home / ".codex" / "auth.json"}

    def materialize(self, home: Path, creds: dict[str, Any]) -> dict[str, Path]:
        files = self.watched_files(home)
        atomic_write_0600(files["auth.json"], json.dumps(creds.get("auth_json") or {}, indent=2) + "\n")
        (home / ".codex" / "sessions").mkdir(parents=True, exist_ok=True)
        (home / ".codex" / "log").mkdir(parents=True, exist_ok=True)
        return files

    def extract_from_sandbox(self, home: Path, prior_creds: dict[str, Any]) -> dict[str, Any] | None:
        auth_file = self.watched_files(home)["auth.json"]
        if not auth_file.is_file():
            return None
        try:
            auth_obj = json.loads(auth_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return {**prior_creds, "auth_json": auth_obj}

    def compatible_coding_agents(
        self,
        creds: dict[str, Any],
        metadata: dict[str, Any] | None = None,
    ) -> frozenset[CodingAgentId]:
        auth = creds.get("auth_json") or {}
        if not isinstance(auth, dict) or auth.get("auth_mode") in ("apikey", "api_key"):
            return frozenset()
        tokens = auth.get("tokens") or {}
        if isinstance(tokens, dict) and (tokens.get("access_token") or tokens.get("refresh_token")):
            return frozenset({"codex"})
        return frozenset()

    def build_runtime_overlay(
        self,
        creds: dict[str, Any],
        metadata: dict[str, Any] | None = None,
    ) -> RuntimeProviderOverlay | None:
        return None

    def build_env(self, home: Path | None, creds: dict[str, Any], base_env: dict[str, str]) -> dict[str, str]:
        env = dict(base_env)
        for key in STRIPPED_SUBSCRIPTION_ENV_KEYS:
            env.pop(key, None)
        if home is not None:
            env["CODEX_HOME"] = str(home / ".codex")
        return env

    def infer_expiry(self, creds: dict[str, Any]) -> datetime | None:
        auth = creds.get("auth_json") or {}
        if auth.get("auth_mode") in ("apikey", "api_key"):
            return None
        tokens = auth.get("tokens") or {}
        exp = jwt_exp_utc(tokens.get("access_token"))
        if exp is not None:
            return exp
        last = parse_iso_utc(auth.get("last_refresh"))
        return last + timedelta(minutes=50) if last else None

    def infer_subject(self, creds: dict[str, Any]) -> str | None:
        auth = creds.get("auth_json") or {}
        if auth.get("auth_mode") in ("apikey", "api_key"):
            return "openai-api-key-unsupported"
        tokens = auth.get("tokens") or {}
        return tokens.get("account_id") or tokens.get("login_owner_id")

    def refresh_if_needed(
        self,
        account: AccountRecord,
        home: Path | None,
        creds: dict[str, Any],
        now: datetime,
        lead_s: int = 900,
        force: bool = False,
    ) -> RefreshOutcome:
        auth = json.loads(json.dumps(creds.get("auth_json") or {}))
        if auth.get("auth_mode") in ("apikey", "api_key"):
            raise AuthRevokedError("Codex API key mode is unsupported; re-login with ChatGPT OAuth subscription")
        tokens = auth.get("tokens") or {}
        rt = tokens.get("refresh_token")
        if not rt:
            raise AuthRevokedError("Codex OAuth account has no refresh_token")
        exp = self.infer_expiry(creds)
        if not force and exp is not None and exp > now + timedelta(seconds=lead_s):
            return RefreshOutcome(False, creds, exp, self.infer_subject(creds))

        prov = tokens.get("oauth_provenance") or {}
        issuer = str(prov.get("issuer") or DEFAULT_OPENAI_ISSUER).rstrip("/")
        client_id = str(prov.get("client_id") or DEFAULT_CODEX_CLIENT_ID)
        resp = self._client.post(
            f"{issuer}/oauth/token",
            json={"grant_type": "refresh_token", "client_id": client_id, "refresh_token": rt},
            headers={"Content-Type": "application/json"},
        )
        if resp.status_code in (400, 401, 403):
            raise AuthRevokedError(f"Codex OAuth refresh rejected (HTTP {resp.status_code}): {resp.text[:200]}")
        resp.raise_for_status()
        body = resp.json()
        tokens["access_token"] = body["access_token"]
        if body.get("refresh_token"):
            tokens["refresh_token"] = body["refresh_token"]
        if body.get("id_token"):
            tokens["id_token"] = body["id_token"]
        auth["tokens"] = tokens
        auth["last_refresh"] = now.astimezone(UTC).isoformat().replace("+00:00", "Z")
        updated = {**creds, "auth_json": auth}
        if home is not None:
            self.materialize(home, updated)
        return RefreshOutcome(True, updated, self.infer_expiry(updated), self.infer_subject(updated))

    def probe_quota(self, account: AccountRecord, home: Path | None, creds: dict[str, Any]) -> list[QuotaReading]:
        auth = creds.get("auth_json") or {}
        if auth.get("auth_mode") in ("apikey", "api_key"):
            raise AuthRevokedError("Codex API key mode is unsupported; re-login with ChatGPT OAuth subscription")
        tokens = auth.get("tokens") or {}
        access = tokens.get("access_token")
        if not access:
            raise QuotaProbeError("Codex account missing access_token")
        headers = {"Authorization": f"Bearer {access}", "Accept": "application/json"}
        if tokens.get("account_id"):
            headers["ChatGPT-Account-Id"] = str(tokens["account_id"])
        try:
            resp = self._client.get(self._usage_url, headers=headers)
            if resp.status_code in (401, 403):
                raise AuthRevokedError(f"Codex usage rejected with HTTP {resp.status_code}")
            resp.raise_for_status()
            payload = resp.json()
            rl = payload.get("rate_limit") or {}
            now = datetime.now(UTC)
            out: list[QuotaReading] = []
            for key, win_name in (("primary_window", "5h"), ("secondary_window", "weekly")):
                win = rl.get(key)
                if not isinstance(win, dict):
                    continue
                used_pct = float(win.get("used_percent") or 0.0)
                rem = max(0.0, min(1.0, 1.0 - used_pct / 100.0))
                if win.get("reset_at") is not None:
                    reset_dt = datetime.fromtimestamp(float(win["reset_at"]), UTC)
                elif win.get("reset_after_seconds") is not None:
                    reset_dt = now + timedelta(seconds=float(win["reset_after_seconds"]))
                else:
                    reset_dt = None
                out.append(QuotaReading("codex_sub", win_name, rem, reset_dt))
            if not out:
                raise QuotaProbeError("Codex /wham/usage payload missing rate_limit windows")
            return out
        except AuthRevokedError:
            raise
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            raise QuotaProbeError(f"Codex quota probe failed: {type(exc).__name__}") from exc
