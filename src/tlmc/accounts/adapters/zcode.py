"""ZCode (GLM Coding Plan) account adapter."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from tlmc.accounts.models import AccountRecord, AuthRevokedError, ProviderId, RefreshOutcome
from tlmc.accounts.sandbox import atomic_write_0600
from tlmc.quota.base import QuotaProbeError, QuotaReading
from tlmc.quota.glm import QUOTA_PATH, latest_quota_block, parse_glm_quota


class ZCodeAdapter:
    provider: ProviderId = "zcode"

    def __init__(
        self,
        glm_base_url: str = "https://api.z.ai",
        auth_header: str = "raw",
        ambient_skills_dir: Path | None = None,
        client: httpx.Client | None = None,
    ):
        self._url = glm_base_url.rstrip("/") + QUOTA_PATH
        self._auth_mode = auth_header
        self._skills = ambient_skills_dir
        self._client = client or httpx.Client(timeout=20)

    def watched_files(self, home: Path) -> dict[str, Path]:
        v2 = home / ".zcode" / "v2"
        return {
            "credentials.json": v2 / "credentials.json",
            "provider_config.json": v2 / "provider_config.json",
        }

    def materialize(self, home: Path, creds: dict[str, Any]) -> dict[str, Path]:
        files = self.watched_files(home)
        atomic_write_0600(files["credentials.json"], json.dumps(creds.get("credentials_json") or {}, indent=2) + "\n")
        atomic_write_0600(
            files["provider_config.json"],
            json.dumps(creds.get("provider_config_json") or {}, indent=2) + "\n",
        )
        if creds.get("cli_config_json") is not None:
            atomic_write_0600(
                home / ".zcode" / "cli" / "config.json",
                json.dumps(creds["cli_config_json"], indent=2) + "\n",
            )
        (home / ".zcode" / "cli" / "db").mkdir(parents=True, exist_ok=True)
        (home / ".zcode" / "cli" / "log").mkdir(parents=True, exist_ok=True)
        skills_link = home / ".zcode" / "skills"
        if self._skills and self._skills.is_dir() and not skills_link.exists():
            skills_link.symlink_to(self._skills)
        return files

    def extract_from_sandbox(self, home: Path, prior_creds: dict[str, Any]) -> dict[str, Any] | None:
        files = self.watched_files(home)
        if not files["credentials.json"].is_file():
            return None
        try:
            cred_obj = json.loads(files["credentials.json"].read_text(encoding="utf-8"))
            prov_obj = (
                json.loads(files["provider_config.json"].read_text(encoding="utf-8"))
                if files["provider_config.json"].is_file()
                else prior_creds.get("provider_config_json") or {}
            )
        except (OSError, json.JSONDecodeError):
            return None
        out = dict(prior_creds)
        out["credentials_json"] = cred_obj
        out["provider_config_json"] = prov_obj
        return out

    def build_env(self, home: Path | None, creds: dict[str, Any], base_env: dict[str, str]) -> dict[str, str]:
        env = dict(base_env)
        if home is not None:
            env["ZCODE_DATA_BASE_DIR"] = str(home)
            env["ZCODE_HOME"] = str(home / ".zcode")
        return env

    def infer_expiry(self, creds: dict[str, Any]) -> datetime | None:
        return None

    def infer_subject(self, creds: dict[str, Any]) -> str | None:
        for k in creds.get("credentials_json") or {}:
            if k.startswith("project-key-location:"):
                return k[-48:]
        return None

    def _auth_value(self, token: str) -> str:
        return token if self._auth_mode == "raw" else f"Bearer {token}"

    def refresh_if_needed(
        self,
        account: AccountRecord,
        home: Path | None,
        creds: dict[str, Any],
        now: datetime,
        lead_s: int = 900,
        force: bool = False,
    ) -> RefreshOutcome:
        api_key = (creds.get("zai_api_key") or "").strip()
        if api_key and force:
            resp = self._client.get(
                self._url,
                headers={"Authorization": self._auth_value(api_key), "Content-Type": "application/json"},
            )
            if resp.status_code in (401, 403):
                raise AuthRevokedError(f"Z.ai quota token rejected with HTTP {resp.status_code}")
        return RefreshOutcome(False, creds, None, self.infer_subject(creds))

    def probe_quota(self, account: AccountRecord, home: Path | None, creds: dict[str, Any]) -> list[QuotaReading]:
        api_key = (creds.get("zai_api_key") or "").strip()
        log_dir = (home / ".zcode" / "cli" / "log") if home is not None else Path.home() / ".zcode" / "cli" / "log"
        if api_key:
            try:
                resp = self._client.get(
                    self._url,
                    headers={"Authorization": self._auth_value(api_key), "Content-Type": "application/json"},
                )
                if resp.status_code in (401, 403):
                    raise AuthRevokedError(f"Z.ai quota token rejected with HTTP {resp.status_code}")
                resp.raise_for_status()
                return parse_glm_quota(resp.json())
            except AuthRevokedError:
                raise
            except (httpx.HTTPError, ValueError, KeyError, QuotaProbeError) as exc:
                blocked = latest_quota_block(log_dir, datetime.now(UTC))
                if blocked:
                    return [QuotaReading("zcode", "5h", 0.0, blocked), QuotaReading("zcode", "weekly", 0.0, blocked)]
                raise QuotaProbeError(f"ZCode/GLM quota unavailable: {type(exc).__name__}") from exc
        blocked = latest_quota_block(log_dir, datetime.now(UTC))
        if blocked:
            return [QuotaReading("zcode", "5h", 0.0, blocked), QuotaReading("zcode", "weekly", 0.0, blocked)]
        return [QuotaReading("zcode", "5h", 1.0, None), QuotaReading("zcode", "weekly", 1.0, None)]
