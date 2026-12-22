# Multi-Account & Quota Manager Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build an in-process and background-supervised Account Manager inside `tlmc` that manages encrypted credentials, proactive OAuth/refresh-token rotation, persistent `0700` per-account CLI sandboxes, `CodexRunner` + full-text archiving, and multi-dimensional quota/concurrency/rate-limit routing across ZCode (GLM), Antigravity (`agy`), Codex, and GitHub.

**Architecture:** All cross-process coordination stays in PostgreSQL (`schema tlmc`, table `accounts` + foreign keys on `tasks`, `rounds`, `agent_runs`, `quota_snapshots`, `submissions`) and Redis (`tlmc:acct:*` keys + Lua concurrency leases). `tlmc.accounts` provides AES-256-GCM encryption, bidirectional `0700` sandbox sync, four `ProviderAdapter` implementations, a 6-layer admission filter with 3 configurable selection policies, and an `AccountPool` facade that transparently falls back to v1 single-account behavior when `tlmc.accounts` is empty. A supervised daemon `tlmc run account-manager` proactively refreshes expiring OAuth tokens and pre-warms quota snapshots.

**Tech Stack:** Python 3.12, `cryptography` (`AESGCM`, `PBKDF2HMAC`), Pydantic 2, SQLAlchemy 2 + psycopg 3, Alembic, `redis-py` + Lua (`fakeredis[lua]` in tests), `httpx`, Typer, `pytest`.

**Spec:** `docs/superpowers/specs/2026-12-23-account-manager-design.md`

## Global Constraints

- Code, comments, docstrings, commit messages, PR templates: **English**.
- Secrets live only in `SK/sk.json` (git-ignored) or encrypted `tlmc.accounts.encrypted_credentials`; never print, log, or commit plaintext tokens, refresh tokens, or API keys.
- Runtime sandboxes live only under `var/accounts/<provider>/<account_id>/` with mode `0700` on directories and `0600` on credential files.
- **Never** call `POST /api/v1/coding-plan/reset/status` on Z.ai (consumes paid reset quota).
- Empty `tlmc.accounts` table must preserve 100% backward compatibility with all existing v1 configs, CLI commands, and unit/integration tests.
- Prover (`PROVING`) uses strict session affinity: Round 1 dynamically selects and binds `prover_account_id`; Rounds 2+ and resumptions stay pinned to `prover_account_id` via `--resume`. Stateless stages (`triage`, `reviewer`, `sync`) lease dynamically on each run.
- `review.require_distinct_provider` defaults to `True` (a task's reviewer cannot use the same provider as `task.prover_provider`).
- Unit tests run offline via `.venv/bin/pytest` (no external network or PostgreSQL required); PostgreSQL schema/pipeline tests are marked `@pytest.mark.integration` and use throwaway schemas via `TLMC_TEST_PG_URL`.

---

## File Structure

| File | Responsibility |
|---|---|
| `pyproject.toml`, `requirements.txt` | Add `cryptography>=43.0` runtime dependency and pinned wheel closure |
| `SK/sk.json.example` | Document optional `account_master_key` secret entry |
| `src/tlmc/config.py` | Add `ProviderId`, `SelectionPolicy`, `RoleAgentSpec`, `AccountsCfg`, fallback chains on `TriageCfg`/`ProverCfg`/`ReviewerCfg`, `ReviewCfg.require_distinct_provider`, and `Secrets.account_master_key` |
| `src/tlmc/paths.py` | Add `accounts_dir()` (`var/accounts`) |
| `src/tlmc/quota/base.py` | Extend `QuotaWindow` with `"1h_core"` / `"1h_graphql"` and add `evaluate_provider_quota` |
| `src/tlmc/db/models.py` | Add `Account` ORM model and nullable `account_id` / provider / session columns on `Task`, `Round`, `AgentRun`, `QuotaSnapshot`, `Submission` |
| `migrations/versions/0002_account_manager.py` | Idempotent Alembic migration from `0001` to `0002` |
| `src/tlmc/accounts/__init__.py` | Package exports |
| `src/tlmc/accounts/models.py` | DTOs (`AccountRecord`, `AccountLease`, `RefreshOutcome`, `BundleAccountEntry`, exceptions) |
| `src/tlmc/accounts/crypto.py` | `MasterKeyRing`, AES-256-GCM AAD envelope, `canonical_sha256`, PBKDF2 `tlmc-acct-bundle-v1` cipher, `ensure_master_key` |
| `src/tlmc/accounts/leases.py` | Redis Lua concurrency lease acquire/renew/release + daily/weekly token & request counters + credential mutex |
| `src/tlmc/accounts/sandbox.py` | `SandboxManager`: `0700` materialization, crash-before-sync promotion, post-run SHA-256 rotation sync-back |
| `src/tlmc/accounts/adapters/base.py` | `ProviderAdapter` protocol and JWT `exp` helper |
| `src/tlmc/accounts/adapters/zcode.py` | ZCode credential materialization, env injection, GLM monitor quota + sandbox log fallback |
| `src/tlmc/accounts/adapters/agy.py` | Agy OAuth token materialization, `HOME` env, `agy usage --json` proactive refresh & quota probe |
| `src/tlmc/accounts/adapters/codex.py` | Codex `auth.json` (`chatgpt` OAuth & `apikey`), OIDC `/oauth/token` refresh, `/backend-api/wham/usage` quota probe |
| `src/tlmc/accounts/adapters/github.py` | GitHub in-memory token, `/rate_limit` (`1h_core`/`1h_graphql`) + `github-authentication-token-expiration` probe |
| `src/tlmc/accounts/selector.py` | 6-layer admission filter and 3 selection policies (`earliest_reset_balanced`, `most_headroom`, `priority_drain`) |
| `src/tlmc/accounts/pool.py` | `AccountPool` facade (DB + Redis + Adapters + SandboxManager, rate-limit cooldown, legacy fallback detection) |
| `src/tlmc/accounts/onboarding.py` | `import_ambient`, `interactive_login`, `export_bundle`, `import_bundle` |
| `src/tlmc/agents/base.py` | Add `env_overrides: dict[str, str] \| None` to `AgentRequest` |
| `src/tlmc/agents/zcode.py` | Honor `req.env_overrides` and per-sandbox `ZCODE_HOME` DB/log lookup |
| `src/tlmc/agents/agy.py` | Honor `req.env_overrides`, `--no-server` under managed home, role-aware `--json-schema`/`--project`/`--resume` |
| `src/tlmc/agents/codex.py` | `CodexRunner` (`codex exec` / `codex exec resume`, `--json`, `--output-schema`, JSONL parser & failure classifier) |
| `src/tlmc/archiver/codex.py`, `src/tlmc/archiver/service.py` | Export Codex JSONL/rollout artifacts, parse `AgentStep` rows, resolve per-account sandbox roots |
| `src/tlmc/worker.py`, `src/tlmc/triage.py`, `src/tlmc/services/scheduler.py`, `src/tlmc/services/resumer.py`, `src/tlmc/services/pr_tracker.py`, `src/tlmc/sync/run.py`, `src/tlmc/submitter.py`, `src/tlmc/git_mirror.py`, `src/tlmc/wiring.py`, `src/tlmc/services/runtime.py`, `src/tlmc/services/submit_wiring.py`, `templates/pr_body.md` | Wire `AccountPool` into sticky Prover, distinct-provider Reviewer, Triage, Scheduler, Resumer, GitHub sync/submit pools, and PR disclosure |
| `src/tlmc/services/account_manager.py`, `deploy/supervisord.conf` | `tlmc run account-manager` periodic refresh & quota pre-warm daemon |
| `src/tlmc/cli.py`, `AGENTS.md` | `tlmc account ...` commands, `tlmc task rebind-account`, `--agent codex`, multi-account `tlmc quota`, updated docs |

---

### Task 1: Cryptography, keyring, encrypted bundles, and core DTOs

**Files:**
- Modify: `pyproject.toml`
- Modify: `requirements.txt`
- Modify: `SK/sk.json.example`
- Create: `src/tlmc/accounts/__init__.py`
- Create: `src/tlmc/accounts/models.py`
- Create: `src/tlmc/accounts/crypto.py`
- Test: `tests/test_accounts_crypto.py`

**Interfaces:**
- Produces:
  - `ProviderId = Literal["zcode", "agy", "codex", "github"]`
  - `AccountRole = Literal["triage", "prover", "reviewer", "sync", "submit"]`
  - `AccountStatus = Literal["active", "cooldown", "needs_reauth", "disabled"]`
  - `CredentialDecryptionError(Exception)`, `AuthRevokedError(Exception)`
  - `AccountRecord`, `RefreshOutcome`, `BundleAccountEntry`, `AccountLease` dataclasses in `tlmc.accounts.models`
  - `MasterKeyRing.from_sources(env_val: str | None, active_key: str | None, extra_keys: dict[str, str] | None) -> MasterKeyRing`
  - `MasterKeyRing.encrypt_json(account_id: uuid.UUID, provider: str, payload: dict[str, Any]) -> tuple[str, str]` returning `(envelope, sha256_hex)`
  - `MasterKeyRing.decrypt_json(account_id: uuid.UUID, provider: str, envelope: str) -> dict[str, Any]`
  - `canonical_sha256(payload: dict[str, Any]) -> str`
  - `encrypt_bundle(entries: list[BundleAccountEntry], secret: str) -> dict[str, Any]`
  - `decrypt_bundle(blob: dict[str, Any], secret: str) -> list[BundleAccountEntry]`
  - `ensure_master_key(sk_path: Path) -> str`

- [ ] **Step 1: Add `cryptography>=43.0` to `pyproject.toml`, install in `.venv`, and update `requirements.txt` & `SK/sk.json.example`**

Update `pyproject.toml` `dependencies` list to include `"cryptography>=43.0"`:

```toml
dependencies = [
  "pydantic>=2.7",
  "sqlalchemy>=2.0.30",
  "psycopg[binary]>=3.1",
  "alembic>=1.13",
  "redis>=5.0",
  "typer>=0.12",
  "httpx>=0.27",
  "zstandard>=0.22",
  "cryptography>=43.0",
]
```

Update `SK/sk.json.example`:

```json
{
  "pg_url": "postgresql://rsi_the_last_math_competition:CHANGE_ME@your-server.example:5433/RSI-The-Last-Math-Competition",
  "redis_url": "redis://:CHANGE_ME@127.0.0.1:6384/5",
  "github_token": "github_pat_CHANGE_ME",
  "ZAI_API_KEY": "CHANGE_ME",
  "account_master_key": "GENERATE_WITH_tlmc_account_OR_32B_URLSFE_BASE64"
}
```

Run: `.venv/bin/pip install -e '.[dev]' && .venv/bin/python -m pip freeze --exclude-editable` and update the pinned lines in `requirements.txt` (`cryptography`, `cffi`, `pycparser`).

- [ ] **Step 2: Write the failing test `tests/test_accounts_crypto.py`**

```python
import json
import uuid
from pathlib import Path

import pytest

from tlmc.accounts.crypto import (
    CredentialDecryptionError,
    MasterKeyRing,
    canonical_sha256,
    decrypt_bundle,
    encrypt_bundle,
    ensure_master_key,
    generate_master_key,
)
from tlmc.accounts.models import BundleAccountEntry


def test_aes_gcm_roundtrip_and_aad_binding():
    raw_key = generate_master_key()
    ring = MasterKeyRing.from_sources(None, raw_key, None)
    aid = uuid.uuid4()
    creds = {"refresh_token": "rt_secret_1", "access_token": "at_1"}
    env, digest = ring.encrypt_json(aid, "codex", creds)
    assert env.startswith("v1:default:")
    assert "rt_secret_1" not in env
    assert digest == canonical_sha256(creds)
    assert ring.decrypt_json(aid, "codex", env) == creds

    # Cross-account or cross-provider transplant must fail AAD authentication
    with pytest.raises(CredentialDecryptionError):
        ring.decrypt_json(uuid.uuid4(), "codex", env)
    with pytest.raises(CredentialDecryptionError):
        ring.decrypt_json(aid, "agy", env)


def test_key_rotation_reads_old_kid_and_writes_new_kid():
    k1 = generate_master_key()
    k2 = generate_master_key()
    aid = uuid.uuid4()
    old_ring = MasterKeyRing.from_sources(f"k1:{k1}", None, None)
    env_k1, _ = old_ring.encrypt_json(aid, "agy", {"token": "abc"})
    assert env_k1.startswith("v1:k1:")

    rotated = MasterKeyRing.from_sources(None, f"k2:{k2}", {"k1": k1, "k2": k2})
    assert rotated.decrypt_json(aid, "agy", env_k1) == {"token": "abc"}
    env_k2, _ = rotated.encrypt_json(aid, "agy", {"token": "def"})
    assert env_k2.startswith("v1:k2:")


def test_bundle_encrypt_and_decrypt_with_passphrase():
    entry = BundleAccountEntry(
        name="codex-main",
        provider="codex",
        subject="acct_123",
        roles=["prover", "reviewer"],
        priority=10,
        max_concurrent=2,
        weekly_min=0.1,
        five_hour_min=0.15,
        daily_token_limit=5_000_000,
        weekly_token_limit=None,
        daily_request_limit=None,
        metadata_json={"auth_mode": "chatgpt"},
        credentials={"auth_json": {"tokens": {"refresh_token": "rt_xyz"}}},
    )
    blob = encrypt_bundle([entry], "correct-horse-battery-staple", iterations=10_000)
    assert blob["format"] == "tlmc-acct-bundle-v1"
    assert "rt_xyz" not in json.dumps(blob)
    restored = decrypt_bundle(blob, "correct-horse-battery-staple")
    assert len(restored) == 1
    assert restored[0].name == "codex-main"
    assert restored[0].credentials["auth_json"]["tokens"]["refresh_token"] == "rt_xyz"

    with pytest.raises(CredentialDecryptionError):
        decrypt_bundle(blob, "wrong-passphrase")


def test_ensure_master_key_persists_atomically_to_sk_json(tmp_path: Path):
    sk = tmp_path / "sk.json"
    sk.write_text(json.dumps({"pg_url": "postgresql://u:p@h/db"}), encoding="utf-8")
    k1 = ensure_master_key(sk)
    k2 = ensure_master_key(sk)
    assert k1 == k2
    saved = json.loads(sk.read_text(encoding="utf-8"))
    assert saved["account_master_key"] == k1
    assert saved["pg_url"] == "postgresql://u:p@h/db"
    assert (sk.stat().st_mode & 0o777) == 0o600
```

- [ ] **Step 3: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_accounts_crypto.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tlmc.accounts'`.

- [ ] **Step 4: Implement `src/tlmc/accounts/__init__.py`, `src/tlmc/accounts/models.py`, and `src/tlmc/accounts/crypto.py`**

`src/tlmc/accounts/__init__.py`:

```python
"""Multi-account credential, sandbox, and quota management."""
```

`src/tlmc/accounts/models.py`:

```python
"""Core DTOs and exceptions for the Account Manager."""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

ProviderId = Literal["zcode", "agy", "codex", "github"]
AccountRole = Literal["triage", "prover", "reviewer", "sync", "submit"]
AccountStatus = Literal["active", "cooldown", "needs_reauth", "disabled"]

ALL_PROVIDERS: tuple[ProviderId, ...] = ("zcode", "agy", "codex", "github")
ALL_ROLES: tuple[AccountRole, ...] = ("triage", "prover", "reviewer", "sync", "submit")


class CredentialDecryptionError(Exception):
    """Raised when an encrypted credential envelope or bundle cannot be authenticated/decrypted."""


class AuthRevokedError(Exception):
    """Raised when a refresh token or PAT is permanently rejected (401 / invalid_grant)."""


@dataclass(frozen=True)
class AccountRecord:
    id: uuid.UUID
    name: str
    provider: ProviderId
    subject: str | None
    roles: list[str]
    priority: int
    status: AccountStatus
    status_reason: str | None
    cooldown_until: datetime | None
    consecutive_rate_limits: int
    max_concurrent: int
    weekly_min: float | None
    five_hour_min: float | None
    daily_token_limit: int | None
    weekly_token_limit: int | None
    daily_request_limit: int | None
    encrypted_credentials: str
    credentials_sha256: str
    credentials_version: int
    token_expires_at: datetime | None
    last_refreshed_at: datetime | None
    last_quota_at: datetime | None
    last_used_at: datetime | None
    metadata_json: dict[str, Any] = field(default_factory=dict)
    created_at: datetime | None = None


@dataclass
class RefreshOutcome:
    refreshed: bool
    credentials: dict[str, Any]
    token_expires_at: datetime | None
    subject: str | None = None


@dataclass
class BundleAccountEntry:
    name: str
    provider: ProviderId
    subject: str | None
    roles: list[str]
    priority: int
    max_concurrent: int
    weekly_min: float | None
    five_hour_min: float | None
    daily_token_limit: int | None
    weekly_token_limit: int | None
    daily_request_limit: int | None
    metadata_json: dict[str, Any]
    credentials: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BundleAccountEntry:
        return cls(**data)


@dataclass
class AccountLease:
    lease_id: str
    account: AccountRecord
    provider: ProviderId
    model: str | None
    reasoning_level: str | None
    effort: str | None
    sandbox_home: Path | None
    env_overrides: dict[str, str]
    credentials: dict[str, Any]
```

`src/tlmc/accounts/crypto.py`:

```python
"""AES-256-GCM credential encryption and PBKDF2 cross-machine bundle cipher."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import tempfile
import uuid
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from tlmc.accounts.models import BundleAccountEntry, CredentialDecryptionError

BUNDLE_FORMAT = "tlmc-acct-bundle-v1"
DEFAULT_PBKDF2_ITERATIONS = 600_000


def generate_master_key() -> str:
    """Return a URL-safe base64-encoded 32-byte random master key."""
    return base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")


def canonical_json_bytes(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def canonical_sha256(payload: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


def _parse_key_spec(spec: str, default_kid: str = "default") -> tuple[str, bytes]:
    text = spec.strip()
    if ":" in text:
        kid, raw_b64 = text.split(":", 1)
    else:
        kid, raw_b64 = default_kid, text
    padded = raw_b64 + "=" * (-len(raw_b64) % 4)
    try:
        key = base64.urlsafe_b64decode(padded.encode("ascii"))
    except Exception as exc:
        raise CredentialDecryptionError(f"invalid base64 master key for kid={kid!r}") from exc
    if len(key) != 32:
        raise CredentialDecryptionError(f"master key for kid={kid!r} must decode to 32 bytes (got {len(key)})")
    return kid, key


def _aad(account_id: uuid.UUID, provider: str) -> bytes:
    return f"{account_id}:{provider}".encode("utf-8")


class MasterKeyRing:
    """Holds one active 256-bit AES-GCM key and optional historical keys for rotation."""

    def __init__(self, active_kid: str, keys: dict[str, bytes]):
        if active_kid not in keys:
            raise CredentialDecryptionError(f"active key {active_kid!r} missing from keyring")
        self.active_kid = active_kid
        self._keys = dict(keys)

    @classmethod
    def from_sources(
        cls,
        env_val: str | None,
        active_key: str | None,
        extra_keys: dict[str, str] | None = None,
    ) -> MasterKeyRing:
        keys: dict[str, bytes] = {}
        for kid, raw in (extra_keys or {}).items():
            _, decoded = _parse_key_spec(raw, default_kid=kid)
            keys[kid] = decoded
        primary = (env_val or "").strip() or (active_key or "").strip()
        if not primary:
            raise CredentialDecryptionError(
                "no account master key configured (set TLMC_ACCOUNT_MASTER_KEY or SK/sk.json:account_master_key)"
            )
        active_kid, active_bytes = _parse_key_spec(primary, default_kid="default")
        keys[active_kid] = active_bytes
        return cls(active_kid, keys)

    def encrypt_json(self, account_id: uuid.UUID, provider: str, payload: dict[str, Any]) -> tuple[str, str]:
        plaintext = canonical_json_bytes(payload)
        digest = hashlib.sha256(plaintext).hexdigest()
        nonce = os.urandom(12)
        ct = AESGCM(self._keys[self.active_kid]).encrypt(nonce, plaintext, _aad(account_id, provider))
        nb64 = base64.urlsafe_b64encode(nonce).decode("ascii")
        cb64 = base64.urlsafe_b64encode(ct).decode("ascii")
        return f"v1:{self.active_kid}:{nb64}:{cb64}", digest

    def decrypt_json(self, account_id: uuid.UUID, provider: str, envelope: str) -> dict[str, Any]:
        parts = envelope.split(":")
        if len(parts) != 4 or parts[0] != "v1":
            raise CredentialDecryptionError("unsupported credential envelope format")
        _, kid, nb64, cb64 = parts
        key = self._keys.get(kid)
        if key is None:
            raise CredentialDecryptionError(f"unknown master key id {kid!r}")
        try:
            nonce = base64.urlsafe_b64decode(nb64 + "=" * (-len(nb64) % 4))
            ct = base64.urlsafe_b64decode(cb64 + "=" * (-len(cb64) % 4))
            pt = AESGCM(key).decrypt(nonce, ct, _aad(account_id, provider))
            obj = json.loads(pt.decode("utf-8"))
        except (InvalidTag, ValueError, UnicodeDecodeError) as exc:
            raise CredentialDecryptionError("credential authentication or decryption failed") from exc
        if not isinstance(obj, dict):
            raise CredentialDecryptionError("decrypted credentials must be a JSON object")
        return obj


def _derive_bundle_key(secret: str, salt: bytes, iterations: int) -> bytes:
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=iterations)
    return kdf.derive(secret.encode("utf-8"))


def encrypt_bundle(
    entries: list[BundleAccountEntry],
    secret: str,
    iterations: int = DEFAULT_PBKDF2_ITERATIONS,
) -> dict[str, Any]:
    if not secret:
        raise ValueError("bundle passphrase/secret must not be empty")
    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = _derive_bundle_key(secret, salt, iterations)
    body = json.dumps({"accounts": [e.to_dict() for e in entries]}, ensure_ascii=False).encode("utf-8")
    ct = AESGCM(key).encrypt(nonce, body, BUNDLE_FORMAT.encode("utf-8"))
    return {
        "format": BUNDLE_FORMAT,
        "kdf": "pbkdf2-sha256",
        "iterations": iterations,
        "salt": base64.urlsafe_b64encode(salt).decode("ascii"),
        "nonce": base64.urlsafe_b64encode(nonce).decode("ascii"),
        "ciphertext": base64.urlsafe_b64encode(ct).decode("ascii"),
    }


def decrypt_bundle(blob: dict[str, Any], secret: str) -> list[BundleAccountEntry]:
    if blob.get("format") != BUNDLE_FORMAT or blob.get("kdf") != "pbkdf2-sha256":
        raise CredentialDecryptionError(f"unsupported bundle format: {blob.get('format')!r}")
    try:
        iterations = int(blob["iterations"])
        salt = base64.urlsafe_b64decode(blob["salt"])
        nonce = base64.urlsafe_b64decode(blob["nonce"])
        ct = base64.urlsafe_b64decode(blob["ciphertext"])
        key = _derive_bundle_key(secret, salt, iterations)
        pt = AESGCM(key).decrypt(nonce, ct, BUNDLE_FORMAT.encode("utf-8"))
        parsed = json.loads(pt.decode("utf-8"))
        return [BundleAccountEntry.from_dict(item) for item in parsed["accounts"]]
    except (InvalidTag, KeyError, ValueError, TypeError, UnicodeDecodeError) as exc:
        raise CredentialDecryptionError("bundle decryption failed (wrong passphrase or corrupted file)") from exc


def ensure_master_key(sk_path: Path) -> str:
    """Return existing `account_master_key` from `sk_path`, or generate and atomically save one."""
    env_key = os.environ.get("TLMC_ACCOUNT_MASTER_KEY", "").strip()
    if env_key:
        return env_key
    raw = json.loads(sk_path.read_text(encoding="utf-8")) if sk_path.exists() else {}
    existing = str(raw.get("account_master_key") or "").strip()
    if existing:
        _parse_key_spec(existing)
        return existing
    generated = generate_master_key()
    raw["account_master_key"] = generated
    sk_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=sk_path.parent, prefix=".sk-", suffix=".tmp")
    try:
        os.chmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(raw, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp_name, sk_path)
    except BaseException:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return generated
```

- [ ] **Step 5: Run test to verify it passes and commit**

Run: `.venv/bin/pytest tests/test_accounts_crypto.py -v`
Expected: PASS (4 passed).

```bash
git add pyproject.toml requirements.txt SK/sk.json.example src/tlmc/accounts/__init__.py src/tlmc/accounts/models.py src/tlmc/accounts/crypto.py tests/test_accounts_crypto.py
git commit -m "feat(accounts): add AES-256-GCM keyring, bundle cipher, and account DTOs"
```

---

### Task 2: Configuration extensions, paths, quota window types, ORM models, and Alembic migration `0002`

**Files:**
- Modify: `src/tlmc/config.py`
- Modify: `src/tlmc/paths.py`
- Modify: `src/tlmc/quota/base.py`
- Modify: `src/tlmc/db/models.py`
- Create: `migrations/versions/0002_account_manager.py`
- Modify: `tests/test_config.py`
- Modify: `tests/test_db_schema.py`

**Interfaces:**
- Consumes: `ProviderId` from `tlmc.accounts.models`
- Produces:
  - `AgentCliId = Literal["zcode", "agy", "codex"]`
  - `SelectionPolicy = Literal["earliest_reset_balanced", "most_headroom", "priority_drain"]`
  - `RoleAgentSpec(cli: AgentCliId, model: str, reasoning_level: str | None = None, effort: str | None = None)`
  - `TriageCfg.chain() -> list[RoleAgentSpec]`, `ProverCfg.chain() -> list[RoleAgentSpec]`, `ReviewerCfg.chain() -> list[RoleAgentSpec]`
  - `ReviewCfg.require_distinct_provider: bool = True`
  - `AccountsCfg` on `Settings.accounts`
  - `Secrets.account_master_key: SecretStr | None`, `Secrets.account_master_keys: dict[str, SecretStr]`
  - `paths.accounts_dir() -> Path`
  - `QuotaWindow = Literal["5h", "weekly", "1h_core", "1h_graphql"]` and `evaluate_provider_quota(...) -> QuotaStatus`
  - `Account` ORM model in `tlmc.db.models` + tracking columns on `Task`, `Round`, `AgentRun`, `QuotaSnapshot`, `Submission`

- [ ] **Step 1: Write failing tests in `tests/test_config.py` and `tests/test_db_schema.py`**

Append to `tests/test_config.py`:

```python
def test_multi_provider_fallback_chains_and_accounts_defaults(tmp_path: Path):
    data = json.loads((repo_root() / "config.json").read_text(encoding="utf-8"))
    data["prover"]["fallbacks"] = [{"cli": "codex", "model": "gpt-5.4", "effort": "high"}]
    data["reviewer"]["fallbacks"] = [{"cli": "codex", "model": "gpt-5.4", "effort": "high"}]
    data["accounts"] = {"selection_policy": "most_headroom", "refresh_interval_seconds": 180}
    p = tmp_path / "config.json"
    p.write_text(json.dumps(data), encoding="utf-8")

    s = load_settings(p)
    assert s.review.require_distinct_provider is True
    assert s.accounts.selection_policy == "most_headroom"
    assert s.accounts.refresh_interval_seconds == 180
    p_chain = s.prover.chain()
    assert [(x.cli, x.model) for x in p_chain] == [("zcode", s.prover.model), ("codex", "gpt-5.4")]
```

Append to `tests/test_db_schema.py`:

```python
def test_accounts_table_and_foreign_key_columns_exist(engine):
    from sqlalchemy import inspect
    from tlmc.db.models import Account
    from tlmc.db.session import session_scope

    with session_scope(engine) as s:
        acct = Account(
            name="glm-1",
            provider="zcode",
            subject="user@z.ai",
            roles=["triage", "prover"],
            priority=10,
            max_concurrent=2,
            encrypted_credentials="v1:default:aa:bb",
            credentials_sha256="0" * 64,
        )
        s.add(acct)
        s.flush()
        assert acct.id is not None

    insp = inspect(engine)
    schema = engine.get_execution_options().get("schema_translate_map", {}).get("tlmc", "tlmc")
    task_cols = {c["name"] for c in insp.get_columns("tasks", schema=schema)}
    assert {"prover_account_id", "prover_provider", "prover_model", "prover_session_id"} <= task_cols
    round_cols = {c["name"] for c in insp.get_columns("rounds", schema=schema)}
    assert {"reviewer_account_id", "reviewer_provider", "reviewer_model", "reviewer_session_id"} <= round_cols
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_config.py -v`
Expected: FAIL (`ValidationError` on `fallbacks` / `accounts`).

- [ ] **Step 3: Update `src/tlmc/paths.py`, `src/tlmc/config.py`, `src/tlmc/quota/base.py`, `src/tlmc/db/models.py`, and create `migrations/versions/0002_account_manager.py`**

In `src/tlmc/paths.py`, add:

```python
def accounts_dir() -> Path:
    return var_dir() / "accounts"
```

In `src/tlmc/config.py`, extend the config models while keeping all existing defaults intact:

```python
AgentCliId = Literal["zcode", "agy", "codex"]
SelectionPolicy = Literal["earliest_reset_balanced", "most_headroom", "priority_drain"]


class RoleAgentSpec(_Strict):
    cli: AgentCliId
    model: str
    reasoning_level: str | None = None
    effort: str | None = None


class TriageCfg(_Strict):
    enabled: bool = True
    batch_size: int = Field(50, ge=1, le=200)
    cli: AgentCliId = "zcode"
    model: str = "GLM-5.4"
    reasoning_level: str = "low"
    effort: str | None = None
    selection_policy: SelectionPolicy | None = None
    fallbacks: list[RoleAgentSpec] = Field(default_factory=list)

    def chain(self) -> list[RoleAgentSpec]:
        primary = RoleAgentSpec(cli=self.cli, model=self.model, reasoning_level=self.reasoning_level, effort=self.effort)
        return [primary, *self.fallbacks]


class ProverCfg(_Strict):
    cli: AgentCliId = "zcode"
    model: str = "GLM-5.4"
    reasoning_level: str = "max"
    effort: str | None = None
    timeout_hours: float = Field(48, gt=0)
    session_db_per_task: bool = False
    selection_policy: SelectionPolicy | None = None
    fallbacks: list[RoleAgentSpec] = Field(default_factory=list)

    def chain(self) -> list[RoleAgentSpec]:
        primary = RoleAgentSpec(cli=self.cli, model=self.model, reasoning_level=self.reasoning_level, effort=self.effort)
        return [primary, *self.fallbacks]


class ReviewerCfg(_Strict):
    cli: AgentCliId = "agy"
    model: str = "gemini-4-carbon-high"
    effort: str | None = None  # Carbon tier is part of the model id; agy rejects --effort with it (spike S4)
    reasoning_level: str | None = None
    timeout_hours: float = Field(6, gt=0)
    isolated_project: bool = True
    selection_policy: SelectionPolicy | None = None
    fallbacks: list[RoleAgentSpec] = Field(default_factory=list)

    def chain(self) -> list[RoleAgentSpec]:
        primary = RoleAgentSpec(cli=self.cli, model=self.model, reasoning_level=self.reasoning_level, effort=self.effort)
        return [primary, *self.fallbacks]


class ReviewCfg(_Strict):
    mode: Literal["layered_with_prior", "layered_fresh", "gemini_only"] = "layered_with_prior"
    max_rounds: int = Field(30, ge=1)
    require_distinct_provider: bool = True


class AccountsCfg(_Strict):
    selection_policy: SelectionPolicy = "earliest_reset_balanced"
    refresh_interval_seconds: int = Field(300, ge=10)
    refresh_lead_seconds: int = Field(900, ge=60)
    rate_limit_cooldown_seconds: int = Field(300, ge=10)
    rate_limit_max_cooldown_seconds: int = Field(3600, ge=30)
    github_min_remaining: float = Field(0.05, ge=0, le=1)
```

Add `accounts: AccountsCfg = AccountsCfg()` to `Settings`, and add to `Secrets`:

```python
    account_master_key: SecretStr | None = None
    account_master_keys: dict[str, SecretStr] = Field(default_factory=dict)
```

In `src/tlmc/quota/base.py`, generalize window evaluation so both Coding Agents (`5h`/`weekly`) and GitHub (`1h_core`/`1h_graphql`) share `QuotaStatus`:

```python
QuotaWindow = Literal["5h", "weekly", "1h_core", "1h_graphql"]


@dataclass(frozen=True)
class QuotaReading:
    provider: str
    window: QuotaWindow
    remaining: float
    reset_at: datetime | None


def evaluate_provider_quota(
    provider: str,
    readings: list[QuotaReading],
    weekly_min: float,
    five_hour_min: float,
    github_min: float = 0.05,
) -> QuotaStatus:
    if provider == "github":
        windows = {r.window: r for r in readings}
        if "1h_core" not in windows:
            return QuotaStatus(provider, False, readings, "missing windows: ['1h_core']", None)
        failing = [r for r in readings if r.window in ("1h_core", "1h_graphql") and r.remaining < github_min]
        if not failing:
            return QuotaStatus(provider, True, readings, None, None)
        reason = ", ".join(f"{r.window} remaining {r.remaining:.1%}" for r in failing)
        resets = [r.reset_at for r in failing]
        resume = max(resets) if all(resets) else None
        return QuotaStatus(provider, False, readings, reason, resume)
    return evaluate(provider, readings, weekly_min, five_hour_min)
```

In `src/tlmc/db/models.py`, add `Account` and the nullable foreign-key columns:

```python
class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    provider: Mapped[str] = mapped_column(String(16), index=True)
    subject: Mapped[str | None] = mapped_column(String(128))
    roles: Mapped[list] = mapped_column(JsonB, default=list, server_default=text("'[]'::jsonb"))
    priority: Mapped[int] = mapped_column(Integer, default=100)
    status: Mapped[str] = mapped_column(String(24), default="active", index=True)
    status_reason: Mapped[str | None] = mapped_column(Text)
    cooldown_until: Mapped[datetime | None] = mapped_column(TS)
    consecutive_rate_limits: Mapped[int] = mapped_column(Integer, default=0)
    max_concurrent: Mapped[int] = mapped_column(Integer, default=2)
    weekly_min: Mapped[float | None] = mapped_column(Float)
    five_hour_min: Mapped[float | None] = mapped_column(Float)
    daily_token_limit: Mapped[int | None] = mapped_column(BigInteger)
    weekly_token_limit: Mapped[int | None] = mapped_column(BigInteger)
    daily_request_limit: Mapped[int | None] = mapped_column(Integer)
    encrypted_credentials: Mapped[str] = mapped_column(Text)
    credentials_sha256: Mapped[str] = mapped_column(String(64))
    credentials_version: Mapped[int] = mapped_column(Integer, default=1)
    token_expires_at: Mapped[datetime | None] = mapped_column(TS)
    last_refreshed_at: Mapped[datetime | None] = mapped_column(TS)
    last_quota_at: Mapped[datetime | None] = mapped_column(TS)
    last_used_at: Mapped[datetime | None] = mapped_column(TS)
    metadata_json: Mapped[dict] = mapped_column(JsonB, default=dict, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now(), onupdate=func.now())
```

Add columns to `Task`, `Round`, `AgentRun`, `QuotaSnapshot`, `Submission`:
- `Task`:
  ```python
  prover_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"), index=True)
  prover_provider: Mapped[str | None] = mapped_column(String(16))
  prover_model: Mapped[str | None] = mapped_column(String(64))
  prover_session_id: Mapped[str | None] = mapped_column(String(64))
  ```
- `Round`:
  ```python
  reviewer_account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))
  reviewer_provider: Mapped[str | None] = mapped_column(String(16))
  reviewer_model: Mapped[str | None] = mapped_column(String(64))
  reviewer_session_id: Mapped[str | None] = mapped_column(String(64))
  ```
- `AgentRun`: `account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"), index=True)`
- `QuotaSnapshot`: `account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"), index=True)`
- `Submission`: `account_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("accounts.id"))`

Create `migrations/versions/0002_account_manager.py`:

```python
"""Add accounts table and per-account tracking columns.

Revision ID: 0002
Revises: 0001
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

SCHEMA = "tlmc"


def _cols(bind, table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(bind).get_columns(table, schema=SCHEMA)}


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table("accounts", schema=SCHEMA):
        op.create_table(
            "accounts",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("name", sa.String(64), nullable=False, unique=True),
            sa.Column("provider", sa.String(16), nullable=False),
            sa.Column("subject", sa.String(128), nullable=True),
            sa.Column("roles", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("priority", sa.Integer(), nullable=False, server_default="100"),
            sa.Column("status", sa.String(24), nullable=False, server_default="active"),
            sa.Column("status_reason", sa.Text(), nullable=True),
            sa.Column("cooldown_until", sa.DateTime(timezone=True), nullable=True),
            sa.Column("consecutive_rate_limits", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("max_concurrent", sa.Integer(), nullable=False, server_default="2"),
            sa.Column("weekly_min", sa.Float(), nullable=True),
            sa.Column("five_hour_min", sa.Float(), nullable=True),
            sa.Column("daily_token_limit", sa.BigInteger(), nullable=True),
            sa.Column("weekly_token_limit", sa.BigInteger(), nullable=True),
            sa.Column("daily_request_limit", sa.Integer(), nullable=True),
            sa.Column("encrypted_credentials", sa.Text(), nullable=False),
            sa.Column("credentials_sha256", sa.String(64), nullable=False),
            sa.Column("credentials_version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_refreshed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_quota_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("metadata_json", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            schema=SCHEMA,
        )
        op.create_index("ix_tlmc_accounts_name", "accounts", ["name"], unique=True, schema=SCHEMA)
        op.create_index("ix_tlmc_accounts_provider", "accounts", ["provider"], schema=SCHEMA)
        op.create_index("ix_tlmc_accounts_status", "accounts", ["status"], schema=SCHEMA)

    task_cols = _cols(bind, "tasks")
    for col_name, col_type in (
        ("prover_account_id", postgresql.UUID(as_uuid=True)),
        ("prover_provider", sa.String(16)),
        ("prover_model", sa.String(64)),
        ("prover_session_id", sa.String(64)),
    ):
        if col_name not in task_cols:
            op.add_column("tasks", sa.Column(col_name, col_type, nullable=True), schema=SCHEMA)
            if col_name == "prover_account_id":
                op.create_foreign_key("fk_tasks_prover_account", "tasks", "accounts", ["prover_account_id"], ["id"],
                                      source_schema=SCHEMA, referent_schema=SCHEMA)
                op.create_index("ix_tlmc_tasks_prover_account_id", "tasks", ["prover_account_id"], schema=SCHEMA)

    round_cols = _cols(bind, "rounds")
    for col_name, col_type in (
        ("reviewer_account_id", postgresql.UUID(as_uuid=True)),
        ("reviewer_provider", sa.String(16)),
        ("reviewer_model", sa.String(64)),
        ("reviewer_session_id", sa.String(64)),
    ):
        if col_name not in round_cols:
            op.add_column("rounds", sa.Column(col_name, col_type, nullable=True), schema=SCHEMA)
            if col_name == "reviewer_account_id":
                op.create_foreign_key("fk_rounds_reviewer_account", "rounds", "accounts", ["reviewer_account_id"],
                                      ["id"], source_schema=SCHEMA, referent_schema=SCHEMA)

    for tbl, idx in (("agent_runs", True), ("quota_snapshots", True), ("submissions", False)):
        if "account_id" not in _cols(bind, tbl):
            op.add_column(tbl, sa.Column("account_id", postgresql.UUID(as_uuid=True), nullable=True), schema=SCHEMA)
            op.create_foreign_key(f"fk_{tbl}_account", tbl, "accounts", ["account_id"], ["id"],
                                  source_schema=SCHEMA, referent_schema=SCHEMA)
            if idx:
                op.create_index(f"ix_tlmc_{tbl}_account_id", tbl, ["account_id"], schema=SCHEMA)


def downgrade() -> None:
    for tbl in ("submissions", "quota_snapshots", "agent_runs"):
        op.drop_column(tbl, "account_id", schema=SCHEMA)
    for col in ("reviewer_session_id", "reviewer_model", "reviewer_provider", "reviewer_account_id"):
        op.drop_column("rounds", col, schema=SCHEMA)
    for col in ("prover_session_id", "prover_model", "prover_provider", "prover_account_id"):
        op.drop_column("tasks", col, schema=SCHEMA)
    op.drop_table("accounts", schema=SCHEMA)
```

- [ ] **Step 4: Run tests to verify they pass and commit**

Run: `.venv/bin/pytest tests/test_config.py tests/test_quota.py -v`
Expected: PASS.

```bash
git add src/tlmc/paths.py src/tlmc/config.py src/tlmc/quota/base.py src/tlmc/db/models.py migrations/versions/0002_account_manager.py tests/test_config.py tests/test_db_schema.py
git commit -m "feat(accounts): add account schema, migration 0002, and multi-provider config"
```

---

### Task 3: Redis atomic concurrency leases, usage ledger, and persistent `0700` sandbox manager

**Files:**
- Create: `src/tlmc/accounts/leases.py`
- Create: `src/tlmc/accounts/sandbox.py`
- Test: `tests/test_accounts_leases.py`
- Test: `tests/test_accounts_sandbox.py`

**Interfaces:**
- Consumes: `RedisState` (`tlmc.redis_state`), `MasterKeyRing` (`tlmc.accounts.crypto`), `AccountRecord` (`tlmc.accounts.models`)
- Produces:
  - `AccountLeaseStore(rs: RedisState)` with:
    - `try_acquire(account_id: uuid.UUID, max_concurrent: int, now_ts: float, stale_s: int = 120) -> str | None`
    - `renew(account_id: uuid.UUID, lease_id: str, now_ts: float) -> bool`
    - `release(account_id: uuid.UUID, lease_id: str) -> None`
    - `active_count(account_id: uuid.UUID, now_ts: float, stale_s: int = 120) -> int`
    - `record_usage(account_id: uuid.UUID, ts: datetime, tokens: int, requests: int = 1) -> None`
    - `get_usage(account_id: uuid.UUID, ts: datetime, hydrate_fn: Callable[[], tuple[int, int, int]] | None = None) -> tuple[int, int, int]` returning `(daily_tokens, weekly_tokens, daily_requests)`
    - `cred_lock(account_id: uuid.UUID, ttl_s: int = 30, wait_s: float = 10.0) -> ContextManager[None]`
  - `SandboxFileAdapter` protocol (`materialize(home: Path, creds: dict) -> dict[str, Path]`, `extract_from_sandbox(home: Path, prior_creds: dict) -> dict | None`)
  - `SandboxManager(base_dir: Path, keyring: MasterKeyRing, leases: AccountLeaseStore)` with:
    - `sandbox_root(provider: str, account_id: uuid.UUID) -> Path`
    - `prepare(account: AccountRecord, adapter: SandboxFileAdapter) -> tuple[Path, dict[str, Any], dict[str, Any] | None]` returning `(home_dir, active_creds, promoted_disk_creds_if_any)`
    - `sync_back(account: AccountRecord, adapter: SandboxFileAdapter) -> tuple[str, str, dict[str, Any]] | None` returning `(new_envelope, new_sha256, updated_creds)` when disk files rotated, else `None`

- [ ] **Step 1: Write failing tests `tests/test_accounts_leases.py` and `tests/test_accounts_sandbox.py`**

`tests/test_accounts_leases.py`:

```python
import uuid
from datetime import UTC, datetime

import fakeredis

from tlmc.accounts.leases import AccountLeaseStore
from tlmc.redis_state import RedisState


def test_atomic_lease_cap_renewal_and_stale_pruning():
    store = AccountLeaseStore(RedisState(fakeredis.FakeRedis()))
    aid = uuid.uuid4()

    l1 = store.try_acquire(aid, max_concurrent=2, now_ts=1000.0, stale_s=120)
    l2 = store.try_acquire(aid, max_concurrent=2, now_ts=1005.0, stale_s=120)
    assert l1 is not None and l2 is not None
    assert store.active_count(aid, now_ts=1010.0, stale_s=120) == 2

    # Third concurrent lease is rejected at max_concurrent=2
    assert store.try_acquire(aid, max_concurrent=2, now_ts=1010.0, stale_s=120) is None

    # Renew l2, let l1 go stale past 1000 + 120 = 1120
    assert store.renew(aid, l2, now_ts=1100.0) is True
    l3 = store.try_acquire(aid, max_concurrent=2, now_ts=1130.0, stale_s=120)
    assert l3 is not None
    assert store.active_count(aid, now_ts=1130.0, stale_s=120) == 2

    store.release(aid, l2)
    assert store.active_count(aid, now_ts=1131.0, stale_s=120) == 1


def test_daily_and_weekly_usage_counters_and_hydration():
    store = AccountLeaseStore(RedisState(fakeredis.FakeRedis()))
    aid = uuid.uuid4()
    now = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)

    # Cache miss hydrates from callback
    d_tok, w_tok, d_req = store.get_usage(aid, now, hydrate_fn=lambda: (1000, 5000, 2))
    assert (d_tok, w_tok, d_req) == (1000, 5000, 2)

    store.record_usage(aid, now, tokens=450, requests=1)
    assert store.get_usage(aid, now) == (1450, 5450, 3)
```

`tests/test_accounts_sandbox.py`:

```python
import json
import uuid
from pathlib import Path

import fakeredis

from tlmc.accounts.crypto import MasterKeyRing, generate_master_key
from tlmc.accounts.leases import AccountLeaseStore
from tlmc.accounts.models import AccountRecord
from tlmc.accounts.sandbox import SandboxManager
from tlmc.redis_state import RedisState


class DummyCodexFileAdapter:
    def watched_files(self, home: Path) -> dict[str, Path]:
        return {"auth.json": home / ".codex" / "auth.json"}

    def materialize(self, home: Path, creds: dict) -> dict[str, Path]:
        target = home / ".codex" / "auth.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(creds["auth_json"]), encoding="utf-8")
        target.chmod(0o600)
        return {"auth.json": target}

    def extract_from_sandbox(self, home: Path, prior_creds: dict) -> dict | None:
        target = home / ".codex" / "auth.json"
        if not target.exists():
            return None
        return {**prior_creds, "auth_json": json.loads(target.read_text(encoding="utf-8"))}


def _record(ring: MasterKeyRing, aid: uuid.UUID, creds: dict, version: int = 1) -> AccountRecord:
    env, sha = ring.encrypt_json(aid, "codex", creds)
    return AccountRecord(
        id=aid, name="codex-1", provider="codex", subject="u1", roles=["prover"], priority=100,
        status="active", status_reason=None, cooldown_until=None, consecutive_rate_limits=0,
        max_concurrent=2, weekly_min=None, five_hour_min=None, daily_token_limit=None,
        weekly_token_limit=None, daily_request_limit=None, encrypted_credentials=env,
        credentials_sha256=sha, credentials_version=version, token_expires_at=None,
        last_refreshed_at=None, last_quota_at=None, last_used_at=None,
    )


def test_sandbox_materializes_0700_and_syncs_rotated_refresh_token(tmp_path: Path):
    ring = MasterKeyRing.from_sources(None, generate_master_key(), None)
    leases = AccountLeaseStore(RedisState(fakeredis.FakeRedis()))
    mgr = SandboxManager(tmp_path / "accounts", ring, leases)
    adapter = DummyCodexFileAdapter()
    aid = uuid.uuid4()
    acct = _record(ring, aid, {"auth_json": {"tokens": {"refresh_token": "rt_v1"}}}, version=1)

    home, creds, promoted = mgr.prepare(acct, adapter)
    assert promoted is None
    assert (home.stat().st_mode & 0o777) == 0o700
    auth_file = home / ".codex" / "auth.json"
    assert (auth_file.stat().st_mode & 0o777) == 0o600
    assert creds["auth_json"]["tokens"]["refresh_token"] == "rt_v1"

    # Unchanged sandbox produces no sync-back write
    assert mgr.sync_back(acct, adapter) is None

    # Simulate CLI rotating refresh_token during a run
    auth_file.write_text(json.dumps({"tokens": {"refresh_token": "rt_v2"}}), encoding="utf-8")
    synced = mgr.sync_back(acct, adapter)
    assert synced is not None
    new_env, new_sha, new_creds = synced
    assert new_creds["auth_json"]["tokens"]["refresh_token"] == "rt_v2"
    assert ring.decrypt_json(aid, "codex", new_env) == new_creds
    assert new_sha != acct.credentials_sha256


def test_prepare_promotes_uncommitted_disk_rotation_after_worker_crash(tmp_path: Path):
    ring = MasterKeyRing.from_sources(None, generate_master_key(), None)
    leases = AccountLeaseStore(RedisState(fakeredis.FakeRedis()))
    mgr = SandboxManager(tmp_path / "accounts", ring, leases)
    adapter = DummyCodexFileAdapter()
    aid = uuid.uuid4()
    acct = _record(ring, aid, {"auth_json": {"tokens": {"refresh_token": "rt_v1"}}}, version=1)

    home, _, _ = mgr.prepare(acct, adapter)
    # Simulate worker crash right after CLI rotated auth.json on disk, before sync_back ran
    (home / ".codex" / "auth.json").write_text(
        json.dumps({"tokens": {"refresh_token": "rt_crashed_new"}}), encoding="utf-8"
    )

    _, active_creds, promoted = mgr.prepare(acct, adapter)
    assert promoted is not None
    assert active_creds["auth_json"]["tokens"]["refresh_token"] == "rt_crashed_new"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_accounts_leases.py tests/test_accounts_sandbox.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `src/tlmc/accounts/leases.py` and `src/tlmc/accounts/sandbox.py`**

`src/tlmc/accounts/leases.py`:

```python
"""Redis Lua atomic concurrency leases, credential mutex, and daily/weekly usage counters."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

from tlmc.redis_state import P, RedisState

_ACQUIRE_ACCT_LEASE = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', tonumber(ARGV[1]) - tonumber(ARGV[2]))
if redis.call('ZCARD', KEYS[1]) < tonumber(ARGV[3]) then
  redis.call('ZADD', KEYS[1], ARGV[1], ARGV[4])
  return 1
end
return 0
"""

_RENEW_ACCT_LEASE = """
if redis.call('ZSCORE', KEYS[1], ARGV[2]) then
  redis.call('ZADD', KEYS[1], ARGV[1], ARGV[2])
  return 1
end
return 0
"""


def _day_tag(ts: datetime) -> str:
    return ts.astimezone(UTC).strftime("%Y-%m-%d")


def _week_tag(ts: datetime) -> str:
    iso = ts.astimezone(UTC).isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


class AccountLeaseStore:
    def __init__(self, rs: RedisState):
        self.rs = rs
        self.r = rs.r
        self._acquire = self.r.register_script(_ACQUIRE_ACCT_LEASE)
        self._renew = self.r.register_script(_RENEW_ACCT_LEASE)

    @staticmethod
    def _lease_key(account_id: uuid.UUID) -> str:
        return f"{P}acct:leases:{account_id}"

    def try_acquire(
        self,
        account_id: uuid.UUID,
        max_concurrent: int,
        now_ts: float | None = None,
        stale_s: int = 120,
    ) -> str | None:
        if max_concurrent <= 0:
            return None
        now = time.time() if now_ts is None else now_ts
        lease_id = uuid.uuid4().hex
        ok = self._acquire(keys=[self._lease_key(account_id)], args=[now, stale_s, max_concurrent, lease_id])
        return lease_id if int(ok) == 1 else None

    def renew(self, account_id: uuid.UUID, lease_id: str, now_ts: float | None = None) -> bool:
        now = time.time() if now_ts is None else now_ts
        return int(self._renew(keys=[self._lease_key(account_id)], args=[now, lease_id])) == 1

    def release(self, account_id: uuid.UUID, lease_id: str) -> None:
        self.r.zrem(self._lease_key(account_id), lease_id)

    def active_count(self, account_id: uuid.UUID, now_ts: float | None = None, stale_s: int = 120) -> int:
        now = time.time() if now_ts is None else now_ts
        key = self._lease_key(account_id)
        self.r.zremrangebyscore(key, "-inf", now - stale_s)
        return int(self.r.zcard(key))

    @staticmethod
    def _day_key(account_id: uuid.UUID, ts: datetime) -> str:
        return f"{P}acct:usage:{account_id}:day:{_day_tag(ts)}"

    @staticmethod
    def _week_key(account_id: uuid.UUID, ts: datetime) -> str:
        return f"{P}acct:usage:{account_id}:week:{_week_tag(ts)}"

    def get_usage(
        self,
        account_id: uuid.UUID,
        ts: datetime,
        hydrate_fn: Callable[[], tuple[int, int, int]] | None = None,
    ) -> tuple[int, int, int]:
        dk, wk = self._day_key(account_id, ts), self._week_key(account_id, ts)
        if hydrate_fn is not None and (not self.r.exists(dk) or not self.r.exists(wk)):
            d_tok, w_tok, d_req = hydrate_fn()
            if not self.r.exists(dk):
                self.r.hset(dk, mapping={"tokens": d_tok, "requests": d_req})
                self.r.expire(dk, 48 * 3600)
            if not self.r.exists(wk):
                self.r.hset(wk, mapping={"tokens": w_tok})
                self.r.expire(wk, 10 * 86400)
        d_vals = self.r.hmget(dk, ["tokens", "requests"])
        w_val = self.r.hget(wk, "tokens")
        return (
            int(d_vals[0] or 0),
            int(w_val or 0),
            int(d_vals[1] or 0),
        )

    def record_usage(self, account_id: uuid.UUID, ts: datetime, tokens: int, requests: int = 1) -> None:
        dk, wk = self._day_key(account_id, ts), self._week_key(account_id, ts)
        tok = max(0, int(tokens))
        req = max(0, int(requests))
        pipe = self.r.pipeline()
        pipe.hincrby(dk, "tokens", tok)
        pipe.hincrby(dk, "requests", req)
        pipe.expire(dk, 48 * 3600)
        pipe.hincrby(wk, "tokens", tok)
        pipe.expire(wk, 10 * 86400)
        pipe.execute()

    @contextmanager
    def cred_lock(self, account_id: uuid.UUID, ttl_s: int = 30, wait_s: float = 10.0) -> Iterator[None]:
        name = f"acct-cred:{account_id}"
        owner = uuid.uuid4().hex
        deadline = time.monotonic() + wait_s
        while not self.rs.acquire_lock(name, owner, ttl_s):
            if time.monotonic() >= deadline:
                raise TimeoutError(f"timed out acquiring credential lock for account {account_id}")
            time.sleep(0.05)
        try:
            yield
        finally:
            self.rs.release_lock(name, owner)
```

`src/tlmc/accounts/sandbox.py`:

```python
"""Persistent 0700 per-account CLI sandboxes with bidirectional token-rotation sync."""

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


class SandboxManager:
    def __init__(self, base_dir: Path, keyring: MasterKeyRing, leases: AccountLeaseStore):
        self.base_dir = base_dir
        self.keyring = keyring
        self.leases = leases

    def sandbox_root(self, provider: str, account_id: uuid.UUID) -> Path:
        return self.base_dir / provider / str(account_id)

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

    def prepare(
        self,
        account: AccountRecord,
        adapter: SandboxFileAdapter,
    ) -> tuple[Path, dict[str, Any], dict[str, Any] | None]:
        """Ensure the 0700 sandbox home matches `account`, promoting uncommitted disk rotations."""
        root = self.sandbox_root(account.provider, account.id)
        home = root / "home"
        with self.leases.cred_lock(account.id):
            root.mkdir(parents=True, exist_ok=True)
            home.mkdir(parents=True, exist_ok=True)
            os.chmod(root, 0o700)
            os.chmod(home, 0o700)

            db_creds = self.keyring.decrypt_json(account.id, account.provider, account.encrypted_credentials)
            meta = self._read_meta(root)
            watched = adapter.watched_files(home)
            if meta is not None:
                cur_hashes = self._current_hashes(home, adapter)
                recorded_hashes = meta.get("files_sha256") or {}
                # Detect if a previous CLI run rotated files on disk and crashed before sync_back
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
    ) -> tuple[str, str, dict[str, Any]] | None:
        """If watched files in `home` changed since materialization, encrypt and return new credentials."""
        root = self.sandbox_root(account.provider, account.id)
        home = root / "home"
        if not home.is_dir():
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
            prior_creds = self.keyring.decrypt_json(account.id, account.provider, account.encrypted_credentials)
            updated = adapter.extract_from_sandbox(home, prior_creds)
            if updated is None:
                return None
            new_sha = canonical_sha256(updated)
            if new_sha == account.credentials_sha256:
                self._write_meta(root, account.credentials_version, cur_hashes)
                return None
            new_env, _ = self.keyring.encrypt_json(account.id, account.provider, updated)
            self._write_meta(root, account.credentials_version + 1, cur_hashes)
            return new_env, new_sha, updated
