"""Z.ai / BigModel (`zai_sub`) GLM Coding Plan account adapter (cli_oauth & coding_plan_key)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from tlmc.accounts.models import AccountRecord, AuthRevokedError, ProviderId, RefreshOutcome, RuntimeProviderOverlay
from tlmc.accounts.sandbox import atomic_write_0600
from tlmc.agents.spec import CodingAgentId
from tlmc.quota.base import QuotaProbeError, QuotaReading
from tlmc.quota.glm import QUOTA_PATH, latest_quota_block, parse_glm_quota

ZAI_DEFAULT_API_BASE = {
    "global": "https://api.z.ai/api/coding/paas/v4",
    "cn": "https://open.bigmodel.cn/api/coding/paas/v4",
}
ZAI_DEFAULT_QUOTA_HOST = {
    "global": "https://api.z.ai",
    "cn": "https://open.bigmodel.cn",
}


class ZCodeAdapter:
    """Adapter for the built-in `zai_sub` subscription provider.

    Supports both ``cli_oauth`` (native ``zcode`` CLI only) and ``coding_plan_key``
    (``zcode``, ``opencode``, ``mcode`` via the ``/api/coding/paas/v4`` overlay),
    while always probing ``/api/monitor/usage/quota/limit`` (with ZCode log fallback).
    Never calls ``POST /api/v1/coding-plan/reset/status``.
    """

    provider: ProviderId = "zai_sub"

    def __init__(
        self,
        glm_base_url: str = "https://api.z.ai",
        auth_header: str = "raw",
        ambient_skills_dir: Path | None = None,
        client: httpx.Client | None = None,
    ):
        self._base_url = glm_base_url.rstrip("/")
        self._url = self._base_url + QUOTA_PATH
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

    def _raw_api_key(self, creds: dict[str, Any]) -> str:
        return str(creds.get("api_key") or "").strip()

    def _quota_key(self, creds: dict[str, Any]) -> str:
        return str(
            creds.get("api_key") or creds.get("monitor_api_key") or creds.get("zai_api_key") or ""
        ).strip()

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
            return frozenset({"zcode"}) if creds.get("credentials_json") else frozenset()
        if auth_method == "coding_plan_key":
            return frozenset({"zcode", "opencode", "mcode"}) if self._raw_api_key(creds) else frozenset()
        if self._raw_api_key(creds):
            return frozenset({"zcode", "opencode", "mcode"})
        if creds.get("credentials_json"):
            return frozenset({"zcode"})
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
        default_base = ZAI_DEFAULT_API_BASE.get(region, ZAI_DEFAULT_API_BASE["global"])
        base_url = str(creds.get("base_url") or meta.get("base_url") or default_base).strip().rstrip("/")
        return RuntimeProviderOverlay(
            provider_id="tlmc-runtime",
            protocol="openai_chat",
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
            if coding_agent in (None, "zcode"):
                env["ZCODE_DATA_BASE_DIR"] = str(home)
                env["ZCODE_HOME"] = str(home / ".zcode")
            elif coding_agent == "opencode":
                env["HOME"] = str(home)
                env["XDG_DATA_HOME"] = str(home / ".local" / "share")
                env["XDG_CONFIG_HOME"] = str(home / ".config")
                env["XDG_STATE_HOME"] = str(home / ".local" / "state")
                env["OPENCODE_DATA_DIR"] = str(home / ".local" / "share" / "opencode")
                env.setdefault("OPENCODE_PERMISSION", '{"*":"allow"}')
            elif coding_agent == "mcode":
                env["HOME"] = str(home)
                env["MINIMAX_DATA_DIR"] = str(home / ".minimax")
        return env

    def infer_expiry(self, creds: dict[str, Any]) -> datetime | None:
        return None

    def infer_subject(self, creds: dict[str, Any]) -> str | None:
        for k in creds.get("credentials_json") or {}:
            if k.startswith("project-key-location:"):
                return k[-48:]
        if self._raw_api_key(creds):
            region = str(creds.get("region") or "global")
            return f"zai-coding-plan-key ({region})"
        return None

    def _auth_value(self, token: str) -> str:
        return token if self._auth_mode == "raw" else f"Bearer {token}"

    def _quota_url(self, creds: dict[str, Any], metadata: dict[str, Any] | None = None) -> str:
        meta = metadata or {}
        region = str(creds.get("region") or meta.get("region") or "").strip().lower()
        if region in ZAI_DEFAULT_QUOTA_HOST:
            return ZAI_DEFAULT_QUOTA_HOST[region] + QUOTA_PATH
        return self._url

    def _account_meta(self, account: AccountRecord | None) -> dict[str, Any]:
        if account is None:
            return {}
        meta = dict(account.metadata_json or {})
        region = getattr(account, "region", None)
        if region and "region" not in meta:
            meta["region"] = region
        return meta

    def refresh_if_needed(
        self,
        account: AccountRecord | None,
        home: Path | None,
        creds: dict[str, Any],
        now: datetime,
        lead_s: int = 900,
        force: bool = False,
    ) -> RefreshOutcome:
        api_key = self._quota_key(creds)
        if api_key and force:
            resp = self._client.get(
                self._quota_url(creds, self._account_meta(account)),
                headers={"Authorization": self._auth_value(api_key), "Content-Type": "application/json"},
            )
            if resp.status_code in (401, 403):
                raise AuthRevokedError(f"Z.ai quota token rejected with HTTP {resp.status_code}")
        return RefreshOutcome(False, creds, None, self.infer_subject(creds))

    def probe_quota(
        self,
        account: AccountRecord | None,
        home: Path | None,
        creds: dict[str, Any],
    ) -> list[QuotaReading]:
        api_key = self._quota_key(creds)
        log_dir = (home / ".zcode" / "cli" / "log") if home is not None else Path.home() / ".zcode" / "cli" / "log"
        if api_key:
            try:
                resp = self._client.get(
                    self._quota_url(creds, self._account_meta(account)),
                    headers={"Authorization": self._auth_value(api_key), "Content-Type": "application/json"},
                )
                if resp.status_code in (401, 403):
                    raise AuthRevokedError(f"Z.ai quota token rejected with HTTP {resp.status_code}")
                resp.raise_for_status()
                return [
                    QuotaReading(str(self.provider), r.window, r.remaining, r.reset_at)
                    for r in parse_glm_quota(resp.json())
                ]
            except AuthRevokedError:
                raise
            except (httpx.HTTPError, ValueError, KeyError, QuotaProbeError) as exc:
                blocked = latest_quota_block(log_dir, datetime.now(UTC))
                if blocked:
                    return [
                        QuotaReading(str(self.provider), "5h", 0.0, blocked),
                        QuotaReading(str(self.provider), "weekly", 0.0, blocked),
                    ]
                raise QuotaProbeError(f"Z.ai/GLM quota unavailable: {type(exc).__name__}") from exc
        blocked = latest_quota_block(log_dir, datetime.now(UTC))
        if blocked:
            return [
                QuotaReading(str(self.provider), "5h", 0.0, blocked),
                QuotaReading(str(self.provider), "weekly", 0.0, blocked),
            ]
        return [
            QuotaReading(str(self.provider), "5h", 1.0, None),
            QuotaReading(str(self.provider), "weekly", 1.0, None),
        ]
