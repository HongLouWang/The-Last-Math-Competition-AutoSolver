"""Claude Code CLI (`claude_sub`) subscription-only account adapter."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tlmc.accounts.adapters.base import jwt_exp_utc, parse_iso_utc
from tlmc.accounts.models import AccountRecord, ProviderId, RefreshOutcome, RuntimeProviderOverlay
from tlmc.accounts.sandbox import atomic_write_0600
from tlmc.agents.spec import STRIPPED_SUBSCRIPTION_ENV_KEYS, CodingAgentId
from tlmc.quota.base import QuotaReading


class ClaudeCodeAdapter:
    provider: ProviderId = "claude_sub"

    def watched_files(self, home: Path) -> dict[str, Path]:
        return {"credentials.json": home / ".claude" / ".credentials.json"}

    def materialize(self, home: Path, creds: dict[str, Any]) -> dict[str, Path]:
        files = self.watched_files(home)
        atomic_write_0600(
            files["credentials.json"],
            json.dumps(creds.get("credentials_json") or {}, indent=2) + "\n",
        )
        if creds.get("claude_json") is not None:
            atomic_write_0600(
                home / ".claude.json",
                json.dumps(creds["claude_json"], indent=2) + "\n",
            )
        (home / ".claude" / "projects").mkdir(parents=True, exist_ok=True)
        return files

    def extract_from_sandbox(self, home: Path, prior_creds: dict[str, Any]) -> dict[str, Any] | None:
        cred_file = self.watched_files(home)["credentials.json"]
        if not cred_file.is_file():
            return None
        try:
            cred_obj = json.loads(cred_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        out = dict(prior_creds)
        out["credentials_json"] = cred_obj
        for cfg_path in (home / ".claude.json", home / ".claude" / ".claude.json"):
            if cfg_path.is_file():
                try:
                    out["claude_json"] = json.loads(cfg_path.read_text(encoding="utf-8"))
                    break
                except (OSError, json.JSONDecodeError):
                    pass
        return out

    def compatible_coding_agents(
        self,
        creds: dict[str, Any],
        metadata: dict[str, Any] | None = None,
    ) -> frozenset[CodingAgentId]:
        if creds.get("oauth_token"):
            return frozenset({"claudecode"})
        cred_obj = creds.get("credentials_json")
        if isinstance(cred_obj, dict) and isinstance(cred_obj.get("claudeAiOauth"), dict) and cred_obj["claudeAiOauth"]:
            return frozenset({"claudecode"})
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
            env["CLAUDE_CONFIG_DIR"] = str(home / ".claude")
        if creds.get("oauth_token"):
            env["CLAUDE_CODE_OAUTH_TOKEN"] = str(creds["oauth_token"])
        return env

    def infer_expiry(self, creds: dict[str, Any]) -> datetime | None:
        cred_obj = creds.get("credentials_json") or {}
        oauth = cred_obj.get("claudeAiOauth") if isinstance(cred_obj, dict) else None
        if isinstance(oauth, dict):
            exp = oauth.get("expiresAt")
            if isinstance(exp, (int, float)):
                ts = float(exp) / 1000.0 if exp > 1e12 else float(exp)
                return datetime.fromtimestamp(ts, UTC)
            if isinstance(exp, str):
                parsed = parse_iso_utc(exp)
                if parsed is not None:
                    return parsed
            tok = oauth.get("accessToken")
            if isinstance(tok, str):
                jexp = jwt_exp_utc(tok)
                if jexp is not None:
                    return jexp
        return None

    def infer_subject(self, creds: dict[str, Any]) -> str | None:
        cfg = creds.get("claude_json") or {}
        if isinstance(cfg, dict):
            acct = cfg.get("oauthAccount") or {}
            if isinstance(acct, dict) and acct.get("emailAddress"):
                return str(acct["emailAddress"])
        cred_obj = creds.get("credentials_json") or {}
        oauth = cred_obj.get("claudeAiOauth") if isinstance(cred_obj, dict) else None
        if isinstance(oauth, dict):
            sub = oauth.get("subscriptionType") or oauth.get("rateLimitTier")
            if sub:
                return str(sub)
        if creds.get("oauth_token"):
            return "claude-oauth-token"
        return None

    def refresh_if_needed(
        self,
        account: AccountRecord,
        home: Path | None,
        creds: dict[str, Any],
        now: datetime,
        lead_s: int = 900,
        force: bool = False,
    ) -> RefreshOutcome:
        return RefreshOutcome(False, creds, self.infer_expiry(creds), self.infer_subject(creds))

    def probe_quota(self, account: AccountRecord, home: Path | None, creds: dict[str, Any]) -> list[QuotaReading]:
        return [QuotaReading("claude_sub", "5h", 1.0, None), QuotaReading("claude_sub", "weekly", 1.0, None)]