```

- [ ] **Step 4: Run tests to verify they pass and commit**

Run: `.venv/bin/pytest tests/test_accounts_leases.py tests/test_accounts_sandbox.py -v`
Expected: PASS (4 passed).

```bash
git add src/tlmc/accounts/leases.py src/tlmc/accounts/sandbox.py tests/test_accounts_leases.py tests/test_accounts_sandbox.py
git commit -m "feat(accounts): add Redis Lua concurrency leases and 0700 sandbox manager"
```

---

### Task 4: Provider adapters (`zcode`, `agy`, `codex`, `github`)

**Files:**
- Create: `src/tlmc/accounts/adapters/__init__.py`
- Create: `src/tlmc/accounts/adapters/base.py`
- Create: `src/tlmc/accounts/adapters/zcode.py`
- Create: `src/tlmc/accounts/adapters/agy.py`
- Create: `src/tlmc/accounts/adapters/codex.py`
- Create: `src/tlmc/accounts/adapters/github.py`
- Test: `tests/test_accounts_adapters.py`

**Interfaces:**
- Consumes: `AccountRecord`, `AuthRevokedError`, `ProviderId`, `RefreshOutcome` (`tlmc.accounts.models`); `atomic_write_0600` (`tlmc.accounts.sandbox`); `QuotaProbeError`, `QuotaReading` (`tlmc.quota.base`); `parse_glm_quota`, `latest_quota_block`, `QUOTA_PATH` (`tlmc.quota.glm`); `parse_agy_usage` (`tlmc.quota.gemini`); `Runner`, `run_cmd` (`tlmc.proc`).
- Produces:
  - `ProviderAdapter` protocol and `jwt_exp_utc(token: str | None) -> datetime | None` in `tlmc.accounts.adapters.base`
  - `ZCodeAdapter(glm_base_url: str = "https://api.z.ai", auth_header: str = "raw", ambient_skills_dir: Path | None = None, client: httpx.Client | None = None)`
  - `AgyAdapter(runner: Runner = run_cmd)`
  - `CodexAdapter(wham_usage_url: str = "https://chatgpt.com/backend-api/wham/usage", client: httpx.Client | None = None)`
  - `GitHubAdapter(api_base_url: str = "https://api.github.com", client: httpx.Client | None = None)`
  - `build_default_adapters(settings: Settings, runner: Runner = run_cmd, client: httpx.Client | None = None) -> dict[ProviderId, ProviderAdapter]`

- [ ] **Step 1: Write failing test `tests/test_accounts_adapters.py`**

```python
import base64
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from tlmc.accounts.adapters.agy import AgyAdapter
from tlmc.accounts.adapters.base import jwt_exp_utc
from tlmc.accounts.adapters.codex import CodexAdapter
from tlmc.accounts.adapters.github import GitHubAdapter
from tlmc.accounts.adapters.zcode import ZCodeAdapter
from tlmc.accounts.models import AccountRecord, AuthRevokedError
from tlmc.proc import CmdResult


def _make_jwt(exp: datetime, sub: str = "user_1") -> str:
    hdr = base64.urlsafe_b64encode(b'{"alg":"none"}').decode().rstrip("=")
    body = base64.urlsafe_b64encode(json.dumps({"exp": int(exp.timestamp()), "sub": sub}).encode()).decode().rstrip("=")
    return f"{hdr}.{body}.sig"


