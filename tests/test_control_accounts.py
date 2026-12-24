import json
import uuid
from datetime import UTC, timedelta
from pathlib import Path
from types import SimpleNamespace

import fakeredis
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.schema import CreateIndex, CreateTable

from tlmc.accounts.crypto import MasterKeyRing, generate_master_key
from tlmc.accounts.models import AuthRevokedError, RefreshOutcome
from tlmc.config import load_settings, repo_root
from tlmc.control import register_all
from tlmc.control.registry import ACTIONS, ControlError
from tlmc.db.models import (
    Account,
    AgentRun,
    Base,
    Event,
    Problem,
    QuotaSnapshot,
    Round,
    Submission,
    Task,
)
from tlmc.db.session import session_scope, utcnow
from tlmc.quota.base import QuotaReading
from tlmc.redis_state import RedisState
from tlmc.states import LocalStatus, TaskState

_TEST_TABLES = [t for t in Base.metadata.sorted_tables if t.name != "agent_steps"]


@pytest.fixture
def acct_ctx(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TLMC_VAR_DIR", str(tmp_path / "var"))
    register_all()
    engine = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})
    with engine.begin() as conn:
        for table in _TEST_TABLES:
            ddl = (
                str(CreateTable(table).compile(engine))
                .replace("::jsonb", "")
                .replace("tlmc.", "")
                .replace("id BIGINT NOT NULL", "id INTEGER NOT NULL")
            )
            conn.exec_driver_sql(ddl)
            for idx in table.indexes:
                idx_ddl = str(CreateIndex(idx).compile(engine)).replace("tlmc.", "")
                conn.exec_driver_sql(idx_ddl)
    r = fakeredis.FakeRedis()
    rs = RedisState(r)
    settings = load_settings(repo_root() / "config.example.json")
    return SimpleNamespace(
        engine=engine,
        redis_state=rs,
        settings=settings,
        settings_fn=lambda: settings,
        secrets=None,
    )


def _seed_account(
    engine,
    *,
    name: str = "glm-1",
    provider: str = "zcode",
    status: str = "active",
    roles: list[str] | None = None,
    priority: int = 10,
    encrypted_credentials: str = "v1:default:nonce:secret_blob_never_expose",
    metadata_json: dict | None = None,
) -> uuid.UUID:
    aid = uuid.uuid4()
    with session_scope(engine) as s:
        s.add(
            Account(
                id=aid,
                name=name,
                provider=provider,
                subject="user@example.com",
                roles=roles if roles is not None else ["prover"],
                priority=priority,
                status=status,
                max_concurrent=2,
                weekly_min=0.1,
                five_hour_min=0.2,
                daily_token_limit=50000,
                weekly_token_limit=200000,
                daily_request_limit=100,
                encrypted_credentials=encrypted_credentials,
                credentials_sha256="0" * 64,
                credentials_version=3,
                metadata_json=(
                    metadata_json
                    if metadata_json is not None
                    else {
                        "auth_mode": "oauth",
                        "github_id": "alice",
                        "fork_repo": "alice/tlmc",
                        "has_zai_api_key": True,
                        "raw_internal_secret": "must_be_filtered",
                        "ambient_home": "/home/alice/.zcode",
                    }
                ),
            )
        )
    return aid


def test_accounts_list_single_account_fallback_when_empty(acct_ctx):
    res = ACTIONS["accounts.list"].handler(acct_ctx, ACTIONS["accounts.list"].model(), "session-1")
    assert res == {"mode": "single_account", "accounts": []}


