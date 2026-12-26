"""Account onboarding: interactive headless sandbox login, ambient import, and bundle I/O."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, select

from tlmc.accounts.adapters.base import ProviderAdapter
from tlmc.accounts.crypto import MasterKeyRing
from tlmc.accounts.leases import AccountLeaseStore
from tlmc.accounts.models import AccountRecord, BundleAccountEntry, ProviderId
from tlmc.accounts.pool import row_to_record
from tlmc.accounts.sandbox import SandboxManager
from tlmc.agents.spec import normalize_legacy_account_provider
from tlmc.db.models import Account
from tlmc.db.session import session_scope
from tlmc.redis_state import RedisState

_ENV_VAR_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
_VALID_WIRE_APIS = frozenset({"chat_completions", "responses"})


def _normalize_models(models: list[str] | None) -> list[str]:
    if not models:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for raw in models:
        item = str(raw).strip()
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def default_roles_for(provider: ProviderId, has_fork: bool = False) -> list[str]:
    prov = normalize_legacy_account_provider(provider)
    if prov == "zai":
        return ["triage", "prover"]
    if prov == "agy":
        return ["reviewer"]
    if prov == "github":
        return ["sync", "submit"] if has_fork else ["sync"]
    return ["triage", "prover", "reviewer"]


def default_concurrency_for(provider: ProviderId) -> int:
    return 8 if provider == "github" else 2


def discover_ambient_entries(
    home_dir: Path,
    sk_path: Path,
    default_github_id: str,
    default_fork_repo: str,
    prefix: str = "ambient",
) -> list[BundleAccountEntry]:
    sk_raw = json.loads(sk_path.read_text(encoding="utf-8")) if sk_path.is_file() else {}
    entries: list[BundleAccountEntry] = []

    z_cred = home_dir / ".zcode" / "v2" / "credentials.json"
    if z_cred.is_file():
        z_prov = home_dir / ".zcode" / "v2" / "provider_config.json"
        z_cli = home_dir / ".zcode" / "cli" / "config.json"
        zai_key = sk_raw.get("ZAI_API_KEY") or sk_raw.get("zai_oauth_token")
        creds: dict[str, Any] = {
            "credentials_json": json.loads(z_cred.read_text(encoding="utf-8")),
            "provider_config_json": json.loads(z_prov.read_text(encoding="utf-8")) if z_prov.is_file() else {},
            "cli_config_json": json.loads(z_cli.read_text(encoding="utf-8")) if z_cli.is_file() else None,
            "zai_api_key": zai_key,
        }
        entries.append(
            BundleAccountEntry(
                name=f"{prefix}-zai",
                provider="zai",
                subject=None,
                roles=default_roles_for("zai"),
                priority=100,
                max_concurrent=2,
                weekly_min=None,
                five_hour_min=None,
                daily_token_limit=None,
                weekly_token_limit=None,
                daily_request_limit=None,
                metadata_json={"auth_mode": "oauth", "has_zai_api_key": bool(zai_key), "ambient_home": str(home_dir)},
                credentials=creds,
            )
        )

    agy_tok = home_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token-unified"
    if agy_tok.is_file():
        oauth_obj = json.loads(agy_tok.read_text(encoding="utf-8"))
        agy_set = home_dir / ".gemini" / "antigravity-cli" / "settings.json"
        entries.append(
            BundleAccountEntry(
                name=f"{prefix}-agy",
                provider="agy",
                subject=oauth_obj.get("id_token_email"),
                roles=default_roles_for("agy"),
                priority=100,
                max_concurrent=2,
                weekly_min=None,
                five_hour_min=None,
                daily_token_limit=None,
                weekly_token_limit=None,
                daily_request_limit=None,
                metadata_json={"auth_mode": "oauth"},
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
            entries.append(
                BundleAccountEntry(
                    name=f"{prefix}-codex",
                    provider="codex_sub",
                    subject=subj,
                    roles=default_roles_for("codex_sub"),
                    priority=100,
                    max_concurrent=2,
                    weekly_min=None,
                    five_hour_min=None,
                    daily_token_limit=None,
                    weekly_token_limit=None,
                    daily_request_limit=None,
                    metadata_json={"auth_mode": auth_obj.get("auth_mode") or "chatgpt"},
                    credentials={"auth_json": auth_obj},
                )
            )

    mc_auth = home_dir / ".minimax" / "auth.json"
    mc_cred = home_dir / ".minimax" / "credentials.json"
    if mc_auth.is_file() or mc_cred.is_file():
        mc_cfg_path = home_dir / ".minimax" / "config.yaml"
        entries.append(
            BundleAccountEntry(
                name=f"{prefix}-minimax",
                provider="minimax",
                subject=None,
                roles=default_roles_for("minimax"),
                priority=100,
                max_concurrent=2,
                weekly_min=None,
                five_hour_min=None,
                daily_token_limit=None,
                weekly_token_limit=None,
                daily_request_limit=None,
                metadata_json={"auth_mode": "oauth"},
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
            entries.append(
                BundleAccountEntry(
                    name=f"{prefix}-claude",
                    provider="claude_sub",
                    subject=cc_subj,
                    roles=default_roles_for("claude_sub"),
                    priority=100,
                    max_concurrent=2,
                    weekly_min=None,
                    five_hour_min=None,
                    daily_token_limit=None,
                    weekly_token_limit=None,
                    daily_request_limit=None,
                    metadata_json={"auth_mode": "oauth"},
                    credentials={"credentials_json": cc_obj, "claude_json": cc_cfg},
                )
            )

    gh_tok = sk_raw.get("github_token")
    if gh_tok and gh_tok != "github_pat_CHANGE_ME":
        entries.append(
            BundleAccountEntry(
                name=f"{prefix}-github",
                provider="github",
                subject=default_github_id,
                roles=default_roles_for("github", has_fork=bool(default_fork_repo)),
                priority=100,
                max_concurrent=8,
                weekly_min=None,
                five_hour_min=None,
                daily_token_limit=None,
                weekly_token_limit=None,
                daily_request_limit=None,
                metadata_json={"github_id": default_github_id, "fork_repo": default_fork_repo},
                credentials={"token": gh_tok, "github_id": default_github_id, "fork_repo": default_fork_repo},
            )
        )
    return entries


def upsert_account_entry(
    engine: Engine,
    rs: RedisState,
    keyring: MasterKeyRing,
    adapters: dict[str, ProviderAdapter],
    sandboxes_dir: Path,
    entry: BundleAccountEntry,
    overwrite: bool = False,
    ambient_zcode_db: Path | None = None,
) -> AccountRecord:
    provider: ProviderId = normalize_legacy_account_provider(entry.provider)  # type: ignore[assignment]
    adapter = adapters[provider]
    exp = adapter.infer_expiry(entry.credentials)
    subj = entry.subject or adapter.infer_subject(entry.credentials)
    with session_scope(engine) as s:
        existing = s.scalar(select(Account).where(Account.name == entry.name))
        if existing is not None and not overwrite:
            raise ValueError(f"account {entry.name!r} already exists (pass overwrite=True to replace)")
        row = existing or Account(
            id=uuid.uuid4(),
            name=entry.name,
            provider=provider,
            encrypted_credentials="",
            credentials_sha256="",
        )
        if existing is None:
            s.add(row)
            s.flush()
        env, sha = keyring.encrypt_json(row.id, provider, entry.credentials)
        row.provider = provider
        row.subject = subj
        row.roles = list(entry.roles)
        row.priority = entry.priority
        row.status = "active"
        row.status_reason = None
        row.cooldown_until = None
        row.max_concurrent = entry.max_concurrent
        row.weekly_min = entry.weekly_min
        row.five_hour_min = entry.five_hour_min
        row.daily_token_limit = entry.daily_token_limit
        row.weekly_token_limit = entry.weekly_token_limit
        row.daily_request_limit = entry.daily_request_limit
        row.encrypted_credentials = env
        row.credentials_sha256 = sha
        row.credentials_version = (row.credentials_version or 0) + 1
        row.token_expires_at = exp
        row.metadata_json = dict(entry.metadata_json)
        s.flush()
        rec = row_to_record(row)

    if provider != "github":
        mgr = SandboxManager(sandboxes_dir, keyring, AccountLeaseStore(rs))
        home, _, _ = mgr.prepare(rec, adapter)
        if provider == "zai" and ambient_zcode_db and ambient_zcode_db.is_file():
            dst_db = home / ".zcode" / "cli" / "db" / "db.sqlite"
            if not dst_db.exists():
                dst_db.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ambient_zcode_db, dst_db)
    return rec


def run_interactive_login_in_sandbox(
    provider: ProviderId,
    staging_home: Path,
    api_key: str | None = None,
    zai_api_key: str | None = None,
    github_id: str | None = None,
    fork_repo: str | None = None,
    region: str | None = None,
    base_url: str | None = None,
    wire_api: str | None = None,
    models: list[str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run headless interactive CLI login inside a 0700 staging home and return `(creds, metadata)`."""
    prov: ProviderId = normalize_legacy_account_provider(provider)  # type: ignore[assignment]
    staging_home.mkdir(parents=True, exist_ok=True)
    os.chmod(staging_home, 0o700)
    env = os.environ.copy()

    if prov == "github":
        if not api_key or not github_id:
            raise ValueError("github login requires token and --github-id")
        creds = {"token": api_key.strip(), "github_id": github_id.strip(), "fork_repo": fork_repo}
        meta = {"github_id": github_id.strip(), "fork_repo": fork_repo}
        return creds, meta

    if prov in ("openai_compat", "anthropic_compat", "gemini_api"):
        return build_direct_credentials(
            prov,
            api_key=api_key,
            base_url=base_url,
            wire_api=wire_api,
            models=models,
        )

    if prov == "zai":
        if api_key:
            return build_direct_credentials(
                "zai",
                api_key=api_key,
                region=region,
                base_url=base_url,
                models=models,
            )
        env["ZCODE_DATA_BASE_DIR"] = str(staging_home)
        env["ZCODE_HOME"] = str(staging_home / ".zcode")
        target = "bigmodel" if region == "cn" else "zai"
        subprocess.run(["zcode", "login", target, "--no-browser"], env=env, check=True)
        return extract_sandbox_login_credentials("zai", staging_home, zai_api_key=zai_api_key)

    if prov == "agy":
        if api_key:
            raise ValueError("agy only supports Google OAuth subscription login (no API key mode)")
        env["HOME"] = str(staging_home)
        subprocess.run(["agy", "login", "--no-browser"], env=env, check=True)
        return extract_sandbox_login_credentials("agy", staging_home)

    if prov == "codex_sub":
        if api_key:
            raise ValueError("codex_sub only supports ChatGPT OAuth subscription login (no API key mode)")
        env["CODEX_HOME"] = str(staging_home / ".codex")
        subprocess.run(["codex", "login", "--device-auth"], env=env, check=True)
        return extract_sandbox_login_credentials("codex_sub", staging_home)

    if prov == "minimax":
        if api_key:
            return build_direct_credentials(
                "minimax",
                api_key=api_key,
                region=region,
                base_url=base_url,
                models=models,
            )
        env["HOME"] = str(staging_home)
        env["MINIMAX_DATA_DIR"] = str(staging_home / ".minimax")
        cmd = ["mcode", "login", "--no-browser"]
        if region in ("cn", "global"):
            cmd.extend(["--region", region])
        subprocess.run(cmd, env=env, check=True)
        return extract_sandbox_login_credentials("minimax", staging_home)

    if prov == "claude_sub":
        if api_key:
            raise ValueError("claude_sub only supports Claude subscription OAuth or setup-token (no API key mode)")
        from tlmc.agents.claudecode import resolve_claude_binary

        env["HOME"] = str(staging_home)
        env["CLAUDE_CONFIG_DIR"] = str(staging_home / ".claude")
        subprocess.run([resolve_claude_binary(), "auth", "login"], env=env, check=True)
        return extract_sandbox_login_credentials("claude_sub", staging_home)

    raise ValueError(f"unsupported provider: {provider}")


