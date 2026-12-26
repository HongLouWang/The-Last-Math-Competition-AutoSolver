"""Persistent 0700 per-(account, coding_agent) CLI sandboxes with bidirectional token-rotation sync."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import uuid
from pathlib import Path
from typing import Any, Protocol

from tlmc.accounts.crypto import MasterKeyRing, canonical_sha256
from tlmc.accounts.leases import AccountLeaseStore
from tlmc.accounts.models import AccountRecord

LEGACY_SANDBOX_PROVIDER_DIR: dict[str, tuple[str, str]] = {
    # (provider_id -> (legacy_dir_name, native_coding_agent))
    "zai_sub": ("zcode", "zcode"),
    "zai": ("zcode", "zcode"),
    "agy": ("agy", "agy"),
    "codex_sub": ("codex", "codex"),
    "minimax_sub": ("mcode", "mcode"),
    "minimax": ("mcode", "mcode"),
    "claude_sub": ("claudecode", "claudecode"),
}


class SandboxFileAdapter(Protocol):
    def watched_files(self, home: Path) -> dict[str, Path]: ...
    def materialize(self, home: Path, creds: dict[str, Any]) -> dict[str, Path]: ...
    def extract_from_sandbox(self, home: Path, prior_creds: dict[str, Any]) -> dict[str, Any] | None: ...


def _file_sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def atomic_write_0600(path: Path, data: bytes | str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = data.encode("utf-8") if isinstance(data, str) else data
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        os.chmod(fd, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
        os.replace(tmp_name, path)
    except BaseException:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def resolve_sandbox_root(
    base_dir: Path,
    provider: str,
    account_id: uuid.UUID,
    coding_agent: str | None = None,
) -> Path:
    """Resolve sandbox root with backward-compatible reuse of legacy single-level native CLI homes."""
    legacy = LEGACY_SANDBOX_PROVIDER_DIR.get(provider)
    if legacy is not None:
        legacy_dir, native_cli = legacy
        if coding_agent is None or coding_agent == native_cli:
            legacy_root = base_dir / legacy_dir / str(account_id)
            if (legacy_root / "home").is_dir():
                return legacy_root
            if coding_agent is None:
                return base_dir / provider / str(account_id)
    if coding_agent:
        return base_dir / provider / str(account_id) / coding_agent
    return base_dir / provider / str(account_id)


def resolve_sandbox_home(
    base_dir: Path,
    provider: str | None,
    account_id: uuid.UUID,
    coding_agent: str,
) -> Path | None:
    """Find an existing sandbox `home/` directory for archiver lookups across new and legacy layouts."""
    candidates: list[Path] = []
    if provider:
        candidates.append(base_dir / provider / str(account_id) / coding_agent / "home")
        candidates.append(base_dir / provider / str(account_id) / "home")
    candidates.append(base_dir / coding_agent / str(account_id) / "home")
    for cand in candidates:
        if cand.is_dir():
            return cand
    return None


class SandboxManager:
    def __init__(self, base_dir: Path, keyring: MasterKeyRing, leases: AccountLeaseStore):
        self.base_dir = base_dir
        self.keyring = keyring
        self.leases = leases

    def sandbox_root(
        self,
        provider: str,
        account_id: uuid.UUID,
        coding_agent: str | None = None,
    ) -> Path:
        return resolve_sandbox_root(self.base_dir, provider, account_id, coding_agent)

    def _meta_path(self, root: Path) -> Path:
        return root / "sandbox_meta.json"

    def _read_meta(self, root: Path) -> dict[str, Any] | None:
        mp = self._meta_path(root)
        if not mp.is_file():
            return None
        try:
            return json.loads(mp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def _write_meta(self, root: Path, version: int, hashes: dict[str, str | None]) -> None:
        atomic_write_0600(
            self._meta_path(root),
            json.dumps({"credentials_version": version, "files_sha256": hashes}, indent=2) + "\n",
        )

    def _current_hashes(self, home: Path, adapter: SandboxFileAdapter) -> dict[str, str | None]:
        return {name: _file_sha256(p) for name, p in adapter.watched_files(home).items()}

    def _uses_native_sandbox_files(
        self,
        provider: str,
        coding_agent: str | None,
        auth_method: str | None = None,
    ) -> bool:
        if auth_method is not None and auth_method != "cli_oauth":
            return False
        if coding_agent is None:
            return True
        legacy = LEGACY_SANDBOX_PROVIDER_DIR.get(provider)
        return legacy is not None and coding_agent == legacy[1]

    def prepare(
        self,
        account: AccountRecord,
        adapter: SandboxFileAdapter,
        coding_agent: str | None = None,
    ) -> tuple[Path, dict[str, Any], dict[str, Any] | None]:
        """Ensure the 0700 sandbox home matches `account`, promoting uncommitted disk rotations."""
        root = self.sandbox_root(account.provider_id, account.id, coding_agent)
        home = root / "home"
        native_files = self._uses_native_sandbox_files(account.provider_id, coding_agent, account.auth_method)
        with self.leases.cred_lock(account.id):
            root.mkdir(parents=True, exist_ok=True)
            home.mkdir(parents=True, exist_ok=True)
            os.chmod(root, 0o700)
            os.chmod(home, 0o700)

            db_creds = self.keyring.decrypt_json(account.id, account.provider_id, account.encrypted_credentials)
            if not native_files:
                return home, db_creds, None

            meta = self._read_meta(root)
            watched = adapter.watched_files(home)
            if meta is not None and watched:
                cur_hashes = self._current_hashes(home, adapter)
                recorded_hashes = meta.get("files_sha256") or {}
                if any(cur_hashes.get(k) and cur_hashes.get(k) != recorded_hashes.get(k) for k in watched):
                    extracted = adapter.extract_from_sandbox(home, db_creds)
                    if extracted is not None and canonical_sha256(extracted) != account.credentials_sha256:
                        self._write_meta(root, account.credentials_version + 1, cur_hashes)
                        return home, extracted, extracted
                if (
                    meta.get("credentials_version") == account.credentials_version
                    and all(p.exists() for p in watched.values())
                ):
                    return home, db_creds, None

            adapter.materialize(home, db_creds)
            os.chmod(home, 0o700)
            self._write_meta(root, account.credentials_version, self._current_hashes(home, adapter))
            return home, db_creds, None

    def sync_back(
        self,
        account: AccountRecord,
        adapter: SandboxFileAdapter,
        coding_agent: str | None = None,
    ) -> tuple[str, str, dict[str, Any]] | None:
        """If watched files in `home` changed since materialization, encrypt and return new credentials."""
        if not self._uses_native_sandbox_files(account.provider_id, coding_agent, account.auth_method):
            return None
        root = self.sandbox_root(account.provider_id, account.id, coding_agent)
        home = root / "home"
        if not home.is_dir():
            return None
        watched = adapter.watched_files(home)
        if not watched:
            return None
        meta = self._read_meta(root)
        cur_hashes = self._current_hashes(home, adapter)
        if meta is not None and cur_hashes == (meta.get("files_sha256") or {}):
            return None

        with self.leases.cred_lock(account.id):
            meta = self._read_meta(root)
            cur_hashes = self._current_hashes(home, adapter)
            if meta is not None and cur_hashes == (meta.get("files_sha256") or {}):
                return None
            prior_creds = self.keyring.decrypt_json(account.id, account.provider_id, account.encrypted_credentials)
            updated = adapter.extract_from_sandbox(home, prior_creds)
            if updated is None:
                return None
            new_sha = canonical_sha256(updated)
            if new_sha == account.credentials_sha256:
                self._write_meta(root, account.credentials_version, cur_hashes)
                return None
            new_env, _ = self.keyring.encrypt_json(account.id, account.provider_id, updated)
            self._write_meta(root, account.credentials_version + 1, cur_hashes)
            return new_env, new_sha, updated