def _dummy_account(provider: str) -> AccountRecord:
    return AccountRecord(
        id=uuid.uuid4(), name=f"{provider}-1", provider=provider, subject=None, roles=["prover"],
        priority=100, status="active", status_reason=None, cooldown_until=None, consecutive_rate_limits=0,
        max_concurrent=2, weekly_min=None, five_hour_min=None, daily_token_limit=None,
        weekly_token_limit=None, daily_request_limit=None, encrypted_credentials="v1:default:a:b",
        credentials_sha256="0" * 64, credentials_version=1, token_expires_at=None,
        last_refreshed_at=None, last_quota_at=None, last_used_at=None,
    )


def test_codex_oauth_refresh_rotation_and_wham_usage_probe(tmp_path: Path):
    now = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)
    soon_jwt = _make_jwt(now + timedelta(minutes=5))
    fresh_jwt = _make_jwt(now + timedelta(hours=1))

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://auth.openai.com/oauth/token":
            payload = json.loads(request.content.decode())
            assert payload["grant_type"] == "refresh_token"
            assert payload["client_id"] == "app_EMoamEEZ73f0CkXaXp7hrann"
            assert payload["refresh_token"] == "rt_old"
            return httpx.Response(200, json={"access_token": fresh_jwt, "refresh_token": "rt_new"})
        if str(request.url) == "https://chatgpt.com/backend-api/wham/usage":
            assert request.headers["ChatGPT-Account-Id"] == "acct_abc"
            return httpx.Response(200, json={
                "rate_limit": {
                    "primary_window": {"used_percent": 25, "reset_at": int((now + timedelta(hours=3)).timestamp())},
                    "secondary_window": {"used_percent": 40, "reset_at": int((now + timedelta(days=4)).timestamp())},
                }
            })
        raise AssertionError(f"unexpected URL {request.url}")

    adapter = CodexAdapter(client=httpx.Client(transport=httpx.MockTransport(handler)))
    creds = {
        "auth_json": {
            "auth_mode": "chatgpt",
            "OPENAI_API_KEY": None,
            "tokens": {
                "access_token": soon_jwt,
                "refresh_token": "rt_old",
                "account_id": "acct_abc",
                "oauth_provenance": {"issuer": "https://auth.openai.com", "client_id": "app_EMoamEEZ73f0CkXaXp7hrann"},
            },
            "last_refresh": "2026-12-23T02:00:00Z",
        }
    }
    acct = _dummy_account("codex")
    home = tmp_path / "codex_home"
    adapter.materialize(home, creds)
    env = adapter.build_env(home, creds, {"PATH": "/usr/bin"})
    assert env["CODEX_HOME"] == str(home / ".codex")

    out = adapter.refresh_if_needed(acct, home, creds, now=now, lead_s=900)
    assert out.refreshed is True
    assert out.credentials["auth_json"]["tokens"]["refresh_token"] == "rt_new"
    assert out.token_expires_at == jwt_exp_utc(fresh_jwt)

    readings = adapter.probe_quota(acct, home, out.credentials)
    by_win = {r.window: r.remaining for r in readings}
    assert by_win == {"5h": 0.75, "weekly": 0.60}


def test_codex_refresh_invalid_grant_raises_auth_revoked(tmp_path: Path):
    now = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)
    client = httpx.Client(transport=httpx.MockTransport(
        lambda req: httpx.Response(400, json={"error": "invalid_grant"})
    ))
    adapter = CodexAdapter(client=client)
    creds = {
        "auth_json": {
            "auth_mode": "chatgpt",
            "tokens": {
                "access_token": _make_jwt(now + timedelta(minutes=2)),
                "refresh_token": "rt_revoked",
                "oauth_provenance": {"issuer": "https://auth.openai.com", "client_id": "cid"},
            },
        }
    }
    with pytest.raises(AuthRevokedError):
        adapter.refresh_if_needed(_dummy_account("codex"), tmp_path, creds, now=now, lead_s=900)


def test_agy_refresh_updates_token_from_usage_cli_and_parses_buckets(tmp_path: Path):
    now = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)
    usage_fixture = Path("tests/fixtures/agy_usage.json").read_text(encoding="utf-8")

    def fake_runner(args, cwd=None, env=None, **kwargs):
        # Simulate agy CLI refreshing the token file inside HOME during `agy usage --json`
        tok_path = Path(env["HOME"]) / ".gemini" / "antigravity-cli" / "antigravity-oauth-token-unified"
        data = json.loads(tok_path.read_text(encoding="utf-8"))
        data["token"]["access_token"] = "ya29.refreshed"
        data["token"]["expiry"] = "2026-12-23T05:00:00Z"
        tok_path.write_text(json.dumps(data), encoding="utf-8")
        return CmdResult(args, 0, usage_fixture, "", False, False, now, now)

    adapter = AgyAdapter(runner=fake_runner)
    creds = {
        "oauth_unified": {
            "token": {"access_token": "ya29.old", "refresh_token": "1//rt", "expiry": "2026-12-23T03:05:00Z"},
            "id_token_email": "alice@example.com",
        }
    }
    home = tmp_path / "agy_home"
    adapter.materialize(home, creds)
    acct = _dummy_account("agy")
    out = adapter.refresh_if_needed(acct, home, creds, now=now, lead_s=900)
    assert out.refreshed is True
    assert out.credentials["oauth_unified"]["token"]["access_token"] == "ya29.refreshed"
    assert out.subject == "alice@example.com"
    readings = adapter.probe_quota(acct, home, out.credentials)
    assert {r.window for r in readings} == {"5h", "weekly"}


def test_github_rate_limit_and_token_expiration_header():
    reset_epoch = int(datetime(2026, 12, 23, 4, 0, tzinfo=UTC).timestamp())
    client = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(
        200,
        headers={"github-authentication-token-expiration": "2027-02-01 00:00:00 UTC"},
        json={
            "resources": {
                "core": {"limit": 5000, "remaining": 4000, "reset": reset_epoch},
                "graphql": {"limit": 5000, "remaining": 4500, "reset": reset_epoch},
            }
        },
    )))
    adapter = GitHubAdapter(client=client)
    creds = {"token": "github_pat_123", "github_id": "HongLouWang", "fork_repo": "HongLouWang/The-Last-Math-Competition"}
    acct = _dummy_account("github")
    out = adapter.refresh_if_needed(acct, None, creds, now=datetime(2026, 12, 23, 3, 0, tzinfo=UTC), force=True)
    assert out.token_expires_at == datetime(2027, 2, 1, 0, 0, tzinfo=UTC)
    readings = adapter.probe_quota(acct, None, creds)
    assert {r.window: r.remaining for r in readings} == {"1h_core": 0.8, "1h_graphql": 0.9}


def test_zcode_adapter_materializes_env_and_probes_glm_quota(tmp_path: Path):
    glm_fixture = json.loads(Path("tests/fixtures/glm_quota.json").read_text(encoding="utf-8"))
    client = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=glm_fixture)))
    adapter = ZCodeAdapter(client=client)
    creds = {
        "credentials_json": {"oauth:active_provider": "enc_1"},
        "provider_config_json": {"default": "zai"},
        "zai_api_key": "zai_key_1",
    }
    home = tmp_path / "zcode_home"
    adapter.materialize(home, creds)
    env = adapter.build_env(home, creds, {"PATH": "/usr/bin", "ZCODE_CREDENTIAL_SECRET_FILE": "/run/sec"})
    assert env["ZCODE_DATA_BASE_DIR"] == str(home)
    assert env["ZCODE_HOME"] == str(home / ".zcode")
    readings = adapter.probe_quota(_dummy_account("zcode"), home, creds)
    assert {r.window for r in readings} == {"5h", "weekly"}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_accounts_adapters.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `src/tlmc/accounts/adapters/base.py`, `zcode.py`, `agy.py`, `codex.py`, `github.py`, and `__init__.py`**

`src/tlmc/accounts/adapters/base.py`:

```python
"""Common ProviderAdapter protocol and token timestamp helpers."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from tlmc.accounts.models import AccountRecord, ProviderId, RefreshOutcome
from tlmc.quota.base import QuotaReading


def jwt_exp_utc(token: str | None) -> datetime | None:
    """Decode an unverified JWT `exp` claim into a UTC datetime, or return `None`."""
    if not token or token.count(".") != 2:
        return None
    payload_b64 = token.split(".")[1]
    padded = payload_b64 + "=" * (-len(payload_b64) % 4)
    try:
        claims = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        exp = claims.get("exp")
        return datetime.fromtimestamp(float(exp), UTC) if exp is not None else None
    except Exception:  # noqa: BLE001
        return None


def parse_iso_utc(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


class ProviderAdapter(Protocol):
    provider: ProviderId

    def watched_files(self, home: Path) -> dict[str, Path]: ...
    def materialize(self, home: Path, creds: dict[str, Any]) -> dict[str, Path]: ...
    def extract_from_sandbox(self, home: Path, prior_creds: dict[str, Any]) -> dict[str, Any] | None: ...
    def build_env(self, home: Path | None, creds: dict[str, Any], base_env: dict[str, str]) -> dict[str, str]: ...
    def infer_expiry(self, creds: dict[str, Any]) -> datetime | None: ...
    def infer_subject(self, creds: dict[str, Any]) -> str | None: ...
    def refresh_if_needed(
        self,
        account: AccountRecord,
        home: Path | None,
        creds: dict[str, Any],
        now: datetime,
        lead_s: int = 900,
        force: bool = False,
    ) -> RefreshOutcome: ...
    def probe_quota(self, account: AccountRecord, home: Path | None, creds: dict[str, Any]) -> list[QuotaReading]: ...
```

`src/tlmc/accounts/adapters/zcode.py`:

```python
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
```

`src/tlmc/accounts/adapters/agy.py`:

```python
"""Antigravity CLI (`agy` / Gemini) account adapter."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from tlmc.accounts.adapters.base import parse_iso_utc
from tlmc.accounts.models import AccountRecord, AuthRevokedError, ProviderId, RefreshOutcome
from tlmc.accounts.sandbox import atomic_write_0600
from tlmc.proc import Runner, run_cmd
from tlmc.quota.base import QuotaProbeError, QuotaReading
from tlmc.quota.gemini import parse_agy_usage


class AgyAdapter:
    provider: ProviderId = "agy"

    def __init__(self, runner: Runner = run_cmd):
        self._run = runner

    def watched_files(self, home: Path) -> dict[str, Path]:
        return {
            "antigravity-oauth-token-unified": home / ".gemini" / "antigravity-cli" / "antigravity-oauth-token-unified"
        }

    def materialize(self, home: Path, creds: dict[str, Any]) -> dict[str, Path]:
        files = self.watched_files(home)
        atomic_write_0600(
            files["antigravity-oauth-token-unified"],
            json.dumps(creds["oauth_unified"], indent=2) + "\n",
        )
        if creds.get("settings_json") is not None:
            atomic_write_0600(
                home / ".gemini" / "antigravity-cli" / "settings.json",
                json.dumps(creds["settings_json"], indent=2) + "\n",
            )
        return files

    def extract_from_sandbox(self, home: Path, prior_creds: dict[str, Any]) -> dict[str, Any] | None:
        tok_file = self.watched_files(home)["antigravity-oauth-token-unified"]
        if not tok_file.is_file():
            return None
        try:
            oauth_obj = json.loads(tok_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return {**prior_creds, "oauth_unified": oauth_obj}

    def build_env(self, home: Path | None, creds: dict[str, Any], base_env: dict[str, str]) -> dict[str, str]:
        env = dict(base_env)
        if home is not None:
            env["HOME"] = str(home)
            env["TLMC_AGY_HOME"] = str(home / ".gemini")
            env["TLMC_AGY_MANAGED"] = "1"
        return env

    def infer_expiry(self, creds: dict[str, Any]) -> datetime | None:
        tok = ((creds.get("oauth_unified") or {}).get("token") or {})
        return parse_iso_utc(tok.get("expiry"))

    def infer_subject(self, creds: dict[str, Any]) -> str | None:
        return (creds.get("oauth_unified") or {}).get("id_token_email")

    def refresh_if_needed(
        self,
        account: AccountRecord,
        home: Path | None,
        creds: dict[str, Any],
        now: datetime,
        lead_s: int = 900,
        force: bool = False,
    ) -> RefreshOutcome:
        exp = self.infer_expiry(creds)
        needs = force or exp is None or exp <= now + timedelta(seconds=lead_s)
        if not needs or home is None:
            return RefreshOutcome(False, creds, exp, self.infer_subject(creds))
        self.materialize(home, creds)
        env = self.build_env(home, creds, os.environ.copy())
        res = self._run(["agy", "usage", "--json"], env=env, timeout_s=90)
        if res.returncode != 0:
            st = self._run(["agy", "login", "--status"], env=env, timeout_s=30)
            if st.returncode != 0:
                raise AuthRevokedError(f"agy session no longer authenticated: {res.stderr.strip()[:250]}")
            raise QuotaProbeError(f"agy refresh probe failed: {res.stderr.strip()[:250]}")
        updated = self.extract_from_sandbox(home, creds) or creds
        changed = updated != creds
        return RefreshOutcome(changed, updated, self.infer_expiry(updated), self.infer_subject(updated))

    def probe_quota(self, account: AccountRecord, home: Path | None, creds: dict[str, Any]) -> list[QuotaReading]:
        env = self.build_env(home, creds, os.environ.copy())
        res = self._run(["agy", "usage", "--json"], env=env, timeout_s=90)
        if res.returncode != 0:
            raise QuotaProbeError(f"agy usage failed: {res.stderr.strip()[:300]}")
        try:
            readings = parse_agy_usage(json.loads(res.stdout))
            return [QuotaReading("agy", r.window, r.remaining, r.reset_at) for r in readings]
        except (ValueError, KeyError) as exc:
            raise QuotaProbeError(f"cannot parse agy usage: {exc}") from exc
```

`src/tlmc/accounts/adapters/codex.py`:

```python
"""Codex CLI (ChatGPT OAuth and OpenAI API Key) account adapter."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from tlmc.accounts.adapters.base import jwt_exp_utc, parse_iso_utc
from tlmc.accounts.models import AccountRecord, AuthRevokedError, ProviderId, RefreshOutcome
from tlmc.accounts.sandbox import atomic_write_0600
from tlmc.quota.base import QuotaProbeError, QuotaReading

DEFAULT_OPENAI_ISSUER = "https://auth.openai.com"
DEFAULT_CODEX_CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"


class CodexAdapter:
    provider: ProviderId = "codex"

    def __init__(
        self,
        wham_usage_url: str = "https://chatgpt.com/backend-api/wham/usage",
        client: httpx.Client | None = None,
    ):
        self._usage_url = wham_usage_url
        self._client = client or httpx.Client(timeout=20)

    def watched_files(self, home: Path) -> dict[str, Path]:
        return {"auth.json": home / ".codex" / "auth.json"}

    def materialize(self, home: Path, creds: dict[str, Any]) -> dict[str, Path]:
        files = self.watched_files(home)
        atomic_write_0600(files["auth.json"], json.dumps(creds["auth_json"], indent=2) + "\n")
        (home / ".codex" / "sessions").mkdir(parents=True, exist_ok=True)
        (home / ".codex" / "log").mkdir(parents=True, exist_ok=True)
        return files

    def extract_from_sandbox(self, home: Path, prior_creds: dict[str, Any]) -> dict[str, Any] | None:
        auth_file = self.watched_files(home)["auth.json"]
        if not auth_file.is_file():
            return None
        try:
            auth_obj = json.loads(auth_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return {**prior_creds, "auth_json": auth_obj}

    def build_env(self, home: Path | None, creds: dict[str, Any], base_env: dict[str, str]) -> dict[str, str]:
        env = dict(base_env)
        if home is not None:
            env["CODEX_HOME"] = str(home / ".codex")
        auth = creds.get("auth_json") or {}
        if auth.get("auth_mode") == "apikey" and auth.get("OPENAI_API_KEY"):
            env["OPENAI_API_KEY"] = str(auth["OPENAI_API_KEY"])
        return env

    def infer_expiry(self, creds: dict[str, Any]) -> datetime | None:
        auth = creds.get("auth_json") or {}
        if auth.get("auth_mode") == "apikey":
            return None
        tokens = auth.get("tokens") or {}
        exp = jwt_exp_utc(tokens.get("access_token"))
        if exp is not None:
            return exp
        last = parse_iso_utc(auth.get("last_refresh"))
        return last + timedelta(minutes=50) if last else None

    def infer_subject(self, creds: dict[str, Any]) -> str | None:
        auth = creds.get("auth_json") or {}
        if auth.get("auth_mode") == "apikey":
            return "openai-api-key"
        tokens = auth.get("tokens") or {}
        return tokens.get("account_id") or tokens.get("login_owner_id")

    def refresh_if_needed(
        self,
        account: AccountRecord,
        home: Path | None,
        creds: dict[str, Any],
        now: datetime,
        lead_s: int = 900,
        force: bool = False,
    ) -> RefreshOutcome:
        auth = json.loads(json.dumps(creds.get("auth_json") or {}))
        if auth.get("auth_mode") == "apikey":
            return RefreshOutcome(False, creds, None, self.infer_subject(creds))
        tokens = auth.get("tokens") or {}
        rt = tokens.get("refresh_token")
        if not rt:
            raise AuthRevokedError("Codex OAuth account has no refresh_token")
        exp = self.infer_expiry(creds)
        if not force and exp is not None and exp > now + timedelta(seconds=lead_s):
            return RefreshOutcome(False, creds, exp, self.infer_subject(creds))

        prov = tokens.get("oauth_provenance") or {}
        issuer = str(prov.get("issuer") or DEFAULT_OPENAI_ISSUER).rstrip("/")
        client_id = str(prov.get("client_id") or DEFAULT_CODEX_CLIENT_ID)
        resp = self._client.post(
            f"{issuer}/oauth/token",
            json={"grant_type": "refresh_token", "client_id": client_id, "refresh_token": rt},
            headers={"Content-Type": "application/json"},
        )
        if resp.status_code in (400, 401, 403):
            raise AuthRevokedError(f"Codex OAuth refresh rejected (HTTP {resp.status_code}): {resp.text[:200]}")
        resp.raise_for_status()
        body = resp.json()
        tokens["access_token"] = body["access_token"]
        if body.get("refresh_token"):
            tokens["refresh_token"] = body["refresh_token"]
        if body.get("id_token"):
            tokens["id_token"] = body["id_token"]
        auth["tokens"] = tokens
        auth["last_refresh"] = now.astimezone(UTC).isoformat().replace("+00:00", "Z")
        updated = {**creds, "auth_json": auth}
        if home is not None:
            self.materialize(home, updated)
        return RefreshOutcome(True, updated, self.infer_expiry(updated), self.infer_subject(updated))

    def probe_quota(self, account: AccountRecord, home: Path | None, creds: dict[str, Any]) -> list[QuotaReading]:
        auth = creds.get("auth_json") or {}
        if auth.get("auth_mode") == "apikey":
            return [QuotaReading("codex", "5h", 1.0, None), QuotaReading("codex", "weekly", 1.0, None)]
        tokens = auth.get("tokens") or {}
        access = tokens.get("access_token")
        if not access:
            raise QuotaProbeError("Codex account missing access_token")
        headers = {"Authorization": f"Bearer {access}", "Accept": "application/json"}
        if tokens.get("account_id"):
            headers["ChatGPT-Account-Id"] = str(tokens["account_id"])
        try:
            resp = self._client.get(self._usage_url, headers=headers)
            if resp.status_code in (401, 403):
                raise AuthRevokedError(f"Codex usage rejected with HTTP {resp.status_code}")
            resp.raise_for_status()
            payload = resp.json()
            rl = payload.get("rate_limit") or {}
            now = datetime.now(UTC)
            out: list[QuotaReading] = []
            for key, win_name in (("primary_window", "5h"), ("secondary_window", "weekly")):
                win = rl.get(key)
                if not isinstance(win, dict):
                    continue
                used_pct = float(win.get("used_percent") or 0.0)
                rem = max(0.0, min(1.0, 1.0 - used_pct / 100.0))
                if win.get("reset_at") is not None:
                    reset_dt = datetime.fromtimestamp(float(win["reset_at"]), UTC)
                elif win.get("reset_after_seconds") is not None:
                    reset_dt = now + timedelta(seconds=float(win["reset_after_seconds"]))
                else:
                    reset_dt = None
                out.append(QuotaReading("codex", win_name, rem, reset_dt))
            if not out:
                raise QuotaProbeError("Codex /wham/usage payload missing rate_limit windows")
            return out
        except AuthRevokedError:
            raise
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            raise QuotaProbeError(f"Codex quota probe failed: {type(exc).__name__}") from exc
```

`src/tlmc/accounts/adapters/github.py`:

```python
"""GitHub PAT / OAuth token adapter (in-memory only, zero disk token files)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from tlmc.accounts.models import AccountRecord, AuthRevokedError, ProviderId, RefreshOutcome
from tlmc.quota.base import QuotaProbeError, QuotaReading


def _parse_gh_expiration(header_val: str | None) -> datetime | None:
    if not header_val:
        return None
    text = header_val.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S UTC", "%Y-%m-%d %H:%M:%S %z"):
        try:
            dt = datetime.strptime(text, fmt)
            return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


class GitHubAdapter:
    provider: ProviderId = "github"

    def __init__(self, api_base_url: str = "https://api.github.com", client: httpx.Client | None = None):
        self._base = api_base_url.rstrip("/")
        self._client = client or httpx.Client(timeout=20)

    def watched_files(self, home: Path) -> dict[str, Path]:
        return {}

    def materialize(self, home: Path, creds: dict[str, Any]) -> dict[str, Path]:
        return {}

    def extract_from_sandbox(self, home: Path, prior_creds: dict[str, Any]) -> dict[str, Any] | None:
        return None

    def build_env(self, home: Path | None, creds: dict[str, Any], base_env: dict[str, str]) -> dict[str, str]:
        env = dict(base_env)
        if creds.get("token"):
            env["GH_TOKEN"] = str(creds["token"])
        return env

    def infer_expiry(self, creds: dict[str, Any]) -> datetime | None:
        return _parse_gh_expiration(creds.get("token_expiration"))

    def infer_subject(self, creds: dict[str, Any]) -> str | None:
        return creds.get("github_id")

    def _fetch_rate_limit(self, token: str) -> httpx.Response:
        resp = self._client.get(
            f"{self._base}/rate_limit",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        if resp.status_code == 401:
            raise AuthRevokedError("GitHub token rejected with HTTP 401")
        resp.raise_for_status()
        return resp

    def refresh_if_needed(
        self,
        account: AccountRecord,
        home: Path | None,
        creds: dict[str, Any],
        now: datetime,
        lead_s: int = 900,
        force: bool = False,
    ) -> RefreshOutcome:
        if not force and account.last_refreshed_at is not None:
            return RefreshOutcome(False, creds, self.infer_expiry(creds), self.infer_subject(creds))
        token = str(creds.get("token") or "").strip()
        if not token:
            raise AuthRevokedError("GitHub account missing token")
        resp = self._fetch_rate_limit(token)
        exp_hdr = resp.headers.get("github-authentication-token-expiration")
        exp = _parse_gh_expiration(exp_hdr)
        updated = {**creds, "token_expiration": exp_hdr} if exp_hdr and exp_hdr != creds.get("token_expiration") else creds
        return RefreshOutcome(updated != creds, updated, exp, self.infer_subject(updated))

    def probe_quota(self, account: AccountRecord, home: Path | None, creds: dict[str, Any]) -> list[QuotaReading]:
        token = str(creds.get("token") or "").strip()
        if not token:
            raise QuotaProbeError("GitHub account missing token")
        try:
            resp = self._fetch_rate_limit(token)
            resources = resp.json()["resources"]
            out: list[QuotaReading] = []
            for key, win in (("core", "1h_core"), ("graphql", "1h_graphql")):
                b = resources.get(key)
                if not isinstance(b, dict) or not b.get("limit"):
                    continue
                rem = max(0.0, min(1.0, float(b["remaining"]) / float(b["limit"])))
                rst = datetime.fromtimestamp(float(b["reset"]), UTC) if b.get("reset") else None
                out.append(QuotaReading("github", win, rem, rst))
            return out
        except AuthRevokedError:
            raise
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            raise QuotaProbeError(f"GitHub rate_limit probe failed: {type(exc).__name__}") from exc
```

`src/tlmc/accounts/adapters/__init__.py`:

```python
"""Provider adapter registry."""

from __future__ import annotations

from pathlib import Path

import httpx

from tlmc.accounts.adapters.agy import AgyAdapter
from tlmc.accounts.adapters.base import ProviderAdapter
from tlmc.accounts.adapters.codex import CodexAdapter
from tlmc.accounts.adapters.github import GitHubAdapter
from tlmc.accounts.adapters.zcode import ZCodeAdapter
from tlmc.accounts.models import ProviderId
from tlmc.config import Settings
from tlmc.proc import Runner, run_cmd


def build_default_adapters(
    settings: Settings,
    runner: Runner = run_cmd,
    client: httpx.Client | None = None,
    ambient_zcode_skills: Path | None = None,
) -> dict[ProviderId, ProviderAdapter]:
    skills = ambient_zcode_skills if ambient_zcode_skills is not None else (Path.home() / ".zcode" / "skills")
    return {
        "zcode": ZCodeAdapter(
            glm_base_url=settings.quota.glm_base_url,
            auth_header=settings.quota.glm_auth_header,
            ambient_skills_dir=skills,
            client=client,
        ),
        "agy": AgyAdapter(runner=runner),
        "codex": CodexAdapter(client=client),
        "github": GitHubAdapter(client=client),
    }
```

- [ ] **Step 4: Run test to verify it passes and commit**

Run: `.venv/bin/pytest tests/test_accounts_adapters.py -v`
Expected: PASS (5 passed).

```bash
git add src/tlmc/accounts/adapters/ tests/test_accounts_adapters.py
git commit -m "feat(accounts): implement ZCode, Agy, Codex, and GitHub provider adapters"
```

---

### Task 5: Six-layer admission filter, three selection policies, and `AccountPool` facade

**Files:**
- Create: `src/tlmc/accounts/selector.py`
- Create: `src/tlmc/accounts/pool.py`
- Test: `tests/test_accounts_selector.py`
- Test: `tests/test_accounts_pool.py`

**Interfaces:**
- Consumes: `AccountRecord`, `AccountLease`, `AccountRole`, `ProviderId` (`tlmc.accounts.models`); `AccountLeaseStore` (`tlmc.accounts.leases`); `SandboxManager` (`tlmc.accounts.sandbox`); `ProviderAdapter` (`tlmc.accounts.adapters.base`); `RoleAgentSpec`, `SelectionPolicy`, `Settings` (`tlmc.config`); `Account`, `AgentRun`, `QuotaSnapshot` (`tlmc.db.models`).
- Produces:
  - `CandidateEval` and `rank_candidates(...) -> list[CandidateEval]` in `tlmc.accounts.selector`
  - `AccountPool` in `tlmc.accounts.pool` with:
    - `is_managed_mode() -> bool`
    - `acquire_agent(role: Literal["triage", "prover", "reviewer"], specs: list[RoleAgentSpec], pinned_account_id: uuid.UUID | None = None, exclude_provider: str | None = None, policy: SelectionPolicy | None = None) -> tuple[AccountLease | None, str | None, datetime | None]` returning `(lease, block_reason, earliest_resume_after)`
    - `acquire_github(role: Literal["sync", "submit"]) -> tuple[AccountLease | None, str | None, datetime | None]`
    - `renew_lease(lease: AccountLease) -> bool`
    - `release_agent(lease: AccountLease, failure: FailureKind | None = None, failure_code: str | None = None, reset_at: datetime | None = None, tokens_used: int = 0) -> None`
    - `release_github(lease: AccountLease) -> None`
    - `available_slots(role: AccountRole, specs: list[RoleAgentSpec] | None = None, exclude_provider: str | None = None) -> int`
    - `check_pinned(account_id: uuid.UUID, role: Literal["triage", "prover", "reviewer"]) -> tuple[bool, str | None, datetime | None]`

- [ ] **Step 1: Write failing unit test `tests/test_accounts_selector.py` and integration test `tests/test_accounts_pool.py`**

`tests/test_accounts_selector.py`:

