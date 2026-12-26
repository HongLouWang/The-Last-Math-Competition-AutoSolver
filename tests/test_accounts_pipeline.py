import json
from datetime import timedelta
from pathlib import Path

import fakeredis
import pytest

from tests.helpers import FakeSpawner, StubProviderAdapter, new_task, seed_problems
from tlmc.accounts.crypto import MasterKeyRing, generate_master_key
from tlmc.accounts.models import AccountLease
from tlmc.accounts.pool import AccountPool
from tlmc.agents.base import FailureKind
from tlmc.agents.fake import FakeAgentRunner, fail_result, ok_result
from tlmc.checker import CheckItem, CheckResult
from tlmc.config import load_settings, repo_root
from tlmc.db.models import Account, Round, Task
from tlmc.db.session import session_scope, utcnow
from tlmc.redis_state import RedisState
from tlmc.routing.cache import RoutingSnapshotCache
from tlmc.routing.presets import seed_builtin_routing
from tlmc.routing.repo import RoutingRepository
from tlmc.services.resumer import Resumer, ResumerDeps
from tlmc.services.scheduler import Scheduler, SchedulerDeps
from tlmc.states import TaskState
from tlmc.worker import Worker, WorkerDeps

pytestmark = pytest.mark.integration

PASS_VERDICT = json.dumps({"pass": True, "compiled": True, "semantic_match": True, "format_ok": True, "issues": [], "summary": "ok"})
REJECT_VERDICT = json.dumps({
    "pass": False,
    "compiled": True,
    "semantic_match": False,
    "format_ok": True,
    "issues": [{"severity": "major", "location": "Main.lean", "description": "gap", "fix_hint": "fix"}],
    "summary": "gap",
})


def _seed_account(
    engine,
    ring: MasterKeyRing,
    name: str,
    provider_id: str,
    auth_method: str,
    priority: int = 10,
):
    with session_scope(engine) as s:
        a = Account(
            name=name,
            provider_id=provider_id,
            auth_method=auth_method,
            priority=priority,
            max_concurrent=2,
            encrypted_credentials="",
            credentials_sha256="",
        )
        s.add(a)
        s.flush()
        env, sha = ring.encrypt_json(a.id, provider_id, {"token": name})
        a.encrypted_credentials, a.credentials_sha256 = env, sha
        return a.id


def test_sticky_prover_distinct_reviewer_and_pinned_pause(engine, tmp_path: Path):
    ring = MasterKeyRing.from_sources(None, generate_master_key(), None)
    rs = RedisState(fakeredis.FakeRedis())
    settings = load_settings(repo_root() / "config.example.json").model_copy(update={"dry_run": True})
    with session_scope(engine) as s:
        seed_builtin_routing(s)
    cache = RoutingSnapshotCache(engine, rs)
    repo = RoutingRepository(engine, cache)
    repo.upsert_profile("codex-gpt54", "codex", "codex_sub", "gpt-5.4", "high", [], actor="test")
    repo.update_role_route("triage", enabled=False, actor="test")
    repo.update_role_route("prover", enabled=True, steps=["codex-gpt54"], actor="test")
    repo.update_role_route("reviewer", enabled=True, steps=["codex-gpt54", "agy-carbon-high"], actor="test")

    pool = AccountPool(
        engine,
        lambda: settings,
        rs,
        ring,
        tmp_path / "sandboxes",
        routing_cache=cache,
        adapter_resolver=lambda psnap: StubProviderAdapter(psnap.id),
    )

    codex_a1 = _seed_account(engine, ring, "codex-1", "codex_sub", "cli_oauth", priority=10)
    _seed_account(engine, ring, "codex-2", "codex_sub", "cli_oauth", priority=20)
    agy_r1 = _seed_account(engine, ring, "agy-1", "agy", "cli_oauth", priority=10)

    seed_problems(engine, ["00000000001"])
    tid = new_task(engine, "00000000001")
    with session_scope(engine) as s:
        s.get(Task, tid).pinned_account_id = codex_a1

    lean_tpl = tmp_path / "lean-tpl"
    (lean_tpl / ".lake" / "packages").mkdir(parents=True)
    for f in ("lean-toolchain", "lakefile.toml", "lake-manifest.json"):
        (lean_tpl / f).write_text("x", encoding="utf-8")

    # Round 1: prover (codex-1) succeeds -> reviewer rejects (must skip codex-* and pick agy-1!)
    # Round 2: prover stays pinned to codex-1 with resume_session="thr_round1", then hits quota -> PAUSED_QUOTA
    seen_leases: list[tuple[str, str, str | None]] = []

    def make_runner(lease: AccountLease, **_kw):
        def step(req):
            seen_leases.append((req.role, lease.account.name, req.resume_session))
            if req.role == "prover" and req.resume_session is None:
                (req.cwd / "result.json").write_text(json.dumps({"verdict": "proved", "main_theorem": "TLMC.P1.main"}))
                return ok_result(lease.coding_agent, session_id="thr_round1")
            if req.role == "reviewer":
                return ok_result(lease.coding_agent, session_id="conv_rev1", text=REJECT_VERDICT)
            return fail_result(
                lease.coding_agent,
                FailureKind.quota,
                code="codex_quota",
                reset_at=utcnow() + timedelta(hours=2),
                session_id="thr_round1",
            )

        return FakeAgentRunner(lease.coding_agent, [step])

    deps = WorkerDeps(
        engine=engine,
        settings_fn=lambda: settings,
        redis_state=rs,
        checker=lambda ws, thm: CheckResult([CheckItem("build", True, "ok")]),
        submitter=None,
        lean_template=lean_tpl,
        runs_base=tmp_path / "runs",
        reviews_base=tmp_path / "reviews",
        archive_base=tmp_path / "archive",
        rules_md="rules",
        account_pool=pool,
        runner_factory=make_runner,
    )
    final_state = Worker(tid, deps).run()
    assert final_state == TaskState.PAUSED_QUOTA
    assert seen_leases == [
        ("prover", "codex-1", None),          # Round 1 picked pinned codex-1
        ("reviewer", "agy-1", None),          # Distinct-provider rule skipped codex-1/codex-2 and picked agy-1!
        ("prover", "codex-1", "thr_round1"),  # Round 2 stayed strictly pinned to codex-1
    ]

    with session_scope(engine) as s:
        t = s.get(Task, tid)
        assert t.affinity_account_id == codex_a1
        assert t.affinity_provider_id == "codex_sub"
        assert t.affinity_session_id == "thr_round1"
        rnd1 = s.query(Round).filter_by(task_id=tid, n=1).one()
        assert rnd1.reviewer_account_id == agy_r1
        assert rnd1.reviewer_provider == "agy"

    # Even though codex-1 is in quota cooldown, codex-2 is still healthy so Scheduler can dispatch a second problem!
    seed_problems(engine, ["00000000002"])
    spawner = FakeSpawner()
    sched = Scheduler(
        SchedulerDeps(
            engine=engine,
            settings_fn=lambda: settings,
            redis_state=rs,
            sync_fn=lambda: None,
            spawner=spawner,
            account_pool=pool,
        )
    )
    rep = sched.tick()
    assert len(rep.dispatched) == 1

    # Meanwhile Resumer keeps task 1 deferred even when resume_after arrives, because its pinned account codex-1 is still in cooldown
    with session_scope(engine) as s:
        s.get(Task, tid).resume_after = utcnow() - timedelta(seconds=1)
    resumer = Resumer(
        ResumerDeps(
            engine=engine,
            settings_fn=lambda: settings,
            redis_state=rs,
            spawner=spawner,
            account_pool=pool,
        )
    )
    r_rep = resumer.tick()
    assert r_rep["deferred"] == 1
    assert r_rep["resumed"] == 0


