from __future__ import annotations

import json
from pathlib import Path

import fakeredis
import pytest
from sqlalchemy import create_engine, event, select

from tlmc.accounts.crypto import MasterKeyRing, generate_master_key
from tlmc.accounts.models import BundleAccountEntry
from tlmc.accounts.onboarding import upsert_account_entry
from tlmc.accounts.pool import AccountPool
from tlmc.agents.base import AgentRequest, AgentResult
from tlmc.checker import CheckResult
from tlmc.config import Settings
from tlmc.db.models import AgentRun, Base, Problem, Round, Task
from tlmc.db.session import session_scope, utcnow
from tlmc.redis_state import RedisState
from tlmc.rework.summarizer import ManagedAgentSummarizer
from tlmc.routing.cache import RoutingSnapshotCache
from tlmc.routing.presets import seed_builtin_routing
from tlmc.routing.repo import RoutingRepository
from tlmc.services.account_manager import AccountManagerService
from tlmc.services.resumer import Resumer, ResumerDeps
from tlmc.services.scheduler import Scheduler, SchedulerDeps
from tlmc.states import LocalStatus, UpstreamStatus
from tlmc.states import TaskState as S
from tlmc.triage import run_triage_batch
from tlmc.worker import Worker, WorkerDeps


@pytest.fixture
def runtime_env(tmp_path: Path):
    eng = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})

    @event.listens_for(eng, "connect")
    def _fk(c, _):
        c.cursor().execute("PRAGMA foreign_keys=ON")
        c.create_function("jsonb_array_length", 1, lambda v: len(json.loads(v)) if v else 0)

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
        lean={"toolchain": "leanprover/lean4:v4.37.1", "mathlib_tag": "v4.37.1", "build_semaphore": 1},
    )
    pool = AccountPool(eng, lambda: settings, rs, ring, tmp_path / "sandboxes", routing_cache=cache)
    return eng, rs, ring, cache, repo, settings, pool, tmp_path


def _seed_problem_and_task(eng, tmp_path: Path, pid: str = "P0001") -> tuple[Task, Path]:
    ws = tmp_path / "runs" / pid / "t1"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "problem").mkdir(exist_ok=True)
    (ws / "problem" / "ORIGINAL.md").write_text("Prove True.\n", encoding="utf-8")
    (ws / "RULES.md").write_text("# Rules\n", encoding="utf-8")
    (ws / ".tlmc" / "reviews").mkdir(parents=True, exist_ok=True)
    (ws / "submission").mkdir(exist_ok=True)
    (ws / "submission" / "Main.lean").write_text("theorem main : True := trivial\n", encoding="utf-8")
    (ws / "submission" / "report.tex").write_text("\\documentclass{article}\\begin{document}ok\\end{document}\n", encoding="utf-8")
    with session_scope(eng) as s:
        s.add(
            Problem(
                id=pid,
                statement_md="Prove True.",
                statement_sha256="abc",
                upstream_status=UpstreamStatus.open,
                local_status=LocalStatus.in_progress,
                last_synced_at=utcnow(),
            )
        )
        task = Task(problem_id=pid, state=S.PROVING, workspace_path=str(ws))
        s.add(task)
        s.flush()
        tid = task.id
    with session_scope(eng) as s:
        return s.get(Task, tid), ws