```python
import uuid
from datetime import UTC, datetime, timedelta

from tlmc.accounts.models import AccountRecord
from tlmc.accounts.selector import CandidateInput, rank_candidates
from tlmc.quota.base import QuotaReading


def _acct(name: str, provider: str = "zcode", priority: int = 100, roles=("prover",), **kw) -> AccountRecord:
    defaults = dict(
        id=uuid.uuid4(), name=name, provider=provider, subject=name, roles=list(roles), priority=priority,
        status="active", status_reason=None, cooldown_until=None, consecutive_rate_limits=0,
        max_concurrent=2, weekly_min=None, five_hour_min=None, daily_token_limit=None,
        weekly_token_limit=None, daily_request_limit=None, encrypted_credentials="v1:default:a:b",
        credentials_sha256="0" * 64, credentials_version=1, token_expires_at=None,
        last_refreshed_at=None, last_quota_at=None, last_used_at=None,
        created_at=datetime(2026, 12, 22, tzinfo=UTC),
    )
    defaults.update(kw)
    return AccountRecord(**defaults)


def test_six_layer_filter_enforces_distinct_provider_cooldown_local_caps_and_floors():
    now = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)
    same_prov = _acct("codex-same", provider="codex", roles=("reviewer",))
    cooling = _acct("agy-cool", provider="agy", roles=("reviewer",), cooldown_until=now + timedelta(minutes=10))
    over_tok = _acct("agy-tok", provider="agy", roles=("reviewer",), daily_token_limit=10_000)
    under_floor = _acct("agy-floor", provider="agy", roles=("reviewer",), weekly_min=0.30)
    good = _acct("agy-good", provider="agy", roles=("reviewer",))

    ok_readings = [
        QuotaReading("agy", "5h", 0.80, now + timedelta(hours=4)),
        QuotaReading("agy", "weekly", 0.25, now + timedelta(days=3)),
    ]
    good_readings = [
        QuotaReading("agy", "5h", 0.80, now + timedelta(hours=4)),
        QuotaReading("agy", "weekly", 0.50, now + timedelta(days=3)),
    ]
    inputs = [
        CandidateInput(same_prov, good_readings, active_leases=0, usage=(0, 0, 0)),
        CandidateInput(cooling, good_readings, active_leases=0, usage=(0, 0, 0)),
        CandidateInput(over_tok, good_readings, active_leases=0, usage=(10_000, 10_000, 5)),
        CandidateInput(under_floor, ok_readings, active_leases=0, usage=(0, 0, 0)),
        CandidateInput(good, good_readings, active_leases=0, usage=(500, 500, 1)),
    ]
    ranked, reasons, resume_at = rank_candidates(
        inputs, role="reviewer", default_weekly_min=0.05, default_five_hour_min=0.10,
        github_min=0.05, policy="most_headroom", now=now, exclude_provider="codex",
    )
    assert [c.account.name for c in ranked] == ["agy-good"]
    assert resume_at == now + timedelta(minutes=10)


def test_all_three_selection_policies_order_deterministically():
    now = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)
    # a1: resets in 1h with 35% left, priority 50
    # a2: resets in 5 days with 90% left, priority 20
    # a3: resets in 5 days with 60% left, priority 10
    a1 = _acct("a1", priority=50)
    a2 = _acct("a2", priority=20)
    a3 = _acct("a3", priority=10)

    inputs = [
        CandidateInput(a1, [QuotaReading("zcode", "5h", 0.35, now + timedelta(hours=1)),
                            QuotaReading("zcode", "weekly", 0.40, now + timedelta(days=2))], 0, (0, 0, 0)),
        CandidateInput(a2, [QuotaReading("zcode", "5h", 0.90, now + timedelta(days=5)),
                            QuotaReading("zcode", "weekly", 0.90, now + timedelta(days=5))], 0, (0, 0, 0)),
        CandidateInput(a3, [QuotaReading("zcode", "5h", 0.60, now + timedelta(days=5)),
                            QuotaReading("zcode", "weekly", 0.60, now + timedelta(days=5))], 0, (0, 0, 0)),
    ]

    r_reset, _, _ = rank_candidates(inputs, "prover", 0.05, 0.10, 0.05, "earliest_reset_balanced", now)
    assert r_reset[0].account.name == "a1"  # Urgent 1h reset burns expiring quota first

    r_headroom, _, _ = rank_candidates(inputs, "prover", 0.05, 0.10, 0.05, "most_headroom", now)
    assert [x.account.name for x in r_headroom] == ["a2", "a3", "a1"]

    r_prio, _, _ = rank_candidates(inputs, "prover", 0.05, 0.10, 0.05, "priority_drain", now)
    assert [x.account.name for x in r_prio] == ["a3", "a2", "a1"]
```

`tests/test_accounts_pool.py`:

```python
from datetime import UTC, datetime, timedelta
from pathlib import Path

import fakeredis
import pytest

from tlmc.accounts.crypto import MasterKeyRing, generate_master_key
from tlmc.accounts.models import AccountRecord, RefreshOutcome
from tlmc.accounts.pool import AccountPool
from tlmc.agents.base import FailureKind
from tlmc.config import RoleAgentSpec, load_settings, repo_root
from tlmc.db.models import Account
from tlmc.db.session import session_scope
from tlmc.quota.base import QuotaReading
from tlmc.redis_state import RedisState

pytestmark = pytest.mark.integration


class FakeAdapter:
    def __init__(self, provider: str, remaining: float = 0.8):
        self.provider = provider
        self.remaining = remaining

    def watched_files(self, home: Path) -> dict[str, Path]:
        return {}

    def materialize(self, home: Path, creds: dict) -> dict[str, Path]:
        return {}

    def extract_from_sandbox(self, home: Path, prior_creds: dict) -> dict | None:
        return None

    def build_env(self, home: Path | None, creds: dict, base_env: dict[str, str]) -> dict[str, str]:
        return {**base_env, "FAKE_PROVIDER": self.provider}

    def infer_expiry(self, creds: dict) -> datetime | None:
        return None

    def infer_subject(self, creds: dict) -> str | None:
        return "subj"

    def refresh_if_needed(self, account: AccountRecord, home, creds, now, lead_s=900, force=False):
        return RefreshOutcome(False, creds, None, "subj")

    def probe_quota(self, account: AccountRecord, home, creds):
        now = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)
        return [
            QuotaReading(self.provider, "5h", self.remaining, now + timedelta(hours=3)),
            QuotaReading(self.provider, "weekly", self.remaining, now + timedelta(days=3)),
        ]


def test_account_pool_acquire_rate_limit_cooldown_and_pinned_behavior(engine, tmp_path: Path):
    ring = MasterKeyRing.from_sources(None, generate_master_key(), None)
    rs = RedisState(fakeredis.FakeRedis())
    settings = load_settings(repo_root() / "config.json")
    adapters = {"zcode": FakeAdapter("zcode"), "codex": FakeAdapter("codex")}
    pool = AccountPool(engine, lambda: settings, rs, ring, adapters, tmp_path / "sandboxes")

    assert pool.is_managed_mode() is False

    with session_scope(engine) as s:
        a1 = Account(name="z1", provider="zcode", roles=["prover"], priority=10, max_concurrent=1,
                     encrypted_credentials="", credentials_sha256="")
        a2 = Account(name="z2", provider="zcode", roles=["prover"], priority=20, max_concurrent=1,
                     encrypted_credentials="", credentials_sha256="")
        s.add_all([a1, a2])
        s.flush()
        for a in (a1, a2):
            env, sha = ring.encrypt_json(a.id, a.provider, {"credentials_json": {}})
            a.encrypted_credentials, a.credentials_sha256 = env, sha
        a1_id, a2_id = a1.id, a2.id

    assert pool.is_managed_mode() is True
    assert pool.available_slots("prover", [RoleAgentSpec(cli="zcode", model="GLM-5.4")]) == 2

    lease1, reason, _ = pool.acquire_agent("prover", [RoleAgentSpec(cli="zcode", model="GLM-5.4")], policy="priority_drain")
    assert lease1 is not None and lease1.account.id == a1_id and reason is None

    # Rate-limiting a1 puts only a1 into cooldown; a2 remains immediately acquirable!
    pool.release_agent(lease1, failure=FailureKind.rate_limit, failure_code="1302", tokens_used=120)
    ok_pin, pin_reason, pin_until = pool.check_pinned(a1_id, "prover")
    assert ok_pin is False and "cooldown" in (pin_reason or "") and pin_until is not None

    lease2, _, _ = pool.acquire_agent("prover", [RoleAgentSpec(cli="zcode", model="GLM-5.4")])
    assert lease2 is not None and lease2.account.id == a2_id
    pool.release_agent(lease2, tokens_used=500)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_accounts_selector.py -v`
Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 3: Implement `src/tlmc/accounts/selector.py` and `src/tlmc/accounts/pool.py`**

`src/tlmc/accounts/selector.py`:

```python
"""Six-layer account admission filter and three configurable selection policies."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from tlmc.accounts.models import AccountRecord
from tlmc.config import SelectionPolicy
from tlmc.quota.base import QuotaReading, evaluate_provider_quota


@dataclass(frozen=True)
class CandidateInput:
    account: AccountRecord
    readings: list[QuotaReading] | None  # None => transient probe unknown -> allow with headroom 0.5
    active_leases: int
    usage: tuple[int, int, int]  # (daily_tokens, weekly_tokens, daily_requests)


@dataclass(frozen=True)
class RankedCandidate:
    account: AccountRecord
    score: float
    headroom: float
    active_leases: int


def _next_day_utc(now: datetime) -> datetime:
    d = now.astimezone(UTC).date() + timedelta(days=1)
    return datetime(d.year, d.month, d.day, tzinfo=UTC)


def _next_week_utc(now: datetime) -> datetime:
    u = now.astimezone(UTC)
    days_ahead = 7 - u.weekday()
    d = u.date() + timedelta(days=days_ahead)
    return datetime(d.year, d.month, d.day, tzinfo=UTC)


def rank_candidates(
    candidates: list[CandidateInput],
    role: str,
    default_weekly_min: float,
    default_five_hour_min: float,
    github_min: float,
    policy: SelectionPolicy,
    now: datetime,
    pinned_account_id=None,
    exclude_provider: str | None = None,
) -> tuple[list[RankedCandidate], list[str], datetime | None]:
    """Filter through Layers 1-5 (and concurrency pre-check) and sort by `policy`."""
    admitted: list[RankedCandidate] = []
    reasons: list[str] = []
    resumes: list[datetime] = []

    for cand in candidates:
        acct = cand.account
        if pinned_account_id is not None and acct.id != pinned_account_id:
            continue
        # Layer 1: Status & Role
        if role not in acct.roles:
            continue
        if acct.status in ("disabled", "needs_reauth"):
            reasons.append(f"{acct.name}: {acct.status}")
            continue
        # Layer 2: Distinct-provider review independence
        if exclude_provider and acct.provider == exclude_provider:
            reasons.append(f"{acct.name}: excluded same provider {exclude_provider}")
            continue
        # Layer 3: Per-account cooldown
        if acct.cooldown_until is not None and acct.cooldown_until > now:
            reasons.append(f"{acct.name}: cooldown until {acct.cooldown_until.isoformat()}")
            resumes.append(acct.cooldown_until)
            continue
        # Layer 4: Local daily/weekly token & request caps
        d_tok, w_tok, d_req = cand.usage
        local_headrooms: list[float] = []
        if acct.daily_token_limit is not None:
            if d_tok >= acct.daily_token_limit:
                reasons.append(f"{acct.name}: daily token cap {acct.daily_token_limit} reached")
                resumes.append(_next_day_utc(now))
                continue
            local_headrooms.append(1.0 - d_tok / max(1, acct.daily_token_limit))
        if acct.weekly_token_limit is not None:
            if w_tok >= acct.weekly_token_limit:
                reasons.append(f"{acct.name}: weekly token cap {acct.weekly_token_limit} reached")
                resumes.append(_next_week_utc(now))
                continue
            local_headrooms.append(1.0 - w_tok / max(1, acct.weekly_token_limit))
        if acct.daily_request_limit is not None:
            if d_req >= acct.daily_request_limit:
                reasons.append(f"{acct.name}: daily request cap {acct.daily_request_limit} reached")
                resumes.append(_next_day_utc(now))
                continue
        # Layer 5: Remote quota floors
        w_min = acct.weekly_min if acct.weekly_min is not None else default_weekly_min
        h_min = acct.five_hour_min if acct.five_hour_min is not None else default_five_hour_min
        gh_min = acct.five_hour_min if acct.five_hour_min is not None else github_min
        if cand.readings is None:
            headroom = 0.5
            earliest_reset_h: float | None = None
        else:
            st = evaluate_provider_quota(acct.provider, cand.readings, w_min, h_min, gh_min)
            if not st.ok:
                reasons.append(f"{acct.name}: {st.reason}")
                if st.resume_after is not None:
                    resumes.append(st.resume_after)
                continue
            if acct.provider == "github":
                headroom = min(r.remaining - gh_min for r in cand.readings)
            else:
                headroom = min(
                    r.remaining - (w_min if r.window == "weekly" else h_min)
                    for r in cand.readings
                    if r.window in ("5h", "weekly")
                )
            active_resets = [
                (r.reset_at - now).total_seconds() / 3600.0
                for r in cand.readings
                if r.reset_at is not None and r.remaining < 0.99 and r.reset_at > now
            ]
            earliest_reset_h = min(active_resets) if active_resets else None

        if local_headrooms:
            headroom = min(headroom, *local_headrooms)
        # Pre-filter active concurrency before Lua acquire
        if cand.active_leases >= acct.max_concurrent:
            reasons.append(f"{acct.name}: at max_concurrent ({acct.max_concurrent})")
            continue

        if policy == "earliest_reset_balanced":
            urgency = (1.0 + 6.0 / max(earliest_reset_h, 0.25)) if (earliest_reset_h is not None and earliest_reset_h <= 24.0) else 1.0
            score = ((headroom + 0.02) * urgency) / (cand.active_leases + 1)
        elif policy == "most_headroom":
            score = headroom / (cand.active_leases + 1)
        else:  # priority_drain
            score = float(-acct.priority)
        admitted.append(RankedCandidate(acct, score, headroom, cand.active_leases))

    if policy == "priority_drain":
        admitted.sort(key=lambda c: (c.account.priority, c.account.created_at or now, str(c.account.id)))
    else:
        admitted.sort(key=lambda c: (-c.score, c.account.priority, str(c.account.id)))

    earliest_resume = min(resumes) if resumes else None
    return admitted, reasons, earliest_resume
```

`src/tlmc/accounts/pool.py`:

```python
"""High-level AccountPool coordinating PostgreSQL accounts, Redis leases, sandboxes, and adapters."""

from __future__ import annotations

import logging
import os
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from sqlalchemy import Engine, func, select

from tlmc.accounts.adapters.base import ProviderAdapter
from tlmc.accounts.crypto import MasterKeyRing
from tlmc.accounts.leases import AccountLeaseStore
from tlmc.accounts.models import AccountLease, AccountRecord, AccountRole, AuthRevokedError
from tlmc.accounts.sandbox import SandboxManager
from tlmc.accounts.selector import CandidateInput, rank_candidates
from tlmc.agents.base import FailureKind
from tlmc.config import RoleAgentSpec, SelectionPolicy, Settings
from tlmc.db.models import Account, AgentRun, QuotaSnapshot
from tlmc.db.repo import add_event
from tlmc.db.session import session_scope, utcnow
from tlmc.quota.base import QuotaProbeError, QuotaReading
from tlmc.quota.gate import _dump, _load
from tlmc.redis_state import RedisState

log = logging.getLogger(__name__)


def row_to_record(a: Account) -> AccountRecord:
    return AccountRecord(
        id=a.id, name=a.name, provider=a.provider, subject=a.subject, roles=list(a.roles or []),
        priority=a.priority, status=a.status, status_reason=a.status_reason, cooldown_until=a.cooldown_until,
        consecutive_rate_limits=a.consecutive_rate_limits, max_concurrent=a.max_concurrent,
        weekly_min=a.weekly_min, five_hour_min=a.five_hour_min, daily_token_limit=a.daily_token_limit,
        weekly_token_limit=a.weekly_token_limit, daily_request_limit=a.daily_request_limit,
        encrypted_credentials=a.encrypted_credentials, credentials_sha256=a.credentials_sha256,
        credentials_version=a.credentials_version, token_expires_at=a.token_expires_at,
        last_refreshed_at=a.last_refreshed_at, last_quota_at=a.last_quota_at, last_used_at=a.last_used_at,
        metadata_json=dict(a.metadata_json or {}), created_at=a.created_at,
    )


class AccountPool:
    def __init__(
        self,
        engine: Engine,
        settings_fn: Callable[[], Settings],
        redis_state: RedisState,
        keyring: MasterKeyRing | None,
        adapters: dict[str, ProviderAdapter],
        sandboxes_dir: Path,
        clock: Callable[[], datetime] = utcnow,
    ):
        self.engine = engine
        self._settings_fn = settings_fn
        self.rs = redis_state
        self.keyring = keyring
        self.adapters = adapters
        self.leases = AccountLeaseStore(redis_state)
        self.sandboxes = SandboxManager(sandboxes_dir, keyring, self.leases) if keyring else None
        self._clock = clock

    def is_managed_mode(self) -> bool:
        if self.keyring is None:
            return False
        with session_scope(self.engine) as s:
            return s.scalar(select(Account.id).limit(1)) is not None

    def has_agent_accounts(self) -> bool:
        if self.keyring is None:
            return False
        with session_scope(self.engine) as s:
            return s.scalar(select(Account.id).where(Account.provider.in_(("zcode", "agy", "codex"))).limit(1)) is not None

    def has_github_accounts(self, role: str | None = None) -> bool:
        if self.keyring is None:
            return False
        accts = self._load_accounts(["github"])
        if role is None:
            return bool(accts)
        return any(role in a.roles and a.status not in ("disabled", "needs_reauth") for a in accts)

    def active_github_submit_targets(self) -> list[tuple[str, str]]:
        if self.keyring is None:
            return []
        targets: list[tuple[str, str]] = []
        seen: set[str] = set()
        for acct in self._load_accounts(["github"]):
            if "submit" not in acct.roles or acct.status in ("disabled", "needs_reauth"):
                continue
            creds = self.keyring.decrypt_json(acct.id, "github", acct.encrypted_credentials)
            fork = str(creds.get("fork_repo") or "").strip()
            tok = str(creds.get("token") or "").strip()
            if fork and tok and fork not in seen:
                seen.add(fork)
                targets.append((fork, tok))
        return targets

    def _load_accounts(self, providers: list[str] | None = None) -> list[AccountRecord]:
        now = self._clock()
        with session_scope(self.engine) as s:
            stmt = select(Account)
            if providers is not None:
                stmt = stmt.where(Account.provider.in_(providers))
            rows = list(s.scalars(stmt))
            out: list[AccountRecord] = []
            for r in rows:
                if r.status == "cooldown" and r.cooldown_until is not None and r.cooldown_until <= now:
                    r.status, r.cooldown_until, r.status_reason = "active", None, None
                out.append(row_to_record(r))
            return out

    def _hydrate_usage(self, account_id: uuid.UUID, now: datetime) -> tuple[int, int, int]:
        u = now.astimezone(UTC)
        day_start = datetime(u.year, u.month, u.day, tzinfo=UTC)
        week_start = day_start - timedelta(days=u.weekday())
        with session_scope(self.engine) as s:
            d_row = s.execute(
                select(
                    func.coalesce(func.sum(func.coalesce(AgentRun.input_tokens, 0) + func.coalesce(AgentRun.output_tokens, 0)), 0),
                    func.count(AgentRun.id),
                ).where(AgentRun.account_id == account_id, AgentRun.started_at >= day_start)
            ).one()
            w_tok = s.scalar(
                select(
                    func.coalesce(func.sum(func.coalesce(AgentRun.input_tokens, 0) + func.coalesce(AgentRun.output_tokens, 0)), 0)
                ).where(AgentRun.account_id == account_id, AgentRun.started_at >= week_start)
            )
            return int(d_row[0] or 0), int(w_tok or 0), int(d_row[1] or 0)

    def get_quota_readings(self, acct: AccountRecord, force: bool = False) -> list[QuotaReading] | None:
        assert self.keyring is not None
        cache_key = f"quota:acct:{acct.id}"
        if not force:
            cached = self.rs.cache_get(cache_key)
            if cached is not None:
                return _load(cached)
        adapter = self.adapters[acct.provider]
        creds = self.keyring.decrypt_json(acct.id, acct.provider, acct.encrypted_credentials)
        home = None
        if acct.provider != "github" and self.sandboxes is not None:
            home, creds, promoted = self.sandboxes.prepare(acct, adapter)
            if promoted is not None:
                self._persist_rotated_creds(acct.id, acct.provider, promoted)
        try:
            readings = adapter.probe_quota(acct, home, creds)
        except AuthRevokedError as exc:
            self._mark_needs_reauth(acct.id, str(exc))
            return []
        except QuotaProbeError as exc:
            log.warning("quota probe failed for account %s (%s): %s", acct.name, acct.provider, exc)
            return None
        ttl = self._settings_fn().quota.cache_seconds
        self.rs.cache_set(cache_key, _dump(readings), ttl)
        now = self._clock()
        with session_scope(self.engine) as s:
            row = s.get(Account, acct.id)
            if row is not None:
                row.last_quota_at = now
            s.add_all(
                QuotaSnapshot(account_id=acct.id, provider=r.provider, window=r.window,
                              remaining_fraction=r.remaining, reset_at=r.reset_at)
                for r in readings
            )
        return readings

    def _persist_rotated_creds(self, account_id: uuid.UUID, provider: str, creds: dict) -> AccountRecord:
        assert self.keyring is not None
        adapter = self.adapters[provider]
        env, sha = self.keyring.encrypt_json(account_id, provider, creds)
        exp = adapter.infer_expiry(creds)
        subj = adapter.infer_subject(creds)
        with session_scope(self.engine) as s:
            row = s.get(Account, account_id)
            row.encrypted_credentials = env
            row.credentials_sha256 = sha
            row.credentials_version = (row.credentials_version or 1) + 1
            if exp is not None:
                row.token_expires_at = exp
            if subj and not row.subject:
                row.subject = subj
            s.flush()
            return row_to_record(row)

    def _mark_needs_reauth(self, account_id: uuid.UUID, reason: str) -> None:
        with session_scope(self.engine) as s:
            row = s.get(Account, account_id)
            if row is not None:
                row.status = "needs_reauth"
                row.status_reason = reason[:500]
                add_event(s, "account_needs_reauth", {"account": row.name, "provider": row.provider, "reason": reason[:500]})

    def _build_inputs(self, accts: list[AccountRecord], now: datetime) -> list[CandidateInput]:
        out: list[CandidateInput] = []
        for a in accts:
            if a.status in ("disabled", "needs_reauth"):
                out.append(CandidateInput(a, [], 0, (0, 0, 0)))
                continue
            leases_cnt = self.leases.active_count(a.id, now.timestamp())
            usage = self.leases.get_usage(a.id, now, hydrate_fn=lambda aid=a.id: self._hydrate_usage(aid, now))
            readings = self.get_quota_readings(a)
            out.append(CandidateInput(a, readings, leases_cnt, usage))
        return out

    def acquire_agent(
        self,
        role: Literal["triage", "prover", "reviewer"],
        specs: list[RoleAgentSpec],
        pinned_account_id: uuid.UUID | None = None,
        exclude_provider: str | None = None,
        policy: SelectionPolicy | None = None,
    ) -> tuple[AccountLease | None, str | None, datetime | None]:
        assert self.keyring is not None and self.sandboxes is not None
        settings = self._settings_fn()
        now = self._clock()
        eff_policy = policy or settings.accounts.selection_policy
        w_min, h_min = settings.quota.thresholds_for(role)
        all_reasons: list[str] = []
        resumes: list[datetime] = []

        if pinned_account_id is not None:
            accts = [a for a in self._load_accounts() if a.id == pinned_account_id]
            if not accts:
                return None, f"pinned account {pinned_account_id} not found", None
            spec = next((sp for sp in specs if sp.cli == accts[0].provider), RoleAgentSpec(cli=accts[0].provider, model=""))
            steps = [(spec, accts)]
        else:
            steps = [(sp, self._load_accounts([sp.cli])) for sp in specs]

        for spec, accts in steps:
            inputs = self._build_inputs(accts, now)
            ranked, reasons, resume_at = rank_candidates(
                inputs, role=role, default_weekly_min=w_min, default_five_hour_min=h_min,
                github_min=settings.accounts.github_min_remaining, policy=eff_policy, now=now,
                pinned_account_id=pinned_account_id, exclude_provider=exclude_provider,
            )
            all_reasons.extend(reasons)
            if resume_at is not None:
                resumes.append(resume_at)
            for cand in ranked:
                lid = self.leases.try_acquire(cand.account.id, cand.account.max_concurrent, now.timestamp(), stale_s=120)
                if lid is None:
                    continue
                adapter = self.adapters[cand.account.provider]
                try:
                    home, creds, promoted = self.sandboxes.prepare(cand.account, adapter)
                    acct_rec = self._persist_rotated_creds(cand.account.id, cand.account.provider, promoted) if promoted else cand.account
                    with session_scope(self.engine) as s:
                        row = s.get(Account, acct_rec.id)
                        if row is not None:
                            row.last_used_at = now
                    env_overrides = adapter.build_env(home, creds, os.environ.copy())
                    return (
                        AccountLease(
                            lease_id=lid, account=acct_rec, provider=acct_rec.provider,
                            model=spec.model or None, reasoning_level=spec.reasoning_level,
                            effort=spec.effort, sandbox_home=home, env_overrides=env_overrides,
                            credentials=creds,
                        ),
                        None,
                        None,
                    )
                except BaseException:
                    self.leases.release(cand.account.id, lid)
                    raise
        return None, ("; ".join(all_reasons[:4]) or f"no active accounts for role {role}"), (min(resumes) if resumes else None)

    def acquire_github(
        self,
        role: Literal["sync", "submit"],
    ) -> tuple[AccountLease | None, str | None, datetime | None]:
        assert self.keyring is not None
        settings = self._settings_fn()
        now = self._clock()
        inputs = self._build_inputs(self._load_accounts(["github"]), now)
        ranked, reasons, resume_at = rank_candidates(
            inputs, role=role, default_weekly_min=0.0, default_five_hour_min=0.0,
            github_min=settings.accounts.github_min_remaining, policy="most_headroom", now=now,
        )
        for cand in ranked:
            lid = self.leases.try_acquire(cand.account.id, cand.account.max_concurrent, now.timestamp(), stale_s=300)
            if lid is None:
                continue
            creds = self.keyring.decrypt_json(cand.account.id, "github", cand.account.encrypted_credentials)
            env_overrides = self.adapters["github"].build_env(None, creds, os.environ.copy())
            return (
                AccountLease(
                    lease_id=lid, account=cand.account, provider="github", model=None,
                    reasoning_level=None, effort=None, sandbox_home=None,
                    env_overrides=env_overrides, credentials=creds,
                ),
                None,
                None,
            )
        return None, ("; ".join(reasons[:4]) or f"no github accounts for role {role}"), resume_at

    def renew_lease(self, lease: AccountLease) -> bool:
        return self.leases.renew(lease.account.id, lease.lease_id, self._clock().timestamp())

    def release_github(self, lease: AccountLease) -> None:
        self.leases.release(lease.account.id, lease.lease_id)

    def release_agent(
        self,
        lease: AccountLease,
        failure: FailureKind | None = None,
        failure_code: str | None = None,
        reset_at: datetime | None = None,
        tokens_used: int = 0,
    ) -> None:
        now = self._clock()
        try:
            if self.sandboxes is not None and lease.provider != "github":
                synced = self.sandboxes.sync_back(lease.account, self.adapters[lease.provider])
                if synced is not None:
                    _, _, new_creds = synced
                    self._persist_rotated_creds(lease.account.id, lease.provider, new_creds)
            self.leases.record_usage(lease.account.id, now, tokens=max(0, tokens_used), requests=1)
            settings = self._settings_fn()
            with session_scope(self.engine) as s:
                row = s.get(Account, lease.account.id)
                if row is None:
                    return
                if failure is None:
                    row.consecutive_rate_limits = 0
                elif failure == FailureKind.rate_limit:
                    k = (row.consecutive_rate_limits or 0) + 1
                    row.consecutive_rate_limits = k
                    cd_s = min(
                        settings.accounts.rate_limit_max_cooldown_seconds,
                        settings.accounts.rate_limit_cooldown_seconds * (2 ** (k - 1)),
                    )
                    until = now + timedelta(seconds=cd_s)
                    row.status = "cooldown"
                    row.cooldown_until = until
                    row.status_reason = f"rate_limit {failure_code or ''}".strip()
                    add_event(s, "account_cooldown", {"account": row.name, "seconds": cd_s, "code": failure_code})
                elif failure == FailureKind.quota:
                    self.rs.r.delete(f"tlmc:cache:quota:acct:{lease.account.id}")
                    until = reset_at or (now + timedelta(minutes=15))
                    row.status = "cooldown"
                    row.cooldown_until = until
                    row.status_reason = f"quota {failure_code or ''}".strip()
                    s.add(QuotaSnapshot(
                        account_id=lease.account.id,
                        provider=lease.provider,
                        window="5h",
                        remaining_fraction=0.0,
                        reset_at=until,
                    ))
        finally:
            self.leases.release(lease.account.id, lease.lease_id)

    def available_slots(
        self,
        role: AccountRole,
        specs: list[RoleAgentSpec] | None = None,
        exclude_provider: str | None = None,
    ) -> int:
        settings = self._settings_fn()
        now = self._clock()
        providers = [sp.cli for sp in specs] if specs else None
        inputs = self._build_inputs(self._load_accounts(providers), now)
        w_min, h_min = (
            settings.quota.thresholds_for(role)
            if role in ("triage", "prover", "reviewer")
            else (0.0, 0.0)
        )
        ranked, _, _ = rank_candidates(
            inputs, role=role, default_weekly_min=w_min, default_five_hour_min=h_min,
            github_min=settings.accounts.github_min_remaining, policy=settings.accounts.selection_policy,
            now=now, exclude_provider=exclude_provider,
        )
        return sum(max(0, c.account.max_concurrent - c.active_leases) for c in ranked)

    def check_pinned(
        self,
        account_id: uuid.UUID,
        role: Literal["triage", "prover", "reviewer"],
    ) -> tuple[bool, str | None, datetime | None]:
        settings = self._settings_fn()
        now = self._clock()
        accts = [a for a in self._load_accounts() if a.id == account_id]
        if not accts:
            return False, f"pinned account {account_id} missing", None
        inputs = self._build_inputs(accts, now)
        w_min, h_min = settings.quota.thresholds_for(role)
        ranked, reasons, resume_at = rank_candidates(
            inputs, role=role, default_weekly_min=w_min, default_five_hour_min=h_min,
            github_min=settings.accounts.github_min_remaining, policy=settings.accounts.selection_policy,
            now=now, pinned_account_id=account_id,
        )
        if ranked:
            return True, None, None
        return False, ("; ".join(reasons) or "pinned account unavailable"), resume_at
```

- [ ] **Step 4: Run unit and integration tests and commit**

Run: `.venv/bin/pytest tests/test_accounts_selector.py -v`
Expected: PASS.

```bash
git add src/tlmc/accounts/selector.py src/tlmc/accounts/pool.py tests/test_accounts_selector.py tests/test_accounts_pool.py
git commit -m "feat(accounts): add 6-layer admission filter, 3 selection policies, and AccountPool"
```

---

### Task 6: `CodexRunner`, per-account runner environment isolation, and Codex full-text archiver

**Files:**
- Modify: `src/tlmc/agents/base.py`
- Modify: `src/tlmc/agents/zcode.py`
- Modify: `src/tlmc/agents/agy.py`
- Create: `src/tlmc/agents/codex.py`
- Create: `src/tlmc/archiver/codex.py`
- Modify: `src/tlmc/archiver/service.py`
- Modify: `src/tlmc/services/runtime.py`
- Modify: `src/tlmc/cli.py`
- Test: `tests/test_agent_codex.py`
- Modify: `tests/test_agent_agy.py`
- Test: `tests/test_archiver_codex.py`