def build_direct_credentials(
    provider: ProviderId,
    *,
    api_key: str | None = None,
    oauth_token: str | None = None,
    api_key_env: str | None = None,
    github_id: str | None = None,
    fork_repo: str | None = None,
    base_url: str | None = None,
    region: str | None = None,
    wire_api: str | None = None,
    models: list[str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build non-interactive credentials for open API providers, Claude subscription token, or GitHub PAT."""
    prov = normalize_legacy_account_provider(provider)
    key = (api_key or "").strip()
    otok = (oauth_token or "").strip()
    clean_url = (base_url or "").strip().rstrip("/") or None
    clean_models = _normalize_models(models)

    if prov == "github":
        gh_id = (github_id or "").strip()
        if not key or not gh_id:
            raise ValueError("github account creation requires api_key (PAT) and github_id")
        fork = (fork_repo or "").strip() or None
        creds: dict[str, Any] = {"token": key, "github_id": gh_id, "fork_repo": fork}
        meta: dict[str, Any] = {"github_id": gh_id, "fork_repo": fork}
        return creds, meta

    if prov in ("agy", "codex_sub"):
        raise ValueError(f"{prov} requires headless OAuth subscription login (API key mode is forbidden)")

    if prov == "claude_sub":
        if key:
            raise ValueError("claude_sub only accepts Claude subscription OAuth or oauth_token (API key mode is forbidden)")
        if not otok:
            raise ValueError("claude_sub direct creation requires subscription oauth_token (from `claude setup-token`)")
        return {"credentials_json": {}, "oauth_token": otok}, {"auth_mode": "oauth_token"}

    if prov == "zai":
        if not key:
            raise ValueError("zai direct creation requires api_key")
        eff_region = region if region in ("global", "cn") else "global"
        creds = {
            "credentials_json": {},
            "provider_config_json": {},
            "api_key": key,
            "zai_api_key": key,
            "region": eff_region,
        }
        meta = {"auth_mode": "api_key", "has_zai_api_key": True, "region": eff_region}
        if clean_url:
            creds["base_url"] = clean_url
            meta["base_url"] = clean_url
        if clean_models:
            meta["models"] = clean_models
        return creds, meta

    if prov == "minimax":
        if not key:
            raise ValueError("minimax direct creation requires api_key")
        eff_region = region if region in ("global", "cn") else "global"
        creds = {
            "auth_json": {},
            "credentials_json": {},
            "api_key": key,
            "region": eff_region,
        }
        meta = {"auth_mode": "api_key", "region": eff_region}
        if clean_url:
            creds["base_url"] = clean_url
            meta["base_url"] = clean_url
        if clean_models:
            meta["models"] = clean_models
        return creds, meta

    if prov == "openai_compat":
        if not key:
            raise ValueError("openai_compat requires api_key")
        from tlmc.accounts.adapters.open_api import normalize_openai_compat_base_url

        eff_url = normalize_openai_compat_base_url(clean_url) or "https://api.openai.com/v1"
        eff_wire = (wire_api or "chat_completions").strip().lower()
        if eff_wire not in _VALID_WIRE_APIS:
            raise ValueError(f"wire_api must be one of {sorted(_VALID_WIRE_APIS)}")
        creds = {"api_key": key, "base_url": eff_url, "wire_api": eff_wire}
        meta = {"auth_mode": "api_key", "base_url": eff_url, "wire_api": eff_wire}
        if clean_models:
            meta["models"] = clean_models
        return creds, meta

    if prov == "anthropic_compat":
        if not key:
            raise ValueError("anthropic_compat requires api_key")
        eff_url = clean_url or "https://api.anthropic.com"
        creds = {"api_key": key, "base_url": eff_url}
        meta = {"auth_mode": "api_key", "base_url": eff_url}
        if clean_models:
            meta["models"] = clean_models
        return creds, meta

    if prov == "gemini_api":
        if not key:
            raise ValueError("gemini_api requires api_key")
        eff_url = clean_url or "https://generativelanguage.googleapis.com/v1beta"
        creds = {"api_key": key, "base_url": eff_url}
        meta = {"auth_mode": "api_key", "base_url": eff_url}
        if clean_models:
            meta["models"] = clean_models
        return creds, meta

    raise ValueError(f"unsupported provider: {provider}")


def extract_sandbox_login_credentials(
    provider: ProviderId,
    staging_home: Path,
    *,
    zai_api_key: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Read and validate credential artifacts created by a headless CLI login."""
    prov = normalize_legacy_account_provider(provider)
    if prov == "zai":
        c_path = staging_home / ".zcode" / "v2" / "credentials.json"
        p_path = staging_home / ".zcode" / "v2" / "provider_config.json"
        if not c_path.is_file():
            raise ValueError("zai login completed without credentials.json")
        cred_obj = json.loads(c_path.read_text(encoding="utf-8"))
        if not cred_obj:
            raise ValueError("zai login wrote empty credentials.json")
        p_obj = json.loads(p_path.read_text(encoding="utf-8")) if p_path.is_file() else {}
        zkey = zai_api_key.strip() if zai_api_key and zai_api_key.strip() else None
        return {
            "credentials_json": cred_obj,
            "provider_config_json": p_obj,
            "cli_config_json": None,
            "zai_api_key": zkey,
        }, {"auth_mode": "oauth", "has_zai_api_key": bool(zkey)}

    if prov == "agy":
        tok_path = staging_home / ".gemini" / "antigravity-cli" / "antigravity-oauth-token-unified"
        if not tok_path.is_file():
            raise ValueError("agy login completed without antigravity-oauth-token-unified")
        tok_obj = json.loads(tok_path.read_text(encoding="utf-8"))
        if not isinstance(tok_obj, dict) or not tok_obj.get("token"):
            raise ValueError("agy login wrote invalid token file")
        set_path = staging_home / ".gemini" / "antigravity-cli" / "settings.json"
        set_obj = json.loads(set_path.read_text(encoding="utf-8")) if set_path.is_file() else None
        return {"oauth_unified": tok_obj, "settings_json": set_obj}, {"auth_mode": "oauth"}

    if prov == "codex_sub":
        auth_path = staging_home / ".codex" / "auth.json"
        if not auth_path.is_file():
            raise ValueError("codex_sub login completed without auth.json")
        auth_obj = json.loads(auth_path.read_text(encoding="utf-8"))
        if not isinstance(auth_obj, dict) or not auth_obj:
            raise ValueError("codex_sub login wrote empty auth.json")
        if auth_obj.get("auth_mode") in ("apikey", "api_key"):
            raise ValueError("codex_sub requires ChatGPT OAuth subscription login")
        return {"auth_json": auth_obj}, {"auth_mode": auth_obj.get("auth_mode") or "chatgpt"}

    if prov == "minimax":
        auth_path = staging_home / ".minimax" / "auth.json"
        cred_path = staging_home / ".minimax" / "credentials.json"
        if not auth_path.is_file() and not cred_path.is_file():
            raise ValueError("minimax login completed without auth.json or credentials.json")
        auth_obj = json.loads(auth_path.read_text(encoding="utf-8")) if auth_path.is_file() else {}
        cred_obj = json.loads(cred_path.read_text(encoding="utf-8")) if cred_path.is_file() else {}
        if not auth_obj and not cred_obj:
            raise ValueError("minimax login wrote empty credentials")
        cfg_path = staging_home / ".minimax" / "config.yaml"
        return {
            "auth_json": auth_obj,
            "credentials_json": cred_obj,
            "config_yaml": cfg_path.read_text(encoding="utf-8") if cfg_path.is_file() else None,
        }, {"auth_mode": "oauth"}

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
        return {"credentials_json": cred_obj, "claude_json": cfg_obj}, {"auth_mode": "oauth"}

    raise ValueError(f"unsupported headless login provider: {provider}")