def test_managed_rework_summarizer_leases_rework_role_and_persists_cost_usd(runtime_env):
    eng, rs, ring, _cache, repo, settings, pool, tmp_path = runtime_env

    repo.create_provider("deepseek", "DeepSeek", "openai_chat", "https://api.deepseek.com/v1", actor="test")
    repo.upsert_model(
        "deepseek",
        "deepseek-chat",
        input_per_1m_usd=0.30,
        output_per_1m_usd=1.20,
        cache_write_12h_per_1m_usd=0.50,
        actor="test",
    )
    repo.upsert_profile("ds-triage", "opencode", "deepseek", "deepseek-chat", "low", [], actor="test")
    repo.update_role_route("triage", steps=["ds-triage"], actor="test")
    upsert_account_entry(
        eng,
        rs,
        ring,
        pool._sandboxes_dir,
        BundleAccountEntry(
            name="ds-triage-acct",
            provider_id="deepseek",
            auth_method="api_key",
            priority=100,
            max_concurrent=2,
            credentials={"api_key": "k-sum"},
        ),
    )

    class _FakeSummarizerRunner:
        name = "opencode"

        def run(self, req: AgentRequest) -> AgentResult:
            (Path(req.cwd) / "rejection.json").write_text(
                json.dumps({"category": "axioms", "summary": "Used sorryAx", "action_items": ["Remove sorry"]}),
                encoding="utf-8",
            )
            now = utcnow()
            return AgentResult(
                agent="opencode",
                command=["opencode"],
                exit_code=0,
                session_id="s-sum",
                failure=None,
                failure_code=None,
                reset_at=None,
                output_text="DONE",
                started_at=now,
                ended_at=now,
                input_tokens=200_000,
                output_tokens=50_000,
                cache_miss_tokens=100_000,
                cache_hit_tokens=0,
                cache_write_30m_tokens=0,
                cache_write_12h_tokens=100_000,
            )

    summarizer = ManagedAgentSummarizer(
        account_pool=pool,
        runner_factory=lambda _lease: _FakeSummarizerRunner(),
        settings_fn=lambda: settings,
        engine=eng,
        redis_state=rs,
        workdir_base=tmp_path,
    )
    out = summarizer.summarize({"comments": [{"body": "axiom sorryAx detected"}]})
    assert out.known is True
    assert out.category == "axioms"

    with session_scope(eng) as s:
        run = s.scalar(select(AgentRun).where(AgentRun.role == "rework"))
        assert run is not None
        assert run.account_name_snapshot == "ds-triage-acct"
        assert run.provider_id == "deepseek"
        assert run.cache_write_12h_tokens == 100_000
        # 0.1M * 0.30 ($0.03) + 0.1M * 0.50 ($0.05) + 0.05M * 1.20 ($0.06) = $0.14
        assert abs(run.cost_usd - 0.14) < 1e-6