def test_reviewer_rate_limit_immediate_failover(engine, tmp_path: Path):
    ring = MasterKeyRing.from_sources(None, generate_master_key(), None)
    rs = RedisState(fakeredis.FakeRedis())
    settings = load_settings(repo_root() / "config.example.json").model_copy(update={"dry_run": True})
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
        adapter_resolver=lambda psnap: StubProviderAdapter(psnap.id),
    )
    _seed_account(engine, ring, "zcode-1", "zai_sub", "coding_plan_key", priority=10)
    _seed_account(engine, ring, "agy-primary", "agy", "cli_oauth", priority=10)
    agy_backup = _seed_account(engine, ring, "agy-backup", "agy", "cli_oauth", priority=20)

    seed_problems(engine, ["00000000009"])
    tid = new_task(engine, "00000000009")
    lean_tpl = tmp_path / "lean-tpl"
    (lean_tpl / ".lake" / "packages").mkdir(parents=True)
    for f in ("lean-toolchain", "lakefile.toml", "lake-manifest.json"):
        (lean_tpl / f).write_text("x", encoding="utf-8")

    attempts: list[str] = []

    def make_runner(lease: AccountLease, **_kw):
        def step(req):
            attempts.append(f"{req.role}:{lease.account.name}")
            if req.role == "prover":
                (req.cwd / "result.json").write_text(json.dumps({"verdict": "proved", "main_theorem": "TLMC.P9.main"}))
                return ok_result(lease.coding_agent, session_id="sess_z1")
            if lease.account.name == "agy-primary":
                return fail_result(lease.coding_agent, FailureKind.rate_limit, code="429")
            return ok_result(lease.coding_agent, session_id="conv_ok", text=PASS_VERDICT)

        return FakeAgentRunner(lease.coding_agent, [step])

    deps = WorkerDeps(
        engine=engine,
        settings_fn=lambda: settings,
        redis_state=rs,
        checker=lambda ws, thm: CheckResult([CheckItem("build", True, "ok")]),
        submitter=None,
        lean_template=lean_tpl,
        runs_base=tmp_path / "runs",
        reviews_base=tmp_path / "reviews",
        archive_base=tmp_path / "archive",
        rules_md="rules",
        account_pool=pool,
        runner_factory=make_runner,
    )
    assert Worker(tid, deps).run() == TaskState.READY_TO_SUBMIT
    assert attempts == ["prover:zcode-1", "reviewer:agy-primary", "reviewer:agy-backup"]
    with session_scope(engine) as s:
        rnd = s.query(Round).filter_by(task_id=tid, n=1).one()
        assert rnd.reviewer_account_id == agy_backup
