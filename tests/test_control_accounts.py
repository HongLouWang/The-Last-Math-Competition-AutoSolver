import json
import uuid
from datetime import UTC, timedelta
from pathlib import Path
from types import SimpleNamespace

import fakeredis
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool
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
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        execution_options={"schema_translate_map": {"tlmc": None}},
    )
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

    # Setting token/request caps to 0 normalizes to None (unlimited)
    upd_zero = ACTIONS["accounts.set_limits"].handler(
        acct_ctx,
        ACTIONS["accounts.set_limits"].model(
            name="glm-1",
            daily_token_limit=0,
            weekly_token_limit=0,
            daily_request_limit=0,
        ),
        "session-1",
    )
    assert upd_zero["account"]["daily_token_limit"] is None
    assert upd_zero["account"]["weekly_token_limit"] is None
    assert upd_zero["account"]["daily_request_limit"] is None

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


def test_accounts_import_ambient_and_hot_reload_keyring(acct_ctx, tmp_path: Path, monkeypatch):
    home_dir = tmp_path / "home"
    (home_dir / ".zcode" / "v2").mkdir(parents=True)
    (home_dir / ".zcode" / "v2" / "credentials.json").write_text(
        json.dumps({"project-key-location:user123": "enc_secret"}), encoding="utf-8"
    )
    (home_dir / ".gemini" / "antigravity-cli").mkdir(parents=True)
    (home_dir / ".gemini" / "antigravity-cli" / "antigravity-oauth-token-unified").write_text(
        json.dumps({"id_token_email": "alice@example.com", "token": {"access_token": "tok_secret"}}),
        encoding="utf-8",
    )
    (home_dir / ".codex").mkdir(parents=True)
    (home_dir / ".codex" / "auth.json").write_text(
        json.dumps({"auth_mode": "chatgpt", "tokens": {"access_token": "at_secret", "refresh_token": "rt_secret", "account_id": "acc_1"}}),
        encoding="utf-8",
    )

    sk_path = tmp_path / "SK" / "sk.json"
    sk_path.parent.mkdir(parents=True)
    sk_path.write_text(
        json.dumps(
            {
                "pg_url": "postgresql://u:p@127.0.0.1:5432/db",
                "redis_url": "redis://127.0.0.1:6379/0",
                "github_token": "ghp_secret_ambient",
            }
        ),
        encoding="utf-8",
    )

    from tlmc.config import load_secrets
    from tlmc.wiring import build_keyring

    acct_ctx.ambient_home = home_dir
    acct_ctx.secrets_path = sk_path
    acct_ctx.secrets = load_secrets(sk_path)
    assert build_keyring(acct_ctx) is None

    monkeypatch.setattr(
        "tlmc.accounts.adapters.agy.AgyAdapter.probe_quota",
        lambda self, acct, home, creds: [QuotaReading("agy", "5h", 0.88, None)],
    )
    monkeypatch.setattr(
        "tlmc.accounts.adapters.github.GitHubAdapter.probe_quota",
        lambda self, acct, home, creds: [QuotaReading("github", "1h_core", 0.95, None)],
    )

    monkeypatch.setattr(
        "tlmc.accounts.adapters.codex.CodexAdapter.probe_quota",
        lambda self, acct, home, creds: [QuotaReading("codex_sub", "5h", 0.90, None), QuotaReading("codex_sub", "weekly", 0.90, None)],
    )
    res = ACTIONS["accounts.import_ambient"].handler(
        acct_ctx, ACTIONS["accounts.import_ambient"].model(prefix="amb", overwrite=True), "session-1"
    )
    assert res["mode"] == "managed"
    assert res["count"] == 4
    names = {a["name"] for a in res["imported"]}
    assert names == {"amb-zai", "amb-agy", "amb-codex", "amb-github"}

    # Ensure account_master_key was auto-generated and hot-reloaded without process restart
    saved_sk = json.loads(sk_path.read_text(encoding="utf-8"))
    assert saved_sk.get("account_master_key")
    assert build_keyring(acct_ctx) is not None

    dumped = json.dumps(res)
    for secret in ("enc_secret", "tok_secret", "at_secret", "rt_secret", "ghp_secret_ambient"):
        assert secret not in dumped


