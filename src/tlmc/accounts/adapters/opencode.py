"""OpenCode CLI account adapter."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from tlmc.accounts.adapters.base import jwt_exp_utc, parse_iso_utc
from tlmc.accounts.models import AccountRecord, ProviderId, RefreshOutcome
from tlmc.accounts.sandbox import atomic_write_0600
from tlmc.quota.base import QuotaReading


class OpenCodeAdapter:
    provider: ProviderId = "opencode"

    def watched_files(self, home: Path) -> dict[str, Path]:
        return {"auth.json": home / ".local" / "share" / "opencode" / "auth.json"}

    def materialize(self, home: Path, creds: dict[str, Any]) -> dict[str, Path]:
        files = self.watched_files(home)
        atomic_write_0600(files["auth.json"], json.dumps(creds.get("auth_json") or {}, indent=2) + "\n")
        if creds.get("config_json") is not None:
            atomic_write_0600(
                home / ".config" / "opencode" / "opencode.json",
                json.dumps(creds["config_json"], indent=2) + "\n",
            )
        (home / ".local" / "share" / "opencode" / "log").mkdir(parents=True, exist_ok=True)
        (home / ".local" / "state" / "opencode").mkdir(parents=True, exist_ok=True)
        return files

    def extract_from_sandbox(self, home: Path, prior_creds: dict[str, Any]) -> dict[str, Any] | None:
        auth_file = self.watched_files(home)["auth.json"]
        if not auth_file.is_file():
            return None
        try:
            auth_obj = json.loads(auth_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        out = dict(prior_creds)
        out["auth_json"] = auth_obj
        cfg_file = home / ".config" / "opencode" / "opencode.json"
        if cfg_file.is_file():
            try:
                out["config_json"] = json.loads(cfg_file.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                pass
        return out

    def build_env(self, home: Path | None, creds: dict[str, Any], base_env: dict[str, str]) -> dict[str, str]:
        env = dict(base_env)
        if home is not None:
            env["HOME"] = str(home)
            env["XDG_DATA_HOME"] = str(home / ".local" / "share")
            env["XDG_CONFIG_HOME"] = str(home / ".config")
            env["XDG_STATE_HOME"] = str(home / ".local" / "state")
            env["OPENCODE_DATA_DIR"] = str(home / ".local" / "share" / "opencode")
        env.setdefault("OPENCODE_PERMISSION", '{"*":"allow"}')
        if creds.get("api_key"):
            env_name = str(creds.get("api_key_env") or "OPENCODE_API_KEY")
            env[env_name] = str(creds["api_key"])
        env_keys = creds.get("env_api_keys")
        if isinstance(env_keys, dict):
            for k, v in env_keys.items():
                if k and v:
                    env[str(k)] = str(v)
        return env

    def infer_expiry(self, creds: dict[str, Any]) -> datetime | None:
        auth = creds.get("auth_json") or {}
        if isinstance(auth, dict):
            for val in auth.values():
                if isinstance(val, dict):
                    exp = val.get("expires") or val.get("expiresAt") or val.get("expiry")
                    if isinstance(exp, (int, float)):
                        ts = float(exp) / 1000.0 if exp > 1e12 else float(exp)
                        return datetime.fromtimestamp(ts, tz=datetime.now().astimezone().tzinfo).astimezone(
                            parse_iso_utc("2026-01-01T00:00:00Z").tzinfo
                        )
                    if isinstance(exp, str):
                        parsed = parse_iso_utc(exp)
                        if parsed is not None:
                            return parsed
                    tok = val.get("access") or val.get("access_token")
                    if isinstance(tok, str):
                        jexp = jwt_exp_utc(tok)
                        if jexp is not None:
                            return jexp
        return None

    def infer_subject(self, creds: dict[str, Any]) -> str | None:
        auth = creds.get("auth_json") or {}
        if isinstance(auth, dict) and auth:
            for val in auth.values():
                if isinstance(val, dict):
                    email = val.get("email") or val.get("accountId") or val.get("account_id")
                    if email:
                        return str(email)
            return ",".join(sorted(str(k) for k in auth.keys()))[:128]
        if creds.get("api_key"):
            return str(creds.get("api_key_env") or "opencode-api-key")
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
        return [QuotaReading("opencode", "5h", 1.0, None), QuotaReading("opencode", "weekly", 1.0, None)]