**Interfaces:**
- Consumes: `AgentRequest`, `AgentResult`, `FailureKind` (`tlmc.agents.base`); `Step` (`tlmc.archiver.steps`); `Account` (`tlmc.db.models`).
- Produces:
  - `AgentRequest.env_overrides: dict[str, str] | None = None`
  - `CodexRunner(model: str = "gpt-5.4", effort: str | None = "high", schema_path: Path | None = None, runner: Runner = run_cmd, quota_probe=None)`
  - `codex_steps(jsonl_path: Path) -> list[Step]` and `copy_codex_run(codex_home: Path | None, session_id: str | None, log_dir: Path | None, out_dir: Path) -> list[Path]` in `tlmc.archiver.codex`
  - `ArchiveRoots.accounts_base: Path | None = None` so `archive_run` resolves per-account sandbox roots (`var/accounts/<provider>/<account_id>/home/...`) when `AgentRun.account_id` is set.

- [ ] **Step 1: Write failing tests `tests/test_agent_codex.py`, `tests/test_archiver_codex.py`, and role-aware test in `tests/test_agent_agy.py`**

`tests/test_agent_codex.py`:

```python
import json
from datetime import UTC, datetime
from pathlib import Path

from tlmc.agents.base import AgentRequest, FailureKind
from tlmc.agents.codex import CodexRunner
from tlmc.proc import CmdResult


def test_codex_runner_fresh_reviewer_and_resumed_prover_commands(tmp_path: Path):
    schema = tmp_path / "review.schema.json"
    schema.write_text("{}", encoding="utf-8")
    now = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)
    seen = []

    def fake_run(args, cwd=None, env=None, stdout_path=None, **kw):
        seen.append((args, cwd, env))
        # Simulate -o last message file and JSONL event stream
        if "-o" in args:
            out_file = Path(args[args.index("-o") + 1])
            out_file.parent.mkdir(parents=True, exist_ok=True)
            out_file.write_text('{"pass": true}', encoding="utf-8")
        jsonl = "\n".join([
            json.dumps({"type": "thread.started", "thread_id": "thr_123"}),
            json.dumps({"type": "turn.completed", "usage": {"input_tokens": 1200, "output_tokens": 340}}),
        ])
        if stdout_path:
            stdout_path.write_text(jsonl, encoding="utf-8")
        return CmdResult(args, 0, jsonl, "", False, False, now, now)

    runner = CodexRunner(model="gpt-5.4", effort="high", schema_path=schema, runner=fake_run)

    # 1. Reviewer invocation includes --cd and --output-schema
    rev_req = AgentRequest("reviewer", "Audit proof", tmp_path, 3600, env_overrides={"CODEX_HOME": "/sbx/.codex"})
    rev_res = runner.run(rev_req)
    assert rev_res.ok
    assert rev_res.session_id == "thr_123"
    assert rev_res.output_text == '{"pass": true}'
    assert (rev_res.input_tokens, rev_res.output_tokens) == (1200, 340)
    assert "--output-schema" in seen[0][0]
    assert "--cd" in seen[0][0]
    assert seen[0][2]["CODEX_HOME"] == "/sbx/.codex"

    # 2. Resumed prover invocation uses `codex exec resume` without `--cd` or `--output-schema`
    prv_req = AgentRequest("prover", "Fix lemma", tmp_path, 3600, resume_session="thr_123")
    prv_res = runner.run(prv_req)
    assert prv_res.ok
    assert seen[1][0][:3] == ["codex", "exec", "resume"]
    assert "--cd" not in seen[1][0]
    assert "--output-schema" not in seen[1][0]
    assert seen[1][0][-2:] == ["thr_123", "Fix lemma"]


def test_codex_runner_classifies_quota_and_rate_limit(tmp_path: Path):
    now = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)

    def quota_run(args, **kw):
        err = json.dumps({"type": "error", "message": "You have hit your usage_limit_reached for this window"})
        return CmdResult(args, 1, err, "", False, False, now, now)

    res = CodexRunner(runner=quota_run).run(AgentRequest("prover", "hi", tmp_path, 60))
    assert res.failure == FailureKind.quota

    def rl_run(args, **kw):
        return CmdResult(args, 1, "", "HTTP 429 Too Many Requests: rate_limit_exceeded", False, False, now, now)

    res2 = CodexRunner(runner=rl_run).run(AgentRequest("prover", "hi", tmp_path, 60))
    assert res2.failure == FailureKind.rate_limit
```

`tests/test_archiver_codex.py`:

```python
import json
from pathlib import Path

from tlmc.archiver.codex import codex_steps, copy_codex_run


def test_codex_steps_extracts_thinking_text_and_tool_calls(tmp_path: Path):
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    events = [
        {"type": "thread.started", "thread_id": "thr_99"},
        {"type": "item.completed", "item": {"type": "reasoning", "text": "Try induction on k"}},
        {"type": "item.completed", "item": {"type": "command_execution", "command": "lake build",
                                            "aggregated_output": "Build completed successfully", "exit_code": 0}},
        {"type": "item.completed", "item": {"type": "agent_message", "text": "Proof verified and written to result.json"}},
    ]
    out_file = log_dir / "codex-prover-20261223T030000.out"
    out_file.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")

    codex_home = tmp_path / ".codex"
    sess_dir = codex_home / "sessions" / "2026" / "12" / "23"
    sess_dir.mkdir(parents=True)
    (sess_dir / "rollout-2026-12-23-thr_99.jsonl").write_text('{"rollout": 1}\n', encoding="utf-8")

    archive_out = tmp_path / "archive_out"
    transcripts = copy_codex_run(codex_home, "thr_99", log_dir, archive_out)
    assert len(transcripts) == 1
    assert (archive_out / "rollout" / "rollout-2026-12-23-thr_99.jsonl").is_file()

    steps = codex_steps(transcripts[0])
    assert [(s.kind, s.content) for s in steps] == [
        ("thinking", "Try induction on k"),
        ("tool_call", "command_execution lake build"),
        ("tool_result", "Build completed successfully"),
        ("text", "Proof verified and written to result.json"),
    ]
```

Append to `tests/test_agent_agy.py`:

```python
def test_agy_runner_managed_prover_uses_no_server_and_omits_review_schema(tmp_path: Path):
    from datetime import UTC, datetime
    from tlmc.agents.agy import AgyRunner
    from tlmc.agents.base import AgentRequest
    from tlmc.config import ReviewerCfg
    from tlmc.proc import CmdResult

    now = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)
    captured = {}

    def fake_run(args, env=None, **kw):
        captured["args"] = args
        captured["env"] = env
        return CmdResult(args, 0, '{"status":"SUCCESS","conversation_id":"conv_2","response":"done"}', "", False, False, now, now)

    runner = AgyRunner(ReviewerCfg(), tmp_path / "review.schema.json", runner=fake_run)
    req = AgentRequest(
        "prover", "Continue proof", tmp_path, 600, resume_session="conv_1",
        env_overrides={"HOME": "/sbx/home", "TLMC_AGY_MANAGED": "1"},
    )
    res = runner.run(req)
    assert res.ok
    assert "--no-server" in captured["args"]
    assert "--resume" in captured["args"]
    assert "--json-schema" not in captured["args"]
    assert "--project" not in captured["args"]
    assert captured["env"]["HOME"] == "/sbx/home"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_agent_codex.py tests/test_archiver_codex.py tests/test_agent_agy.py -v`
Expected: FAIL.

- [ ] **Step 3: Update `src/tlmc/agents/base.py`, `zcode.py`, `agy.py`, create `src/tlmc/agents/codex.py` and `src/tlmc/archiver/codex.py`, and update `src/tlmc/archiver/service.py` & `src/tlmc/ctx.py`**

In `src/tlmc/agents/base.py`, add `env_overrides: dict[str, str] | None = None` to `AgentRequest`:

```python
@dataclass
class AgentRequest:
    role: str
    prompt: str
    cwd: Path
    timeout_s: float
    resume_session: str | None = None
    cancel: threading.Event | None = None
    log_dir: Path | None = None
    env_overrides: dict[str, str] | None = None
```

In `src/tlmc/agents/zcode.py`, merge `req.env_overrides` and resolve per-sandbox `db` / `log_dir` when `ZCODE_HOME` is overridden:

```python
    def run(self, req: AgentRequest) -> AgentResult:
        env = os.environ.copy()
        if req.env_overrides:
            env.update(req.env_overrides)
        zcode_home = Path(env["ZCODE_HOME"]) if req.env_overrides and "ZCODE_HOME" in req.env_overrides else None
        active_db = (
            req.cwd / ".tlmc" / "zcode-db.sqlite"
            if self.cfg.session_db_per_task
            else ((zcode_home / "cli" / "db" / "db.sqlite") if zcode_home else self._db)
        )
        active_log_dir = (zcode_home / "cli" / "log") if zcode_home else self._log_dir
        if self.cfg.session_db_per_task:
            active_db.parent.mkdir(parents=True, exist_ok=True)
            env["ZCODE_SESSION_DB_PATH"] = str(active_db)
        args = self.build_command(req)
        log_dir = req.log_dir or (req.cwd / ".tlmc" / "logs")
        log_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
        res = self._run(args, cwd=req.cwd, env=env, timeout_s=req.timeout_s, cancel=req.cancel,
                        stdout_path=log_dir / f"zcode-{req.role}-{stamp}.out",
                        stderr_path=log_dir / f"zcode-{req.role}-{stamp}.err")
        parsed_out: dict = {}
        try:
            maybe_obj = json.loads(res.stdout) if res.stdout.lstrip().startswith("{") else {}
            if isinstance(maybe_obj, dict):
                parsed_out = maybe_obj
        except json.JSONDecodeError:
            parsed_out = {}
        session = req.resume_session or parsed_out.get("sessionId") or find_session_for_cwd(active_db, req.cwd, res.started_at)
        failures = scan_zcode_failures(active_log_dir, res.started_at - timedelta(seconds=5), session) if session else []
        kind, code, reset = classify_zcode(res, failures)
        tin = tout = None
        if session and active_db.exists():
            sel = read_model_selection(active_db, session) or {}
            level = (sel.get("options") or {}).get("reasoningLevel")
            if kind is None and (sel.get("modelId") != self.cfg.model or level != self._level):
                kind, code = FailureKind.crash, "model_mismatch"
            tin, tout = sum_tokens(active_db, session, res.started_at)
        output_text = parsed_out["response"] if isinstance(parsed_out.get("response"), str) else res.stdout
        return AgentResult(self.name, args, res.returncode, session, kind, code, reset,
                           output_text, res.started_at, res.ended_at, tin, tout)
```

In `src/tlmc/agents/agy.py`, update `build_command` and `run`:

```python
    def build_command(self, req: AgentRequest) -> list[str]:
        args = ["agy", "-p", req.prompt, "--model", self.cfg.model]
        if self.cfg.effort:  # spike S4: never combine --effort with a tier-suffixed model id
            args += ["--effort", self.cfg.effort]
        if req.env_overrides and req.env_overrides.get("TLMC_AGY_MANAGED") == "1":
            args += ["--no-server"]
        if req.resume_session and req.role != "reviewer":
            args += ["--resume", req.resume_session]
        args += ["--output-format", "json", "--print-timeout", f"{int(req.timeout_s)}s",
                 "--dangerously-skip-permissions"]
        if req.role == "reviewer":
            args += ["--json-schema", str(self._schema)]
            if self.cfg.isolated_project:
                args += ["--project", "tlmc-review"]
        return args
```

And pass `env=merged_env` in `AgyRunner.run`:

```python
        env = {**os.environ, **req.env_overrides} if req.env_overrides else None
        res = self._run(args, cwd=req.cwd, env=env, timeout_s=req.timeout_s + 300, cancel=req.cancel,
                        stdout_path=log_dir / "agy.out", stderr_path=log_dir / "agy.err")
```

Create `src/tlmc/agents/codex.py`:

```python
"""Codex CLI runner (`codex exec` / `codex exec resume`, JSONL output)."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path

from tlmc.agents.base import AgentRequest, AgentResult, FailureKind
from tlmc.proc import Runner, run_cmd
from tlmc.quota.base import QuotaProbeError

CODEX_QUOTA_RE = re.compile(
    r"usage_limit_reached|quota_exceeded|insufficient_quota|usage limit|billing hard limit",
    re.I,
)
CODEX_RATE_RE = re.compile(r"rate_limit_exceeded|429 Too Many Requests|rate limit", re.I)


def parse_codex_jsonl(stdout: str) -> tuple[str | None, int | None, int | None, str, list[str]]:
    thread_id: str | None = None
    tin = 0
    tout = 0
    has_usage = False
    last_msg = ""
    errors: list[str] = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        typ = ev.get("type")
        if typ == "thread.started" and ev.get("thread_id"):
            thread_id = str(ev["thread_id"])
        elif typ == "turn.completed" and isinstance(ev.get("usage"), dict):
            has_usage = True
            tin += int(ev["usage"].get("input_tokens") or 0)
            tout += int(ev["usage"].get("output_tokens") or 0)
        elif typ == "item.completed" and isinstance(ev.get("item"), dict):
            item = ev["item"]
            if item.get("type") == "agent_message" and item.get("text"):
                last_msg = str(item["text"])
        elif typ in ("error", "turn.failed"):
            msg = ev.get("message") or (ev.get("error") or {}).get("message") or json.dumps(ev)
            errors.append(str(msg))
    return thread_id, (tin if has_usage else None), (tout if has_usage else None), last_msg, errors


class CodexRunner:
    name = "codex"

    def __init__(
        self,
        model: str = "gpt-5.4",
        effort: str | None = "high",
        schema_path: Path | None = None,
        runner: Runner = run_cmd,
        quota_probe=None,
    ):
        self.model = model
        self.effort = effort
        self._schema = schema_path
        self._run = runner
        self._probe = quota_probe

    def build_command(self, req: AgentRequest, last_msg_path: Path) -> list[str]:
        common = [
            "--dangerously-bypass-approvals-and-sandbox",
            "--skip-git-repo-check",
            "--json",
            "-o",
            str(last_msg_path),
        ]
        if self.model:
            common += ["-m", self.model]
        if self.effort:
            common += ["-c", f'model_reasoning_effort="{self.effort}"']
        if req.resume_session and req.role != "reviewer":
            return ["codex", "exec", "resume", *common, req.resume_session, req.prompt]
        args = ["codex", "exec", "--cd", str(req.cwd), *common]
        if req.role == "reviewer" and self._schema is not None:
            args += ["--output-schema", str(self._schema)]
        args.append(req.prompt)
        return args

    def _reset_from_probe(self) -> datetime | None:
        if self._probe is None:
            return None
        try:
            readings = self._probe()
        except QuotaProbeError:
            return None
        exhausted = [r.reset_at for r in readings if r.remaining <= 0.01 and r.reset_at]
        return max(exhausted) if exhausted else None

    def run(self, req: AgentRequest) -> AgentResult:
        log_dir = req.log_dir or (req.cwd / ".tlmc" / "logs")
        log_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
        last_msg_path = log_dir / f"codex-{req.role}-{stamp}.last.txt"
        args = self.build_command(req, last_msg_path)
        env = {**os.environ, **req.env_overrides} if req.env_overrides else None
        res = self._run(
            args, cwd=req.cwd, env=env, timeout_s=req.timeout_s, cancel=req.cancel,
            stdout_path=log_dir / f"codex-{req.role}-{stamp}.out",
            stderr_path=log_dir / f"codex-{req.role}-{stamp}.err",
        )
        thread_id, tin, tout, parsed_msg, errors = parse_codex_jsonl(res.stdout)
        session = req.resume_session or thread_id
        output = last_msg_path.read_text(encoding="utf-8") if last_msg_path.is_file() else parsed_msg
        kind = code = reset = None
        if res.interrupted:
            kind = FailureKind.interrupted
        elif res.timed_out:
            kind = FailureKind.timeout
        elif res.returncode != 0 or errors:
            blob = "\n".join([res.stdout, res.stderr, *errors])
            if CODEX_QUOTA_RE.search(blob):
                kind, code, reset = FailureKind.quota, "codex_quota", self._reset_from_probe()
            elif CODEX_RATE_RE.search(blob):
                kind, code = FailureKind.rate_limit, "codex_rate_limit"
            elif res.returncode != 0:
                kind, code = FailureKind.crash, f"exit_{res.returncode}"
        return AgentResult(self.name, args, res.returncode, session, kind, code, reset,
                           output, res.started_at, res.ended_at, tin, tout)
```

Create `src/tlmc/archiver/codex.py`:

```python
"""Export and full-text step parsing for Codex CLI runs."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from tlmc.archiver.sources import copy_file
from tlmc.archiver.steps import Step, _dump, _finish


def copy_codex_run(
    codex_home: Path | None,
    session_id: str | None,
    log_dir: Path | None,
    out_dir: Path,
    since: datetime | None = None,
) -> list[Path]:
    transcripts: list[Path] = []
    if log_dir is not None and log_dir.is_dir():
        cutoff = since.timestamp() - 5 if since else 0
        for f in sorted(log_dir.glob("codex-*")):
            if f.stat().st_mtime >= cutoff:
                dst = out_dir / "cli-logs" / f.name
                if copy_file(f, dst) and f.suffix == ".out":
                    transcripts.append(dst)
    if codex_home is not None and session_id and (codex_home / "sessions").is_dir():
        for rf in sorted((codex_home / "sessions").rglob(f"*{session_id}*")):
            if rf.is_file():
                copy_file(rf, out_dir / "rollout" / rf.name)
    return transcripts


def codex_steps(jsonl_path: Path) -> list[Step]:
    steps: list[Step] = []
    for line in jsonl_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.lstrip().startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("type") != "item.completed" or not isinstance(ev.get("item"), dict):
            continue
        item = ev["item"]
        itype = item.get("type")
        if itype == "reasoning":
            steps.append(Step("thinking", _dump(item.get("text") or item.get("summary") or "")))
        elif itype == "agent_message":
            steps.append(Step("text", _dump(item.get("text") or "")))
        elif itype == "command_execution":
            steps.append(Step("tool_call", f"command_execution {item.get('command') or ''}".strip()))
            if item.get("aggregated_output"):
                steps.append(Step("tool_result", _dump(item["aggregated_output"])))
        elif itype in ("mcp_tool_call", "file_change", "web_search"):
            steps.append(Step("tool_call", f"{itype} {_dump(item)}"))
    return _finish(steps)
```

Update `src/tlmc/archiver/service.py` so `ArchiveRoots` accepts `accounts_base: Path | None = None` and `archive_run` resolves per-account sandbox roots for `zcode`, `agy`, and `codex`:

```python
@dataclass
class ArchiveRoots:
    archive: Path
    zcode_cli: Path
    agy_home: Path
    accounts_base: Path | None = None
    codex_home: Path | None = None
```

And inside `archive_run` in `src/tlmc/archiver/service.py` (importing `Account` from `tlmc.db.models` and `codex_steps`, `copy_codex_run` from `tlmc.archiver.codex`):

```python
    with session_scope(engine) as s:
        run = s.get(AgentRun, run_id)
        if run is None:
            return 0
        acct_id = run.account_id
        task = s.get(Task, run.task_id) if run.task_id else None
        rnd = (s.scalar(select(Round).where(Round.task_id == run.task_id, Round.n == run.round_n))
               if task is not None else None)
        round_info = ({"n": rnd.n, "status": rnd.status, "check_result": rnd.check_result,
                       "review_verdict": rnd.review_verdict, "review_report_path": rnd.review_report_path,
                       "gemini_conversation_id": rnd.gemini_conversation_id,
                       "reviewer_provider": rnd.reviewer_provider, "reviewer_model": rnd.reviewer_model,
                       "reviewer_session_id": rnd.reviewer_session_id} if rnd is not None else None)
    base = round_dir(roots, run, task.problem_id if task else None)
    tag = f"run-{run.id}"
    cwd = Path(run.cwd) if run.cwd else None
    sbx_home = (roots.accounts_base / run.agent / str(acct_id) / "home") if (acct_id and roots.accounts_base) else None
    files: list[tuple[Path, str]] = []
    steps: list[Step] = []
    if run.agent == "zcode" and run.session_id:
        out = base / "zcode" / tag
        z_cli = (sbx_home / ".zcode" / "cli") if (sbx_home and (sbx_home / ".zcode" / "cli").is_dir()) else roots.zcode_cli
        task_db = cwd / ".tlmc" / "zcode-db.sqlite" if cwd else None
        db = task_db if task_db is not None and task_db.exists() else z_cli / "db" / "db.sqlite"
        if db.exists():
            steps = zcode_steps(export_zcode_session(db, run.session_id, run.started_at, out))
        copy_zcode_extras(z_cli, run.session_id, cwd, out, run.started_at)
        files += _collect(out)
    elif run.agent == "agy" and run.session_id:
        out = base / "agy" / tag
        a_home = (sbx_home / ".gemini") if (sbx_home and (sbx_home / ".gemini").is_dir()) else roots.agy_home
        transcript = copy_agy_conversation(a_home, run.session_id, out)
        if transcript is not None:
            steps = agy_steps(transcript)
        logs = (cwd.parent / f"logs-{run.round_n}") if (cwd and run.role == "reviewer") else (cwd / ".tlmc" / "logs" if cwd else None)
        if logs is not None and logs.is_dir():
            for f in sorted(logs.iterdir()):
                copy_file(f, out / "cli-logs" / f.name)
        files += _collect(out)
    elif run.agent == "codex":
        out = base / "codex" / tag
        c_home = (
            (sbx_home / ".codex")
            if (sbx_home and (sbx_home / ".codex").is_dir())
            else (roots.codex_home or (Path.home() / ".codex"))
        )
        logs = (cwd.parent / f"logs-{run.round_n}") if (cwd and run.role == "reviewer") else (cwd / ".tlmc" / "logs" if cwd else None)
        for tr in copy_codex_run(c_home, run.session_id, logs, out, since=run.started_at):
            steps += codex_steps(tr)
        files += _collect(out)
```

Update `archive_roots()` in `src/tlmc/services/runtime.py`:

```python
def archive_roots() -> ArchiveRoots:
    from pathlib import Path
    from tlmc.paths import accounts_dir

    return ArchiveRoots(
        archive=archive_dir(),
        zcode_cli=ZCODE_HOME / "cli",
        agy_home=AGY_HOME,
        accounts_base=accounts_dir(),
        codex_home=Path.home() / ".codex",
    )
```

Update the `--agent` option help string in `ctx_search` in `src/tlmc/cli.py`:

```python
    agent: str | None = typer.Option(None, "--agent", help="zcode | agy | codex"),
```

- [ ] **Step 4: Run tests to verify they pass and commit**

Run: `.venv/bin/pytest tests/test_agent_codex.py tests/test_archiver_codex.py tests/test_agent_agy.py tests/test_agent_zcode.py -v`
Expected: PASS.

```bash
git add src/tlmc/agents/ src/tlmc/archiver/ src/tlmc/services/runtime.py src/tlmc/cli.py tests/test_agent_codex.py tests/test_archiver_codex.py tests/test_agent_agy.py
git commit -m "feat(agents): add CodexRunner, Codex archiver, and per-account runner isolation"
```

---

### Task 7: Pipeline integration (`Worker`, `Scheduler`, `Resumer`, `Triage`, `Sync`, `PrSubmitter`, `PrTracker`, `Wiring`, `pr_body.md`)

**Files:**
- Modify: `src/tlmc/git_mirror.py`
- Modify: `src/tlmc/wiring.py`
- Modify: `src/tlmc/worker.py`
- Modify: `src/tlmc/triage.py`
- Modify: `src/tlmc/services/scheduler.py`
- Modify: `src/tlmc/services/resumer.py`
- Modify: `src/tlmc/services/pr_tracker.py`
- Modify: `src/tlmc/services/runtime.py`
- Modify: `src/tlmc/services/submit_wiring.py`
- Modify: `src/tlmc/sync/run.py`
- Modify: `src/tlmc/submitter.py`
- Modify: `templates/pr_body.md`
- Test: `tests/test_accounts_pipeline.py`

**Interfaces:**
- Consumes: `AccountPool` (`tlmc.accounts.pool`), `AccountLease` (`tlmc.accounts.models`), `CodexRunner` (`tlmc.agents.codex`), `RoleAgentSpec` (`tlmc.config`).
- Produces:
  - `build_account_pool(ctx: AppContext) -> AccountPool` and `runner_for_lease(settings: Settings, lease: AccountLease) -> AgentRunner` in `tlmc.wiring`
  - `WorkerDeps.account_pool: AccountPool | None = None` and `WorkerDeps.runner_factory: Callable[[AccountLease], AgentRunner] | None = None`
  - `SchedulerDeps.account_pool: AccountPool | None = None`
  - `ResumerDeps.account_pool: AccountPool | None = None`
  - `PrSubmitter(..., account_pool: AccountPool | None = None)`
  - `run_sync(engine, settings, mirror, gh, account_pool: AccountPool | None = None)`
  - `poll_once(engine, gh, upstream_repo, account_pool: AccountPool | None = None)`

- [ ] **Step 1: Write failing integration test `tests/test_accounts_pipeline.py`**