def test_accounts_create_direct_all_supported_providers_and_validation(acct_ctx, tmp_path: Path, monkeypatch):
    sk_path = tmp_path / "SK" / "sk.json"
    sk_path.parent.mkdir(parents=True)
    sk_path.write_text(
        json.dumps({"pg_url": "postgresql://u:p@127.0.0.1:5432/db", "redis_url": "redis://127.0.0.1:6379/0"}),
        encoding="utf-8",
    )
    acct_ctx.secrets_path = sk_path
    monkeypatch.setattr(
        "tlmc.accounts.adapters.github.GitHubAdapter.probe_quota",
        lambda self, acct, home, creds: [QuotaReading("github", "1h_core", 0.91, None)],
    )

    # Reserved / invalid names rejected with 422
    for bad_name in ("import-ambient", "refresh-all", "login", "bad name!"):
        with pytest.raises(ControlError) as exc:
            ACTIONS["accounts.create"].handler(
                acct_ctx,
                ACTIONS["accounts.create"].model(name=bad_name, provider="openai_compat", api_key="sk-1"),
                "session-1",
            )
        assert exc.value.status == 422

    # Proprietary subscription providers reject API key creation with 422
    for sub_prov in ("agy", "codex_sub", "claude_sub"):
        with pytest.raises(ControlError) as exc_sub:
            ACTIONS["accounts.create"].handler(
                acct_ctx,
                ACTIONS["accounts.create"].model(name=f"bad-{sub_prov}", provider=sub_prov, api_key="k"),
                "session-1",
            )
        assert exc_sub.value.status == 422

    # Create github, claude_sub (oauth_token), minimax, openai_compat
    gh_res = ACTIONS["accounts.create"].handler(
        acct_ctx,
        ACTIONS["accounts.create"].model(
            name="gh-web",
            provider="github",
            api_key="ghp_super_secret",
            github_id="bob",
            fork_repo="bob/tlmc",
        ),
        "session-1",
    )
    assert gh_res["account"]["roles"] == ["sync", "submit"]
    assert gh_res["account"]["metadata"] == {"github_id": "bob", "fork_repo": "bob/tlmc"}

    cc_res = ACTIONS["accounts.create"].handler(
        acct_ctx,
        ACTIONS["accounts.create"].model(
            name="cc-oauth",
            provider="claude_sub",
            oauth_token="claude-oauth-secret",
        ),
        "session-1",
    )
    assert cc_res["account"]["metadata"]["auth_mode"] == "oauth_token"

    mc_res = ACTIONS["accounts.create"].handler(
        acct_ctx,
        ACTIONS["accounts.create"].model(name="mc-api", provider="minimax", api_key="mm-secret"),
        "session-1",
    )
    assert mc_res["account"]["provider"] == "minimax"

    oc_res = ACTIONS["accounts.create"].handler(
        acct_ctx,
        ACTIONS["accounts.create"].model(
            name="oc-api",
            provider="openai_compat",
            api_key="oc-secret",
            base_url="https://api.deepseek.com/v1",
            models=["deepseek-reasoner"],
        ),
        "session-1",
    )
    assert oc_res["account"]["provider"] == "openai_compat"
    assert oc_res["account"]["compatible_agents"] == ["mcode", "opencode", "zcode"]

    # Duplicate without overwrite -> 409 already_exists
    with pytest.raises(ControlError) as exc_dup:
        ACTIONS["accounts.create"].handler(
            acct_ctx,
            ACTIONS["accounts.create"].model(name="oc-api", provider="openai_compat", api_key="sk-new"),
            "session-1",
        )
    assert exc_dup.value.status == 409
    assert exc_dup.value.code == "already_exists"

    # Verify zero secrets leaked in responses or Event log
    with session_scope(acct_ctx.engine) as s:
        ev_dump = json.dumps([e.payload for e in s.scalars(select(Event))])
    all_dump = ev_dump + json.dumps([gh_res, cc_res, mc_res, oc_res])
    for secret in ("ghp_super_secret", "claude-oauth-secret", "mm-secret", "oc-secret"):
        assert secret not in all_dump


