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
from tlmc.db.models import Account
from tlmc.db.session import session_scope
from tlmc.redis_state import RedisState


def default_roles_for(provider: ProviderId, has_fork: bool = False) -> list[str]:
    if provider == "zcode":
        return ["triage", "prover"]
    if provider == "agy":
        return ["reviewer"]
    if provider in ("codex", "opencode", "mcode", "claudecode"):
        return ["triage", "prover", "reviewer"]
    return ["sync", "submit"] if has_fork else ["sync"]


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
        entries.append(BundleAccountEntry(
            name=f"{prefix}-zcode", provider="zcode", subject=None,
            roles=default_roles_for("zcode"), priority=100, max_concurrent=2,
            weekly_min=None, five_hour_min=None, daily_token_limit=None,
            weekly_token_limit=None, daily_request_limit=None,
            metadata_json={"has_zai_api_key": bool(zai_key), "ambient_home": str(home_dir)},
            credentials=creds,
        ))

    agy_tok = home_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token-unified"
    if agy_tok.is_file():
        oauth_obj = json.loads(agy_tok.read_text(encoding="utf-8"))
        agy_set = home_dir / ".gemini" / "antigravity-cli" / "settings.json"
        entries.append(BundleAccountEntry(
            name=f"{prefix}-agy", provider="agy", subject=oauth_obj.get("id_token_email"),
            roles=default_roles_for("agy"), priority=100, max_concurrent=2,
            weekly_min=None, five_hour_min=None, daily_token_limit=None,
            weekly_token_limit=None, daily_request_limit=None,
            metadata_json={},
            credentials={
                "oauth_unified": oauth_obj,
                "settings_json": json.loads(agy_set.read_text(encoding="utf-8")) if agy_set.is_file() else None,
            },
        ))

    cx_auth = home_dir / ".codex" / "auth.json"
    if cx_auth.is_file():
        auth_obj = json.loads(cx_auth.read_text(encoding="utf-8"))
        subj = (auth_obj.get("tokens") or {}).get("account_id") or auth_obj.get("auth_mode")
        entries.append(BundleAccountEntry(
            name=f"{prefix}-codex", provider="codex", subject=subj,
            roles=default_roles_for("codex"), priority=100, max_concurrent=2,
            weekly_min=None, five_hour_min=None, daily_token_limit=None,
            weekly_token_limit=None, daily_request_limit=None,
            metadata_json={"auth_mode": auth_obj.get("auth_mode") or "chatgpt"},
            credentials={"auth_json": auth_obj},
        ))

    oc_auth = home_dir / ".local" / "share" / "opencode" / "auth.json"
    if oc_auth.is_file():
        oc_obj = json.loads(oc_auth.read_text(encoding="utf-8"))
        oc_cfg_path = home_dir / ".config" / "opencode" / "opencode.json"
        oc_cfg = json.loads(oc_cfg_path.read_text(encoding="utf-8")) if oc_cfg_path.is_file() else None
        entries.append(BundleAccountEntry(
            name=f"{prefix}-opencode", provider="opencode", subject=None,
            roles=default_roles_for("opencode"), priority=100, max_concurrent=2,
            weekly_min=None, five_hour_min=None, daily_token_limit=None,
            weekly_token_limit=None, daily_request_limit=None,
            metadata_json={},
            credentials={"auth_json": oc_obj, "config_json": oc_cfg},
        ))

    mc_auth = home_dir / ".minimax" / "auth.json"
    mc_cred = home_dir / ".minimax" / "credentials.json"
    if mc_auth.is_file() or mc_cred.is_file():
        mc_cfg_path = home_dir / ".minimax" / "config.yaml"
        entries.append(BundleAccountEntry(
            name=f"{prefix}-mcode", provider="mcode", subject=None,
            roles=default_roles_for("mcode"), priority=100, max_concurrent=2,
            weekly_min=None, five_hour_min=None, daily_token_limit=None,
            weekly_token_limit=None, daily_request_limit=None,
            metadata_json={},
            credentials={
                "auth_json": json.loads(mc_auth.read_text(encoding="utf-8")) if mc_auth.is_file() else {},
                "credentials_json": json.loads(mc_cred.read_text(encoding="utf-8")) if mc_cred.is_file() else {},
                "config_yaml": mc_cfg_path.read_text(encoding="utf-8") if mc_cfg_path.is_file() else None,
            },
        ))

    cc_cred = home_dir / ".claude" / ".credentials.json"
    if cc_cred.is_file():
        cc_obj = json.loads(cc_cred.read_text(encoding="utf-8"))
        cc_cfg_path = home_dir / ".claude.json"
        if not cc_cfg_path.is_file():
            cc_cfg_path = home_dir / ".claude" / ".claude.json"
        cc_cfg = json.loads(cc_cfg_path.read_text(encoding="utf-8")) if cc_cfg_path.is_file() else None
        cc_subj = ((cc_cfg or {}).get("oauthAccount") or {}).get("emailAddress")
        entries.append(BundleAccountEntry(
            name=f"{prefix}-claudecode", provider="claudecode", subject=cc_subj,
            roles=default_roles_for("claudecode"), priority=100, max_concurrent=2,
            weekly_min=None, five_hour_min=None, daily_token_limit=None,
            weekly_token_limit=None, daily_request_limit=None,
            metadata_json={},
            credentials={"credentials_json": cc_obj, "claude_json": cc_cfg},
        ))

    gh_tok = sk_raw.get("github_token")
    if gh_tok and gh_tok != "github_pat_CHANGE_ME":
        entries.append(BundleAccountEntry(
            name=f"{prefix}-github", provider="github", subject=default_github_id,
            roles=default_roles_for("github", has_fork=bool(default_fork_repo)),
            priority=100, max_concurrent=8, weekly_min=None, five_hour_min=None,
            daily_token_limit=None, weekly_token_limit=None, daily_request_limit=None,
            metadata_json={"github_id": default_github_id, "fork_repo": default_fork_repo},
            credentials={"token": gh_tok, "github_id": default_github_id, "fork_repo": default_fork_repo},
        ))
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
    adapter = adapters[entry.provider]
    exp = adapter.infer_expiry(entry.credentials)
    subj = entry.subject or adapter.infer_subject(entry.credentials)
    with session_scope(engine) as s:
        existing = s.scalar(select(Account).where(Account.name == entry.name))
        if existing is not None and not overwrite:
            raise ValueError(f"account {entry.name!r} already exists (pass overwrite=True to replace)")
        row = existing or Account(id=uuid.uuid4(), name=entry.name, provider=entry.provider,
                                  encrypted_credentials="", credentials_sha256="")
        if existing is None:
            s.add(row)
            s.flush()
        env, sha = keyring.encrypt_json(row.id, entry.provider, entry.credentials)
        row.provider = entry.provider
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

    if entry.provider != "github":
        mgr = SandboxManager(sandboxes_dir, keyring, AccountLeaseStore(rs))
        home, _, _ = mgr.prepare(rec, adapter)
        # Preserve ambient ZCode session DB so any existing in-flight session remains resumable
        if entry.provider == "zcode" and ambient_zcode_db and ambient_zcode_db.is_file():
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
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run headless interactive CLI login inside a 0700 staging home and return `(creds, metadata)`."""
    staging_home.mkdir(parents=True, exist_ok=True)
    os.chmod(staging_home, 0o700)
    env = os.environ.copy()

    if provider == "github":
        if not api_key or not github_id:
            raise ValueError("github login requires token and --github-id")
        creds = {"token": api_key.strip(), "github_id": github_id.strip(), "fork_repo": fork_repo}
        meta = {"github_id": github_id.strip(), "fork_repo": fork_repo}
        return creds, meta

    if provider == "zcode":
        env["ZCODE_DATA_BASE_DIR"] = str(staging_home)
        env["ZCODE_HOME"] = str(staging_home / ".zcode")
        subprocess.run(["zcode", "login", "zai", "--no-browser"], env=env, check=True)
        c_path = staging_home / ".zcode" / "v2" / "credentials.json"
        p_path = staging_home / ".zcode" / "v2" / "provider_config.json"
        creds = {
            "credentials_json": json.loads(c_path.read_text(encoding="utf-8")),
            "provider_config_json": json.loads(p_path.read_text(encoding="utf-8")) if p_path.is_file() else {},
            "cli_config_json": None,
            "zai_api_key": zai_api_key.strip() if zai_api_key else None,
        }
        return creds, {"has_zai_api_key": bool(zai_api_key)}

    if provider == "agy":
        env["HOME"] = str(staging_home)
        subprocess.run(["agy", "login", "--no-browser"], env=env, check=True)
        tok_path = staging_home / ".gemini" / "antigravity-cli" / "antigravity-oauth-token-unified"
        return {"oauth_unified": json.loads(tok_path.read_text(encoding="utf-8")), "settings_json": None}, {}

    if provider == "codex":
        env["CODEX_HOME"] = str(staging_home / ".codex")
        if api_key:
            subprocess.run(["codex", "login", "--with-api-key"], input=api_key.strip() + "\n",
                           text=True, env=env, check=True)
        else:
            subprocess.run(["codex", "login", "--device-auth"], env=env, check=True)
        auth_obj = json.loads((staging_home / ".codex" / "auth.json").read_text(encoding="utf-8"))
        return {"auth_json": auth_obj}, {"auth_mode": auth_obj.get("auth_mode") or "chatgpt"}

    if provider == "opencode":
        env["HOME"] = str(staging_home)
        env["XDG_DATA_HOME"] = str(staging_home / ".local" / "share")
        env["XDG_CONFIG_HOME"] = str(staging_home / ".config")
        env["OPENCODE_DATA_DIR"] = str(staging_home / ".local" / "share" / "opencode")
        if api_key:
            return {"auth_json": {}, "api_key": api_key.strip()}, {"auth_mode": "api_key"}
        subprocess.run(["opencode", "auth", "login"], env=env, check=True)
        auth_path = staging_home / ".local" / "share" / "opencode" / "auth.json"
        auth_obj = json.loads(auth_path.read_text(encoding="utf-8")) if auth_path.is_file() else {}
        return {"auth_json": auth_obj, "config_json": None}, {"auth_mode": "oauth"}

    if provider == "mcode":
        env["HOME"] = str(staging_home)
        env["MINIMAX_DATA_DIR"] = str(staging_home / ".minimax")
        if api_key:
            return {"auth_json": {}, "credentials_json": {}, "api_key": api_key.strip()}, {"auth_mode": "api_key"}
        subprocess.run(["mcode", "login", "--no-browser"], env=env, check=True)
        return extract_sandbox_login_credentials(provider, staging_home)

    if provider == "claudecode":
        from tlmc.agents.claudecode import resolve_claude_binary

        env["HOME"] = str(staging_home)
        env["CLAUDE_CONFIG_DIR"] = str(staging_home / ".claude")
        if api_key:
            return {"credentials_json": {}, "api_key": api_key.strip()}, {"auth_mode": "api_key"}
        subprocess.run([resolve_claude_binary(), "auth", "login"], env=env, check=True)
        return extract_sandbox_login_credentials(provider, staging_home)

    raise ValueError(f"unsupported provider: {provider}")


_ENV_VAR_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")


def build_direct_credentials(
    provider: ProviderId,
    *,
    api_key: str | None = None,
    oauth_token: str | None = None,
    api_key_env: str | None = None,
    github_id: str | None = None,
    fork_repo: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build non-interactive API-key, token, or PAT credentials for a provider."""
    key = (api_key or "").strip()
    otok = (oauth_token or "").strip()

    if provider == "github":
        gh_id = (github_id or "").strip()
        if not key or not gh_id:
            raise ValueError("github account creation requires api_key (PAT) and github_id")
        fork = (fork_repo or "").strip() or None
        creds: dict[str, Any] = {"token": key, "github_id": gh_id, "fork_repo": fork}
        meta: dict[str, Any] = {"github_id": gh_id, "fork_repo": fork}
        return creds, meta

    if provider == "codex":
        if not key:
            raise ValueError("codex direct creation requires api_key")
        creds = {
            "auth_json": {
                "auth_mode": "apikey",
                "OPENAI_API_KEY": key,
                "tokens": None,
            }
        }
        return creds, {"auth_mode": "apikey"}

    if provider == "claudecode":
        if not key and not otok:
            raise ValueError("claudecode direct creation requires api_key or oauth_token")
        creds = {"credentials_json": {}}
        if key:
            creds["api_key"] = key
        if otok:
            creds["oauth_token"] = otok
        auth_mode = "oauth_token" if (otok and not key) else "api_key"
        return creds, {"auth_mode": auth_mode}

    if provider == "mcode":
        if not key:
            raise ValueError("mcode direct creation requires api_key")
        return {"auth_json": {}, "credentials_json": {}, "api_key": key}, {"auth_mode": "api_key"}

    if provider == "opencode":
        if not key:
            raise ValueError("opencode direct creation requires api_key")
        env_name = (api_key_env or "OPENCODE_API_KEY").strip()
        if not _ENV_VAR_NAME_RE.match(env_name):
            raise ValueError("api_key_env must match ^[A-Z][A-Z0-9_]{1,63}$")
        return {
            "auth_json": {},
            "api_key": key,
            "api_key_env": env_name,
        }, {"auth_mode": "api_key"}

    if provider in ("zcode", "agy"):
        raise ValueError(f"{provider} requires headless OAuth login")

    raise ValueError(f"unsupported provider: {provider}")