```python
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import fakeredis
import pytest

from tests.helpers import FakeSpawner, new_task, seed_problems
from tlmc.accounts.crypto import MasterKeyRing, generate_master_key
from tlmc.accounts.models import AccountLease, AccountRecord, RefreshOutcome
from tlmc.accounts.pool import AccountPool
from tlmc.agents.base import FailureKind
from tlmc.agents.fake import FakeAgentRunner, fail_result, ok_result
from tlmc.checker import CheckItem, CheckResult
from tlmc.config import load_settings, repo_root
from tlmc.db.models import Account, AgentRun, Round, Task
from tlmc.db.session import session_scope, utcnow
from tlmc.quota.base import QuotaReading
from tlmc.redis_state import RedisState
from tlmc.services.resumer import Resumer, ResumerDeps
from tlmc.services.scheduler import Scheduler, SchedulerDeps
from tlmc.states import TaskState
from tlmc.worker import Worker, WorkerDeps

pytestmark = pytest.mark.integration

PASS_VERDICT = json.dumps({"pass": True, "compiled": True, "semantic_match": True, "format_ok": True, "issues": [], "summary": "ok"})
REJECT_VERDICT = json.dumps({"pass": False, "compiled": True, "semantic_match": False, "format_ok": True,
                             "issues": [{"severity": "major", "location": "Main.lean", "description": "gap", "fix_hint": "fix"}],
                             "summary": "gap"})


class StubAdapter:
    def __init__(self, provider: str):
        self.provider = provider

    def watched_files(self, home: Path):
        return {}

    def materialize(self, home: Path, creds: dict):
        return {}

    def extract_from_sandbox(self, home: Path, prior_creds: dict):
        return None

    def build_env(self, home, creds, base_env):
        return {**base_env, "STUB_PROV": self.provider}

    def infer_expiry(self, creds):
        return None

    def infer_subject(self, creds):
        return "stub"

    def refresh_if_needed(self, account: AccountRecord, home, creds, now, lead_s=900, force=False):
        return RefreshOutcome(False, creds, None, "stub")

    def probe_quota(self, account: AccountRecord, home, creds):
        now = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)
        return [
            QuotaReading(self.provider, "5h", 0.9, now + timedelta(hours=3)),
            QuotaReading(self.provider, "weekly", 0.9, now + timedelta(days=3)),
        ]


def _seed_account(engine, ring, name: str, provider: str, roles: list[str], priority: int = 10):
    with session_scope(engine) as s:
        a = Account(name=name, provider=provider, roles=roles, priority=priority, max_concurrent=2,
                    encrypted_credentials="", credentials_sha256="")
        s.add(a)
        s.flush()
        env, sha = ring.encrypt_json(a.id, provider, {"token": name})
        a.encrypted_credentials, a.credentials_sha256 = env, sha
        return a.id


def test_sticky_prover_distinct_reviewer_and_pinned_pause(engine, tmp_path: Path):
    ring = MasterKeyRing.from_sources(None, generate_master_key(), None)
    rs = RedisState(fakeredis.FakeRedis())
    raw_cfg = json.loads((repo_root() / "config.json").read_text(encoding="utf-8"))
    raw_cfg["dry_run"] = True
    raw_cfg["triage"]["enabled"] = False
    raw_cfg["prover"] = {"cli": "codex", "model": "gpt-5.4", "effort": "high", "timeout_hours": 1}
    raw_cfg["reviewer"] = {
        "cli": "codex", "model": "gpt-5.4", "effort": "high", "timeout_hours": 1,
        "fallbacks": [{"cli": "agy", "model": "gemini-4-carbon-high"}],
    }
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps(raw_cfg), encoding="utf-8")
    settings = load_settings(cfg_path)

    adapters = {p: StubAdapter(p) for p in ("zcode", "agy", "codex", "github")}
    pool = AccountPool(engine, lambda: settings, rs, ring, adapters, tmp_path / "sandboxes")

    codex_a1 = _seed_account(engine, ring, "codex-1", "codex", ["prover", "reviewer"], priority=10)
    codex_a2 = _seed_account(engine, ring, "codex-2", "codex", ["prover", "reviewer"], priority=20)
    agy_r1 = _seed_account(engine, ring, "agy-1", "agy", ["reviewer"], priority=10)

    seed_problems(engine, ["00000000001"])
    tid = new_task(engine, "00000000001")
    lean_tpl = tmp_path / "lean-tpl"
    (lean_tpl / ".lake" / "packages").mkdir(parents=True)
    for f in ("lean-toolchain", "lakefile.toml"):
        (lean_tpl / f).write_text("x", encoding="utf-8")

    # Round 1: prover (codex-1) succeeds -> reviewer rejects (must skip codex-* and pick agy-1!)
    # Round 2: prover must stick to codex-1 with resume_session="thr_round1", then hits quota -> PAUSED_QUOTA
    seen_leases: list[tuple[str, str, str | None]] = []

    def make_runner(lease: AccountLease):
        def step(req):
            seen_leases.append((req.role, lease.account.name, req.resume_session))
            if req.role == "prover" and req.resume_session is None:
                (req.cwd / "result.json").write_text(json.dumps({"verdict": "proved", "main_theorem": "TLMC.P1.main"}))
                return ok_result(lease.provider, session_id="thr_round1")
            if req.role == "reviewer":
                return ok_result(lease.provider, session_id="conv_rev1", output=REJECT_VERDICT)
            return fail_result(lease.provider, FailureKind.quota, code="codex_quota",
                               reset_at=utcnow() + timedelta(hours=2), session_id="thr_round1")
        return FakeAgentRunner(lease.provider, [step])

    deps = WorkerDeps(
        engine=engine, settings_fn=lambda: settings, redis_state=rs,
        prover=FakeAgentRunner("zcode", []), reviewer=FakeAgentRunner("agy", []),
        quota=None, account_pool=pool, runner_factory=make_runner,
        checker=lambda ws, thm: CheckResult([CheckItem("build", True, "ok")]),
        submitter=None, lean_template=lean_tpl, runs_base=tmp_path / "runs",
        reviews_base=tmp_path / "reviews", archive_base=tmp_path / "archive", rules_md="rules",
    )
    final_state = Worker(tid, deps).run()
    assert final_state == TaskState.PAUSED_QUOTA
    assert seen_leases == [
        ("prover", "codex-1", None),          # Round 1 picked codex-1
        ("reviewer", "agy-1", None),          # Distinct-provider rule skipped codex-1/codex-2 and picked agy-1!
        ("prover", "codex-1", "thr_round1"),  # Round 2 stayed strictly pinned to codex-1 (did NOT hop to codex-2)
    ]

    with session_scope(engine) as s:
        t = s.get(Task, tid)
        assert t.prover_account_id == codex_a1
        assert t.prover_provider == "codex"
        assert t.prover_session_id == "thr_round1"
        rnd1 = s.query(Round).filter_by(task_id=tid, n=1).one()
        assert rnd1.reviewer_account_id == agy_r1
        assert rnd1.reviewer_provider == "agy"

    # Even though codex-1 is in quota cooldown, codex-2 is still healthy so Scheduler can dispatch a second problem!
    seed_problems(engine, ["00000000002"])
    spawner = FakeSpawner()
    sched = Scheduler(SchedulerDeps(
        engine=engine, settings_fn=lambda: settings, redis_state=rs,
        quota=None, account_pool=pool, sync_fn=lambda: None, spawner=spawner,
    ))
    rep = sched.tick()
    assert len(rep.dispatched) == 1

    # Meanwhile Resumer keeps task 1 deferred because its pinned account codex-1 is still in cooldown
    resumer = Resumer(ResumerDeps(
        engine=engine, settings_fn=lambda: settings, redis_state=rs,
        quota=None, account_pool=pool, spawner=spawner,
    ))
    r_rep = resumer.tick()
    assert r_rep["deferred"] == 1
    assert r_rep["resumed"] == 0


def test_reviewer_rate_limit_immediate_failover(engine, tmp_path: Path):
    ring = MasterKeyRing.from_sources(None, generate_master_key(), None)
    rs = RedisState(fakeredis.FakeRedis())
    raw_cfg = json.loads((repo_root() / "config.json").read_text(encoding="utf-8"))
    raw_cfg["dry_run"] = True
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps(raw_cfg), encoding="utf-8")
    settings = load_settings(cfg_path)

    adapters = {p: StubAdapter(p) for p in ("zcode", "agy", "codex", "github")}
    pool = AccountPool(engine, lambda: settings, rs, ring, adapters, tmp_path / "sandboxes")
    _seed_account(engine, ring, "zcode-1", "zcode", ["prover"], priority=10)
    _seed_account(engine, ring, "agy-primary", "agy", ["reviewer"], priority=10)
    agy_backup = _seed_account(engine, ring, "agy-backup", "agy", ["reviewer"], priority=20)

    seed_problems(engine, ["00000000009"])
    tid = new_task(engine, "00000000009")
    lean_tpl = tmp_path / "lean-tpl"
    (lean_tpl / ".lake" / "packages").mkdir(parents=True)
    for f in ("lean-toolchain", "lakefile.toml"):
        (lean_tpl / f).write_text("x", encoding="utf-8")

    attempts: list[str] = []

    def make_runner(lease: AccountLease):
        def step(req):
            attempts.append(f"{req.role}:{lease.account.name}")
            if req.role == "prover":
                (req.cwd / "result.json").write_text(json.dumps({"verdict": "proved", "main_theorem": "TLMC.P9.main"}))
                return ok_result(lease.provider, session_id="sess_z1")
            if lease.account.name == "agy-primary":
                return fail_result(lease.provider, FailureKind.rate_limit, code="429")
            return ok_result(lease.provider, session_id="conv_ok", output=PASS_VERDICT)
        return FakeAgentRunner(lease.provider, [step])

    deps = WorkerDeps(
        engine=engine, settings_fn=lambda: settings, redis_state=rs,
        prover=FakeAgentRunner("zcode", []), reviewer=FakeAgentRunner("agy", []),
        quota=None, account_pool=pool, runner_factory=make_runner,
        checker=lambda ws, thm: CheckResult([CheckItem("build", True, "ok")]),
        submitter=None, lean_template=lean_tpl, runs_base=tmp_path / "runs",
        reviews_base=tmp_path / "reviews", archive_base=tmp_path / "archive", rules_md="rules",
    )
    assert Worker(tid, deps).run() == TaskState.READY_TO_SUBMIT
    assert attempts == ["prover:zcode-1", "reviewer:agy-primary", "reviewer:agy-backup"]
    with session_scope(engine) as s:
        rnd = s.query(Round).filter_by(task_id=tid, n=1).one()
        assert rnd.reviewer_account_id == agy_backup
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_accounts_pipeline.py -v`
Expected: FAIL (`TypeError` on unexpected `account_pool` / `runner_factory` keyword arguments).

- [ ] **Step 3: Update `templates/pr_body.md`, `git_mirror.py`, `wiring.py`, `worker.py`, `triage.py`, `scheduler.py`, `resumer.py`, `sync/run.py`, `submitter.py`, `pr_tracker.py`, `runtime.py`, and `submit_wiring.py`**

`templates/pr_body.md` (replace the `## Disclosure` section):

```markdown
## Disclosure

This submission was produced autonomously. The Lean proof and the report were written by
{prover_model} (via the {prover_cli_label}) and independently reviewed by {reviewer_model} (via the
{reviewer_cli_label}) over {rounds} round(s). Deterministic checks (`lake build`, forbidden-token
scan, axiom audit, `latexmk`) passed before submission.
```