def test_accounts_refresh_all_and_fast_snapshot_read(acct_ctx, monkeypatch):
    key_b64 = generate_master_key()
    ring = MasterKeyRing.from_sources(key_b64, None)
    aid1, aid2 = uuid.uuid4(), uuid.uuid4()
    env1, sha1 = ring.encrypt_json(aid1, "github", {"token": "tok1", "github_id": "u1"})
    env2, sha2 = ring.encrypt_json(aid2, "github", {"token": "tok2", "github_id": "u2"})
    with session_scope(acct_ctx.engine) as s:
        s.add(
            Account(
                id=aid1,
                name="gh-ok",
                provider="github",
                roles=["sync"],
                encrypted_credentials=env1,
                credentials_sha256=sha1,
                metadata_json={"github_id": "u1"},
            )
        )
        s.add(
            Account(
                id=aid2,
                name="gh-bad",
                provider="github",
                roles=["sync"],
                encrypted_credentials=env2,
                credentials_sha256=sha2,
                metadata_json={"github_id": "u2"},
            )
        )

    class _MixedGithubAdapter:
        provider = "github"

        def refresh_if_needed(self, account, home, creds, now, lead_s=900, force=False):
            if account.name == "gh-bad":
                raise AuthRevokedError("token revoked")
            return RefreshOutcome(True, {**creds, "r": 1}, now + timedelta(days=5), "u1")

        def probe_quota(self, account, home, creds):
            return [QuotaReading("github", "1h_core", 0.88, None)]

        def infer_expiry(self, creds):
            return None

        def infer_subject(self, creds):
            return creds.get("github_id")

    from tlmc.accounts.pool import AccountPool
    from tlmc.paths import accounts_dir

    pool = AccountPool(
        engine=acct_ctx.engine,
        settings_fn=acct_ctx.settings_fn,
        redis_state=acct_ctx.redis_state,
        keyring=ring,
        adapters={"github": _MixedGithubAdapter()},
        sandboxes_dir=accounts_dir(),
    )
    monkeypatch.setattr("tlmc.control.accounts_ops.build_account_pool", lambda _ctx: pool)

    res = ACTIONS["accounts.refresh_all"].handler(acct_ctx, ACTIONS["accounts.refresh_all"].model(), "session-1")
    assert res["refreshed_count"] == 1
    assert len(res["errors"]) == 1
    assert res["errors"][0]["name"] == "gh-bad"
    ok_acct = next(a for a in res["accounts"] if a["name"] == "gh-ok")
    assert ok_acct["readings"][0]["remaining"] == pytest.approx(0.88)

    # Clear Redis cache and verify accounts.list reads recent QuotaSnapshot without live probe
    acct_ctx.redis_state.r.delete(f"tlmc:cache:quota:acct:{aid1}")
    monkeypatch.setattr(
        _MixedGithubAdapter,
        "probe_quota",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("should use DB snapshot")),
    )
    listed = ACTIONS["accounts.list"].handler(acct_ctx, ACTIONS["accounts.list"].model(), "session-1")
    ok_listed = next(a for a in listed["accounts"] if a["name"] == "gh-ok")
    assert ok_listed["readings"][0]["remaining"] == pytest.approx(0.88)


