"""Unit tests for unified AccountPool, Soft Session Affinity, 3-tier review independence, and GitHubAccountPool."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta
from pathlib import Path

import fakeredis
import pytest
from sqlalchemy import create_engine, event, select

from tlmc.accounts.crypto import MasterKeyRing, generate_master_key
from tlmc.accounts.models import BundleAccountEntry
from tlmc.accounts.onboarding import discover_ambient_entries, upsert_account_entry
from tlmc.accounts.pool import AccountPool
from tlmc.config import Settings
from tlmc.db.models import AgentRun, Base, Round, Submission, Task
from tlmc.db.session import session_scope, utcnow
from tlmc.github_pool import GitHubAccountPool
from tlmc.quota.base import QuotaReading
from tlmc.redis_state import RedisState
from tlmc.routing.cache import RoutingSnapshotCache
from tlmc.routing.presets import seed_builtin_routing
from tlmc.routing.repo import RoutingRepository
from tlmc.states import TaskState
from tlmc.submitter import PrSubmitter
from tlmc.sync.run import run_sync


@pytest.fixture
def pool_env(tmp_path: Path):
    eng = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})

    @event.listens_for(eng, "connect")
    def _fk(c, _):
        c.cursor().execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(eng)
    with session_scope(eng) as s:
        seed_builtin_routing(s)
    rs = RedisState(fakeredis.FakeRedis())
    ring = MasterKeyRing.from_sources(None, generate_master_key(), None)
    cache = RoutingSnapshotCache(eng, rs)
    repo = RoutingRepository(eng, cache)
    settings = Settings(
        max_parallel=4,
        dry_run=True,
        upstream_repo="RSI-Labs/The-Last-Math-Competition",
        lean={"toolchain": "leanprover/lean4:v4.37.1", "mathlib_tag": "v4.37.1", "build_semaphore": 2},
    )
    pool = AccountPool(eng, lambda: settings, rs, ring, tmp_path / "sandboxes", routing_cache=cache)
    gh_pool = GitHubAccountPool(eng, rs, ring, routing_cache=cache)
    return eng, rs, ring, repo, pool, gh_pool


def test_soft_affinity_reuses_healthy_account_and_fails_over_when_budget_exhausted(pool_env):
    eng, _rs, ring, repo, pool, _gh = pool_env
    repo.create_provider("deepseek", "DeepSeek", "openai_chat", "https://api.deepseek.com/v1", actor="test")
    repo.upsert_model("deepseek", "deepseek-reasoner", input_per_1m_usd=1.0, output_per_1m_usd=2.0, actor="test")
    repo.upsert_profile("ds-r1", "opencode", "deepseek", "deepseek-reasoner", "high", [], actor="test")
    repo.update_role_route("prover", steps=["ds-r1"], actor="test")

    a1 = upsert_account_entry(
        eng,
        pool.rs,
        ring,
        pool._sandboxes_dir,
        BundleAccountEntry(
            name="ds-1",
            provider_id="deepseek",
            auth_method="api_key",
            priority=100,
            max_concurrent=2,
            daily_budget_usd=5.0,
            credentials={"api_key": "k1"},
        ),
    )
    a2 = upsert_account_entry(
        eng,
        pool.rs,
        ring,
        pool._sandboxes_dir,
        BundleAccountEntry(
            name="ds-2",
            provider_id="deepseek",
            auth_method="api_key",
            priority=50,
            max_concurrent=2,
            daily_budget_usd=5.0,
            credentials={"api_key": "k2"},
        ),
    )

    # Even though ds-2 has higher priority (50 < 100), soft affinity keeps ds-1 with --resume sess-abc while healthy
    lease1, err, _ = pool.acquire_agent(
        "prover",
        affinity_account_id=a1.id,
        affinity_provider_id="deepseek",
        affinity_coding_agent="opencode",
        affinity_session_id="sess-abc",
    )
    assert err is None and lease1 is not None
    assert lease1.account.id == a1.id
    assert lease1.resume_session == "sess-abc"
    assert lease1.provider_id == "deepseek"
    assert lease1.provider_kind == "metered_api"
    assert lease1.coding_agent == "opencode"
    assert lease1.agent_profile == "ds-r1"
    assert lease1.model == "deepseek-reasoner"
    assert lease1.thinking_effort == "high"
    assert lease1.model_pricing is not None
    assert lease1.model_pricing.input_per_1m_usd == pytest.approx(1.0)
    assert lease1.runtime_overlay is not None
    assert lease1.runtime_overlay.base_url == "https://api.deepseek.com/v1"
    pool.release_agent(lease1)

    # Exhaust ds-1 daily USD budget ($5.50 >= $5.00) -> automatically fails over to ds-2 with fresh session (None)!
    with session_scope(eng) as s:
        s.add(
            AgentRun(
                account_id=a1.id,
                provider_id="deepseek",
                agent="opencode",
                role="prover",
                command=["opencode"],
                started_at=utcnow(),
                cost_usd=5.50,
            )
        )

    day_cost, week_cost = pool.hydrate_cost_usd(a1.id, utcnow())
    assert day_cost == pytest.approx(5.50)
    assert week_cost == pytest.approx(5.50)

    lease2, err2, _ = pool.acquire_agent(
        "prover",
        affinity_account_id=a1.id,
        affinity_provider_id="deepseek",
        affinity_coding_agent="opencode",
        affinity_session_id="sess-abc",
    )
    assert err2 is None and lease2 is not None
    assert lease2.account.id == a2.id
    assert lease2.resume_session is None
    pool.release_agent(lease2)

    # Mismatched affinity provider/coding_agent -> do not pass resume_session even if same account
    lease3, err3, _ = pool.acquire_agent(
        "prover",
        affinity_account_id=a2.id,
        affinity_provider_id="deepseek",
        affinity_coding_agent="zcode",
        affinity_session_id="sess-other",
    )
    assert err3 is None and lease3 is not None
    assert lease3.account.id == a2.id
    assert lease3.resume_session is None
    pool.release_agent(lease3)


def test_distinct_provider_vs_distinct_model_review_independence_and_github_pool(pool_env):
    eng, _rs, ring, repo, pool, gh_pool = pool_env
    repo.create_provider("openrouter", "OpenRouter", "openai_chat", "https://openrouter.ai/api/v1", actor="test")
    repo.upsert_profile("or-claude", "opencode", "openrouter", "anthropic/claude-opus-4-6", "high", [], actor="test")
    repo.update_role_route("reviewer", steps=["or-claude"], actor="test")
    upsert_account_entry(
        eng,
        pool.rs,
        ring,
        pool._sandboxes_dir,
        BundleAccountEntry(
            name="or-1",
            provider_id="openrouter",
            auth_method="api_key",
            priority=100,
            max_concurrent=2,
            credentials={"api_key": "orkey"},
        ),
    )

    # Under default distinct_provider, openrouter == openrouter is blocked
    blocked, reason, _ = pool.acquire_agent(
        "reviewer", last_prover_provider_id="openrouter", last_prover_model="deepseek/deepseek-r1"
    )
    assert blocked is None and "provider" in (reason or "")
    assert pool.available_slots("reviewer", last_prover_provider_id="openrouter", last_prover_model="deepseek/deepseek-r1") == 0

    # Switch independence to distinct_model -> same aggregator provider openrouter with different model succeeds!
    pool._settings_fn().review.independence = "distinct_model"
    assert pool.available_slots("reviewer", last_prover_provider_id="openrouter", last_prover_model="deepseek/deepseek-r1") == 2
    allowed, err, _ = pool.acquire_agent(
        "reviewer", last_prover_provider_id="openrouter", last_prover_model="deepseek/deepseek-r1"
    )
    assert err is None and allowed is not None
    pool.release_agent(allowed)

    # Under distinct_model, same model is blocked
    blocked_same_model, reason_same_model, _ = pool.acquire_agent(
        "reviewer", last_prover_provider_id="openrouter", last_prover_model="anthropic/claude-opus-4-6"
    )
    assert blocked_same_model is None and "model" in (reason_same_model or "")

    # Under independence = none, even identical provider and model is allowed
    pool._settings_fn().review.independence = "none"
    allowed_same, err_same, _ = pool.acquire_agent(
        "reviewer", last_prover_provider_id="openrouter", last_prover_model="anthropic/claude-opus-4-6"
    )
    assert err_same is None and allowed_same is not None
    pool.release_agent(allowed_same)

    # Dedicated GitHub pool
    gh_rec = gh_pool.upsert_account(
        name="gh-main",
        github_id="alice",
        fork_repo="alice/The-Last-Math-Competition",
        token="ghp_test_token",
        can_sync=True,
        can_submit=True,
    )
    assert gh_rec.github_id == "alice"
    gh_lease, gh_err, _ = gh_pool.acquire("submit")
    assert gh_err is None and gh_lease is not None
    assert gh_pool.active_submit_targets() == [
        ("alice", "alice/The-Last-Math-Competition", "ghp_test_token", gh_rec.id, "gh-main")
    ]
    gh_pool.release(gh_lease)


def test_subscription_coding_plan_key_enforces_quota_floors_and_rework_follows_triage(pool_env):
    eng, rs, ring, repo, pool, _gh = pool_env
    # zai_sub coding_plan_key is a subscription provider -> must still enforce 5h/weekly quota readings!
    repo.upsert_profile("zai-opencode", "opencode", "zai_sub", "GLM-5.4", "high", [], actor="test")
    repo.update_role_route("triage", steps=["zai-opencode"], weekly_min=0.10, five_hour_min=0.20, actor="test")

    acct = upsert_account_entry(
        eng,
        rs,
        ring,
        pool._sandboxes_dir,
        BundleAccountEntry(
            name="zai-cp-1",
            provider_id="zai_sub",
            auth_method="coding_plan_key",
            region="global",
            priority=100,
            max_concurrent=2,
            credentials={"api_key": "cp-key", "region": "global"},
        ),
    )

    # Seed low 5h quota in Redis cache -> rework (following triage) should be blocked
    reset_at = utcnow() + timedelta(hours=2)
    from tlmc.accounts.pool import _dump_readings

    rs.cache_set(
        f"quota:acct:{acct.id}",
        _dump_readings([QuotaReading("zai_sub", "5h", 0.05, reset_at), QuotaReading("zai_sub", "weekly", 0.80, reset_at)]),
        300,
    )
    lease_blocked, reason, resume = pool.acquire_agent("rework")
    assert lease_blocked is None
    assert reason is not None and "5h" in reason
    assert resume is not None

    # Seed healthy quota -> rework acquires via follow_role -> triage!
    rs.cache_set(
        f"quota:acct:{acct.id}",
        _dump_readings([QuotaReading("zai_sub", "5h", 0.75, reset_at), QuotaReading("zai_sub", "weekly", 0.80, reset_at)]),
        300,
    )
    lease_ok, err, _ = pool.acquire_agent("rework")
    assert err is None and lease_ok is not None
    assert lease_ok.account.id == acct.id
    assert lease_ok.provider_kind == "subscription"
    assert lease_ok.runtime_overlay is not None
    assert lease_ok.runtime_overlay.base_url == "https://api.z.ai/api/coding/paas/v4"
    pool.release_agent(lease_ok)


def test_discover_ambient_entries_splits_inference_and_github(tmp_path: Path):
    home = tmp_path / "home"
    (home / ".zcode" / "v2").mkdir(parents=True)
    (home / ".zcode" / "v2" / "credentials.json").write_text('{"project-key-location:abc": "x"}', encoding="utf-8")
    sk_path = tmp_path / "sk.json"
    sk_path.write_text(json.dumps({"github_token": "ghp_real_token", "ZAI_API_KEY": "zai-mon"}), encoding="utf-8")

    inf_entries, gh_entries = discover_ambient_entries(
        home_dir=home,
        sk_path=sk_path,
        default_github_id="bob",
        default_fork_repo="bob/The-Last-Math-Competition",
    )
    assert len(inf_entries) == 1
    assert inf_entries[0].provider_id == "zai_sub"
    assert inf_entries[0].auth_method == "cli_oauth"
    assert len(gh_entries) == 1
    assert gh_entries[0]["github_id"] == "bob"
    assert gh_entries[0]["fork_repo"] == "bob/The-Last-Math-Competition"
    assert gh_entries[0]["can_submit"] is True


def test_github_pool_rate_limit_and_test_token(pool_env):
    _eng, _rs, _ring, _repo, _pool, gh_pool = pool_env

    class _FakeResp:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
            self._payload = payload

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

        def json(self):
            return self._payload

    class _FakeClient:
        def get(self, url: str, headers=None):
            if url.endswith("/user"):
                return _FakeResp(200, {"login": "alice"})
            if url.endswith("/rate_limit"):
                return _FakeResp(
                    200,
                    {
                        "resources": {
                            "core": {"remaining": 4800, "limit": 5000, "reset": int((utcnow() + timedelta(hours=1)).timestamp())},
                            "graphql": {"remaining": 4900, "limit": 5000, "reset": int((utcnow() + timedelta(hours=1)).timestamp())},
                        }
                    },
                )
            if "/repos/alice/The-Last-Math-Competition" in url:
                return _FakeResp(200, {"full_name": "alice/The-Last-Math-Competition", "permissions": {"push": True}})
            return _FakeResp(404, {})

    res = gh_pool.test_token("ghp_tok", github_id="alice", fork_repo="alice/The-Last-Math-Competition", client=_FakeClient())
    assert res["ok"] is True
    assert res["login"] == "alice"
    assert res["rate_limit_remaining"] == 4800
    assert res["fork_accessible"] is True


def test_sync_and_submitter_use_github_pool_and_last_prover_attribution(pool_env, tmp_path: Path):
    eng, rs, _ring, _repo, _pool, gh_pool = pool_env
    settings = Settings(
        max_parallel=2,
        dry_run=False,
        upstream_repo="RSI-Labs/The-Last-Math-Competition",
        lean={"toolchain": "leanprover/lean4:v4.37.1", "mathlib_tag": "v4.37.1", "build_semaphore": 1},
    )
    gh_rec = gh_pool.upsert_account(
        name="gh-main",
        github_id="alice",
        fork_repo="alice/The-Last-Math-Competition",
        token="ghp_test_token",
        can_sync=True,
        can_submit=True,
    )

    # Set up fake mirror dir with metadata.csv & conjectures/
    mirror_dir = tmp_path / "mirror"
    (mirror_dir / "conjectures").mkdir(parents=True)
    (mirror_dir / "metadata.csv").write_text("id,proven,disproven,first_solver\n00000000001,false,false,\n", encoding="utf-8")
    (mirror_dir / "conjectures" / "00000000001.md").write_text("# Conjecture 00000000001\n", encoding="utf-8")

    class _FakeMirror:
        def __init__(self, path: Path):
            self.path = path
            self.fork_repo = "alice/The-Last-Math-Competition"
            self.upstream_repo = settings.upstream_repo
            self._run = None
            self._url_for = None

        def ensure(self):
            return None

        def fetch_upstream(self):
            return "deadbeef"

        def checkout_upstream(self):
            return None

        def start_branch(self, branch: str):
            return None

        def commit_all(self, msg: str, author: str):
            return "cafebabe"

        def push(self, branch: str, fork_repo: str | None = None):
            return None

    class _FakeGh:
        def __init__(self):
            self.created_bodies: list[str] = []
            self.synced_forks: list[str] = []

        def list_open_prs(self, repo: str):
            return []

        def repo_sync(self, fork_repo: str):
            self.synced_forks.append(fork_repo)

        def pr_create(self, repo: str, head: str, base: str, title: str, body: str):
            self.created_bodies.append(body)
            return 42, "https://github.com/RSI-Labs/The-Last-Math-Competition/pull/42"

    fake_mirror = _FakeMirror(mirror_dir)
    fake_gh = _FakeGh()

    # Monkeypatch GhClient and GitMirror to avoid real gh/git CLI calls
    import tlmc.gh as gh_mod
    import tlmc.git_mirror as gm_mod

    orig_gh_client = gh_mod.GhClient
    orig_git_mirror = gm_mod.GitMirror
    gh_mod.GhClient = lambda token: fake_gh  # type: ignore[assignment]
    gm_mod.GitMirror = lambda *args, **kwargs: fake_mirror  # type: ignore[assignment]
    try:
        sync_res = run_sync(eng, settings, fake_mirror, fake_gh, github_pool=gh_pool)
        assert sync_res.upstream_sha == "deadbeef"
        assert fake_gh.synced_forks == ["alice/The-Last-Math-Competition"]

        ws = tmp_path / "ws"
        (ws / "submission").mkdir(parents=True)
        (ws / "submission" / "Main.lean").write_text("theorem t : True := trivial\n", encoding="utf-8")
        (ws / "result.json").write_text(json.dumps({"verdict": "proved", "main_theorem": "t"}), encoding="utf-8")

        tid = uuid.uuid4()
        with session_scope(eng) as s:
            s.add(
                Task(
                    id=tid,
                    problem_id="00000000001",
                    state=TaskState.READY_TO_SUBMIT,
                    outcome="proved",
                    round=2,
                    workspace_path=str(ws),
                    last_prover_provider_id="deepseek",
                    last_prover_coding_agent="opencode",
                    last_prover_model="deepseek-reasoner",
                )
            )
            s.flush()
            s.add(
                Round(
                    task_id=tid,
                    n=2,
                    status="passed",
                    reviewer_provider="agy",
                    reviewer_coding_agent="agy",
                    reviewer_model="gemini-3-pro-high",
                    check_result={"items": [{"name": "axioms", "detail": "standard only"}]},
                )
            )

        submitter = PrSubmitter(
            eng,
            lambda: settings,
            rs,
            fake_mirror,
            fake_gh,
            sync_fn=None,
            github_pool=gh_pool,
        )
        state = submitter.submit(tid)
        assert state == TaskState.SUBMITTED
    finally:
        gm_mod.GitMirror = orig_git_mirror
        gh_mod.GhClient = orig_gh_client

    with session_scope(eng) as s:
        sub = s.scalar(select(Submission).where(Submission.task_id == tid))
        assert sub is not None
        assert sub.github_account_id == gh_rec.id
        assert sub.github_account_name_snapshot == "gh-main"
        assert sub.pr_number == 42
    assert fake_gh.created_bodies
    assert "deepseek-reasoner" in fake_gh.created_bodies[0]
    assert "gemini-3-pro-high" in fake_gh.created_bodies[0]
