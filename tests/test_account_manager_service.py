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
    settings = load_settings(repo_root() / "config.example.json")
    adapters = {
        "codex_sub": ScriptedAdapter("codex_sub", mode="refresh"),
        "agy": ScriptedAdapter("agy", mode="revoked"),
    }
    pool = AccountPool(engine, lambda: settings, rs, ring, adapters, tmp_path / "sbx", clock=lambda: now)

    with session_scope(engine) as s:
        a_cool = Account(name="codex-cool", provider="codex_sub", roles=["prover"], status="cooldown",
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
        assert ring.decrypt_json(c.id, "codex_sub", c.encrypted_credentials)["gen"] == 2
        r = s.get(Account, rev_id)
        assert r.status == "needs_reauth"
        assert s.query(QuotaSnapshot).filter_by(account_id=cool_id).count() == 2
