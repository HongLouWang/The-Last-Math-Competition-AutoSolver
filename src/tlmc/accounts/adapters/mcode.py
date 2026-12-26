"""MiniMax (`minimax_sub`) Coding Plan account adapter (cli_oauth & coding_plan_key)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tlmc.accounts.adapters.base import jwt_exp_utc, parse_iso_utc
from tlmc.accounts.models import AccountRecord, ProviderId, RefreshOutcome, RuntimeProviderOverlay
from tlmc.accounts.sandbox import atomic_write_0600
from tlmc.agents.spec import CodingAgentId
from tlmc.quota.base import QuotaReading

MINIMAX_DEFAULT_API_BASE = {
    "global": "https://api.minimax.io/anthropic",
    "cn": "https://api.minimaxi.com/anthropic",
}


class MCodeAdapter:
    """Adapter for the built-in ``minimax_sub`` subscription provider."""

    provider: ProviderId = "minimax_sub"

    def watched_files(self, home: Path) -> dict[str, Path]:
        base = home / ".minimax"
        return {
            "auth.json": base / "auth.json",
            "credentials.json": base / "credentials.json",
        }

    def materialize(self, home: Path, creds: dict[str, Any]) -> dict[str, Path]:
        files = self.watched_files(home)
        atomic_write_0600(files["auth.json"], json.dumps(creds.get("auth_json") or {}, indent=2) + "\n")
        atomic_write_0600(
            files["credentials.json"],
            json.dumps(creds.get("credentials_json") or {}, indent=2) + "\n",
        )
        cfg = creds.get("config_yaml")
        if cfg is not None:
            text = cfg if isinstance(cfg, str) else json.dumps(cfg, indent=2) + "\n"
            atomic_write_0600(home / ".minimax" / "config.yaml", text)
        (home / ".minimax" / "sessions").mkdir(parents=True, exist_ok=True)
        (home / ".minimax" / "logs").mkdir(parents=True, exist_ok=True)
        return files

    def extract_from_sandbox(self, home: Path, prior_creds: dict[str, Any]) -> dict[str, Any] | None:
        files = self.watched_files(home)
        auth_file = files["auth.json"]
        cred_file = files["credentials.json"]
        if not auth_file.is_file() and not cred_file.is_file():
            return None
        out = dict(prior_creds)
        if auth_file.is_file():
            try:
                out["auth_json"] = json.loads(auth_file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                pass
        if cred_file.is_file():
            try:
                out["credentials_json"] = json.loads(cred_file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                pass
        cfg_file = home / ".minimax" / "config.yaml"
        if cfg_file.is_file():
            try:
                out["config_yaml"] = cfg_file.read_text(encoding="utf-8")
            except OSError:
                pass
        return out

    def _raw_api_key(self, creds: dict[str, Any]) -> str:
        return str(creds.get("api_key") or "").strip()

    def _auth_method(self, creds: dict[str, Any], metadata: dict[str, Any] | None = None) -> str | None:
        meta = metadata or {}
        raw = meta.get("auth_method") or creds.get("auth_method")
        return str(raw).strip() if raw else None

    def compatible_coding_agents(
        self,
        creds: dict[str, Any],
        metadata: dict[str, Any] | None = None,
    ) -> frozenset[CodingAgentId]:
        auth_method = self._auth_method(creds, metadata)
        if auth_method == "cli_oauth":
            return frozenset({"mcode"}) if (creds.get("auth_json") or creds.get("credentials_json")) else frozenset()
        if auth_method == "coding_plan_key":
            return frozenset({"mcode", "zcode", "opencode"}) if self._raw_api_key(creds) else frozenset()
        if self._raw_api_key(creds):
            return frozenset({"mcode", "zcode", "opencode"})
        if creds.get("auth_json") or creds.get("credentials_json"):
            return frozenset({"mcode"})
        return frozenset()

    def build_runtime_overlay(
        self,
        creds: dict[str, Any],
        metadata: dict[str, Any] | None = None,
    ) -> RuntimeProviderOverlay | None:
        auth_method = self._auth_method(creds, metadata)
        if auth_method == "cli_oauth":
            return None
        api_key = self._raw_api_key(creds)
        if not api_key:
            return None
        meta = metadata or {}
        region = str(creds.get("region") or meta.get("region") or "global").strip().lower()
        default_base = MINIMAX_DEFAULT_API_BASE.get(region, MINIMAX_DEFAULT_API_BASE["global"])
        base_url = str(creds.get("base_url") or meta.get("base_url") or default_base).strip().rstrip("/")
        return RuntimeProviderOverlay(
            provider_id="tlmc-runtime",
            protocol="anthropic_messages",
            base_url=base_url,
            api_key=api_key,
        )

    def build_env(
        self,
        home: Path | None,
        creds: dict[str, Any],
        base_env: dict[str, str],
        coding_agent: CodingAgentId | None = None,
    ) -> dict[str, str]:
        env = dict(base_env)
        if home is not None:
            if coding_agent in (None, "mcode"):
                env["HOME"] = str(home)
                env["MINIMAX_DATA_DIR"] = str(home / ".minimax")
            elif coding_agent == "zcode":
                env["ZCODE_DATA_BASE_DIR"] = str(home)
                env["ZCODE_HOME"] = str(home / ".zcode")
            elif coding_agent == "opencode":
                env["HOME"] = str(home)
                env["XDG_DATA_HOME"] = str(home / ".local" / "share")
                env["XDG_CONFIG_HOME"] = str(home / ".config")
                env["XDG_STATE_HOME"] = str(home / ".local" / "state")
                env["OPENCODE_DATA_DIR"] = str(home / ".local" / "share" / "opencode")
                env.setdefault("OPENCODE_PERMISSION", '{"*":"allow"}')
        if coding_agent in (None, "mcode") and self._raw_api_key(creds):
            key = self._raw_api_key(creds)
            env["MCODE_PROVIDER_API_KEY"] = key
            env["MINIMAX_API_KEY"] = key
        return env

    def infer_expiry(self, creds: dict[str, Any]) -> datetime | None:
        for container_key in ("auth_json", "credentials_json"):
            obj = creds.get(container_key)
            if not isinstance(obj, dict):
                continue
            exp = obj.get("expiresAt") or obj.get("expires_at") or obj.get("expiry")
            if isinstance(exp, (int, float)):
                ts = float(exp) / 1000.0 if exp > 1e12 else float(exp)
                return datetime.fromtimestamp(ts, UTC)
            if isinstance(exp, str):
                parsed = parse_iso_utc(exp)
                if parsed is not None:
                    return parsed
            tok = obj.get("access_token") or obj.get("accessToken")
            if isinstance(tok, str):
                jexp = jwt_exp_utc(tok)
                if jexp is not None:
                    return jexp
        return None

    def infer_subject(self, creds: dict[str, Any]) -> str | None:
        for container_key in ("auth_json", "credentials_json"):
            obj = creds.get(container_key)
            if not isinstance(obj, dict):
                continue
            for key in ("email", "user_id", "userId", "account_id", "accountId", "region"):
                if obj.get(key):
                    return str(obj[key])
        if self._raw_api_key(creds):
            region = str(creds.get("region") or "global")
            return f"minimax-coding-plan-key ({region})"
        return None

    def refresh_if_needed(
        self,
        account: AccountRecord | None,
        home: Path | None,
        creds: dict[str, Any],
        now: datetime,
        lead_s: int = 900,
        force: bool = False,
    ) -> RefreshOutcome:
        return RefreshOutcome(False, creds, self.infer_expiry(creds), self.infer_subject(creds))

    def probe_quota(
        self,
        account: AccountRecord | None,
        home: Path | None,
        creds: dict[str, Any],
    ) -> list[QuotaReading]:
        return [
            QuotaReading(str(self.provider), "5h", 1.0, None),
            QuotaReading(str(self.provider), "weekly", 1.0, None),
        ]
