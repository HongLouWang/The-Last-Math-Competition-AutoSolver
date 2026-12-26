import uuid

import fakeredis
import pytest

from tests.helpers import FakeSpawner, force_state, make_test_pool, new_task, seed_problems
from tlmc.config import load_settings, repo_root
from tlmc.db.models import Account, Event, Problem, RoleRoute, Task
from tlmc.db.session import session_scope
from tlmc.redis_state import RedisState
from tlmc.routing.repo import RoutingRepository
from tlmc.services.scheduler import Scheduler, SchedulerDeps
from tlmc.states import Pause

pytestmark = pytest.mark.integration


def cfg(**kw):
    s = load_settings(repo_root() / "config.example.json")
    return s.model_copy(update=kw) if kw else s


def make(engine, tmp_path, settings_obj, *, triage: bool = False, blocked_providers=(), sync=None):
    rs = RedisState(fakeredis.FakeRedis())
    sp = FakeSpawner()
    pool, ring, cache = make_test_pool(engine, settings_obj, rs, tmp_path, blocked_providers=blocked_providers)
    with session_scope(engine) as s:
        route = s.get(RoleRoute, "triage")
        if route is not None:
            route.enabled = triage
    cache.invalidate()
    deps = SchedulerDeps(
        engine=engine,
        settings_fn=lambda: settings_obj,
        redis_state=rs,
        sync_fn=sync or (lambda: None),
        spawner=sp,
        account_pool=pool,
    )
    return Scheduler(deps), rs, sp, pool, ring, cache


def test_dispatches_up_to_capacity_in_id_order(engine, tmp_path):
    seed_problems(engine, ["00000000003", "00000000001", "00000000002"])
    sch, rs, sp, *_ = make(engine, tmp_path, cfg(max_parallel=2))
    rep = sch.tick()
    assert rep.synced and len(rep.dispatched) == 2 and rep.skipped is None
    with session_scope(engine) as s:
        tasks = s.query(Task).all()
        assert sorted(t.problem_id for t in tasks) == ["00000000001", "00000000002"]
        assert all(t.pid == 4242 for t in tasks)
    assert len(sp.workers) == 2
    assert sch.tick().skipped == "no capacity"


def test_pause_quota_and_sync_failure_block_dispatch(engine, tmp_path):
    seed_problems(engine, ["00000000001"])
    sch, rs, sp, *_ = make(engine, tmp_path / "s1", cfg())
    rs.set_pause(Pause.drain)
    assert sch.tick().skipped == "pause drain"
    sch2, _, sp2, *_ = make(engine, tmp_path / "s2", cfg(), blocked_providers={"zai_sub"})
    assert sch2.tick().skipped == "no healthy prover account slots"

    def boom():
        raise RuntimeError("git fetch failed")

    sch3, _, sp3, *_ = make(engine, tmp_path / "s3", cfg(), sync=boom)
    assert sch3.tick().skipped == "sync failed"
    assert not (sp.workers or sp2.workers or sp3.workers)
    with session_scope(engine) as s:
        assert s.query(Event).filter_by(type="sync_failed").count() >= 1


def test_resumable_tasks_reserve_capacity_and_triage_takes_a_slot(engine, tmp_path):
    seed_problems(engine, ["00000000001", "00000000002", "00000000003"])
    tid = new_task(engine, "00000000001")
    force_state(engine, tid, "PAUSED_QUOTA", resume_stage="PROVING", resume_after=None)
    sch, rs, sp, *_ = make(engine, tmp_path, cfg(max_parallel=2), triage=True)
    rep = sch.tick()
    assert rep.triage_spawned and rep.dispatched == [] and sp.triage == 1
    rs.acquire_lock("triage", "other", 60)
    assert sch.tick().skipped == "no capacity"
    assert sp.triage == 1


def test_triage_enabled_waits_for_triage_before_dispatching(engine, tmp_path):
    seed_problems(engine, ["00000000001", "00000000002", "00000000003"])
    sch, rs, sp, *_ = make(engine, tmp_path, cfg(max_parallel=4), triage=True)
    rep1 = sch.tick()
    assert rep1.triage_spawned and rep1.dispatched == [] and sp.triage == 1 and sp.workers == []
    rs.acquire_lock("triage", "other", 60)
    rep2 = sch.tick()
    assert rep2.skipped == "waiting for triage" and rep2.dispatched == [] and sp.triage == 1 and sp.workers == []
    rs.release_lock("triage", "other")
    with session_scope(engine) as s:
        s.get(Problem, "00000000002").triage_score = 0.9
        s.get(Problem, "00000000003").triage_score = 0.4
    rep3 = sch.tick()
    assert rep3.triage_spawned and len(rep3.dispatched) == 2 and sp.triage == 2
    with session_scope(engine) as s:
        tasks = s.query(Task).all()
        assert sorted(t.problem_id for t in tasks) == ["00000000002", "00000000003"]


def test_per_role_quota_gates_triage_and_prover_independently(engine, tmp_path):
    seed_problems(engine, ["00000000001", "00000000002"])
    with session_scope(engine) as s:
        s.get(Problem, "00000000001").triage_score = 0.8

    # Route triage to minimax_sub and prover to zai_sub so each role's quota gates independently
    sch1, _, sp1, _pool1, ring1, cache1 = make(
        engine, tmp_path / "g1", cfg(max_parallel=4), triage=True, blocked_providers={"minimax_sub"}
    )
    repo1 = RoutingRepository(engine, cache1)
    repo1.upsert_profile("mcode-triage", "mcode", "minimax_sub", "MiniMax-M2", "low", [], actor="test")
    repo1.update_role_route("triage", enabled=True, steps=["mcode-triage"], actor="test")
    with session_scope(engine) as s:
        aid = uuid.uuid4()
        enc, sha = ring1.encrypt_json(aid, "minimax_sub", {"api_key": "mm-key"})
        s.add(
            Account(
                id=aid,
                name="test-minimax",
                provider_id="minimax_sub",
                auth_method="coding_plan_key",
                max_concurrent=4,
                encrypted_credentials=enc,
                credentials_sha256=sha,
            )
        )

    rep1 = sch1.tick()
    assert not rep1.triage_spawned and len(rep1.dispatched) == 1 and sp1.triage == 0 and len(sp1.workers) == 1

    # Now block zai_sub (prover) while minimax_sub (triage) is healthy
    sch2, _, sp2, _pool2, ring2, cache2 = make(
        engine, tmp_path / "g2", cfg(max_parallel=4), triage=True, blocked_providers={"zai_sub"}
    )
    with session_scope(engine) as s:
        acct = s.query(Account).filter_by(name="test-minimax").one()
        acct.encrypted_credentials, acct.credentials_sha256 = ring2.encrypt_json(
            acct.id, "minimax_sub", {"api_key": "mm-key"}
        )
    cache2.invalidate()
    rep2 = sch2.tick()
    assert rep2.triage_spawned and rep2.dispatched == [] and sp2.triage == 1 and sp2.workers == []