def test_worker_soft_affinity_failover_and_review_attribution(runtime_env):
    eng, rs, ring, _cache, repo, settings, pool, tmp_path = runtime_env
    settings.isolation.enabled = False

    repo.create_provider("deepseek", "DeepSeek", "openai_chat", "https://api.deepseek.com/v1", actor="test")
    repo.upsert_model(
        "deepseek",
        "deepseek-reasoner",
        input_per_1m_usd=1.0,
        output_per_1m_usd=2.0,
        cache_write_30m_per_1m_usd=1.25,
        cache_write_12h_per_1m_usd=1.5,
        actor="test",
    )
    repo.upsert_profile("ds-prover", "opencode", "deepseek", "deepseek-reasoner", "high", [], actor="test")
    repo.update_role_route("prover", steps=["ds-prover"], actor="test")

    repo.create_provider("openrouter", "OpenRouter", "openai_chat", "https://openrouter.ai/api/v1", actor="test")
    repo.upsert_model(
        "openrouter",
        "anthropic/claude-opus-4-6",
        input_per_1m_usd=5.0,
        output_per_1m_usd=15.0,
        actor="test",
    )
    repo.upsert_profile("or-rev", "opencode", "openrouter", "anthropic/claude-opus-4-6", "high", [], actor="test")
    repo.update_role_route("reviewer", steps=["or-rev"], actor="test")

    a1 = upsert_account_entry(
        eng,
        rs,
        ring,
        pool._sandboxes_dir,
        BundleAccountEntry(
            name="ds-1",
            provider_id="deepseek",
            auth_method="api_key",
            priority=10,
            max_concurrent=2,
            daily_budget_usd=1.0,
            credentials={"api_key": "k1"},
        ),
    )
    a2 = upsert_account_entry(
        eng,
        rs,
        ring,
        pool._sandboxes_dir,
        BundleAccountEntry(
            name="ds-2",
            provider_id="deepseek",
            auth_method="api_key",
            priority=20,
            max_concurrent=2,
            daily_budget_usd=5.0,
            credentials={"api_key": "k2"},
        ),
    )
    rev_acct = upsert_account_entry(
        eng,
        rs,
        ring,
        pool._sandboxes_dir,
        BundleAccountEntry(
            name="or-1",
            provider_id="openrouter",
            auth_method="api_key",
            priority=10,
            max_concurrent=2,
            credentials={"api_key": "ork"},
        ),
    )

    task, ws = _seed_problem_and_task(eng, tmp_path)
    seen_calls: list[tuple[str, str, str | None]] = []
    prove_calls = 0

    def _runner_factory(lease):
        class _Runner:
            name = lease.coding_agent

            def run(self, req: AgentRequest) -> AgentResult:
                nonlocal prove_calls
                seen_calls.append((req.role, lease.account.name, req.resume_session))
                now = utcnow()
                if req.role == "prover":
                    prove_calls += 1
                    (Path(req.cwd) / "result.json").write_text(
                        json.dumps({"verdict": "proved", "main_theorem": "main"}),
                        encoding="utf-8",
                    )
                    if prove_calls == 1:
                        # Cost: 0.5M miss * 1.0 ($0.50) + 0.2M w30m * 1.25 ($0.25) + 0.2M out * 2.0 ($0.40) = $1.15
                        # Exceeds ds-1's $1.00 daily budget!
                        return AgentResult(
                            agent="opencode",
                            command=["opencode"],
                            exit_code=0,
                            session_id="sess-ds1",
                            failure=None,
                            failure_code=None,
                            reset_at=None,
                            output_text="DONE",
                            started_at=now,
                            ended_at=now,
                            input_tokens=700_000,
                            output_tokens=200_000,
                            cache_hit_tokens=0,
                            cache_miss_tokens=500_000,
                            cache_write_30m_tokens=200_000,
                            cache_write_12h_tokens=0,
                        )
                    return AgentResult(
                        agent="opencode",
                        command=["opencode"],
                        exit_code=0,
                        session_id="sess-ds2",
                        failure=None,
                        failure_code=None,
                        reset_at=None,
                        output_text="DONE",
                        started_at=now,
                        ended_at=now,
                        input_tokens=100_000,
                        output_tokens=50_000,
                    )
                # Reviewer: reject round 1, accept round 2
                verdict_obj = (
                    {
                        "pass": False,
                        "compiled": True,
                        "semantic_match": True,
                        "format_ok": True,
                        "summary": "needs detail",
                        "issues": [{"severity": "major", "location": "Main.lean:1", "description": "too short"}],
                    }
                    if prove_calls == 1
                    else {
                        "pass": True,
                        "compiled": True,
                        "semantic_match": True,
                        "format_ok": True,
                        "summary": "all good",
                        "issues": [],
                    }
                )
                return AgentResult(
                    agent="opencode",
                    command=["opencode"],
                    exit_code=0,
                    session_id=f"rev-sess-{prove_calls}",
                    failure=None,
                    failure_code=None,
                    reset_at=None,
                    output_text=json.dumps(verdict_obj),
                    started_at=now,
                    ended_at=now,
                    input_tokens=100_000,
                    output_tokens=10_000,
                )

        return _Runner()

    lean_tpl = tmp_path / "lean_tpl"
    (lean_tpl / ".lake" / "packages").mkdir(parents=True, exist_ok=True)
    deps = WorkerDeps(
        engine=eng,
        settings_fn=lambda: settings,
        redis_state=rs,
        checker=lambda _ws, _thm: CheckResult(items=[]),
        submitter=None,
        lean_template=lean_tpl,
        runs_base=tmp_path / "runs",
        reviews_base=tmp_path / "reviews",
        archive_base=tmp_path / "archive",
        rules_md="",
        account_pool=pool,
        runner_factory=_runner_factory,
    )
    final_state = Worker(task.id, deps).run()
    assert final_state == S.READY_TO_SUBMIT

    # Round 1 used ds-1 (resume=None), reviewer used or-1.
    # Round 2 failed over to ds-2 (because ds-1 spent $1.15 >= $1.00) with resume=None!
    assert seen_calls == [
        ("prover", "ds-1", None),
        ("reviewer", "or-1", None),
        ("prover", "ds-2", None),
        ("reviewer", "or-1", None),
    ]

    with session_scope(eng) as s:
        t = s.get(Task, task.id)
        assert t.affinity_account_id == a2.id
        assert t.affinity_provider_id == "deepseek"
        assert t.affinity_coding_agent == "opencode"
        assert t.affinity_session_id == "sess-ds2"
        assert t.last_prover_provider_id == "deepseek"
        assert t.last_prover_coding_agent == "opencode"
        assert t.last_prover_model == "deepseek-reasoner"

        r2 = s.scalar(select(Round).where(Round.task_id == task.id, Round.n == 2))
        assert r2 is not None
        assert r2.reviewer_account_id == rev_acct.id
        assert r2.reviewer_account_name_snapshot == "or-1"
        assert r2.reviewer_agent_profile == "or-rev"
        assert r2.reviewer_coding_agent == "opencode"
        assert r2.reviewer_provider == "openrouter"
        assert r2.reviewer_model == "anthropic/claude-opus-4-6"
        assert r2.reviewer_thinking_effort == "high"
        assert r2.reviewer_session_id == "rev-sess-2"

        runs = list(s.scalars(select(AgentRun).where(AgentRun.task_id == task.id).order_by(AgentRun.id)))
        assert len(runs) == 4
        assert runs[0].account_id == a1.id
        assert runs[0].account_name_snapshot == "ds-1"
        assert runs[0].cache_write_30m_tokens == 200_000
        assert abs(runs[0].cost_usd - 1.15) < 1e-6


