"""Account onboarding: interactive headless sandbox login, ambient import, and DB upsert."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, select

from tlmc.accounts.adapters import resolve_adapter
from tlmc.accounts.crypto import MasterKeyRing
from tlmc.accounts.leases import AccountLeaseStore
from tlmc.accounts.models import AccountRecord, AuthMethod, BundleAccountEntry
from tlmc.accounts.pool import row_to_record
from tlmc.accounts.sandbox import SandboxManager
from tlmc.agents.spec import normalize_legacy_account_provider
from tlmc.db.models import Account, Provider
from tlmc.db.session import session_scope
from tlmc.redis_state import RedisState
from tlmc.routing.cache import ROUTING_GEN_SUFFIX, ProviderSnapshot, RoutingSnapshotCache

_PROPRIETARY_OAUTH_PROVIDERS: frozenset[str] = frozenset({"agy", "codex_sub"})
_DUAL_SUBSCRIPTION_PROVIDERS: frozenset[str] = frozenset({"zai_sub", "minimax_sub"})


def default_concurrency_for(provider_id: str) -> int:
    return 8 if provider_id == "github" else 2


def discover_ambient_entries(
    home_dir: Path,
    sk_path: Path,
    default_github_id: str = "",
    default_fork_repo: str = "",
    prefix: str = "ambient",
) -> tuple[list[BundleAccountEntry], list[dict[str, Any]]]:
    """Discover ambient CLI OAuth credentials and GitHub PATs from ``home_dir`` and ``sk_path``.

    Returns ``(inference_entries, github_entries)`` where inference entries target
    ``tlmc.accounts`` and GitHub entries target ``tlmc.github_accounts``.
    """
    sk_raw = json.loads(sk_path.read_text(encoding="utf-8")) if sk_path.is_file() else {}
    inference_entries: list[BundleAccountEntry] = []
    github_entries: list[dict[str, Any]] = []

    z_cred = home_dir / ".zcode" / "v2" / "credentials.json"
    if z_cred.is_file():
        z_prov = home_dir / ".zcode" / "v2" / "provider_config.json"
        z_cli = home_dir / ".zcode" / "cli" / "config.json"
        monitor_key = sk_raw.get("ZAI_API_KEY") or sk_raw.get("zai_oauth_token")
        creds: dict[str, Any] = {
            "credentials_json": json.loads(z_cred.read_text(encoding="utf-8")),
            "provider_config_json": json.loads(z_prov.read_text(encoding="utf-8")) if z_prov.is_file() else {},
            "cli_config_json": json.loads(z_cli.read_text(encoding="utf-8")) if z_cli.is_file() else None,
            "monitor_api_key": monitor_key,
            "zai_api_key": monitor_key,
        }
        inference_entries.append(
            BundleAccountEntry(
                name=f"{prefix}-zai",
                provider_id="zai_sub",
                auth_method="cli_oauth",
                region="global",
                subject=None,
                priority=100,
                max_concurrent=2,
                metadata_json={"has_monitor_api_key": bool(monitor_key), "ambient_home": str(home_dir)},
                credentials=creds,
            )
        )

    agy_tok = home_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token-unified"
    if agy_tok.is_file():
        oauth_obj = json.loads(agy_tok.read_text(encoding="utf-8"))
        agy_set = home_dir / ".gemini" / "antigravity-cli" / "settings.json"
        inference_entries.append(
            BundleAccountEntry(
                name=f"{prefix}-agy",
                provider_id="agy",
                auth_method="cli_oauth",
                subject=oauth_obj.get("id_token_email"),
                priority=100,
                max_concurrent=2,
                metadata_json={},
                credentials={
                    "oauth_unified": oauth_obj,
                    "settings_json": json.loads(agy_set.read_text(encoding="utf-8")) if agy_set.is_file() else None,
                },
            )
        )

    cx_auth = home_dir / ".codex" / "auth.json"
    if cx_auth.is_file():
        auth_obj = json.loads(cx_auth.read_text(encoding="utf-8"))
        if auth_obj.get("auth_mode") not in ("apikey", "api_key"):
            subj = (auth_obj.get("tokens") or {}).get("account_id") or auth_obj.get("auth_mode")
            inference_entries.append(
                BundleAccountEntry(
                    name=f"{prefix}-codex",
                    provider_id="codex_sub",
                    auth_method="cli_oauth",
                    subject=subj,
                    priority=100,
                    max_concurrent=2,
                    metadata_json={},
                    credentials={"auth_json": auth_obj},
                )
            )

    mc_auth = home_dir / ".minimax" / "auth.json"
    mc_cred = home_dir / ".minimax" / "credentials.json"
    if mc_auth.is_file() or mc_cred.is_file():
        mc_cfg_path = home_dir / ".minimax" / "config.yaml"
        inference_entries.append(
            BundleAccountEntry(
                name=f"{prefix}-minimax",
                provider_id="minimax_sub",
                auth_method="cli_oauth",
                region="global",
                subject=None,
                priority=100,
                max_concurrent=2,
                metadata_json={},
                credentials={
                    "auth_json": json.loads(mc_auth.read_text(encoding="utf-8")) if mc_auth.is_file() else {},
                    "credentials_json": json.loads(mc_cred.read_text(encoding="utf-8")) if mc_cred.is_file() else {},
                    "config_yaml": mc_cfg_path.read_text(encoding="utf-8") if mc_cfg_path.is_file() else None,
                },
            )
        )

    cc_cred = home_dir / ".claude" / ".credentials.json"
    if cc_cred.is_file():
        cc_obj = json.loads(cc_cred.read_text(encoding="utf-8"))
        if isinstance(cc_obj, dict) and cc_obj.get("claudeAiOauth"):
            cc_cfg_path = home_dir / ".claude.json"
            if not cc_cfg_path.is_file():
                cc_cfg_path = home_dir / ".claude" / ".claude.json"
            cc_cfg = json.loads(cc_cfg_path.read_text(encoding="utf-8")) if cc_cfg_path.is_file() else None
            cc_subj = ((cc_cfg or {}).get("oauthAccount") or {}).get("emailAddress")
            inference_entries.append(
                BundleAccountEntry(
                    name=f"{prefix}-claude",
                    provider_id="claude_sub",
                    auth_method="cli_oauth",
                    subject=cc_subj,
                    priority=100,
                    max_concurrent=2,
                    metadata_json={},
                    credentials={"credentials_json": cc_obj, "claude_json": cc_cfg},
                )
            )

    gh_tok = sk_raw.get("github_token")
    if gh_tok and gh_tok != "github_pat_CHANGE_ME":
        fork = (default_fork_repo or "").strip() or None
        github_entries.append(
            {
                "name": f"{prefix}-github",
                "github_id": (default_github_id or "").strip(),
                "fork_repo": fork,
                "token": str(gh_tok).strip(),
                "can_sync": True,
                "can_submit": bool(fork),
                "priority": 100,
                "max_concurrent": 8,
            }
        )

    return inference_entries, github_entries


def _load_provider_snapshot(engine: Engine, provider_id: str) -> ProviderSnapshot:
    with session_scope(engine) as s:
        row = s.get(Provider, provider_id)
        if row is None:
            raise ValueError(f"unknown provider_id {provider_id!r}; register the provider first")
        headers = row.custom_headers if isinstance(row.custom_headers, dict) else {}
        return ProviderSnapshot(
            id=row.id,
            display_name=row.display_name,
            kind=row.kind,
            is_builtin=bool(row.is_builtin),
            protocol=row.protocol,
            base_url=row.base_url,
            custom_headers={str(k): str(v) for k, v in headers.items() if k},
            enabled=bool(row.enabled),
        )


def upsert_account_entry(
    engine: Engine,
    rs: RedisState,
    keyring: MasterKeyRing,
    sandboxes_dir: Path,
    entry: BundleAccountEntry,
    *,
    overwrite: bool = False,
    ambient_zcode_db: Path | None = None,
    routing_cache: RoutingSnapshotCache | None = None,
) -> AccountRecord:
    """Encrypt and upsert an inference ``Account`` row, preparing a sandbox for OAuth accounts."""
    provider_id = normalize_legacy_account_provider(entry.provider_id)
    provider_snap = _load_provider_snapshot(engine, provider_id)
    adapter = resolve_adapter(provider_snap)
    exp = adapter.infer_expiry(entry.credentials)
    subj = entry.subject or adapter.infer_subject(entry.credentials)

    with session_scope(engine) as s:
        existing = s.scalar(select(Account).where(Account.name == entry.name))
        if existing is not None and not overwrite:
            raise ValueError(f"account {entry.name!r} already exists (pass overwrite=True to replace)")
        row = existing or Account(
            id=uuid.uuid4(),
            name=entry.name,
            provider_id=provider_id,
            auth_method=entry.auth_method,
            encrypted_credentials="",
            credentials_sha256="",
        )
        if existing is None:
            s.add(row)
            s.flush()
        env, sha = keyring.encrypt_json(row.id, provider_id, entry.credentials)
        row.provider_id = provider_id
        row.auth_method = entry.auth_method
        row.region = entry.region
        row.subject = subj
        row.priority = entry.priority
        row.status = "active"
        row.status_reason = None
        row.cooldown_until = None
        row.max_concurrent = entry.max_concurrent
        row.weekly_min = entry.weekly_min
        row.five_hour_min = entry.five_hour_min
        row.daily_token_limit = entry.daily_token_limit
        row.weekly_token_limit = entry.weekly_token_limit
        row.daily_budget_usd = entry.daily_budget_usd
        row.weekly_budget_usd = entry.weekly_budget_usd
        row.daily_request_limit = entry.daily_request_limit
        row.encrypted_credentials = env
        row.credentials_sha256 = sha
        row.credentials_version = (row.credentials_version or 0) + 1
        row.token_expires_at = exp
        row.metadata_json = dict(entry.metadata_json)
        s.flush()
        rec = row_to_record(row)

    if routing_cache is not None:
        routing_cache.bump()
    else:
        rs.r.incr(f"{rs.p}{ROUTING_GEN_SUFFIX}")

    if entry.auth_method == "cli_oauth":
        mgr = SandboxManager(sandboxes_dir, keyring, AccountLeaseStore(rs))
        home, _, _ = mgr.prepare(rec, adapter)
        if provider_id == "zai_sub" and ambient_zcode_db and ambient_zcode_db.is_file():
            dst_db = home / ".zcode" / "cli" / "db" / "db.sqlite"
            if not dst_db.exists():
                dst_db.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ambient_zcode_db, dst_db)
    return rec


def build_direct_credentials(
    provider_id: str,
    *,
    auth_method: AuthMethod | None = None,
    api_key: str | None = None,
    oauth_token: str | None = None,
    region: str | None = None,
    base_url: str | None = None,
) -> tuple[AuthMethod, dict[str, Any], dict[str, Any]]:
    """Build non-interactive credentials for API-key, Coding-Plan-key, or Claude setup-token accounts."""
    prov = normalize_legacy_account_provider(provider_id)
    key = (api_key or "").strip()
    otok = (oauth_token or "").strip()
    clean_url = (base_url or "").strip().rstrip("/") or None

    if prov in _PROPRIETARY_OAUTH_PROVIDERS:
        raise ValueError(f"{prov} requires headless OAuth subscription login (API key mode is forbidden)")

    if prov == "claude_sub":
        if key:
            raise ValueError("claude_sub only accepts Claude subscription OAuth or oauth_token (API key mode is forbidden)")
        if not otok:
            raise ValueError("claude_sub direct creation requires subscription oauth_token (from `claude setup-token`)")
        return "cli_oauth", {"credentials_json": {}, "oauth_token": otok}, {}

    if prov == "zai_sub":
        if not key:
            raise ValueError("zai_sub direct creation requires coding_plan_key (api_key)")
        eff_region = region if region in ("global", "cn") else "global"
        creds: dict[str, Any] = {
            "credentials_json": {},
            "provider_config_json": {},
            "api_key": key,
            "monitor_api_key": key,
            "region": eff_region,
        }
        meta: dict[str, Any] = {"has_monitor_api_key": True, "region": eff_region}
        if clean_url:
            creds["base_url"] = clean_url
            meta["base_url_override"] = clean_url
        return "coding_plan_key", creds, meta

    if prov == "minimax_sub":
        if not key:
            raise ValueError("minimax_sub direct creation requires coding_plan_key (api_key)")
        eff_region = region if region in ("global", "cn") else "global"
        creds = {
            "auth_json": {},
            "credentials_json": {},
            "api_key": key,
            "region": eff_region,
        }
        meta = {"region": eff_region}
        if clean_url:
            creds["base_url"] = clean_url
            meta["base_url_override"] = clean_url
        return "coding_plan_key", creds, meta

    # Any named metered_api provider
    if not key:
        raise ValueError(f"{prov} requires api_key")
    eff_method: AuthMethod = auth_method or "api_key"
    creds = {"api_key": key}
    meta = {}
    if clean_url:
        creds["base_url"] = clean_url
        meta["base_url_override"] = clean_url
    return eff_method, creds, meta


def run_interactive_login_in_sandbox(
    provider_id: str,
    staging_home: Path,
    *,
    api_key: str | None = None,
    monitor_api_key: str | None = None,
    region: str | None = None,
    base_url: str | None = None,
) -> tuple[AuthMethod, dict[str, Any], dict[str, Any]]:
    """Run headless interactive CLI login inside a 0700 staging home and return ``(auth_method, creds, metadata)``."""
    prov = normalize_legacy_account_provider(provider_id)
    staging_home.mkdir(parents=True, exist_ok=True)
    os.chmod(staging_home, 0o700)
    env = os.environ.copy()

    if prov == "zai_sub":
        if api_key:
            return build_direct_credentials("zai_sub", api_key=api_key, region=region, base_url=base_url)
        env["ZCODE_DATA_BASE_DIR"] = str(staging_home)
        env["ZCODE_HOME"] = str(staging_home / ".zcode")
        target = "bigmodel" if region == "cn" else "zai"
        subprocess.run(["zcode", "login", target, "--no-browser"], env=env, check=True)
        creds, meta = extract_sandbox_login_credentials("zai_sub", staging_home, monitor_api_key=monitor_api_key)
        return "cli_oauth", creds, meta

    if prov == "agy":
        if api_key:
            raise ValueError("agy only supports Google OAuth subscription login (no API key mode)")
        env["HOME"] = str(staging_home)
        subprocess.run(["agy", "login", "--no-browser"], env=env, check=True)
        creds, meta = extract_sandbox_login_credentials("agy", staging_home)
        return "cli_oauth", creds, meta

    if prov == "codex_sub":
        if api_key:
            raise ValueError("codex_sub only supports ChatGPT OAuth subscription login (no API key mode)")
        env["CODEX_HOME"] = str(staging_home / ".codex")
        subprocess.run(["codex", "login", "--device-auth"], env=env, check=True)
        creds, meta = extract_sandbox_login_credentials("codex_sub", staging_home)
        return "cli_oauth", creds, meta

    if prov == "minimax_sub":
        if api_key:
            return build_direct_credentials("minimax_sub", api_key=api_key, region=region, base_url=base_url)
        env["HOME"] = str(staging_home)
        env["MINIMAX_DATA_DIR"] = str(staging_home / ".minimax")
        cmd = ["mcode", "login", "--no-browser"]
        if region in ("cn", "global"):
            cmd.extend(["--region", region])
        subprocess.run(cmd, env=env, check=True)
        creds, meta = extract_sandbox_login_credentials("minimax_sub", staging_home)
        return "cli_oauth", creds, meta

    if prov == "claude_sub":
        if api_key:
            raise ValueError("claude_sub only supports Claude subscription OAuth or setup-token (no API key mode)")
        from tlmc.agents.claudecode import resolve_claude_binary

        env["HOME"] = str(staging_home)
        env["CLAUDE_CONFIG_DIR"] = str(staging_home / ".claude")
        subprocess.run([resolve_claude_binary(), "auth", "login"], env=env, check=True)
        creds, meta = extract_sandbox_login_credentials("claude_sub", staging_home)
        return "cli_oauth", creds, meta

    return build_direct_credentials(prov, api_key=api_key, region=region, base_url=base_url)


def extract_sandbox_login_credentials(
    provider_id: str,
    staging_home: Path,
    *,
    monitor_api_key: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Read and validate credential artifacts created by a headless CLI login."""
    prov = normalize_legacy_account_provider(provider_id)
    if prov == "zai_sub":
        c_path = staging_home / ".zcode" / "v2" / "credentials.json"
        p_path = staging_home / ".zcode" / "v2" / "provider_config.json"
        if not c_path.is_file():
            raise ValueError("zai_sub login completed without credentials.json")
        cred_obj = json.loads(c_path.read_text(encoding="utf-8"))
        if not cred_obj:
            raise ValueError("zai_sub login wrote empty credentials.json")
        p_obj = json.loads(p_path.read_text(encoding="utf-8")) if p_path.is_file() else {}
        mkey = monitor_api_key.strip() if monitor_api_key and monitor_api_key.strip() else None
        return {
            "credentials_json": cred_obj,
            "provider_config_json": p_obj,
            "cli_config_json": None,
            "monitor_api_key": mkey,
            "zai_api_key": mkey,
        }, {"has_monitor_api_key": bool(mkey)}

    if prov == "agy":
        tok_path = staging_home / ".gemini" / "antigravity-cli" / "antigravity-oauth-token-unified"
        if not tok_path.is_file():
            raise ValueError("agy login completed without antigravity-oauth-token-unified")
        tok_obj = json.loads(tok_path.read_text(encoding="utf-8"))
        if not isinstance(tok_obj, dict) or not tok_obj.get("token"):
            raise ValueError("agy login wrote invalid token file")
        set_path = staging_home / ".gemini" / "antigravity-cli" / "settings.json"
        set_obj = json.loads(set_path.read_text(encoding="utf-8")) if set_path.is_file() else None
        return {"oauth_unified": tok_obj, "settings_json": set_obj}, {}

    if prov == "codex_sub":
        auth_path = staging_home / ".codex" / "auth.json"
        if not auth_path.is_file():
            raise ValueError("codex_sub login completed without auth.json")
        auth_obj = json.loads(auth_path.read_text(encoding="utf-8"))
        if not isinstance(auth_obj, dict) or not auth_obj:
            raise ValueError("codex_sub login wrote empty auth.json")
        if auth_obj.get("auth_mode") in ("apikey", "api_key"):
            raise ValueError("codex_sub requires ChatGPT OAuth subscription login")
        return {"auth_json": auth_obj}, {}

    if prov == "minimax_sub":
        auth_path = staging_home / ".minimax" / "auth.json"
        cred_path = staging_home / ".minimax" / "credentials.json"
        if not auth_path.is_file() and not cred_path.is_file():
            raise ValueError("minimax_sub login completed without auth.json or credentials.json")
        auth_obj = json.loads(auth_path.read_text(encoding="utf-8")) if auth_path.is_file() else {}
        cred_obj = json.loads(cred_path.read_text(encoding="utf-8")) if cred_path.is_file() else {}
        if not auth_obj and not cred_obj:
            raise ValueError("minimax_sub login wrote empty credentials")
        cfg_path = staging_home / ".minimax" / "config.yaml"
        return {
            "auth_json": auth_obj,
            "credentials_json": cred_obj,
            "config_yaml": cfg_path.read_text(encoding="utf-8") if cfg_path.is_file() else None,
        }, {}

    if prov == "claude_sub":
        cred_path = staging_home / ".claude" / ".credentials.json"
        if not cred_path.is_file():
            raise ValueError("claude_sub login completed without .credentials.json")
        cred_obj = json.loads(cred_path.read_text(encoding="utf-8"))
        if not isinstance(cred_obj, dict) or not cred_obj:
            raise ValueError("claude_sub login wrote empty .credentials.json")
        cfg_path = staging_home / ".claude.json"
        if not cfg_path.is_file():
            cfg_path = staging_home / ".claude" / ".claude.json"
        cfg_obj = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else None
        return {"credentials_json": cred_obj, "claude_json": cfg_obj}, {}

    raise ValueError(f"unsupported headless login provider: {provider_id}")
