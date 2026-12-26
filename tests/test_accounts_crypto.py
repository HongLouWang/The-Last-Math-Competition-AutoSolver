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
        provider_id="codex_sub",
        auth_method="cli_oauth",
        subject="acct_123",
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