def test_worker_pauses_with_actionable_message_when_no_accounts_configured(runtime_env):
    eng, rs, _ring, _cache, _repo, settings, pool, tmp_path = runtime_env
    settings.isolation.enabled = False
    task, _ws = _seed_problem_and_task(eng, tmp_path, pid="P0002")

    lean_tpl = tmp_path / "lean_tpl"
    (lean_tpl / ".lake" / "packages").mkdir(parents=True, exist_ok=True)
    deps = WorkerDeps(
        engine=eng,
        settings_fn=lambda: settings,
        redis_state=rs,
        checker=lambda _ws, _thm: CheckResult(items=[]),
        submitter=None,
        lean_template=lean_tpl,
        runs_base=tmp_path / "runs",
        reviews_base=tmp_path / "reviews",
        archive_base=tmp_path / "archive",
        rules_md="",
        account_pool=pool,
        runner_factory=lambda _lease: None,
    )
    final = Worker(task.id, deps).run()
    assert final == S.PAUSED_QUOTA
    with session_scope(eng) as s:
        t = s.get(Task, task.id)
        assert "no configured accounts" in (t.pause_reason or "")


def test_triage_respects_role_enabled_and_persists_cost(runtime_env):
    eng, rs, ring, _cache, repo, settings, pool, tmp_path = runtime_env
    settings.isolation.enabled = False

    with session_scope(eng) as s:
        s.add(
            Problem(
                id="P0010",
                statement_md="Prove 1+1=2",
                statement_sha256="xyz",
                upstream_status=UpstreamStatus.open,
                local_status=LocalStatus.available,
                last_synced_at=utcnow(),
            )
        )

    repo.create_provider("deepseek", "DeepSeek", "openai_chat", "https://api.deepseek.com/v1", actor="test")
    repo.upsert_model("deepseek", "deepseek-chat", input_per_1m_usd=0.50, output_per_1m_usd=1.0, actor="test")
    repo.upsert_profile("ds-tri", "opencode", "deepseek", "deepseek-chat", "low", [], actor="test")
    repo.update_role_route("triage", enabled=False, steps=["ds-tri"], actor="test")
    upsert_account_entry(
        eng,
        rs,
        ring,
        pool._sandboxes_dir,
        BundleAccountEntry(
            name="ds-t1",
            provider_id="deepseek",
            auth_method="api_key",
            priority=10,
            max_concurrent=2,
            credentials={"api_key": "k"},
        ),
    )

    class _FakeTriageRunner:
        name = "opencode"

        def run(self, req: AgentRequest) -> AgentResult:
            (Path(req.cwd) / "triage.json").write_text(
                json.dumps(
                    [
                        {
                            "id": "P0010",
                            "well_defined": True,
                            "likely_false": False,
                            "est_difficulty": "easy",
                            "score": 0.9,
                        }
                    ]
                ),
                encoding="utf-8",
            )
            now = utcnow()
            return AgentResult(
                agent="opencode",
                command=["opencode"],
                exit_code=0,
                session_id="tri-1",
                failure=None,
                failure_code=None,
                reset_at=None,
                output_text="DONE",
                started_at=now,
                ended_at=now,
                input_tokens=100_000,
                output_tokens=20_000,
            )

    # Disabled triage route -> returns 0 without running
    assert (
        run_triage_batch(
            eng,
            settings,
            rs,
            tmp_path / "triage",
            account_pool=pool,
            runner_factory=lambda _lease: _FakeTriageRunner(),
        )
        == 0
    )

    # Re-enable triage route -> scores P0010 and persists AgentRun with cost_usd
    repo.update_role_route("triage", enabled=True, steps=["ds-tri"], actor="test")
    scored = run_triage_batch(
        eng,
        settings,
        rs,
        tmp_path / "triage",
        account_pool=pool,
        runner_factory=lambda _lease: _FakeTriageRunner(),
    )
    assert scored == 1
    with session_scope(eng) as s:
        run = s.scalar(select(AgentRun).where(AgentRun.role == "triage"))
        assert run is not None
        assert run.account_name_snapshot == "ds-t1"
        assert run.provider_id == "deepseek"
        # 0.1M * 0.50 ($0.05) + 0.02M * 1.0 ($0.02) = $0.07
        assert abs(run.cost_usd - 0.07) < 1e-6