def test_accounts_login_headless_session_lifecycle(acct_ctx, tmp_path: Path, monkeypatch):
    import sys
    import time

    from tlmc.accounts.login_sessions import LoginSessionManager

    sk_path = tmp_path / "SK" / "sk.json"
    sk_path.parent.mkdir(parents=True)
    sk_path.write_text(
        json.dumps({"pg_url": "postgresql://u:p@127.0.0.1:5432/db", "redis_url": "redis://127.0.0.1:6379/0"}),
        encoding="utf-8",
    )
    acct_ctx.secrets_path = sk_path

    helper_script = tmp_path / "fake_agy_login.py"
    helper_script.write_text(
        """
import json, os, sys
from pathlib import Path

home = Path(os.environ["HOME"])
mode = sys.argv[1]
if mode == "interactive":
    print("Open https://accounts.google.com/o/oauth2/v2/auth?foo=1", flush=True)
    print("Device code: ABCD-1234", flush=True)
    print("Paste authorization code:", flush=True)
    code = sys.stdin.readline().strip()
    if code != "my-secret-auth-code":
        sys.exit(2)
    out = home / ".gemini" / "antigravity-cli" / "antigravity-oauth-token-unified"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"id_token_email": "web@example.com", "token": {"access_token": "acc_1"}}))
    sys.exit(0)
else:
    print("Open https://example.com/slow", flush=True)
    import time
    time.sleep(30)
""",
        encoding="utf-8",
    )

    def _fake_cmd_builder(provider, staging_home, *, region=None, target=None):
        staging_home.mkdir(parents=True, exist_ok=True)
        env = {"HOME": str(staging_home), "PATH": os.environ.get("PATH", "")}
        arg = "interactive" if target != "hang" else "hang"
        return [sys.executable, str(helper_script), arg], env

    import os

    mgr = LoginSessionManager(tmp_path / "staging", cmd_builder=_fake_cmd_builder)
    acct_ctx.login_sessions = mgr
    monkeypatch.setattr(
        "tlmc.accounts.adapters.agy.AgyAdapter.probe_quota",
        lambda self, acct, home, creds: [QuotaReading("agy", "5h", 0.99, None)],
    )

    try:
        started = ACTIONS["accounts.login.start"].handler(
            acct_ctx,
            ACTIONS["accounts.login.start"].model(name="agy-web", provider="agy"),
            "session-1",
        )
        assert started["state"] == "running"
        assert started["auth_url"] == "https://accounts.google.com/o/oauth2/v2/auth?foo=1"
        assert started["user_code"] == "ABCD-1234"
        assert started["awaiting_input"] is True

        polled = ACTIONS["accounts.login.status"].handler(
            acct_ctx,
            ACTIONS["accounts.login.status"].model(session_id=started["session_id"]),
            "session-1",
        )
        assert polled["session_id"] == started["session_id"]

        done = ACTIONS["accounts.login.input"].handler(
            acct_ctx,
            ACTIONS["accounts.login.input"].model(session_id=started["session_id"], text="my-secret-auth-code"),
            "session-1",
        )
        for _ in range(20):
            if done["state"] != "running":
                break
            time.sleep(0.1)
            done = ACTIONS["accounts.login.status"].handler(
                acct_ctx,
                ACTIONS["accounts.login.status"].model(session_id=started["session_id"]),
                "session-1",
            )
        assert done["state"] == "succeeded", done
        assert done["account"]["name"] == "agy-web"
        assert done["account"]["subject"] == "web@example.com"

        # Test cancel path
        hang = ACTIONS["accounts.login.start"].handler(
            acct_ctx,
            ACTIONS["accounts.login.start"].model(name="mm-hang", provider="minimax", target="hang"),
            "session-1",
        )
        cancelled = ACTIONS["accounts.login.cancel"].handler(
            acct_ctx,
            ACTIONS["accounts.login.cancel"].model(session_id=hang["session_id"]),
            "session-1",
        )
        assert cancelled["state"] == "cancelled"

        # Auth code must never be stored in Event log
        with session_scope(acct_ctx.engine) as s:
            assert "my-secret-auth-code" not in json.dumps([e.payload for e in s.scalars(select(Event))])
    finally:
        mgr.shutdown()