def test_accounts_list_filters_and_zero_secret_without_keyring(acct_ctx):
    aid1 = _seed_account(acct_ctx.engine, name="glm-1", provider="zcode", status="active", roles=["prover"])
    _seed_account(acct_ctx.engine, name="codex-1", provider="codex", status="disabled", roles=["reviewer"])
    now = utcnow()
    acct_ctx.redis_state.r.hset(
        f"tlmc:acct:usage:{aid1}:day:{now.astimezone(UTC):%Y-%m-%d}",
        mapping={"tokens": 1234, "requests": 7},
    )
    iso = now.astimezone(UTC).isocalendar()
    acct_ctx.redis_state.r.hset(
        f"tlmc:acct:usage:{aid1}:week:{iso.year}-W{iso.week:02d}",
        mapping={"tokens": 5678},
    )

    res_all = ACTIONS["accounts.list"].handler(acct_ctx, ACTIONS["accounts.list"].model(), "session-1")
    assert res_all["mode"] == "managed"
    assert len(res_all["accounts"]) == 2
    dumped = json.dumps(res_all)
    for forbidden in (
        "secret_blob_never_expose",
        "must_be_filtered",
        "ambient_home",
        "encrypted_credentials",
        "credentials_sha256",
        "credentials_version",
        "metadata_json",
    ):
        assert forbidden not in dumped

    glm = next(a for a in res_all["accounts"] if a["name"] == "glm-1")
    assert glm["day_tokens"] == 1234
    assert glm["week_tokens"] == 5678
    assert glm["day_requests"] == 7
    assert glm["daily_request_limit"] == 100
    assert glm["metadata"] == {
        "auth_mode": "oauth",
        "github_id": "alice",
        "fork_repo": "alice/tlmc",
        "has_zai_api_key": True,
    }

    by_prov = ACTIONS["accounts.list"].handler(
        acct_ctx, ACTIONS["accounts.list"].model(provider="codex"), "session-1"
    )
    assert [a["name"] for a in by_prov["accounts"]] == ["codex-1"]

    by_role = ACTIONS["accounts.list"].handler(
        acct_ctx, ACTIONS["accounts.list"].model(role="prover"), "session-1"
    )
    assert [a["name"] for a in by_role["accounts"]] == ["glm-1"]

    by_status = ACTIONS["accounts.list"].handler(
        acct_ctx, ACTIONS["accounts.list"].model(status="disabled"), "session-1"
    )
    assert [a["name"] for a in by_status["accounts"]] == ["codex-1"]


def test_accounts_get_enable_disable_set_limits(acct_ctx):
    aid = _seed_account(acct_ctx.engine, name="glm-1", status="cooldown")
    now = utcnow()
    with session_scope(acct_ctx.engine) as s:
        s.add(QuotaSnapshot(account_id=aid, provider="zcode", window="5h", remaining_fraction=0.75, taken_at=now))
        s.add(Event(type="account_cooldown", payload={"account": "glm-1"}))
        s.add(Event(type="other_event", payload={"account": "someone-else"}))

    with pytest.raises(ControlError) as exc404:
        ACTIONS["accounts.get"].handler(acct_ctx, ACTIONS["accounts.get"].model(name="missing"), "session-1")
    assert exc404.value.status == 404
    assert exc404.value.code == "not_found"

    res_get = ACTIONS["accounts.get"].handler(
        acct_ctx, ACTIONS["accounts.get"].model(name="glm-1", snapshots_limit=10), "session-1"
    )
    assert res_get["account"]["name"] == "glm-1"
    assert res_get["account"]["day_requests"] == 0
    assert res_get["account"]["daily_request_limit"] == 100
    assert len(res_get["snapshots"]) == 1
    assert res_get["snapshots"][0]["window"] == "5h"
    assert res_get["snapshots"][0]["remaining_fraction"] == 0.75
    assert res_get["pinned_tasks"] == 0
    assert len(res_get["recent_events"]) == 1
    assert res_get["recent_events"][0]["type"] == "account_cooldown"
    assert "secret_blob_never_expose" not in json.dumps(res_get)

    dis = ACTIONS["accounts.disable"].handler(
        acct_ctx, ACTIONS["accounts.disable"].model(name="glm-1", reason="maintenance"), "session-1"
    )
    assert dis["account"]["status"] == "disabled"
    assert dis["account"]["status_reason"] == "maintenance"

    ena = ACTIONS["accounts.enable"].handler(acct_ctx, ACTIONS["accounts.enable"].model(name="glm-1"), "session-1")
    assert ena["account"]["status"] == "active"
    assert ena["account"]["status_reason"] is None
    assert ena["account"]["cooldown_until"] is None
    assert ena["account"]["consecutive_rate_limits"] == 0

    # Omitting nullable fields preserves them; explicit null clears them
    upd = ACTIONS["accounts.set_limits"].handler(
        acct_ctx,
        ACTIONS["accounts.set_limits"].model(
            name="glm-1",
            priority=5,
            max_concurrent=4,
            daily_token_limit=100000,
            weekly_min=None,
            daily_request_limit=None,
        ),
        "session-1",
    )
    assert upd["account"]["priority"] == 5
    assert upd["account"]["max_concurrent"] == 4
    assert upd["account"]["daily_token_limit"] == 100000
    assert upd["account"]["weekly_min"] is None
    assert upd["account"]["daily_request_limit"] is None
    assert upd["account"]["five_hour_min"] == 0.2
    assert upd["account"]["weekly_token_limit"] == 200000

    with session_scope(acct_ctx.engine) as s:
        ev_types = [e.type for e in s.scalars(select(Event).order_by(Event.id))]
    assert "ctl_accounts_disable" in ev_types
    assert "ctl_accounts_enable" in ev_types
    assert "ctl_accounts_set_limits" in ev_types