`src/tlmc/git_mirror.py` (allow `push` to target an arbitrary `"submit"` account's `fork_repo` URL):

```python
    def push(self, branch: str, fork_repo: str | None = None) -> None:
        target = self._url_for(fork_repo) if (fork_repo and fork_repo != self.fork_repo) else "origin"
        self._git("push", "--force", target, f"{branch}:{branch}", auth=True)
```

`src/tlmc/wiring.py`:

```python
"""Builds real dependencies from the AppContext."""

from __future__ import annotations

import os

from tlmc.accounts.adapters import build_default_adapters
from tlmc.accounts.crypto import CredentialDecryptionError, MasterKeyRing
from tlmc.accounts.models import AccountLease
from tlmc.accounts.pool import AccountPool
from tlmc.agents.agy import AgyRunner
from tlmc.agents.base import AgentRunner
from tlmc.agents.codex import CodexRunner
from tlmc.agents.zcode import ZCODE_LOG_DIR, ZCodeRunner
from tlmc.checker import run_checks
from tlmc.config import ProverCfg, ReviewerCfg, Settings, load_settings
from tlmc.context import AppContext
from tlmc.lean_template import ensure_template
from tlmc.paths import accounts_dir, archive_dir, mirror_dir, reviews_dir, runs_dir, templates_dir
from tlmc.quota.gate import QuotaGate
from tlmc.quota.gemini import GeminiQuotaProbe
from tlmc.quota.glm import GlmQuotaProbe
from tlmc.worker import Submitter, WorkerDeps
from tlmc.workspace import rules_excerpt

CLI_LABELS: dict[str, str] = {
    "zcode": "ZCode CLI",
    "agy": "Antigravity CLI",
    "codex": "Codex CLI",
}


def build_keyring(ctx: AppContext) -> MasterKeyRing | None:
    env_key = os.environ.get("TLMC_ACCOUNT_MASTER_KEY", "").strip() or None
    active = ctx.secrets.account_master_key.get_secret_value() if (ctx.secrets and ctx.secrets.account_master_key) else None
    extra = (
        {k: v.get_secret_value() for k, v in ctx.secrets.account_master_keys.items()}
        if (ctx.secrets and ctx.secrets.account_master_keys)
        else None
    )
    if not env_key and not active:
        return None
    try:
        return MasterKeyRing.from_sources(env_key, active, extra)
    except CredentialDecryptionError:
        return None


def build_account_pool(ctx: AppContext) -> AccountPool:
    return AccountPool(
        engine=ctx.engine,
        settings_fn=load_settings,
        redis_state=ctx.redis_state,
        keyring=build_keyring(ctx),
        adapters=build_default_adapters(ctx.settings),
        sandboxes_dir=accounts_dir(),
    )


def runner_for_lease(settings: Settings, lease: AccountLease) -> AgentRunner:
    schema = templates_dir() / "review.schema.json"
    if lease.provider == "zcode":
        cfg = ProverCfg(
            cli="zcode",
            model=lease.model or settings.prover.model,
            reasoning_level=lease.reasoning_level or settings.prover.reasoning_level,
            timeout_hours=settings.prover.timeout_hours,
            session_db_per_task=settings.prover.session_db_per_task,
        )
        return ZCodeRunner(cfg, reasoning_level=cfg.reasoning_level)
    if lease.provider == "agy":
        rcfg = ReviewerCfg(
            cli="agy",
            model=lease.model or settings.reviewer.model,
            effort=lease.effort,
            timeout_hours=settings.reviewer.timeout_hours,
            isolated_project=settings.reviewer.isolated_project,
        )
        return AgyRunner(rcfg, schema)
    if lease.provider == "codex":
        return CodexRunner(
            model=lease.model or "gpt-5.4",
            effort=lease.effort or "high",
            schema_path=schema,
        )
    raise ValueError(f"unsupported agent provider on lease: {lease.provider}")


def build_quota_gate(ctx: AppContext) -> QuotaGate:
    q = ctx.settings.quota
    token = ctx.secrets.zai_oauth_token.get_secret_value() if ctx.secrets and ctx.secrets.zai_oauth_token else ""
    probes = {
        "glm": GlmQuotaProbe(token, q.glm_auth_header, q.glm_base_url, ZCODE_LOG_DIR),
        "gemini": GeminiQuotaProbe(),
    }
    return QuotaGate(probes, load_settings, ctx.redis_state, ctx.engine)


def build_worker_deps(ctx: AppContext, submitter: Submitter | None = None) -> WorkerDeps:
    s = ctx.settings
    template = ensure_template(s.lean)
    readme = (mirror_dir() / "README.md").read_text(encoding="utf-8")
    pool = build_account_pool(ctx)
    return WorkerDeps(
        engine=ctx.engine,
        settings_fn=load_settings,
        redis_state=ctx.redis_state,
        prover=ZCodeRunner(s.prover),
        reviewer=AgyRunner(s.reviewer, templates_dir() / "review.schema.json", quota_probe=GeminiQuotaProbe()),
        quota=build_quota_gate(ctx),
        account_pool=pool,
        runner_factory=lambda lease: runner_for_lease(load_settings(), lease),
        checker=lambda ws, thm: run_checks(ws, thm, load_settings(), ctx.redis_state),
        submitter=submitter,
        lean_template=template,
        runs_base=runs_dir(),
        reviews_base=reviews_dir(),
        archive_base=archive_dir(),
        rules_md=rules_excerpt(readme),
    )
```

`src/tlmc/worker.py` (update `WorkerDeps`, `Worker.__init__`, `_background`, `_record_run`, `_failure`, `_prove`, and `_review`, preserving 100% v1 behavior when `not self._managed()`):

```python
@dataclass
class WorkerDeps:
    engine: Engine
    settings_fn: Callable[[], Settings]
    redis_state: RedisState
    prover: AgentRunner
    reviewer: AgentRunner
    quota: object
    checker: Callable[[Path, str], CheckResult]
    submitter: Submitter | None
    lean_template: Path
    runs_base: Path
    reviews_base: Path
    archive_base: Path
    rules_md: str
    heartbeat_s: float = 30.0
    account_pool: object | None = None
    runner_factory: Callable[..., AgentRunner] | None = None
```

Inside `Worker` in `src/tlmc/worker.py`:

```python
    def __init__(self, task_id: uuid.UUID, deps: WorkerDeps):
        self.task_id = task_id
        self.deps = deps
        self.cancel = threading.Event()
        self._stop_bg = threading.Event()
        self._active_lease = None

    def _managed(self) -> bool:
        pool = self.deps.account_pool
        return pool is not None and pool.has_agent_accounts()

    def _background(self) -> None:
        rs, tid = self.deps.redis_state, str(self.task_id)
        while not self._stop_bg.is_set():
            rs.heartbeat(tid, ttl=max(90, int(self.deps.heartbeat_s * 3)))
            lease = self._active_lease
            if lease is not None and self.deps.account_pool is not None:
                self.deps.account_pool.renew_lease(lease)
            if self._pause_level() == Pause.stop:
                self.cancel.set()
            self._stop_bg.wait(self.deps.heartbeat_s)

    def _record_run(
        self,
        task: Task,
        role: str,
        req: AgentRequest,
        res: AgentResult,
        account_id: uuid.UUID | None = None,
    ) -> int:
        with session_scope(self.deps.engine) as s:
            run = AgentRun(task_id=task.id, round_n=task.round, account_id=account_id,
                           agent=res.agent, role=role,
                           session_id=res.session_id, command=res.command, cwd=str(req.cwd),
                           exit_code=res.exit_code, timed_out=res.failure == FailureKind.timeout,
                           failure_kind=res.failure, failure_code=res.failure_code,
                           input_tokens=res.input_tokens, output_tokens=res.output_tokens,
                           started_at=res.started_at, ended_at=res.ended_at)
            s.add(run)
            s.flush()
            run_id = run.id
        self.deps.redis_state.archive_enqueue({"agent_run_id": run_id})
        return run_id

    def _failure(self, res: AgentResult, stage: S, task: Task) -> None:
        settings = self._settings()
        reason = f"{res.agent} {res.failure} {res.failure_code or ''}".strip()
        if res.failure == FailureKind.quota:
            self._move(S.PAUSED_QUOTA, resume_stage=stage, pause_reason=reason,
                       resume_after=res.reset_at or utcnow() + QUOTA_RETRY)
        elif res.failure == FailureKind.rate_limit:
            if settings.adaptive_concurrency and not self._managed():
                self.deps.redis_state.on_rate_limited(settings.max_parallel, utcnow().timestamp())
            self._move(S.PAUSED_QUOTA, resume_stage=stage, pause_reason=reason, resume_after=utcnow() + RATE_RETRY)
        elif res.failure == FailureKind.interrupted:
            self._move(S.PAUSED_MANUAL, resume_stage=stage, pause_reason=reason)
        elif res.failure == FailureKind.timeout and stage == S.PROVING:
            self._budget_exhausted(task, f"prover timeout after {settings.prover.timeout_hours} h")
        else:
            self._move(S.CRASHED, resume_stage=stage, pause_reason=reason, crash_count=task.crash_count + 1)

    def _prove(self, task: Task) -> None:
        settings = self._settings()
        ws = Path(task.workspace_path)
        resume_sid = task.prover_session_id or task.zcode_session_id
        lease = None
        runner = self.deps.prover
        if self._managed():
            pool = self.deps.account_pool
            lease, block_reason, resume_at = pool.acquire_agent(
                "prover",
                settings.prover.chain(),
                pinned_account_id=task.prover_account_id,
                policy=settings.prover.selection_policy,
            )
            if lease is None:
                self._move(S.PAUSED_QUOTA, resume_stage=S.PROVING,
                           pause_reason=f"prover account unavailable: {block_reason}",
                           resume_after=resume_at or utcnow() + QUOTA_RETRY)
                return
            with session_scope(self.deps.engine) as s:
                t = s.get(Task, task.id)
                t.prover_account_id = lease.account.id
                t.prover_provider = lease.provider
                t.prover_model = lease.model or settings.prover.model
            runner = self.deps.runner_factory(lease) if self.deps.runner_factory else self.deps.prover
        elif not self._gate("glm", S.PROVING):
            return

        if resume_sid is None:
            prompt = prover_initial_prompt(task.problem_id, settings.review.max_rounds)
        elif task.last_feedback:
            prompt = prover_feedback_prompt(task.round, settings.review.max_rounds, task.last_feedback)
        else:
            prompt = prover_resume_prompt(task.round)
        with session_scope(self.deps.engine) as s:
            self._round(s, task)
        (ws / "result.json").unlink(missing_ok=True)
        req = AgentRequest(
            "prover", prompt, ws, settings.prover.timeout_hours * 3600,
            resume_session=resume_sid, cancel=self.cancel, log_dir=ws / ".tlmc" / "logs",
            env_overrides=lease.env_overrides if lease else None,
        )
        res = None
        self._active_lease = lease
        try:
            res = runner.run(req)
        finally:
            self._active_lease = None
            if lease is not None:
                toks = (res.input_tokens or 0) + (res.output_tokens or 0) if res else 0
                self.deps.account_pool.release_agent(
                    lease,
                    failure=res.failure if res else FailureKind.crash,
                    failure_code=res.failure_code if res else "exception",
                    reset_at=res.reset_at if res else None,
                    tokens_used=toks,
                )
        self._record_run(task, "prover", req, res, account_id=lease.account.id if lease else None)
        if res.session_id and res.session_id != resume_sid:
            with session_scope(self.deps.engine) as s:
                t = s.get(Task, task.id)
                t.prover_session_id = res.session_id
                if (lease is None) or lease.provider == "zcode":
                    t.zcode_session_id = res.session_id
        if not res.ok:
            self._failure(res, S.PROVING, self._task())
            return
        task = self._task()
        try:
            result = read_result(ws)
        except ContractError as exc:
            self._send_back(task, "contract", str(exc))
            return
        if result.verdict == "unprovable":
            dst = self.deps.archive_base / task.problem_id / str(task.id) / "UNPROVABLE.md"
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ws / "UNPROVABLE.md", dst)
            with session_scope(self.deps.engine) as s:
                transition(s, task.id, S.UNPROVABLE, outcome="unprovable", last_feedback=None)
                set_unprovable(s, task.problem_id, result.unprovable_category, str(dst))
            return
        nxt = S.REVIEWING if settings.review.mode == "gemini_only" else S.CHECKING
        self._move(nxt, outcome=result.verdict, last_feedback=None)

    def _review(self, task: Task) -> None:
        settings = self._settings()
        ws = Path(task.workspace_path)
        prior = None
        if settings.review.mode == "layered_with_prior" and task.round > 1:
            candidate = ws / ".tlmc" / "reviews" / f"round-{task.round - 1}.json"
            prior = candidate if candidate.exists() else None

        if not self._managed():
            if not self._gate("gemini", S.REVIEWING):
                return
            sb = create_review_sandbox(self.deps.reviews_base, ws, str(task.id), task.round,
                                       self.deps.lean_template, prior)
            req = AgentRequest("reviewer", review_prompt(task.problem_id, prior is not None), sb,
                               settings.reviewer.timeout_hours * 3600, cancel=self.cancel,
                               log_dir=sb.parent / f"logs-{task.round}")
            res = self.deps.reviewer.run(req)
            self._record_run(task, "reviewer", req, res)
            lease = None
        else:
            pool = self.deps.account_pool
            excl = (task.prover_provider or settings.prover.cli) if settings.review.require_distinct_provider else None
            res = None
            lease = None
            for attempt in range(2):
                lease, block_reason, resume_at = pool.acquire_agent(
                    "reviewer",
                    settings.reviewer.chain(),
                    exclude_provider=excl,
                    policy=settings.reviewer.selection_policy,
                )
                if lease is None:
                    if res is not None:
                        self._failure(res, S.REVIEWING, self._task())
                    else:
                        self._move(S.PAUSED_QUOTA, resume_stage=S.REVIEWING,
                                   pause_reason=f"reviewer account unavailable: {block_reason}",
                                   resume_after=resume_at or utcnow() + QUOTA_RETRY)
                    return
                sb = create_review_sandbox(self.deps.reviews_base, ws, str(task.id), task.round,
                                           self.deps.lean_template, prior)
                req = AgentRequest(
                    "reviewer", review_prompt(task.problem_id, prior is not None), sb,
                    settings.reviewer.timeout_hours * 3600, cancel=self.cancel,
                    log_dir=sb.parent / f"logs-{task.round}", env_overrides=lease.env_overrides,
                )
                runner = self.deps.runner_factory(lease) if self.deps.runner_factory else self.deps.reviewer
                self._active_lease = lease
                try:
                    res = runner.run(req)
                finally:
                    self._active_lease = None
                    toks = (res.input_tokens or 0) + (res.output_tokens or 0) if res else 0
                    pool.release_agent(
                        lease,
                        failure=res.failure if res else FailureKind.crash,
                        failure_code=res.failure_code if res else "exception",
                        reset_at=res.reset_at if res else None,
                        tokens_used=toks,
                    )
                self._record_run(task, "reviewer", req, res, account_id=lease.account.id)
                if res.ok or res.failure not in (FailureKind.rate_limit, FailureKind.quota) or attempt == 1:
                    break

        if not res.ok:
            self._failure(res, S.REVIEWING, self._task())
            return
        try:
            verdict = parse_verdict(res.output_text)
        except ValueError as exc:
            with session_scope(self.deps.engine) as s:
                add_event(s, "review_unparseable", {"error": str(exc)[:500]}, task_id=task.id)
            self._move(S.CRASHED, resume_stage=S.REVIEWING, pause_reason="unparseable review",
                       crash_count=task.crash_count + 1)
            return
        report = ws / ".tlmc" / "reviews" / f"round-{task.round}.json"
        report.write_text(json.dumps(verdict.model_dump(by_alias=True), indent=2), encoding="utf-8")
        with session_scope(self.deps.engine) as s:
            r = self._round(s, task)
            r.review_verdict, r.review_report_path = verdict.model_dump(by_alias=True), str(report)
            r.reviewer_session_id = res.session_id
            if lease is not None:
                r.reviewer_account_id = lease.account.id
                r.reviewer_provider = lease.provider
                r.reviewer_model = lease.model or settings.reviewer.model
                if lease.provider == "agy":
                    r.gemini_conversation_id = res.session_id
            else:
                r.gemini_conversation_id = res.session_id
        if verdict.accepted:
            with session_scope(self.deps.engine) as s:
                r = self._round(s, task)
                r.status, r.finished_at = "accepted", utcnow()
            self._move(S.READY_TO_SUBMIT, local_status=LocalStatus.ready_to_submit)
        else:
            self._send_back(task, "review", report.read_text(encoding="utf-8"))
```

`src/tlmc/triage.py` (update `run_triage_batch` to accept optional `account_pool` and `runner_factory`):

```python
def run_triage_batch(
    engine: Engine,
    runner: AgentRunner,
    settings: Settings,
    redis_state: RedisState,
    base: Path,
    account_pool=None,
    runner_factory=None,
) -> int:
    with session_scope(engine) as s:
        ids = unscored_ids(s, settings.triage.batch_size)
        statements = {p.id: p.statement_md for p in s.scalars(select(Problem).where(Problem.id.in_(ids)))}
    if not ids:
        return 0
    managed = account_pool is not None and account_pool.has_agent_accounts()
    lease = None
    active_runner = runner
    if managed:
        lease, reason, _ = account_pool.acquire_agent(
            "triage", settings.triage.chain(), policy=settings.triage.selection_policy
        )
        if lease is None:
            log.info("skipping triage batch (no account available: %s)", reason)
            return 0
        if runner_factory is not None:
            active_runner = runner_factory(lease)
    ws = prepare_workspace(base, statements)
    req = AgentRequest(
        "triage", TRIAGE_PROMPT, ws, TRIAGE_TIMEOUT_S,
        log_dir=ws / ".tlmc" / "logs", env_overrides=lease.env_overrides if lease else None,
    )
    res = None
    try:
        res = active_runner.run(req)
    finally:
        if lease is not None:
            toks = (res.input_tokens or 0) + (res.output_tokens or 0) if res else 0
            account_pool.release_agent(
                lease,
                failure=res.failure if res else FailureKind.crash,
                failure_code=res.failure_code if res else "exception",
                reset_at=res.reset_at if res else None,
                tokens_used=toks,
            )
    with session_scope(engine) as s:
        run = AgentRun(task_id=None, round_n=None, account_id=lease.account.id if lease else None,
                       agent=res.agent, role="triage", session_id=res.session_id,
                       command=res.command, cwd=str(ws), exit_code=res.exit_code,
                       timed_out=res.failure == FailureKind.timeout, failure_kind=res.failure,
                       failure_code=res.failure_code, input_tokens=res.input_tokens, output_tokens=res.output_tokens,
                       started_at=res.started_at, ended_at=res.ended_at)
        s.add(run)
        s.flush()
        run_id = run.id
    redis_state.archive_enqueue({"agent_run_id": run_id})
    if not res.ok:
        if res.failure == FailureKind.rate_limit and settings.adaptive_concurrency and not managed:
            redis_state.on_rate_limited(settings.max_parallel, utcnow().timestamp())
        with session_scope(engine) as s:
            add_event(s, "triage_failed", {"agent_run_id": run_id, "failure": res.failure, "code": res.failure_code})
        return 0
    items = parse_triage(ws / "triage.json", ids)
    if not items:
        with session_scope(engine) as s:
            add_event(s, "triage_unparseable", {"agent_run_id": run_id})
        return 0
    with session_scope(engine) as s:
        for pid in ids:
            p = s.get(Problem, pid)
            item = items.get(pid)
            if item is not None:
                p.triage_score = item.score
                p.triage_notes = {**item.model_dump(), "agent_run_id": run_id}
            else:
                p.triage_score = 0.0
                p.triage_notes = {"missing": True, "agent_run_id": run_id}
        add_event(s, "triage_batch", {"agent_run_id": run_id, "problems": len(ids), "scored": len(items)})
    log.info("triage batch scored %d of %d problems", len(items), len(ids))
    return len(items)
```

`src/tlmc/services/scheduler.py` (add `account_pool: object | None = None` to `SchedulerDeps` and update `Scheduler.tick`):

```python
@dataclass
class SchedulerDeps:
    engine: Engine
    settings_fn: Callable[[], Settings]
    redis_state: RedisState
    quota: object
    sync_fn: Callable[[], object]
    spawner: object
    clock: Callable[[], datetime] = utcnow
    account_pool: object | None = None
```

And `Scheduler.tick` in `src/tlmc/services/scheduler.py`:

```python
    def tick(self) -> TickReport:
        d, rep = self.d, TickReport()
        settings, now = d.settings_fn(), d.clock()
        pause = effective_pause(settings.pause, d.redis_state.get_pause())
        if pause != Pause.none:
            return self._skip(rep, f"pause {pause}")

        managed = d.account_pool is not None and d.account_pool.has_agent_accounts()
        if managed:
            prover_slots = d.account_pool.available_slots("prover", settings.prover.chain())
            triage_slots = d.account_pool.available_slots("triage", settings.triage.chain()) if settings.triage.enabled else 0
            prover_ok = prover_slots > 0
            triage_ok = triage_slots > 0
            prover_reason = "no healthy prover account slots"
        else:
            prover_st = d.quota.check("glm", role="prover")
            triage_st = d.quota.check("glm", role="triage") if settings.triage.enabled else None
            prover_ok = prover_st.ok
            triage_ok = bool(triage_st and triage_st.ok)
            prover_slots = settings.max_parallel
            prover_reason = f"glm quota: {prover_st.reason}"

        if not prover_ok and not triage_ok:
            return self._skip(rep, prover_reason)
        triage_running = d.redis_state.lock_held("triage")
        with session_scope(d.engine) as s:
            active = count_active(s)
            reserved = len(resumable_tasks(s, settings, pause, now))
            scored_ready = not settings.triage.enabled or has_scored(s)
        limit = settings.max_parallel if managed else concurrency_limit(settings, d.redis_state, now.timestamp())
        capacity = limit - active - reserved - int(triage_running)
        if capacity <= 0:
            return self._skip(rep, "no capacity")
        if triage_running and not scored_ready:
            return self._skip(rep, "waiting for triage")
        if not self._sync(rep):
            rep.skipped = "sync failed"
            return rep
        if settings.triage.enabled and not triage_running and triage_ok:
            with session_scope(d.engine) as s:
                pending = has_unscored(s)
            if pending:
                d.spawner.spawn_triage()
                rep.triage_spawned = True
                capacity -= 1
        if capacity <= 0:
            return rep
        if not prover_ok:
            if not rep.triage_spawned:
                rep.skipped = prover_reason
            return rep
        dispatch_cap = min(capacity, prover_slots) if managed else capacity
        if dispatch_cap <= 0:
            return rep
        order = "triage" if settings.triage.enabled else "id"
        with session_scope(d.engine) as s:
            task_ids = [create_task(s, pid).id for pid in select_candidates(s, dispatch_cap, order)]
        for tid in task_ids:
            pid = d.spawner.spawn_worker(str(tid))
            with session_scope(d.engine) as s:
                s.get(Task, tid).pid = pid
            rep.dispatched.append(str(tid))
        return rep
```

`src/tlmc/services/resumer.py` (add `account_pool: object | None = None` to `ResumerDeps` and update `Resumer.tick`):

```python
@dataclass
class ResumerDeps:
    engine: Engine
    settings_fn: Callable[[], Settings]
    redis_state: RedisState
    quota: object
    spawner: object
    clock: Callable[[], datetime] = utcnow
    alive_fn: Callable[..., bool] = pid_alive
    account_pool: object | None = None
```

And inside `Resumer.tick` in `src/tlmc/services/resumer.py`:

```python
        managed = d.account_pool is not None and d.account_pool.has_agent_accounts()
        with session_scope(d.engine) as s:
            limit = settings.max_parallel if managed else concurrency_limit(settings, d.redis_state, now.timestamp())
            capacity = limit - count_active(s) - int(d.redis_state.lock_held("triage"))
            candidates = resumable_tasks(s, settings, pause, now)
        for t in candidates:
            if capacity <= 0:
                break
            if self._alive(t):
                continue
            if t.state == S.PAUSED_QUOTA:
                is_review = t.resume_stage == S.REVIEWING
                if managed:
                    if is_review:
                        excl = (t.prover_provider or settings.prover.cli) if settings.review.require_distinct_provider else None
                        ok = d.account_pool.available_slots("reviewer", settings.reviewer.chain(), exclude_provider=excl) > 0
                        reason, resume_after, prov_label = "no reviewer slots", None, "reviewer_pool"
                    elif t.prover_account_id is not None:
                        ok, reason, resume_after = d.account_pool.check_pinned(t.prover_account_id, "prover")
                        prov_label = f"account:{t.prover_account_id}"
                    else:
                        ok = d.account_pool.available_slots("prover", settings.prover.chain()) > 0
                        reason, resume_after, prov_label = "no prover slots", None, "prover_pool"
                else:
                    prov_label = "gemini" if is_review else "glm"
                    role = "reviewer" if is_review else "prover"
                    st = d.quota.check(prov_label, role=role)
                    ok, reason, resume_after = st.ok, st.reason, st.resume_after
                if not ok:
                    retry = resume_after or now + timedelta(minutes=settings.resumer.unknown_reset_probe_minutes)
                    with session_scope(d.engine) as s:
                        s.get(Task, t.id).resume_after = retry
                        add_event(s, "resume_deferred", {"provider": prov_label, "reason": reason, "until": retry},
                                  task_id=t.id, problem_id=t.problem_id)
                    rep["deferred"] += 1
                    continue
            if self._spawn(t.id):
                capacity -= 1
                rep["resumed"] += 1
```

`src/tlmc/sync/run.py` (lease a `"sync"` GitHub account when managed GitHub accounts exist, and sync all active `"submit"` forks):

```python
def run_sync(engine: Engine, settings: Settings, mirror, gh, account_pool=None) -> SyncResult:
    from tlmc.gh import GhClient
    from tlmc.git_mirror import GitMirror

    started = utcnow()
    lease = None
    active_gh = gh
    active_mirror = mirror
    if account_pool is not None and account_pool.has_github_accounts("sync"):
        lease, _, _ = account_pool.acquire_github("sync")
        if lease is not None:
            tok = str(lease.credentials["token"])
            active_gh = GhClient(tok)
            active_mirror = GitMirror(mirror.path, mirror.fork_repo, mirror.upstream_repo, tok,
                                      runner=mirror._run, url_for=mirror._url_for)
    try:
        with mirror_lock(active_mirror.path):
            active_mirror.ensure()
            sha = active_mirror.fetch_upstream()
            active_mirror.checkout_upstream()
            meta = parse_metadata(active_mirror.path / "metadata.csv")
            conj = parse_conjectures(active_mirror.path / "conjectures")
        prs = map_open_prs(active_gh.list_open_prs(settings.upstream_repo), settings.github_id)
        default = UpstreamInfo("open", None)
        snaps = [
            ProblemSnapshot(pid, md, digest, meta.get(pid, default).status, meta.get(pid, default).first_solver,
                            prs.get(pid, []))
            for pid, (md, digest) in conj.items()
        ]
        with session_scope(engine) as s:
            counts = upsert_problems(s, snaps, utcnow())
            run = SyncRun(started_at=started, finished_at=utcnow(), upstream_sha=sha, new_problems=counts.new,
                          newly_solved=counts.newly_solved, statement_changed=counts.statement_changed,
                          foreign_pr_problems=counts.foreign_pr)
            s.add(run)
            s.flush()
            run_id = run.id
        submit_targets = account_pool.active_github_submit_targets() if account_pool is not None else []
        if submit_targets:
            for fork_repo, tok in submit_targets:
                try:
                    GhClient(tok).repo_sync(fork_repo)
                except GhError as exc:
                    log.warning("fork sync failed for %s: %s", fork_repo, exc)
                    with session_scope(engine) as s:
                        add_event(s, "fork_sync_failed", {"fork": fork_repo, "error": str(exc)[:500]})
        else:
            try:
                active_gh.repo_sync(settings.fork_repo)
            except GhError as exc:
                log.warning("fork sync failed: %s", exc)
                with session_scope(engine) as s:
                    add_event(s, "fork_sync_failed", {"error": str(exc)[:500]})
        return SyncResult(sha, counts, run_id)
    finally:
        if lease is not None:
            account_pool.release_github(lease)
```

`src/tlmc/services/pr_tracker.py` (lease a `"sync"` GitHub account when available):

```python
def poll_once(engine: Engine, gh, upstream_repo: str, clock: Callable[[], datetime] = utcnow,
              merged_hook: Callable[[Submission], None] | None = None,
              closed_hook: Callable[[Submission], None] | None = None,
              account_pool=None) -> dict[str, int]:
    from tlmc.gh import GhClient

    lease = None
    active_gh = gh
    if account_pool is not None and account_pool.has_github_accounts("sync"):
        lease, _, _ = account_pool.acquire_github("sync")
        if lease is not None:
            active_gh = GhClient(str(lease.credentials["token"]))
    try:
        rep = dict.fromkeys(("polled", "merged", "closed", "errors"), 0)
        with session_scope(engine) as s:
            open_subs = [(x.id, x.pr_number) for x in s.scalars(
                select(Submission).where(Submission.pr_state == "open", Submission.pr_number.is_not(None))
                .order_by(Submission.id))]
        for sub_id, number in open_subs:
            try:
                view = active_gh.pr_view(upstream_repo, number)
            except GhError as exc:
                log.warning("gh pr view #%s failed: %s", number, exc)
                rep["errors"] += 1
                continue
            rep["polled"] += 1
            state = str(view.get("state", "")).upper()
            hook = None
            with session_scope(engine) as s:
                sub = s.get(Submission, sub_id)
                sub.pr_comments = collect_comments(view)
                sub.last_polled_at = clock()
                if state == "MERGED":
                    sub.pr_state, sub.merged_at = "merged", _ts(view.get("mergedAt")) or clock()
                    s.get(Problem, sub.problem_id).local_status = LocalStatus.merged
                    add_event(s, "pr_merged", {"pr": number}, task_id=sub.task_id, problem_id=sub.problem_id)
                    hook = merged_hook or hooks.on_pr_merged
                    rep["merged"] += 1
                elif state == "CLOSED":
                    sub.pr_state, sub.closed_at = "closed", _ts(view.get("closedAt")) or clock()
                    s.get(Problem, sub.problem_id).local_status = LocalStatus.pr_closed
                    add_event(s, "pr_closed", {"pr": number}, task_id=sub.task_id, problem_id=sub.problem_id)
                    hook = closed_hook or hooks.on_pr_closed
                    rep["closed"] += 1
            if hook is not None:
                try:
                    hook(sub)
                except Exception:  # noqa: BLE001 - hooks must never break tracking
                    log.exception("PR hook failed for #%s", number)
        return rep
    finally:
        if lease is not None:
            account_pool.release_github(lease)
```

`src/tlmc/submitter.py` (accept `account_pool=None`, lease `"submit"` GitHub account when present, render `{prover_cli_label}` and `{reviewer_cli_label}`, and record `Submission.account_id`):

```python
class PrSubmitter:
    def __init__(self, engine: Engine, settings_fn: Callable[[], Settings], redis_state: RedisState, mirror, gh,
                 sync_fn: Callable[[], object] | None, clock: Callable[[], datetime] = utcnow,
                 sleep: Callable[[float], None] = time.sleep, retry_delay_s: float = 30.0,
                 account_pool=None):
        self.engine = engine
        self._settings_fn = settings_fn
        self.redis_state = redis_state
        self.mirror = mirror
        self.gh = gh
        self._sync_fn = sync_fn
        self._clock = clock
        self._sleep = sleep
        self._delay = retry_delay_s
        self.account_pool = account_pool
```

And update `_own_open_pr` and `submit` in `src/tlmc/submitter.py`:

```python
    def _own_open_pr(self, gh_client, upstream_repo: str, github_id: str, branch: str) -> dict | None:
        prs = self._retry("list PRs", lambda: gh_client.list_open_prs(upstream_repo))
        for pr in prs:
            login = ((pr.get("author") or {}).get("login") or "").lower()
            if pr.get("headRefName") == branch and login == github_id.lower():
                return pr
        return None

    def submit(self, task_id: uuid.UUID) -> S:
        from tlmc.gh import GhClient
        from tlmc.git_mirror import GitMirror
        from tlmc.wiring import CLI_LABELS

        settings = self._settings_fn()
        with session_scope(self.engine) as s:
            task = s.get(Task, task_id)
            if task.state != S.READY_TO_SUBMIT:
                return S(task.state)
            problem_id, outcome, ws, rounds = task.problem_id, task.outcome, Path(task.workspace_path), task.round
            p_prov = task.prover_provider or settings.prover.cli
            p_model = task.prover_model or settings.prover.model
            last = s.scalar(select(Round).where(Round.task_id == task_id).order_by(Round.n.desc()).limit(1))
            check = last.check_result if last is not None else None
            r_prov = (last.reviewer_provider if last and last.reviewer_provider else settings.reviewer.cli)
            r_model = (last.reviewer_model if last and last.reviewer_model else settings.reviewer.model)
        if settings.submit.recheck_upstream and self._sync_fn is not None:
            try:
                self._sync_fn()
            except Exception as exc:  # noqa: BLE001 - any sync failure defers the submission
                return self._defer(task_id, "submit_recheck_failed", {"error": str(exc)[:500]}, RETRY_LATER)
        aborted = self._abort_if_unavailable(task_id, problem_id)
        if aborted is not None:
            return aborted
        if not self.redis_state.pr_rate_allow(settings.submit.max_prs_per_hour, self._clock().timestamp()):
            return self._defer(task_id, "pr_rate_limited", {"max_per_hour": settings.submit.max_prs_per_hour},
                               RATE_RETRY_LATER)

        lease = None
        active_gh = self.gh
        active_mirror = self.mirror
        gid = settings.github_id
        fork = settings.fork_repo
        if self.account_pool is not None and self.account_pool.has_github_accounts("submit"):
            lease, block_reason, _ = self.account_pool.acquire_github("submit")
            if lease is None:
                return self._defer(task_id, "submit_github_unavailable", {"reason": block_reason}, RATE_RETRY_LATER)
            tok = str(lease.credentials["token"])
            gid = str(lease.credentials.get("github_id") or settings.github_id)
            fork = str(lease.credentials.get("fork_repo") or settings.fork_repo)
            active_gh = GhClient(tok)
            active_mirror = GitMirror(self.mirror.path, fork, self.mirror.upstream_repo, tok,
                                      runner=self.mirror._run, url_for=self.mirror._url_for)

        branch = f"submission-{problem_id}"
        rel = f"solutions/{problem_id}/{gid}_submission_{self._clock():%Y%m%d%H%M%S}"
        kind = "proof" if outcome == "proved" else "disproof"
        main_theorem = read_result(ws).main_theorem or ""
        try:
            with mirror_lock(active_mirror.path):
                self._retry("fetch upstream", lambda: (active_mirror.ensure(), active_mirror.fetch_upstream()))
                active_mirror.start_branch(branch)
                copy_submission(ws / "submission", active_mirror.path / rel)
                sha = active_mirror.commit_all(f"Add submission for conjecture {problem_id} ({kind})",
                                               f"{gid} <{gid}@users.noreply.github.com>")
                self._retry("push", lambda: active_mirror.push(branch, fork_repo=fork))
            existing = self._own_open_pr(active_gh, settings.upstream_repo, gid, branch)
            if existing is not None:
                number, url = int(existing["number"]), existing.get("url") or ""
            else:
                body = render_pr_body(
                    kind_title=kind.capitalize(), problem_id=problem_id, verdict=outcome or "",
                    main_theorem=main_theorem, submission_dir=rel, axioms=axioms_from_check(check),
                    prover_model=p_model, reviewer_model=r_model,
                    prover_cli_label=CLI_LABELS.get(p_prov, "ZCode CLI"),
                    reviewer_cli_label=CLI_LABELS.get(r_prov, "Antigravity CLI"),
                    rounds=str(rounds),
                )
                number, url = self._retry("create PR", lambda: active_gh.pr_create(
                    settings.upstream_repo, f"{gid}:{branch}", "main", f"{kind.capitalize()} of conjecture {problem_id}",
                    body))
        except (GitError, GhError) as exc:
            return self._defer(task_id, "submit_failed", {"error": str(exc)[:500]}, RETRY_LATER)
        finally:
            if lease is not None:
                self.account_pool.release_github(lease)

        with session_scope(self.engine) as s:
            s.add(Submission(task_id=task_id, problem_id=problem_id, account_id=lease.account.id if lease else None,
                             branch=branch, submission_dir=rel,
                             commit_sha=sha, pr_number=number, pr_url=url, pr_state="open"))
            transition(s, task_id, S.SUBMITTED, resume_after=None)
            s.get(Problem, problem_id).local_status = LocalStatus.submitted
        log.info("submitted task %s as PR #%s", task_id, number)
        return S.SUBMITTED
```

`src/tlmc/services/runtime.py` and `src/tlmc/services/submit_wiring.py`:

```python
# In src/tlmc/services/runtime.py:
from tlmc.wiring import build_account_pool, build_quota_gate


def make_sync_fn(ctx: AppContext) -> Callable[[], object]:
    pool = build_account_pool(ctx)
    return lambda: run_sync(ctx.engine, load_settings(), ctx.mirror, ctx.gh, account_pool=pool)


def build_scheduler(ctx: AppContext, spawner: Spawner) -> Scheduler:
    pool = build_account_pool(ctx)
    return Scheduler(SchedulerDeps(
        engine=ctx.engine, settings_fn=load_settings, redis_state=ctx.redis_state,
        quota=build_quota_gate(ctx), sync_fn=make_sync_fn(ctx), spawner=spawner, account_pool=pool,
    ))


def build_resumer(ctx: AppContext, spawner: Spawner) -> Resumer:
    return Resumer(ResumerDeps(
        engine=ctx.engine, settings_fn=load_settings, redis_state=ctx.redis_state,
        quota=build_quota_gate(ctx), spawner=spawner, account_pool=build_account_pool(ctx),
    ))
```

```python
# In src/tlmc/services/submit_wiring.py:
from tlmc.config import load_settings
from tlmc.context import AppContext
from tlmc.submitter import PrSubmitter
from tlmc.sync.run import run_sync
from tlmc.wiring import build_account_pool


def maybe_submitter(ctx: AppContext) -> PrSubmitter | None:
    if ctx.mirror is None or ctx.gh is None:
        return None
    pool = build_account_pool(ctx)
    return PrSubmitter(
        ctx.engine, load_settings, ctx.redis_state, ctx.mirror, ctx.gh,
        sync_fn=lambda: run_sync(ctx.engine, load_settings(), ctx.mirror, ctx.gh, account_pool=pool),
        account_pool=pool,
    )
```

- [ ] **Step 4: Run full unit + pipeline tests and commit**

Run: `.venv/bin/pytest -v`
Expected: PASS (all existing unit tests remain green; run `.venv/bin/pytest tests/test_accounts_pipeline.py -m integration -v` when `TLMC_TEST_PG_URL` is set).

```bash
git add templates/pr_body.md src/tlmc/git_mirror.py src/tlmc/wiring.py src/tlmc/worker.py src/tlmc/triage.py src/tlmc/services/ src/tlmc/sync/run.py src/tlmc/submitter.py tests/test_accounts_pipeline.py
git commit -m "feat(pipeline): wire AccountPool into sticky prover, distinct reviewer, scheduler, resumer, and github"
```

---

### Task 8: Background service `tlmc run account-manager` and `supervisord.conf`

**Files:**
- Create: `src/tlmc/services/account_manager.py`
- Modify: `src/tlmc/cli.py`
- Modify: `deploy/supervisord.conf`
- Test: `tests/test_account_manager_service.py`

**Interfaces:**
- Consumes: `AccountPool`, `row_to_record` (`tlmc.accounts.pool`); `AuthRevokedError` (`tlmc.accounts.models`); `Account`, `QuotaSnapshot` (`tlmc.db.models`); `run_loop` (`tlmc.services.loop`).
- Produces:
  - `AccountManagerReport(cooled_recovered: int, refreshed: int, probed: int, needs_reauth: int, errors: int)`
  - `AccountManagerService(pool: AccountPool, settings_fn: Callable[[], Settings], clock: Callable[[], datetime] = utcnow)` with `.tick() -> AccountManagerReport`
  - `run_account_manager(svc: AccountManagerService, stop: threading.Event) -> None`
  - `tlmc run account-manager` CLI command and `[program:account-manager]` in `deploy/supervisord.conf`

- [ ] **Step 1: Write failing test `tests/test_account_manager_service.py`**

```python
from datetime import UTC, datetime, timedelta
from pathlib import Path

import fakeredis
import pytest

from tlmc.accounts.crypto import MasterKeyRing, generate_master_key
from tlmc.accounts.models import AccountRecord, AuthRevokedError, RefreshOutcome
from tlmc.accounts.pool import AccountPool
from tlmc.config import load_settings, repo_root
from tlmc.db.models import Account, QuotaSnapshot
from tlmc.db.session import session_scope
from tlmc.quota.base import QuotaReading
from tlmc.redis_state import RedisState
from tlmc.services.account_manager import AccountManagerService

pytestmark = pytest.mark.integration


class ScriptedAdapter:
    def __init__(self, provider: str, mode: str = "refresh"):
        self.provider = provider
        self.mode = mode

    def watched_files(self, home: Path):
        return {}

    def materialize(self, home: Path, creds: dict):
        return {}

    def extract_from_sandbox(self, home: Path, prior_creds: dict):
        return None

    def build_env(self, home, creds, base_env):
        return base_env

    def infer_expiry(self, creds):
        return datetime(2026, 12, 23, 5, 0, tzinfo=UTC)

    def infer_subject(self, creds):
        return "refreshed@example.com"

    def refresh_if_needed(self, account: AccountRecord, home, creds, now, lead_s=900, force=False):
        if self.mode == "revoked":
            raise AuthRevokedError("invalid_grant")
        new_creds = {**creds, "gen": creds.get("gen", 0) + 1}
        return RefreshOutcome(True, new_creds, now + timedelta(hours=2), "refreshed@example.com")

    def probe_quota(self, account: AccountRecord, home, creds):
        now = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)
        return [
            QuotaReading(self.provider, "5h", 0.75, now + timedelta(hours=4)),
            QuotaReading(self.provider, "weekly", 0.65, now + timedelta(days=3)),
        ]


def test_account_manager_recovers_cooldown_refreshes_tokens_and_isolates_revoked(engine, tmp_path: Path):
    now = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)
    ring = MasterKeyRing.from_sources(None, generate_master_key(), None)
    rs = RedisState(fakeredis.FakeRedis())
    settings = load_settings(repo_root() / "config.json")
    adapters = {
        "codex": ScriptedAdapter("codex", mode="refresh"),
        "agy": ScriptedAdapter("agy", mode="revoked"),
    }
    pool = AccountPool(engine, lambda: settings, rs, ring, adapters, tmp_path / "sbx", clock=lambda: now)

    with session_scope(engine) as s:
        a_cool = Account(name="codex-cool", provider="codex", roles=["prover"], status="cooldown",
                         cooldown_until=now - timedelta(minutes=1), token_expires_at=now + timedelta(minutes=5),
                         encrypted_credentials="", credentials_sha256="")
        a_rev = Account(name="agy-rev", provider="agy", roles=["reviewer"], status="active",
                        token_expires_at=now + timedelta(minutes=2),
                        encrypted_credentials="", credentials_sha256="")
        s.add_all([a_cool, a_rev])
        s.flush()
        for a in (a_cool, a_rev):
            a.encrypted_credentials, a.credentials_sha256 = ring.encrypt_json(a.id, a.provider, {"gen": 1})
        cool_id, rev_id = a_cool.id, a_rev.id

    svc = AccountManagerService(pool, lambda: settings, clock=lambda: now)
    rep = svc.tick()
    assert rep.cooled_recovered == 1
    assert rep.refreshed == 1
    assert rep.needs_reauth == 1
    assert rep.probed == 1

    with session_scope(engine) as s:
        c = s.get(Account, cool_id)
        assert c.status == "active"
        assert c.credentials_version == 2
        assert ring.decrypt_json(c.id, "codex", c.encrypted_credentials)["gen"] == 2
        r = s.get(Account, rev_id)
        assert r.status == "needs_reauth"
        assert s.query(QuotaSnapshot).filter_by(account_id=cool_id).count() == 2
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_account_manager_service.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tlmc.services.account_manager'`.

- [ ] **Step 3: Implement `src/tlmc/services/account_manager.py`, wire `tlmc run account-manager` in `src/tlmc/cli.py`, and add `[program:account-manager]` to `deploy/supervisord.conf`**

`src/tlmc/services/account_manager.py`:

```python
"""Background proactive token refresh and quota pre-warming service."""

from __future__ import annotations

import logging
import os
import socket
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select

from tlmc.accounts.models import AuthRevokedError
from tlmc.accounts.pool import AccountPool, row_to_record
from tlmc.config import Settings
from tlmc.db.models import Account
from tlmc.db.repo import add_event
from tlmc.db.session import session_scope, utcnow
from tlmc.services.loop import run_loop

log = logging.getLogger(__name__)
LOCK_TTL_S = 600


@dataclass
class AccountManagerReport:
    cooled_recovered: int = 0
    refreshed: int = 0
    probed: int = 0
    needs_reauth: int = 0
    errors: int = 0


class AccountManagerService:
    def __init__(
        self,
        pool: AccountPool,
        settings_fn: Callable[[], Settings],
        clock: Callable[[], datetime] = utcnow,
    ):
        self.pool = pool
        self._settings_fn = settings_fn
        self._clock = clock

    def tick(self) -> AccountManagerReport:
        rep = AccountManagerReport()
        if self.pool.keyring is None:
            return rep
        now = self._clock()
        cfg = self._settings_fn().accounts

        # 1. Recover expired cooldowns
        with session_scope(self.pool.engine) as s:
            rows = list(s.scalars(select(Account).where(Account.status.in_(("active", "cooldown")))))
            records = []
            for r in rows:
                if r.status == "cooldown" and r.cooldown_until is not None and r.cooldown_until <= now:
                    r.status, r.cooldown_until, r.status_reason = "active", None, None
                    rep.cooled_recovered += 1
                records.append(row_to_record(r))

        # 2. Refresh expiring tokens and sync rotated sandbox credentials
        for rec in records:
            adapter = self.pool.adapters.get(rec.provider)
            if adapter is None:
                continue
            try:
                home = None
                if rec.provider != "github" and self.pool.sandboxes is not None:
                    synced = self.pool.sandboxes.sync_back(rec, adapter)
                    if synced is not None:
                        _, _, disk_creds = synced
                        rec = self.pool._persist_rotated_creds(rec.id, rec.provider, disk_creds)
                    home, creds, promoted = self.pool.sandboxes.prepare(rec, adapter)
                    if promoted is not None:
                        rec = self.pool._persist_rotated_creds(rec.id, rec.provider, promoted)
                        creds = promoted
                else:
                    creds = self.pool.keyring.decrypt_json(rec.id, rec.provider, rec.encrypted_credentials)

                stale_refresh = (
                    rec.last_refreshed_at is None
                    or (now - rec.last_refreshed_at) >= timedelta(hours=6)
                )
                expiring = (
                    rec.token_expires_at is not None
                    and rec.token_expires_at <= now + timedelta(seconds=cfg.refresh_lead_seconds)
                )
                if expiring or stale_refresh:
                    with self.pool.leases.cred_lock(rec.id):
                        outcome = adapter.refresh_if_needed(
                            rec, home, creds, now=now, lead_s=cfg.refresh_lead_seconds, force=expiring
                        )
                        if outcome.refreshed:
                            rec = self.pool._persist_rotated_creds(rec.id, rec.provider, outcome.credentials)
                            if home is not None and self.pool.sandboxes is not None:
                                self.pool.sandboxes.prepare(rec, adapter)
                            rep.refreshed += 1
                        with session_scope(self.pool.engine) as s:
                            row = s.get(Account, rec.id)
                            if row is not None:
                                row.last_refreshed_at = now
                                if outcome.token_expires_at is not None:
                                    row.token_expires_at = outcome.token_expires_at
                                    if rec.provider == "github" and outcome.token_expires_at <= now + timedelta(days=7):
                                        add_event(s, "account_expiring_soon", {
                                            "account": row.name,
                                            "provider": row.provider,
                                            "expires_at": outcome.token_expires_at.isoformat(),
                                        })
                                if outcome.subject and not row.subject:
                                    row.subject = outcome.subject
            except AuthRevokedError as exc:
                self.pool._mark_needs_reauth(rec.id, str(exc))
                rep.needs_reauth += 1
                continue
            except Exception as exc:  # noqa: BLE001
                log.warning("account refresh error on %s: %s", rec.name, exc)
                rep.errors += 1
                continue

            # 3. Pre-warm remote quota snapshots for active accounts
            if rec.status == "active":
                readings = self.pool.get_quota_readings(rec, force=True)
                if readings:
                    rep.probed += 1
                elif readings == []:
                    rep.needs_reauth += 1
        return rep


def run_account_manager(svc: AccountManagerService, stop: threading.Event) -> None:
    rs = svc.pool.rs
    owner = f"{socket.gethostname()}:{os.getpid()}"

    def tick() -> None:
        if not rs.acquire_lock("account_manager", owner, LOCK_TTL_S):
            log.info("account_manager lock is held by another instance")
            return
        rep = svc.tick()
        log.info("account_manager tick: %s", rep)

    try:
        run_loop("account-manager", tick, lambda: svc._settings_fn().accounts.refresh_interval_seconds, stop)
    finally:
        rs.release_lock("account_manager", owner)
```

In `src/tlmc/cli.py`, add `@run_app.command("account-manager")` and pass `account_pool` into `sync`, `triage_batch`, and `run_pr_tracker_cmd`:

```python
@app.command("sync")
def sync() -> None:
    """Sync the upstream problem set into PostgreSQL."""
    from tlmc.sync.run import run_sync
    from tlmc.wiring import build_account_pool

    c = build_context()
    res = run_sync(c.engine, c.settings, c.mirror, c.gh, account_pool=build_account_pool(c))
    typer.echo(f"upstream {res.upstream_sha[:12]}: new={res.counts.new} newly_solved={res.counts.newly_solved} "
               f"statement_changed={res.counts.statement_changed} foreign_pr={res.counts.foreign_pr}")
```

```python
@app.command("triage-batch", hidden=True)
def triage_batch() -> None:
    """Run one triage batch (spawned by the scheduler)."""
    import os

    from tlmc.agents.zcode import ZCodeRunner
    from tlmc.config import load_settings
    from tlmc.paths import var_dir
    from tlmc.triage import run_triage_batch
    from tlmc.wiring import build_account_pool, build_quota_gate, runner_for_lease

    c = build_context()
    owner = f"triage:{os.getpid()}"
    if not c.redis_state.acquire_lock("triage", owner, 5 * 3600):
        typer.echo("another triage batch is running")
        return
    try:
        pool = build_account_pool(c)
        if not pool.has_agent_accounts() and not build_quota_gate(c).check("glm", role="triage").ok:
            typer.echo("GLM quota below threshold; skipping triage")
            return
        s = load_settings()
        runner = ZCodeRunner(s.prover, reasoning_level=s.triage.reasoning_level)
        n = run_triage_batch(
            c.engine, runner, s, c.redis_state, var_dir() / "triage",
            account_pool=pool, runner_factory=lambda lease: runner_for_lease(load_settings(), lease),
        )
        typer.echo(f"triaged {n} problems")
    finally:
        c.redis_state.release_lock("triage", owner)
```

```python
@run_app.command("pr-tracker")
def run_pr_tracker_cmd() -> None:
    from tlmc.config import load_settings
    from tlmc.services.loop import run_loop
    from tlmc.services.pr_tracker import poll_once
    from tlmc.wiring import build_account_pool

    ctx, stop = _service_setup()
    pool = build_account_pool(ctx)
    run_loop("pr-tracker", lambda: poll_once(ctx.engine, ctx.gh, load_settings().upstream_repo, account_pool=pool),
             lambda: load_settings().pr_tracker.poll_minutes * 60, stop)


@run_app.command("account-manager")
def run_account_manager_cmd() -> None:
    from tlmc.config import load_settings
    from tlmc.services.account_manager import AccountManagerService, run_account_manager
    from tlmc.wiring import build_account_pool

    ctx, stop = _service_setup()
    svc = AccountManagerService(build_account_pool(ctx), load_settings)
    run_account_manager(svc, stop)
```

In `deploy/supervisord.conf`, update `[group:tlmc]` to `programs=account-manager,scheduler,resumer,pr-tracker,archiver` and add `[program:account-manager]`:

```ini
[program:account-manager]
command=/The-Last-Math-Competition-AutoResolver/.venv/bin/tlmc run account-manager
directory=/The-Last-Math-Competition-AutoResolver
environment=HOME="/root",PATH="/The-Last-Math-Competition-AutoResolver/.venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
autostart=true
autorestart=true
startsecs=5
stopsignal=TERM
stopwaitsecs=60
redirect_stderr=true
stdout_logfile=/The-Last-Math-Competition-AutoResolver/var/logs/account-manager.log
stdout_logfile_maxbytes=20MB
stdout_logfile_backups=3
```

- [ ] **Step 4: Run tests and commit**

Run: `.venv/bin/pytest tests/test_cli_services.py -v`
Expected: PASS.

```bash
git add src/tlmc/services/account_manager.py src/tlmc/cli.py deploy/supervisord.conf tests/test_account_manager_service.py
git commit -m "feat(services): add account-manager daemon for proactive refresh and quota pre-warm"
```

---

### Task 9: Onboarding (`login`, `import-ambient`, `export-bundle`, `import-bundle`), `tlmc account` CLI, multi-account `tlmc quota`, `tlmc task rebind-account`, and `AGENTS.md`

**Files:**
- Create: `src/tlmc/accounts/onboarding.py`
- Modify: `src/tlmc/cli.py`
- Modify: `AGENTS.md`
- Test: `tests/test_accounts_onboarding.py`
- Test: `tests/test_accounts_cli.py`

**Interfaces:**
- Consumes: `AccountPool`, `row_to_record` (`tlmc.accounts.pool`); `MasterKeyRing`, `encrypt_bundle`, `decrypt_bundle`, `ensure_master_key` (`tlmc.accounts.crypto`); `BundleAccountEntry`, `ProviderId` (`tlmc.accounts.models`); `Account`, `Task` (`tlmc.db.models`).
- Produces:
  - `default_roles_for(provider: ProviderId, has_fork: bool = False) -> list[str]`
  - `default_concurrency_for(provider: ProviderId) -> int`
  - `discover_ambient_entries(home_dir: Path, sk_path: Path, default_github_id: str, default_fork_repo: str, prefix: str = "ambient") -> list[BundleAccountEntry]`
  - `upsert_account_entry(engine: Engine, rs: RedisState, keyring: MasterKeyRing, adapters: dict[str, ProviderAdapter], sandboxes_dir: Path, entry: BundleAccountEntry, overwrite: bool = False, ambient_zcode_db: Path | None = None) -> AccountRecord`
  - `run_interactive_login_in_sandbox(provider: ProviderId, staging_home: Path, api_key: str | None = None, zai_api_key: str | None = None, github_id: str | None = None, fork_repo: str | None = None) -> tuple[dict[str, Any], dict[str, Any]]`
  - `tlmc account login|import-ambient|export-bundle|import-bundle|list|show|refresh|enable|disable|set-limits|remove`
  - `tlmc task rebind-account <task_id> [--account <name> | --auto]`
  - Multi-account `tlmc quota` output (with automatic fallback to v1 output when `tlmc.accounts` is empty)

- [ ] **Step 1: Write failing unit tests `tests/test_accounts_onboarding.py` and CLI tests `tests/test_accounts_cli.py`**

`tests/test_accounts_onboarding.py`:

```python
import json
from pathlib import Path

from tlmc.accounts.onboarding import default_roles_for, discover_ambient_entries


def test_discover_ambient_entries_reads_zcode_agy_codex_and_github(tmp_path: Path):
    home = tmp_path / "root"
    # 1. Ambient ZCode
    z_v2 = home / ".zcode" / "v2"
    z_v2.mkdir(parents=True)
    (z_v2 / "credentials.json").write_text(json.dumps({"oauth:active_provider": "zai"}), encoding="utf-8")
    (z_v2 / "provider_config.json").write_text(json.dumps({"p": 1}), encoding="utf-8")

    # 2. Ambient Agy
    agy_dir = home / ".gemini" / "antigravity-cli"
    agy_dir.mkdir(parents=True)
    (agy_dir / "antigravity-oauth-token-unified").write_text(
        json.dumps({"token": {"access_token": "ya29.x", "refresh_token": "1//r"}, "id_token_email": "me@g.com"}),
        encoding="utf-8",
    )

    # 3. Ambient Codex
    cx_dir = home / ".codex"
    cx_dir.mkdir(parents=True)
    (cx_dir / "auth.json").write_text(
        json.dumps({"auth_mode": "chatgpt", "tokens": {"access_token": "at", "refresh_token": "rt", "account_id": "acc_1"}}),
        encoding="utf-8",
    )

    # 4. SK/sk.json
    sk = tmp_path / "sk.json"
    sk.write_text(json.dumps({"ZAI_API_KEY": "zai_k", "github_token": "ghp_tok"}), encoding="utf-8")

    entries = discover_ambient_entries(home, sk, "HongLouWang", "HongLouWang/The-Last-Math-Competition", prefix="amb")
    by_prov = {e.provider: e for e in entries}
    assert set(by_prov) == {"zcode", "agy", "codex", "github"}
    assert by_prov["zcode"].credentials["zai_api_key"] == "zai_k"
    assert by_prov["zcode"].roles == ["triage", "prover"]
    assert by_prov["agy"].subject == "me@g.com"
    assert by_prov["codex"].subject == "acc_1"
    assert by_prov["github"].roles == ["sync", "submit"]
    assert default_roles_for("github", has_fork=False) == ["sync"]
```

`tests/test_accounts_cli.py`:

```python
from typer.testing import CliRunner

from tlmc.cli import app


def test_account_cli_help_exposes_all_management_subcommands():
    runner = CliRunner()
    res = runner.invoke(app, ["account", "--help"])
    assert res.exit_code == 0
    for cmd in (
        "login",
        "import-ambient",
        "export-bundle",
        "import-bundle",
        "list",
        "show",
        "refresh",
        "enable",
        "disable",
        "set-limits",
        "remove",
    ):
        assert cmd in res.stdout

    t_res = runner.invoke(app, ["task", "--help"])
    assert t_res.exit_code == 0
    assert "rebind-account" in t_res.stdout
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_accounts_onboarding.py tests/test_accounts_cli.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement `src/tlmc/accounts/onboarding.py`, extend `src/tlmc/cli.py`, and document `tlmc account` in `AGENTS.md`**

`src/tlmc/accounts/onboarding.py`:

```python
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
```

Update `src/tlmc/cli.py` to add `account_app`, `task_rebind_account`, and multi-account `quota`:

```python
account_app = typer.Typer(help="Manage multi-provider accounts, tokens, and quotas")
app.add_typer(account_app, name="account")


def _ensure_ctx_with_keyring():
    from tlmc.accounts.crypto import ensure_master_key
    from tlmc.config import repo_root
    from tlmc.wiring import build_account_pool

    ensure_master_key(repo_root() / "SK" / "sk.json")
    ctx = build_context()
    pool = build_account_pool(ctx)
    assert pool.keyring is not None
    return ctx, pool


@account_app.command("login")
def account_login(
    provider: str = typer.Argument(..., help="zcode | agy | codex | github"),
    name: str = typer.Option(..., "--name", help="Unique account slug (e.g. codex-plus-1)"),
    roles: str | None = typer.Option(None, "--roles", help="Comma-separated roles: triage,prover,reviewer,sync,submit"),
    priority: int = typer.Option(100, "--priority"),
    max_concurrent: int | None = typer.Option(None, "--max-concurrent"),
    weekly_min: float | None = typer.Option(None, "--weekly-min"),
    five_hour_min: float | None = typer.Option(None, "--five-hour-min"),
    daily_tokens: int | None = typer.Option(None, "--daily-tokens"),
    weekly_tokens: int | None = typer.Option(None, "--weekly-tokens"),
    daily_requests: int | None = typer.Option(None, "--daily-requests"),
    api_key_stdin: bool = typer.Option(False, "--api-key-stdin", help="Read OpenAI API key or GitHub PAT from stdin"),
    zai_api_key_stdin: bool = typer.Option(False, "--zai-api-key-stdin", help="Read optional ZAI_API_KEY from stdin"),
    github_id: str | None = typer.Option(None, "--github-id"),
    fork_repo: str | None = typer.Option(None, "--fork-repo"),
) -> None:
    """Interactively authenticate an account inside an isolated 0700 sandbox and store encrypted credentials."""
    import shutil
    import sys
    import uuid

    from tlmc.accounts.models import ALL_PROVIDERS, ALL_ROLES, BundleAccountEntry
    from tlmc.accounts.onboarding import (
        default_concurrency_for,
        default_roles_for,
        run_interactive_login_in_sandbox,
        upsert_account_entry,
    )
    from tlmc.paths import accounts_dir

    if provider not in ALL_PROVIDERS:
        typer.echo(f"unsupported provider {provider!r}; choose from {ALL_PROVIDERS}")
        raise typer.Exit(code=1)
    role_list = (
        [r.strip() for r in roles.split(",") if r.strip()]
        if roles
        else default_roles_for(provider, has_fork=bool(fork_repo))
    )
    if any(r not in ALL_ROLES for r in role_list):
        typer.echo(f"invalid roles {role_list}; allowed: {ALL_ROLES}")
        raise typer.Exit(code=1)

    api_key = sys.stdin.readline().strip() if api_key_stdin else (
        typer.prompt("GitHub PAT", hide_input=True) if provider == "github" else None
    )
    zai_key = sys.stdin.readline().strip() if zai_api_key_stdin else None
    ctx, pool = _ensure_ctx_with_keyring()
    eff_gh_id = github_id or (ctx.settings.github_id if provider == "github" else None)

    staging = accounts_dir() / ".staging" / uuid.uuid4().hex
    try:
        creds, meta = run_interactive_login_in_sandbox(
            provider, staging, api_key=api_key, zai_api_key=zai_key,
            github_id=eff_gh_id, fork_repo=fork_repo,
        )
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)

    entry = BundleAccountEntry(
        name=name, provider=provider, subject=None, roles=role_list, priority=priority,
        max_concurrent=max_concurrent or default_concurrency_for(provider),
        weekly_min=weekly_min, five_hour_min=five_hour_min, daily_token_limit=daily_tokens,
        weekly_token_limit=weekly_tokens, daily_request_limit=daily_requests,
        metadata_json=meta, credentials=creds,
    )
    rec = upsert_account_entry(ctx.engine, ctx.redis_state, pool.keyring, pool.adapters, accounts_dir(), entry, overwrite=True)
    readings = pool.get_quota_readings(rec, force=True) or []
    win_summary = ", ".join(f"{r.window}={r.remaining:.0%}" for r in readings) or "quota=pending"
    typer.echo(f"saved account {rec.name} ({rec.provider}) subject={rec.subject or '-'} roles={rec.roles} {win_summary}")


