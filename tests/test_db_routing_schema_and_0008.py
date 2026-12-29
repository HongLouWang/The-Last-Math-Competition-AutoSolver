from __future__ import annotations

import importlib.util
import uuid

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError

from tlmc.accounts.crypto import MasterKeyRing, generate_master_key
from tlmc.accounts.models import CredentialDecryptionError
from tlmc.config import repo_root
from tlmc.db.models import (
    Account,
    AgentProfile,
    AgentRun,
    AgentStep,
    Base,
    GitHubAccount,
    Problem,
    ProfileAccount,
    Provider,
    ProviderModel,
    RoleRoute,
    Round,
    RoutingRevision,
    Submission,
    Task,
)
from tlmc.db.session import session_scope, utcnow
from tlmc.routing.presets import (
    BUILTIN_SUBSCRIPTION_PROVIDERS,
    METERED_PROVIDER_PRESETS,
    seed_builtin_routing,
)


@pytest.fixture
def pg_like_engine():
    eng = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})

    @event.listens_for(eng, "connect")
    def _enable_fk(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(eng)
    return eng


def test_seed_builtin_routing_and_restrict_constraints(pg_like_engine):
    with session_scope(pg_like_engine) as s:
        seed_builtin_routing(s)
        seed_builtin_routing(s)  # idempotent

        providers = {p.id: p for p in s.scalars(select(Provider))}
        assert set(providers) == {"agy", "claude_sub", "codex_sub", "zai_sub", "minimax_sub"}
        assert all(p.kind == "subscription" and p.is_builtin for p in providers.values())

        roles = {r.role: r for r in s.scalars(select(RoleRoute))}
        assert set(roles) == {"triage", "prover", "reviewer", "rework"}
        assert roles["rework"].follow_role == "triage"

    # Profile referenced by RoleRouteStep cannot be deleted (RESTRICT)
    with pytest.raises(IntegrityError):
        with session_scope(pg_like_engine) as s:
            prof = s.get(AgentProfile, "zcode-glm-max")
            assert prof is not None
            s.delete(prof)
            s.flush()

    # Custom provider with an account cannot be deleted (RESTRICT), while AgentRun survives account deletion (SET NULL)
    acct_id = uuid.uuid4()
    with session_scope(pg_like_engine) as s:
        s.add(
            Provider(
                id="deepseek",
                display_name="DeepSeek",
                kind="metered_api",
                is_builtin=False,
                protocol="openai_chat",
                base_url="https://api.deepseek.com/v1",
            )
        )
        s.add(
            ProviderModel(
                provider_id="deepseek",
                model_id="deepseek-reasoner",
                input_per_1m_usd=0.55,
                output_per_1m_usd=2.19,
                cache_hit_per_1m_usd=0.14,
                cache_miss_per_1m_usd=0.55,
                cache_write_30m_per_1m_usd=0.0,
                cache_write_12h_per_1m_usd=0.55,
            )
        )
        s.flush()
        acct = Account(
            id=acct_id,
            name="ds-key-1",
            provider_id="deepseek",
            auth_method="api_key",
            encrypted_credentials="enc",
            credentials_sha256="0" * 64,
            daily_budget_usd=25.0,
        )
        s.add(acct)
        s.flush()
        run = AgentRun(
            account_id=acct_id,
            account_name_snapshot="ds-key-1",
            provider_id="deepseek",
            agent="opencode",
            agent_profile="ds-r1",
            model="deepseek-reasoner",
            role="prover",
            command=["opencode"],
            started_at=utcnow(),
            cache_write_30m_tokens=1000,
            cache_write_12h_tokens=4000,
            cost_usd=0.42,
        )
        s.add(run)
        s.flush()
        run_id = run.id

    with pytest.raises(IntegrityError):
        with session_scope(pg_like_engine) as s:
            s.delete(s.get(Provider, "deepseek"))
            s.flush()

    with session_scope(pg_like_engine) as s:
        s.delete(s.get(Account, acct_id))
        s.flush()
        saved_run = s.get(AgentRun, run_id)
        assert saved_run is not None
        assert saved_run.account_id is None
        assert saved_run.account_name_snapshot == "ds-key-1"
        assert saved_run.cost_usd == pytest.approx(0.42)


def test_task_affinity_round_step_submission_and_github_account(pg_like_engine):
    acct_id = uuid.uuid4()
    gh_id = uuid.uuid4()
    task_id = uuid.uuid4()

    with session_scope(pg_like_engine) as s:
        seed_builtin_routing(s)
        acct = Account(
            id=acct_id,
            name="zai-main",
            provider_id="zai_sub",
            auth_method="cli_oauth",
            region="global",
            encrypted_credentials="enc",
            credentials_sha256="1" * 64,
        )
        s.add(acct)
        s.add(ProfileAccount(profile_name="zcode-glm-max", account_id=acct_id))
        gh = GitHubAccount(
            id=gh_id,
            name="gh-main",
            github_id="alice",
            fork_repo="alice/The-Last-Math-Competition",
            can_sync=True,
            can_submit=True,
            encrypted_token="enc-gh",
            token_sha256="2" * 64,
        )
        s.add(gh)
        s.add(
            Problem(
                id="TLMC-0001",
                statement_md="Prove 1+1=2.",
                statement_sha256="3" * 64,
                last_synced_at=utcnow(),
            )
        )
        s.flush()

        task = Task(
            id=task_id,
            problem_id="TLMC-0001",
            state="PROVING",
            affinity_account_id=acct_id,
            affinity_provider_id="zai_sub",
            affinity_coding_agent="zcode",
            affinity_session_id="sess-1",
            pinned_profile_name="zcode-glm-max",
            pinned_account_id=acct_id,
            last_prover_provider_id="zai_sub",
            last_prover_coding_agent="zcode",
            last_prover_model="GLM-5.4",
        )
        s.add(task)
        s.flush()

        rnd = Round(
            task_id=task_id,
            n=1,
            reviewer_account_id=acct_id,
            reviewer_account_name_snapshot="zai-main",
        )
        s.add(rnd)
        run = AgentRun(
            task_id=task_id,
            round_n=1,
            account_id=acct_id,
            account_name_snapshot="zai-main",
            provider_id="zai_sub",
            agent="zcode",
            role="prover",
            command=["zcode"],
            started_at=utcnow(),
        )
        s.add(run)
        s.flush()
        step = AgentStep(
            agent_run_id=run.id,
            step_idx=0,
            kind="assistant",
            content="proof step",
            cache_write_30m_tokens=100,
            cache_write_12h_tokens=200,
        )
        s.add(step)
        sub = Submission(
            task_id=task_id,
            problem_id="TLMC-0001",
            github_account_id=gh_id,
            github_account_name_snapshot="gh-main",
            branch="solve/TLMC-0001",
            submission_dir="submissions/TLMC-0001",
        )
        s.add(sub)
        s.add(
            RoutingRevision(
                actor="test",
                action="seed",
                reason="initial",
                diff={},
                snapshot={},
            )
        )
        s.flush()
        sub_id = sub.id

    # Deleting GitHubAccount sets Submission.github_account_id to NULL while keeping snapshot
    with session_scope(pg_like_engine) as s:
        s.delete(s.get(GitHubAccount, gh_id))
        s.flush()
        saved_sub = s.get(Submission, sub_id)
        assert saved_sub is not None
        assert saved_sub.github_account_id is None
        assert saved_sub.github_account_name_snapshot == "gh-main"


def test_keyring_decrypts_legacy_provider_aad_after_zai_sub_migration():
    ring = MasterKeyRing.from_sources(None, generate_master_key(), None)
    aid = uuid.uuid4()
    for old_prov, new_prov in (
        ("zcode", "zai_sub"),
        ("zai", "zai_sub"),
        ("mcode", "minimax_sub"),
        ("minimax", "minimax_sub"),
        ("codex", "codex_sub"),
        ("claudecode", "claude_sub"),
        ("openai_compat", "deepseek"),
        ("anthropic_compat", "anthropic"),
        ("gemini_api", "gemini"),
    ):
        env, _ = ring.encrypt_json(aid, old_prov, {"api_key": f"secret-{old_prov}"})
        decrypted = ring.decrypt_json(aid, new_prov, env)
        assert decrypted == {"api_key": f"secret-{old_prov}"}

    # Unrelated built-in provider still fails authentication
    env_agy, _ = ring.encrypt_json(aid, "agy", {"token": "secret"})
    with pytest.raises(CredentialDecryptionError):
        ring.decrypt_json(aid, "zai_sub", env_agy)


def test_presets_and_migration_0008_module_loads():
    assert {p["id"] for p in BUILTIN_SUBSCRIPTION_PROVIDERS} == {
        "agy",
        "claude_sub",
        "codex_sub",
        "zai_sub",
        "minimax_sub",
    }
    assert {p["id"] for p in METERED_PROVIDER_PRESETS} == {
        "deepseek",
        "openrouter",
        "zai_api_global",
        "zai_api_cn",
        "minimax_api_global",
        "minimax_api_cn",
        "openai",
        "anthropic",
        "gemini",
    }

    mig_path = repo_root() / "migrations" / "versions" / "0008_unified_ai_routing.py"
    assert mig_path.is_file()
    spec = importlib.util.spec_from_file_location("mig0008", mig_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.revision == "0008"
    assert mod.down_revision == "0007"
    assert callable(mod.upgrade) and callable(mod.downgrade)


def test_fresh_db_sequential_migrations_0001_to_0008():
    """Simulate fresh DB upgrade 0001 -> 0008 where 0001 creates the latest ORM schema."""
    import sqlalchemy as sa
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    eng = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})

    @event.listens_for(eng, "connect")
    def _enable_fk(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    versions_dir = repo_root() / "migrations" / "versions"
    migration_files = sorted(versions_dir.glob("000*.py"))
    assert [p.name[:4] for p in migration_files] == [
        "0001",
        "0002",
        "0003",
        "0004",
        "0005",
        "0006",
        "0007",
        "0008",
        "0009",
    ]

    with eng.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            for idx, path in enumerate(migration_files):
                spec = importlib.util.spec_from_file_location(f"mig_seq_{idx}", path)
                assert spec is not None and spec.loader is not None
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                mod.upgrade()

        insp = sa.inspect(conn)
        acct_cols = {c["name"] for c in insp.get_columns("accounts")}
        task_cols = {c["name"] for c in insp.get_columns("tasks")}
        sub_cols = {c["name"] for c in insp.get_columns("submissions")}
        run_cols = {c["name"] for c in insp.get_columns("agent_runs")}

        # 0002 and 0005 must NOT re-add legacy columns when provider_id is already present
        assert "provider_id" in acct_cols
        assert "provider" not in acct_cols
        assert "prover_account_id" not in task_cols
        assert "prover_provider" not in task_cols
        assert "affinity_account_id" in task_cols
        assert "account_id" not in sub_cols
        assert "github_account_id" in sub_cols
        assert "account_provider" not in run_cols
        assert "provider_id" in run_cols
        assert {"llm_calls", "tool_calls"} <= run_cols

    # Built-in routing rows should be seeded by 0008
    with session_scope(eng) as s:
        providers = {p.id for p in s.scalars(select(Provider))}
        assert {"agy", "claude_sub", "codex_sub", "zai_sub", "minimax_sub"}.issubset(providers)
        roles = {r.role for r in s.scalars(select(RoleRoute))}
        assert roles == {"triage", "prover", "reviewer", "rework"}
    eng.dispose()
