from datetime import UTC, datetime, timedelta
from pathlib import Path

import fakeredis
import pytest

from tlmc.accounts.crypto import MasterKeyRing, generate_master_key
from tlmc.accounts.models import AccountRecord, RefreshOutcome
from tlmc.accounts.pool import AccountPool
from tlmc.agents.base import FailureKind
from tlmc.config import load_settings, repo_root
from tlmc.db.models import Account
from tlmc.db.session import session_scope
from tlmc.quota.base import QuotaReading
from tlmc.redis_state import RedisState
from tlmc.routing.cache import RoutingSnapshotCache
from tlmc.routing.presets import seed_builtin_routing

pytestmark = pytest.mark.integration


class FakeAdapter:
    def __init__(self, provider: str, remaining: float = 0.8):
        self.provider = provider
        self.remaining = remaining

    def compatible_coding_agents(self, creds: dict, metadata: dict | None = None) -> set[str]:
        return {"zai_sub": {"zcode"}, "codex_sub": {"codex"}}.get(self.provider, set())

    def watched_files(self, home: Path) -> dict[str, Path]:
        return {}

    def materialize(self, home: Path, creds: dict) -> dict[str, Path]:
        return {}

    def extract_from_sandbox(self, home: Path, prior_creds: dict) -> dict | None:
        return None

    def build_env(self, home: Path | None, creds: dict, base_env: dict[str, str], coding_agent=None) -> dict[str, str]:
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
    settings = load_settings(repo_root() / "config.example.json")
    with session_scope(engine) as s:
        seed_builtin_routing(s)
    cache = RoutingSnapshotCache(engine, rs)
    pool = AccountPool(
        engine,
        lambda: settings,
        rs,
        ring,
        tmp_path / "sandboxes",
        routing_cache=cache,
        adapter_resolver=lambda psnap: FakeAdapter(psnap.id),
    )

    assert pool.has_agent_accounts() is False

    with session_scope(engine) as s:
        a1 = Account(
            name="z1",
            provider_id="zai_sub",
            auth_method="cli_oauth",
            priority=10,
            max_concurrent=1,
            encrypted_credentials="",
            credentials_sha256="",
        )
        a2 = Account(
            name="z2",
            provider_id="zai_sub",
            auth_method="cli_oauth",
            priority=20,
            max_concurrent=1,
            encrypted_credentials="",
            credentials_sha256="",
        )
        s.add_all([a1, a2])
        s.flush()
        for a in (a1, a2):
            env, sha = ring.encrypt_json(a.id, a.provider_id, {"credentials_json": {}})
            a.encrypted_credentials, a.credentials_sha256 = env, sha
        a1_id, a2_id = a1.id, a2.id

    assert pool.has_agent_accounts() is True
    assert pool.available_slots("prover") == 2

    lease1, reason, _ = pool.acquire_agent("prover")
    assert lease1 is not None and lease1.account.id in {a1_id, a2_id} and reason is None
    other_id = a2_id if lease1.account.id == a1_id else a1_id

    pool.release_agent(lease1, failure=FailureKind.rate_limit, failure_code="1302", tokens_used=120)

    lease2, _, _ = pool.acquire_agent("prover")
    assert lease2 is not None and lease2.account.id == other_id
    pool.release_agent(lease2, tokens_used=500)