def test_accounts_refresh_requires_keyring_and_updates_when_present(acct_ctx, monkeypatch):
    _seed_account(acct_ctx.engine, name="gh-1", provider="github", roles=["sync", "submit"])

    with pytest.raises(ControlError) as exc:
        ACTIONS["accounts.refresh"].handler(acct_ctx, ACTIONS["accounts.refresh"].model(name="gh-1"), "session-1")
    assert exc.value.status == 409
    assert exc.value.code == "no_keyring"

    # Now configure a keyring and fake adapter refresh/probe
    key_b64 = generate_master_key()
    monkeypatch.setenv("TLMC_ACCOUNT_MASTER_KEY", key_b64)
    ring = MasterKeyRing.from_sources(key_b64, None)
    aid = uuid.uuid4()
    env, sha = ring.encrypt_json(aid, "github", {"token": "ghp_secret", "github_id": "bob"})
    with session_scope(acct_ctx.engine) as s:
        s.add(
            Account(
                id=aid,
                name="gh-real",
                provider="github",
                roles=["sync"],
                encrypted_credentials=env,
                credentials_sha256=sha,
                metadata_json={"github_id": "bob"},
            )
        )

    class _FakeGithubAdapter:
        provider = "github"

        def refresh_if_needed(self, account, home, creds, now, lead_s=900, force=False):
            new_exp = now + timedelta(days=7)
            return RefreshOutcome(
                refreshed=True,
                credentials={**creds, "rotated": True},
                token_expires_at=new_exp,
            )

        def probe_quota(self, account, home, creds):
            return [QuotaReading(provider="github", window="core", remaining=0.92, reset_at=None)]

        def infer_expiry(self, creds):
            return None

        def infer_subject(self, creds):
            return "bob"

    from tlmc.accounts.pool import AccountPool
    from tlmc.paths import accounts_dir

    pool = AccountPool(
        engine=acct_ctx.engine,
        settings_fn=acct_ctx.settings_fn,
        redis_state=acct_ctx.redis_state,
        keyring=ring,
        adapters={"github": _FakeGithubAdapter()},
        sandboxes_dir=accounts_dir(),
    )
    monkeypatch.setattr("tlmc.control.accounts_ops.build_account_pool", lambda _ctx: pool)

    res = ACTIONS["accounts.refresh"].handler(acct_ctx, ACTIONS["accounts.refresh"].model(name="gh-real"), "session-1")
    assert res["refreshed"] is True
    assert res["account"]["name"] == "gh-real"
    assert res["readings"][0]["remaining"] == pytest.approx(0.92)
    assert "ghp_secret" not in json.dumps(res)

    with session_scope(acct_ctx.engine) as s:
        ev_types = [e.type for e in s.scalars(select(Event))]
    assert "ctl_accounts_refresh" in ev_types


def test_accounts_remove_respects_pinned_tasks_and_nulls_fks(acct_ctx):
    aid = _seed_account(acct_ctx.engine, name="glm-1", provider="zcode")
    from tlmc.paths import accounts_dir

    sbx_dir = accounts_dir() / "zcode" / str(aid)
    (sbx_dir / "home").mkdir(parents=True, exist_ok=True)
    (sbx_dir / "home" / "dummy.txt").write_text("x", encoding="utf-8")

    tid = uuid.uuid4()
    with session_scope(acct_ctx.engine) as s:
        s.add(
            Problem(
                id="00000000001",
                statement_md="x",
                statement_sha256="a" * 64,
                local_status=LocalStatus.in_progress,
                last_synced_at=utcnow(),
            )
        )
        t = Task(id=tid, problem_id="00000000001", state=TaskState.PROVING, prover_account_id=aid)
        s.add(t)
        s.add(Round(task_id=tid, n=1, reviewer_account_id=aid))
        s.add(AgentRun(task_id=tid, account_id=aid, agent="zcode", role="prover", command=[], started_at=utcnow()))
        s.add(QuotaSnapshot(account_id=aid, provider="zcode", window="5h", remaining_fraction=0.5))
        s.add(Submission(task_id=tid, problem_id="00000000001", account_id=aid, branch="b1", submission_dir="d1"))

    with pytest.raises(ControlError) as exc:
        ACTIONS["accounts.remove"].handler(acct_ctx, ACTIONS["accounts.remove"].model(name="glm-1"), "session-1")
    assert exc.value.status == 409
    assert exc.value.code == "pinned_tasks"
    assert sbx_dir.exists()

    rem = ACTIONS["accounts.remove"].handler(
        acct_ctx,
        ACTIONS["accounts.remove"].model(name="glm-1", force=True, purge_sandbox=True),
        "session-1",
    )
    assert rem["removed"] == "glm-1"
    assert rem["sandbox_purged"] is True
    assert not sbx_dir.exists()

    with session_scope(acct_ctx.engine) as s:
        assert s.scalar(select(Account).where(Account.name == "glm-1")) is None
        assert s.get(Task, tid).prover_account_id is None
        assert s.scalar(select(Round).where(Round.task_id == tid)).reviewer_account_id is None
        assert s.scalar(select(AgentRun).where(AgentRun.task_id == tid)).account_id is None
        assert s.scalar(select(QuotaSnapshot)).account_id is None
        assert s.scalar(select(Submission).where(Submission.task_id == tid)).account_id is None
        assert any(e.type == "ctl_accounts_remove" for e in s.scalars(select(Event)))


