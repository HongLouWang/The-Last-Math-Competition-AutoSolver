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
    env, sha = ring.encrypt_json(aid, "codex_sub", creds)
    return AccountRecord(
        id=aid, name="codex-1", provider_id="codex_sub", auth_method="cli_oauth", region=None,
        subject="u1", priority=100, status="active", status_reason=None, cooldown_until=None,
        consecutive_rate_limits=0, max_concurrent=2, weekly_min=None, five_hour_min=None,
        daily_token_limit=None, weekly_token_limit=None, daily_budget_usd=None, weekly_budget_usd=None,
        daily_request_limit=None, encrypted_credentials=env, credentials_sha256=sha,
        credentials_version=version, token_expires_at=None, last_refreshed_at=None,
        last_quota_at=None, last_used_at=None,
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
    assert ring.decrypt_json(aid, "codex_sub", new_env) == new_creds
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