def test_resumer_allows_soft_affinity_failover_and_account_manager_skips_metered_probe(runtime_env):
    eng, rs, ring, _cache, repo, settings, pool, tmp_path = runtime_env

    repo.create_provider("deepseek", "DeepSeek", "openai_chat", "https://api.deepseek.com/v1", actor="test")
    repo.upsert_model("deepseek", "deepseek-reasoner", input_per_1m_usd=1.0, output_per_1m_usd=2.0, actor="test")
    repo.upsert_profile("ds-prover", "opencode", "deepseek", "deepseek-reasoner", "high", [], actor="test")
    repo.update_role_route("prover", steps=["ds-prover"], actor="test")

    a1 = upsert_account_entry(
        eng,
        rs,
        ring,
        pool._sandboxes_dir,
        BundleAccountEntry(
            name="ds-exhausted",
            provider_id="deepseek",
            auth_method="api_key",
            priority=10,
            max_concurrent=1,
            daily_budget_usd=1.0,
            credentials={"api_key": "k1"},
        ),
    )
    upsert_account_entry(
        eng,
        rs,
        ring,
        pool._sandboxes_dir,
        BundleAccountEntry(
            name="ds-healthy",
            provider_id="deepseek",
            auth_method="api_key",
            priority=20,
            max_concurrent=1,
            daily_budget_usd=10.0,
            credentials={"api_key": "k2"},
        ),
    )

    # Exhaust a1's daily budget
    with session_scope(eng) as s:
        s.add(
            AgentRun(
                account_id=a1.id,
                provider_id="deepseek",
                agent="opencode",
                role="prover",
                command=["opencode"],
                started_at=utcnow(),
                cost_usd=2.0,
            )
        )

    # Create a PAUSED_QUOTA task with soft affinity to a1 (NOT pinned_account_id)
    with session_scope(eng) as s:
        s.add(
            Problem(
                id="P0020",
                statement_md="Prove it",
                statement_sha256="hhh",
                upstream_status=UpstreamStatus.open,
                local_status=LocalStatus.in_progress,
                last_synced_at=utcnow(),
            )
        )
        t = Task(
            problem_id="P0020",
            state=S.PAUSED_QUOTA,
            resume_stage=S.PROVING,
            affinity_account_id=a1.id,
            affinity_provider_id="deepseek",
            affinity_coding_agent="opencode",
            affinity_session_id="old-sess",
        )
        s.add(t)
        s.flush()
        tid = t.id

    spawned: list[str] = []

    class _FakeSpawner:
        def spawn_worker(self, task_id: str) -> int:
            spawned.append(task_id)
            return 12345

        def spawn_triage(self) -> int:
            return 12346

        def reap(self) -> None:
            pass

    resumer = Resumer(
        ResumerDeps(
            engine=eng,
            settings_fn=lambda: settings,
            redis_state=rs,
            spawner=_FakeSpawner(),
            account_pool=pool,
            alive_fn=lambda _pid, _tid: False,
        )
    )
    rep = resumer.tick()
    assert rep["resumed"] == 1
    assert spawned == [str(tid)]

    # Scheduler uses AccountPool.available_slots("prover")
    sched = Scheduler(
        SchedulerDeps(
            engine=eng,
            settings_fn=lambda: settings,
            redis_state=rs,
            sync_fn=lambda: None,
            spawner=_FakeSpawner(),
            account_pool=pool,
        )
    )
    tick_rep = sched.tick()
    assert tick_rep.skipped is None

    # AccountManagerService skips quota probes for metered_api providers
    mgr = AccountManagerService(pool, lambda: settings)
    mgr_rep = mgr.tick()
    assert mgr_rep.probed == 0
    assert mgr_rep.errors == 0