def test_accounts_action_kinds_and_edge_cases(acct_ctx, monkeypatch):
    expected_reads = {"accounts.list", "accounts.get"}
    expected_writes = {
        "accounts.enable",
        "accounts.disable",
        "accounts.refresh",
        "accounts.set_limits",
        "accounts.remove",
    }
    for name in expected_reads:
        assert ACTIONS[name].kind == "read"
    for name in expected_writes:
        assert ACTIONS[name].kind == "write"

    # Managed mode preserved even when filter matches nothing
    _seed_account(acct_ctx.engine, name="glm-1", provider="zcode", status="active")
    empty_filtered = ACTIONS["accounts.list"].handler(
        acct_ctx, ACTIONS["accounts.list"].model(provider="agy"), "session-1"
    )
    assert empty_filtered == {"mode": "managed", "accounts": []}

    # 404 on missing account across write actions
    for act_name, kwargs in (
        ("accounts.enable", {"name": "missing"}),
        ("accounts.disable", {"name": "missing"}),
        ("accounts.set_limits", {"name": "missing", "priority": 1}),
        ("accounts.remove", {"name": "missing"}),
    ):
        with pytest.raises(ControlError) as exc404:
            ACTIONS[act_name].handler(acct_ctx, ACTIONS[act_name].model(**kwargs), "session-1")
        assert exc404.value.status == 404
        assert exc404.value.code == "not_found"

    # Explicit null on non-nullable fields rejected with 422
    for field_kwargs in (
        {"roles": None},
        {"priority": None},
        {"max_concurrent": None},
    ):
        with pytest.raises(ControlError) as exc422:
            ACTIONS["accounts.set_limits"].handler(
                acct_ctx, ACTIONS["accounts.set_limits"].model(name="glm-1", **field_kwargs), "session-1"
            )
        assert exc422.value.status == 422
        assert exc422.value.code == "invalid_body"

    # AuthRevokedError during refresh marks needs_reauth and raises 409 auth_revoked
    key_b64 = generate_master_key()
    ring = MasterKeyRing.from_sources(key_b64, None)
    aid = uuid.uuid4()
    env, sha = ring.encrypt_json(aid, "github", {"token": "revoked"})
    with session_scope(acct_ctx.engine) as s:
        s.add(
            Account(
                id=aid,
                name="gh-revoked",
                provider="github",
                roles=["sync"],
                encrypted_credentials=env,
                credentials_sha256=sha,
            )
        )

    class _RevokedAdapter:
        provider = "github"

        def refresh_if_needed(self, account, home, creds, now, lead_s=900, force=False):
            raise AuthRevokedError("401 bad credentials")

    from tlmc.accounts.pool import AccountPool
    from tlmc.paths import accounts_dir

    pool = AccountPool(
        engine=acct_ctx.engine,
        settings_fn=acct_ctx.settings_fn,
        redis_state=acct_ctx.redis_state,
        keyring=ring,
        adapters={"github": _RevokedAdapter()},
        sandboxes_dir=accounts_dir(),
    )
    monkeypatch.setattr("tlmc.control.accounts_ops.build_account_pool", lambda _ctx: pool)
    with pytest.raises(ControlError) as exc_rev:
        ACTIONS["accounts.refresh"].handler(
            acct_ctx, ACTIONS["accounts.refresh"].model(name="gh-revoked"), "session-1"
        )
    assert exc_rev.value.status == 409
    assert exc_rev.value.code == "auth_revoked"
    with session_scope(acct_ctx.engine) as s:
        row = s.scalar(select(Account).where(Account.name == "gh-revoked"))
        assert row.status == "needs_reauth"
