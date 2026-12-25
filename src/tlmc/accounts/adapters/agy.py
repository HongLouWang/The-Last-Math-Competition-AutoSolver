"""Antigravity CLI (`agy` / Gemini) account adapter."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from tlmc.accounts.adapters.base import parse_iso_utc
from tlmc.accounts.models import AccountRecord, AuthRevokedError, ProviderId, RefreshOutcome, RuntimeProviderOverlay
from tlmc.accounts.sandbox import atomic_write_0600
from tlmc.agents.spec import STRIPPED_SUBSCRIPTION_ENV_KEYS, CodingAgentId
from tlmc.proc import Runner, run_cmd
from tlmc.quota.base import QuotaProbeError, QuotaReading
from tlmc.quota.gemini import parse_agy_usage


class AgyAdapter:
    provider: ProviderId = "agy"

    def __init__(self, runner: Runner = run_cmd):
        self._run = runner

    def watched_files(self, home: Path) -> dict[str, Path]:
        return {
            "antigravity-oauth-token-unified": home / ".gemini" / "antigravity-cli" / "antigravity-oauth-token-unified"
        }

    def materialize(self, home: Path, creds: dict[str, Any]) -> dict[str, Path]:
        files = self.watched_files(home)
        atomic_write_0600(
            files["antigravity-oauth-token-unified"],
            json.dumps(creds["oauth_unified"], indent=2) + "\n",
        )
        session_marker = home / ".gemini" / "antigravity-cli" / "antigravity-oauth-token-unified-session"
        if not session_marker.is_file():
            atomic_write_0600(session_marker, "")
        if creds.get("settings_json") is not None:
            atomic_write_0600(
                home / ".gemini" / "antigravity-cli" / "settings.json",
                json.dumps(creds["settings_json"], indent=2) + "\n",
            )
        return files

    def extract_from_sandbox(self, home: Path, prior_creds: dict[str, Any]) -> dict[str, Any] | None:
        tok_file = self.watched_files(home)["antigravity-oauth-token-unified"]
        if not tok_file.is_file():
            return None
        try:
            oauth_obj = json.loads(tok_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return {**prior_creds, "oauth_unified": oauth_obj}

    def compatible_coding_agents(
        self,
        creds: dict[str, Any],
        metadata: dict[str, Any] | None = None,
    ) -> frozenset[CodingAgentId]:
        oauth = creds.get("oauth_unified")
        if isinstance(oauth, dict) and oauth.get("token"):
            return frozenset({"agy"})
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
            env["HOME"] = str(home)
            env["TLMC_AGY_HOME"] = str(home / ".gemini")
            env["TLMC_AGY_MANAGED"] = "1"
        return env

    def infer_expiry(self, creds: dict[str, Any]) -> datetime | None:
        tok = ((creds.get("oauth_unified") or {}).get("token") or {})
        return parse_iso_utc(tok.get("expiry"))

    def infer_subject(self, creds: dict[str, Any]) -> str | None:
        return (creds.get("oauth_unified") or {}).get("id_token_email")

    def refresh_if_needed(
        self,
        account: AccountRecord,
        home: Path | None,
        creds: dict[str, Any],
        now: datetime,
        lead_s: int = 900,
        force: bool = False,
    ) -> RefreshOutcome:
        exp = self.infer_expiry(creds)
        needs = force or exp is None or exp <= now + timedelta(seconds=lead_s)
        if not needs or home is None:
            return RefreshOutcome(False, creds, exp, self.infer_subject(creds))
        self.materialize(home, creds)
        env = self.build_env(home, creds, os.environ.copy())
        res = self._run(["agy", "usage", "--json"], env=env, timeout_s=90)
        if res.returncode != 0:
            st = self._run(["agy", "login", "--status"], env=env, timeout_s=30)
            if st.returncode != 0:
                raise AuthRevokedError(f"agy session no longer authenticated: {res.stderr.strip()[:250]}")
            raise QuotaProbeError(f"agy refresh probe failed: {res.stderr.strip()[:250]}")
        updated = self.extract_from_sandbox(home, creds) or creds
        changed = updated != creds
        return RefreshOutcome(changed, updated, self.infer_expiry(updated), self.infer_subject(updated))

    def probe_quota(self, account: AccountRecord, home: Path | None, creds: dict[str, Any]) -> list[QuotaReading]:
        if home is not None:
            session_marker = home / ".gemini" / "antigravity-cli" / "antigravity-oauth-token-unified-session"
            if not session_marker.is_file():
                atomic_write_0600(session_marker, "")
        env = self.build_env(home, creds, os.environ.copy())
        res = self._run(["agy", "usage", "--json"], env=env, timeout_s=90)
        if res.returncode != 0:
            raise QuotaProbeError(f"agy usage failed: {res.stderr.strip()[:300]}")
        try:
            readings = parse_agy_usage(json.loads(res.stdout))
            return [QuotaReading("agy", r.window, r.remaining, r.reset_at) for r in readings]
        except (ValueError, KeyError) as exc:
            raise QuotaProbeError(f"cannot parse agy usage: {exc}") from exc
