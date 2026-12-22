"""Account onboarding: interactive headless sandbox login, ambient import, and bundle I/O."""

from __future__ import annotations

import json
import os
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
    if provider == "codex":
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

    raise ValueError(f"unsupported provider: {provider}")
