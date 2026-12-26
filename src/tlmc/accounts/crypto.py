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
    return f"{account_id}:{provider}".encode()


LEGACY_AAD_PROVIDERS: dict[str, tuple[str, ...]] = {
    "zai_sub": ("zai", "zcode"),
    "zai": ("zcode",),
    "minimax_sub": ("minimax", "mcode"),
    "minimax": ("mcode",),
    "codex_sub": ("codex",),
    "claude_sub": ("claudecode",),
    "openai_compat": ("opencode",),
    "anthropic_compat": (),
    "gemini_api": (),
    "agy": (),
    "github": (),
}

_CUSTOM_PROVIDER_LEGACY_AAD_FALLBACKS: tuple[str, ...] = (
    "openai_compat",
    "anthropic_compat",
    "gemini_api",
    "opencode",
    "zai_sub",
    "zai",
    "zcode",
    "minimax_sub",
    "minimax",
    "mcode",
)


def _aad_candidates(provider: str) -> tuple[str, ...]:
    """Return ordered AAD provider tags to try when decrypting an account envelope."""
    if provider in LEGACY_AAD_PROVIDERS:
        fallbacks = LEGACY_AAD_PROVIDERS[provider]
    else:
        fallbacks = _CUSTOM_PROVIDER_LEGACY_AAD_FALLBACKS
    seen: list[str] = [provider]
    for candidate in fallbacks:
        if candidate not in seen:
            seen.append(candidate)
    return tuple(seen)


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
            cipher = AESGCM(key)
            pt: bytes | None = None
            last_exc: Exception | None = None
            for aad_provider in _aad_candidates(provider):
                try:
                    pt = cipher.decrypt(nonce, ct, _aad(account_id, aad_provider))
                    break
                except InvalidTag as exc:
                    last_exc = exc
            if pt is None:
                raise last_exc or InvalidTag()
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