def extract_sandbox_login_credentials(
    provider: ProviderId,
    staging_home: Path,
    *,
    zai_api_key: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Read and validate credential artifacts created by a headless CLI login."""
    if provider == "zcode":
        c_path = staging_home / ".zcode" / "v2" / "credentials.json"
        p_path = staging_home / ".zcode" / "v2" / "provider_config.json"
        if not c_path.is_file():
            raise ValueError("zcode login completed without credentials.json")
        cred_obj = json.loads(c_path.read_text(encoding="utf-8"))
        if not cred_obj:
            raise ValueError("zcode login wrote empty credentials.json")
        p_obj = json.loads(p_path.read_text(encoding="utf-8")) if p_path.is_file() else {}
        zkey = zai_api_key.strip() if zai_api_key and zai_api_key.strip() else None
        return {
            "credentials_json": cred_obj,
            "provider_config_json": p_obj,
            "cli_config_json": None,
            "zai_api_key": zkey,
        }, {"has_zai_api_key": bool(zkey)}

    if provider == "agy":
        tok_path = staging_home / ".gemini" / "antigravity-cli" / "antigravity-oauth-token-unified"
        if not tok_path.is_file():
            raise ValueError("agy login completed without antigravity-oauth-token-unified")
        tok_obj = json.loads(tok_path.read_text(encoding="utf-8"))
        if not isinstance(tok_obj, dict) or not tok_obj.get("token"):
            raise ValueError("agy login wrote invalid token file")
        set_path = staging_home / ".gemini" / "antigravity-cli" / "settings.json"
        set_obj = json.loads(set_path.read_text(encoding="utf-8")) if set_path.is_file() else None
        return {"oauth_unified": tok_obj, "settings_json": set_obj}, {}

    if provider == "codex":
        auth_path = staging_home / ".codex" / "auth.json"
        if not auth_path.is_file():
            raise ValueError("codex login completed without auth.json")
        auth_obj = json.loads(auth_path.read_text(encoding="utf-8"))
        if not isinstance(auth_obj, dict) or not auth_obj:
            raise ValueError("codex login wrote empty auth.json")
        return {"auth_json": auth_obj}, {"auth_mode": auth_obj.get("auth_mode") or "chatgpt"}

    if provider == "opencode":
        auth_path = staging_home / ".local" / "share" / "opencode" / "auth.json"
        if not auth_path.is_file():
            raise ValueError("opencode login completed without auth.json")
        auth_obj = json.loads(auth_path.read_text(encoding="utf-8"))
        if not isinstance(auth_obj, dict) or not auth_obj:
            raise ValueError("opencode login wrote empty auth.json")
        cfg_path = staging_home / ".config" / "opencode" / "opencode.json"
        cfg_obj = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else None
        return {"auth_json": auth_obj, "config_json": cfg_obj}, {"auth_mode": "oauth"}

    if provider == "mcode":
        auth_path = staging_home / ".minimax" / "auth.json"
        cred_path = staging_home / ".minimax" / "credentials.json"
        if not auth_path.is_file() and not cred_path.is_file():
            raise ValueError("mcode login completed without auth.json or credentials.json")
        auth_obj = json.loads(auth_path.read_text(encoding="utf-8")) if auth_path.is_file() else {}
        cred_obj = json.loads(cred_path.read_text(encoding="utf-8")) if cred_path.is_file() else {}
        if not auth_obj and not cred_obj:
            raise ValueError("mcode login wrote empty credentials")
        cfg_path = staging_home / ".minimax" / "config.yaml"
        return {
            "auth_json": auth_obj,
            "credentials_json": cred_obj,
            "config_yaml": cfg_path.read_text(encoding="utf-8") if cfg_path.is_file() else None,
        }, {"auth_mode": "oauth"}

    if provider == "claudecode":
        cred_path = staging_home / ".claude" / ".credentials.json"
        if not cred_path.is_file():
            raise ValueError("claudecode login completed without .credentials.json")
        cred_obj = json.loads(cred_path.read_text(encoding="utf-8"))
        if not isinstance(cred_obj, dict) or not cred_obj:
            raise ValueError("claudecode login wrote empty .credentials.json")
        cfg_path = staging_home / ".claude.json"
        if not cfg_path.is_file():
            cfg_path = staging_home / ".claude" / ".claude.json"
        cfg_obj = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else None
        return {"credentials_json": cred_obj, "claude_json": cfg_obj}, {"auth_mode": "oauth"}

    raise ValueError(f"unsupported provider: {provider}")