@account_app.command("import-ambient")
def account_import_ambient(
    prefix: str = typer.Option("ambient", "--prefix"),
    overwrite: bool = typer.Option(True, "--overwrite/--no-overwrite"),
) -> None:
    """Import existing container logins (~/.zcode, ~/.gemini, ~/.codex, SK/sk.json) into tlmc.accounts."""
    from pathlib import Path

    from tlmc.accounts.onboarding import discover_ambient_entries, upsert_account_entry
    from tlmc.config import repo_root
    from tlmc.paths import accounts_dir

    ctx, pool = _ensure_ctx_with_keyring()
    home = Path.home()
    entries = discover_ambient_entries(
        home, repo_root() / "SK" / "sk.json", ctx.settings.github_id, ctx.settings.fork_repo, prefix=prefix,
    )
    if not entries:
        typer.echo("no ambient credentials discovered")
        return
    z_db = home / ".zcode" / "cli" / "db" / "db.sqlite"
    for entry in entries:
        rec = upsert_account_entry(
            ctx.engine, ctx.redis_state, pool.keyring, pool.adapters, accounts_dir(),
            entry, overwrite=overwrite, ambient_zcode_db=z_db if entry.provider == "zcode" else None,
        )
        readings = pool.get_quota_readings(rec, force=True) or []
        win_summary = ", ".join(f"{r.window}={r.remaining:.0%}" for r in readings) or "quota=pending"
        typer.echo(f"imported {rec.name} ({rec.provider}) roles={rec.roles} {win_summary}")


def _resolve_bundle_secret(ctx, use_master_key: bool, passphrase_stdin: bool) -> str:
    import os
    import sys

    if use_master_key:
        sec = os.environ.get("TLMC_ACCOUNT_MASTER_KEY", "").strip() or (
            ctx.secrets.account_master_key.get_secret_value() if (ctx.secrets and ctx.secrets.account_master_key) else ""
        )
        if not sec:
            raise typer.BadParameter("no account_master_key available for --use-master-key")
        return sec
    if passphrase_stdin:
        return sys.stdin.readline().rstrip("\r\n")
    return typer.prompt("Bundle passphrase", hide_input=True)


@account_app.command("export-bundle")
def account_export_bundle(
    path: str,
    accounts: str | None = typer.Option(None, "--accounts", help="Optional comma-separated account names"),
    use_master_key: bool = typer.Option(False, "--use-master-key"),
    passphrase_stdin: bool = typer.Option(False, "--passphrase-stdin"),
) -> None:
    """Export encrypted account bundle (tlmc-acct-bundle-v1) with mode 0600."""
    import json
    from pathlib import Path

    from tlmc.accounts.crypto import encrypt_bundle
    from tlmc.accounts.models import BundleAccountEntry
    from tlmc.accounts.sandbox import atomic_write_0600
    from tlmc.db.models import Account

    ctx, pool = _ensure_ctx_with_keyring()
    secret = _resolve_bundle_secret(ctx, use_master_key, passphrase_stdin)
    wanted = {x.strip() for x in accounts.split(",") if x.strip()} if accounts else None
    entries: list[BundleAccountEntry] = []
    with session_scope(ctx.engine) as s:
        for row in s.scalars(select(Account).order_by(Account.name)):
            if wanted and row.name not in wanted:
                continue
            creds = pool.keyring.decrypt_json(row.id, row.provider, row.encrypted_credentials)
            entries.append(BundleAccountEntry(
                name=row.name, provider=row.provider, subject=row.subject, roles=list(row.roles or []),
                priority=row.priority, max_concurrent=row.max_concurrent, weekly_min=row.weekly_min,
                five_hour_min=row.five_hour_min, daily_token_limit=row.daily_token_limit,
                weekly_token_limit=row.weekly_token_limit, daily_request_limit=row.daily_request_limit,
                metadata_json=dict(row.metadata_json or {}), credentials=creds,
            ))
    blob = encrypt_bundle(entries, secret)
    atomic_write_0600(Path(path), json.dumps(blob, indent=2) + "\n")
    typer.echo(f"exported {len(entries)} account(s) to {path}")


@account_app.command("import-bundle")
def account_import_bundle(
    path: str,
    overwrite: bool = typer.Option(False, "--overwrite"),
    use_master_key: bool = typer.Option(False, "--use-master-key"),
    passphrase_stdin: bool = typer.Option(False, "--passphrase-stdin"),
) -> None:
    """Decrypt and import an encrypted account bundle (tlmc-acct-bundle-v1)."""
    import json
    from pathlib import Path

    from tlmc.accounts.crypto import decrypt_bundle
    from tlmc.accounts.onboarding import upsert_account_entry
    from tlmc.paths import accounts_dir

    ctx, pool = _ensure_ctx_with_keyring()
    secret = _resolve_bundle_secret(ctx, use_master_key, passphrase_stdin)
    blob = json.loads(Path(path).read_text(encoding="utf-8"))
    entries = decrypt_bundle(blob, secret)
    for entry in entries:
        rec = upsert_account_entry(
            ctx.engine, ctx.redis_state, pool.keyring, pool.adapters, accounts_dir(), entry, overwrite=overwrite,
        )
        typer.echo(f"imported {rec.name} ({rec.provider}) roles={rec.roles}")


@account_app.command("list")
def account_list(
    provider: str | None = typer.Option(None, "--provider"),
    role: str | None = typer.Option(None, "--role"),
) -> None:
    """List managed accounts with status, active leases, remote quota, and local token usage."""
    from tlmc.accounts.pool import row_to_record
    from tlmc.db.models import Account
    from tlmc.db.session import utcnow
    from tlmc.wiring import build_account_pool

    ctx = build_context()
    pool = build_account_pool(ctx)
    now = utcnow()
    with session_scope(ctx.engine) as s:
        rows = [row_to_record(r) for r in s.scalars(select(Account).order_by(Account.priority, Account.name))]
    if not rows:
        typer.echo("no managed accounts (running in v1 single-account fallback mode)")
        return
    for a in rows:
        if provider and a.provider != provider:
            continue
        if role and role not in a.roles:
            continue
        active = pool.leases.active_count(a.id, now.timestamp())
        d_tok, w_tok, _ = pool.leases.get_usage(a.id, now)
        readings = pool.get_quota_readings(a) if (pool.keyring and a.status == "active") else []
        q_str = " ".join(f"{r.window}={r.remaining:.0%}" for r in (readings or [])) or "-"
        exp_str = f"{a.token_expires_at:%Y-%m-%d %H:%M}Z" if a.token_expires_at else "-"
        typer.echo(
            f"{a.name:18s} {a.provider:7s} {a.status:12s} prio={a.priority:<3d} "
            f"leases={active}/{a.max_concurrent} roles={','.join(a.roles)} "
            f"quota=[{q_str}] day_tok={d_tok} week_tok={w_tok} exp={exp_str}"
        )


@account_app.command("show")
def account_show(name: str) -> None:
    """Show non-secret metadata, limits, sandbox path, and recent events for one account."""
    from tlmc.db.models import Account
    from tlmc.paths import accounts_dir

    ctx = build_context()
    with session_scope(ctx.engine) as s:
        a = s.scalar(select(Account).where(Account.name == name))
        if a is None:
            typer.echo(f"account {name!r} not found")
            raise typer.Exit(code=1)
        sbx = "-" if a.provider == "github" else str(accounts_dir() / a.provider / str(a.id) / "home")
        typer.echo(
            f"name: {a.name}\nid: {a.id}\nprovider: {a.provider}\nsubject: {a.subject or '-'}\n"
            f"status: {a.status} ({a.status_reason or '-'})\ncooldown_until: {a.cooldown_until}\n"
            f"roles: {a.roles}\npriority: {a.priority}\nmax_concurrent: {a.max_concurrent}\n"
            f"weekly_min: {a.weekly_min}  five_hour_min: {a.five_hour_min}\n"
            f"daily_token_limit: {a.daily_token_limit}  weekly_token_limit: {a.weekly_token_limit}  "
            f"daily_request_limit: {a.daily_request_limit}\n"
            f"credentials_version: {a.credentials_version}  sha256: {a.credentials_sha256[:16]}...\n"
            f"token_expires_at: {a.token_expires_at}  last_refreshed_at: {a.last_refreshed_at}\n"
            f"last_quota_at: {a.last_quota_at}  last_used_at: {a.last_used_at}\n"
            f"sandbox: {sbx}\nmetadata: {a.metadata_json}"
        )


@account_app.command("refresh")
def account_refresh(
    name: str | None = typer.Argument(None),
    all_accounts: bool = typer.Option(False, "--all"),
) -> None:
    """Force token refresh and remote quota probe for one or all accounts."""
    from tlmc.accounts.pool import row_to_record
    from tlmc.db.models import Account
    from tlmc.db.session import utcnow

    if not name and not all_accounts:
        typer.echo("specify an account <name> or --all")
        raise typer.Exit(code=1)
    ctx, pool = _ensure_ctx_with_keyring()
    now = utcnow()
    with session_scope(ctx.engine) as s:
        stmt = select(Account) if all_accounts else select(Account).where(Account.name == name)
        recs = [row_to_record(r) for r in s.scalars(stmt)]
    if not recs:
        typer.echo("no matching accounts")
        raise typer.Exit(code=1)
    for rec in recs:
        adapter = pool.adapters[rec.provider]
        home = None
        if rec.provider != "github" and pool.sandboxes is not None:
            home, creds, promoted = pool.sandboxes.prepare(rec, adapter)
            if promoted is not None:
                rec = pool._persist_rotated_creds(rec.id, rec.provider, promoted)
                creds = promoted
        else:
            creds = pool.keyring.decrypt_json(rec.id, rec.provider, rec.encrypted_credentials)
        out = adapter.refresh_if_needed(rec, home, creds, now=now, force=True)
        if out.refreshed:
            rec = pool._persist_rotated_creds(rec.id, rec.provider, out.credentials)
        with session_scope(ctx.engine) as s:
            row = s.get(Account, rec.id)
            row.last_refreshed_at = now
            if out.token_expires_at is not None:
                row.token_expires_at = out.token_expires_at
        readings = pool.get_quota_readings(rec, force=True) or []
        q_str = ", ".join(f"{r.window}={r.remaining:.0%}" for r in readings) or "unavailable"
        typer.echo(f"{rec.name}: refreshed={out.refreshed} {q_str}")


@account_app.command("enable")
def account_enable(name: str) -> None:
    """Re-enable a disabled/cooldown/needs_reauth account."""
    from tlmc.db.models import Account

    ctx = build_context()
    with session_scope(ctx.engine) as s:
        a = s.scalar(select(Account).where(Account.name == name))
        if a is None:
            raise typer.Exit(code=1)
        a.status, a.status_reason, a.cooldown_until, a.consecutive_rate_limits = "active", None, None, 0
    typer.echo(f"enabled {name}")


@account_app.command("disable")
def account_disable(name: str, reason: str = typer.Option("manual disable", "--reason")) -> None:
    """Disable an account so no new leases are issued to it."""
    from tlmc.db.models import Account

    ctx = build_context()
    with session_scope(ctx.engine) as s:
        a = s.scalar(select(Account).where(Account.name == name))
        if a is None:
            raise typer.Exit(code=1)
        a.status, a.status_reason = "disabled", reason
    typer.echo(f"disabled {name}")


@account_app.command("set-limits")
def account_set_limits(
    name: str,
    roles: str | None = typer.Option(None, "--roles"),
    priority: int | None = typer.Option(None, "--priority"),
    max_concurrent: int | None = typer.Option(None, "--max-concurrent"),
    weekly_min: float | None = typer.Option(None, "--weekly-min", help="Pass -1 to clear"),
    five_hour_min: float | None = typer.Option(None, "--five-hour-min", help="Pass -1 to clear"),
    daily_tokens: int | None = typer.Option(None, "--daily-tokens", help="Pass -1 to clear"),
    weekly_tokens: int | None = typer.Option(None, "--weekly-tokens", help="Pass -1 to clear"),
    daily_requests: int | None = typer.Option(None, "--daily-requests", help="Pass -1 to clear"),
) -> None:
    """Update per-account roles, priority, concurrency cap, reserve floors, or local token budgets."""
    from tlmc.db.models import Account

    ctx = build_context()
    with session_scope(ctx.engine) as s:
        a = s.scalar(select(Account).where(Account.name == name))
        if a is None:
            typer.echo(f"account {name!r} not found")
            raise typer.Exit(code=1)
        if roles is not None:
            a.roles = [r.strip() for r in roles.split(",") if r.strip()]
        if priority is not None:
            a.priority = priority
        if max_concurrent is not None:
            a.max_concurrent = max_concurrent
        if weekly_min is not None:
            a.weekly_min = None if weekly_min < 0 else weekly_min
        if five_hour_min is not None:
            a.five_hour_min = None if five_hour_min < 0 else five_hour_min
        if daily_tokens is not None:
            a.daily_token_limit = None if daily_tokens < 0 else daily_tokens
        if weekly_tokens is not None:
            a.weekly_token_limit = None if weekly_tokens < 0 else weekly_tokens
        if daily_requests is not None:
            a.daily_request_limit = None if daily_requests < 0 else daily_requests
    typer.echo(f"updated limits on {name}")


@account_app.command("remove")
def account_remove(
    name: str,
    purge_sandbox: bool = typer.Option(False, "--purge-sandbox"),
    force: bool = typer.Option(False, "--force"),
) -> None:
    """Remove an account from PostgreSQL (and optionally purge its 0700 sandbox)."""
    import shutil

    from tlmc.db.models import Account, AgentRun, QuotaSnapshot, Round, Submission
    from tlmc.paths import accounts_dir

    ctx = build_context()
    with session_scope(ctx.engine) as s:
        a = s.scalar(select(Account).where(Account.name == name))
        if a is None:
            typer.echo(f"account {name!r} not found")
            raise typer.Exit(code=1)
        pinned = s.scalar(select(func.count()).select_from(Task).where(
            Task.prover_account_id == a.id, Task.finished_at.is_(None)
        ))
        if pinned and not force:
            typer.echo(f"refusing to remove {name}: {pinned} unfinished task(s) are pinned to it (use --force or tlmc task rebind-account)")
            raise typer.Exit(code=1)
        for model, attr in ((Task, "prover_account_id"), (Round, "reviewer_account_id"),
                            (AgentRun, "account_id"), (QuotaSnapshot, "account_id"), (Submission, "account_id")):
            for row in s.scalars(select(model).where(getattr(model, attr) == a.id)):
                setattr(row, attr, None)
        aid, prov = a.id, a.provider
        s.delete(a)
    if purge_sandbox and prov != "github":
        shutil.rmtree(accounts_dir() / prov / str(aid), ignore_errors=True)
    typer.echo(f"removed account {name}")


@task_app.command("rebind-account")
def task_rebind_account(
    task_id: str,
    account: str | None = typer.Option(None, "--account", help="Target prover account name"),
    auto: bool = typer.Option(False, "--auto", help="Unpin so next resume picks any healthy prover account"),
) -> None:
    """Rebind a task to a different prover account (clears CLI session ID, preserves workspace files)."""
    import uuid

    from tlmc.db.models import Account
    from tlmc.db.repo import add_event

    if bool(account) == bool(auto):
        typer.echo("specify exactly one of --account <name> or --auto")
        raise typer.Exit(code=1)
    c = build_context()
    with session_scope(c.engine) as s:
        t = s.get(Task, uuid.UUID(task_id))
        if t is None:
            typer.echo(f"task {task_id} not found")
            raise typer.Exit(code=1)
        if auto:
            t.prover_account_id = None
            t.prover_provider = None
            t.prover_model = None
        else:
            acct = s.scalar(select(Account).where(Account.name == account))
            if acct is None:
                typer.echo(f"account {account!r} not found")
                raise typer.Exit(code=1)
            t.prover_account_id = acct.id
            t.prover_provider = acct.provider
        t.prover_session_id = None
        t.zcode_session_id = None
        t.resume_after = None
        add_event(s, "task_account_rebound", {"account": account or "auto"}, task_id=t.id, problem_id=t.problem_id)
    typer.echo(f"task {task_id} rebound to {account or 'auto'}")
```

And update `@app.command("quota")` in `src/tlmc/cli.py` so managed mode shows all accounts plus per-role slot totals while empty-table mode runs the exact v1 output:

```python
@app.command("quota")
def quota() -> None:
    """Show account quotas and healthy role capacity (or v1 GLM/Gemini quota in fallback mode)."""
    from tlmc.accounts.pool import row_to_record
    from tlmc.db.models import Account
    from tlmc.db.session import utcnow
    from tlmc.wiring import build_account_pool, build_quota_gate

    ctx = build_context()
    pool = build_account_pool(ctx)
    if not pool.is_managed_mode():
        gate = build_quota_gate(ctx)
        for provider in ("glm", "gemini"):
            gate.invalidate(provider)
        for role, provider in (("triage", "glm"), ("prover", "glm"), ("reviewer", "gemini")):
            st = gate.check(provider, role=role)
            w_min, h_min = ctx.settings.quota.thresholds_for(role)
            windows = ", ".join(f"{r.window}={r.remaining:.0%} (reset {r.reset_at:%Y-%m-%d %H:%M}Z)" if r.reset_at
                                else f"{r.window}={r.remaining:.0%}" for r in st.readings)
            typer.echo(f"{role} ({provider}, min 5h={h_min:.0%} weekly={w_min:.0%}): "
                       f"{'OK' if st.ok else 'BLOCKED'} {windows} {st.reason or ''}".rstrip())
        return

    now = utcnow()
    with session_scope(ctx.engine) as s:
        recs = [row_to_record(r) for r in s.scalars(select(Account).order_by(Account.priority, Account.name))]
    for a in recs:
        active = pool.leases.active_count(a.id, now.timestamp())
        d_tok, w_tok, _ = pool.leases.get_usage(a.id, now)
        readings = pool.get_quota_readings(a, force=True) if a.status == "active" else []
        windows = ", ".join(
            f"{r.window}={r.remaining:.0%} (reset {r.reset_at:%Y-%m-%d %H:%M}Z)" if r.reset_at else f"{r.window}={r.remaining:.0%}"
            for r in (readings or [])
        ) or "-"
        typer.echo(
            f"[{a.provider}] {a.name} status={a.status} leases={active}/{a.max_concurrent} "
            f"roles={','.join(a.roles)} {windows} day_tokens={d_tok}/{a.daily_token_limit or 'inf'} "
            f"week_tokens={w_tok}/{a.weekly_token_limit or 'inf'}"
        )
    s = ctx.settings
    typer.echo(
        "role healthy slots: "
        f"triage={pool.available_slots('triage', s.triage.chain())} "
        f"prover={pool.available_slots('prover', s.prover.chain())} "
        f"reviewer={pool.available_slots('reviewer', s.reviewer.chain())} "
        f"sync={pool.available_slots('sync')} "
        f"submit={pool.available_slots('submit')}"
    )
```

Update `AGENTS.md` (preserving Chinese style used throughout `AGENTS.md`) to add `account-manager` to `### 进程布局`, `var/accounts/` and `accounts` table to `### 数据位置`, `--agent zcode|agy|codex` to `### 查询历史上下文`, and a concise `### 多账号与额度管理` section:

```markdown
| account-manager | `tlmc run account-manager` | 单实例（Redis 锁 `tlmc:lock:account_manager`）。定期提前刷新即将过期的 OAuth/refresh token、预热各账号远端额度快照、恢复到期的 429/1302 冷却，并隔离失效凭据（`needs_reauth`） |
```

```markdown
### 多账号与额度管理（Account Manager）

设计文档：`docs/superpowers/specs/2026-12-23-account-manager-design.md`。支持 ZCode（`zcode`）、Antigravity（`agy`）、Codex（`codex`）与 GitHub（`github`）四类账号池化、AES-256-GCM 凭据加密（主密钥位于 `SK/sk.json` 的 `account_master_key` 或环境变量 `TLMC_ACCOUNT_MASTER_KEY`）、每账号独立 `0700` 沙箱（`var/accounts/<provider>/<account_id>/home/`）与多维额度路由（当 `tlmc.accounts` 表为空时自动回退至 v1 单账号模式）：

- 导入当前容器已有登录态：`tlmc account import-ambient`
- 沙箱内交互式无头登录新账号：`tlmc account login <zcode|agy|codex|github> --name <slug> [--roles ...]`
- 跨机器加密导入/导出：`tlmc account export-bundle <path>` / `tlmc account import-bundle <path>`
- 查看与运维：`tlmc account list`、`tlmc account show <name>`、`tlmc account refresh --all`、`tlmc account set-limits <name> ...`、`tlmc account enable|disable|remove <name>`、`tlmc task rebind-account <task_id> [--account <name>|--auto]`
```

- [ ] **Step 4: Run full test suite and commit**

Run: `.venv/bin/pytest -v`
Expected: PASS (all unit and CLI tests green).

```bash
git add src/tlmc/accounts/onboarding.py src/tlmc/cli.py AGENTS.md tests/test_accounts_onboarding.py tests/test_accounts_cli.py
git commit -m "feat(cli): add tlmc account management commands, ambient import, bundles, and quota view"
```
