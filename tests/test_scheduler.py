import fakeredis
import pytest

from tests.helpers import FakeSpawner, Gate, force_state, new_task, seed_problems
from tlmc.config import load_settings, repo_root
from tlmc.db.models import Event, Problem, Task
from tlmc.db.session import session_scope
from tlmc.redis_state import RedisState
from tlmc.services.scheduler import Scheduler, SchedulerDeps
from tlmc.states import Pause

pytestmark = pytest.mark.integration


def cfg(triage=False, **kw):
    s = load_settings(repo_root() / "config.example.json")
    return s.model_copy(update={"triage": s.triage.model_copy(update={"enabled": triage}), **kw})


def make(engine, settings_obj, gate=None, sync=None):
    rs = RedisState(fakeredis.FakeRedis())
    sp = FakeSpawner()
    deps = SchedulerDeps(engine=engine, settings_fn=lambda: settings_obj, redis_state=rs, quota=gate or Gate(),
                         sync_fn=sync or (lambda: None), spawner=sp)
    return Scheduler(deps), rs, sp


def test_dispatches_up_to_capacity_in_id_order(engine):
    seed_problems(engine, ["00000000003", "00000000001", "00000000002"])
    sch, rs, sp = make(engine, cfg(max_parallel=2))
    rep = sch.tick()
    assert rep.synced and len(rep.dispatched) == 2 and rep.skipped is None
    with session_scope(engine) as s:
        tasks = s.query(Task).all()
        assert sorted(t.problem_id for t in tasks) == ["00000000001", "00000000002"]
        assert all(t.pid == 4242 for t in tasks)
    assert len(sp.workers) == 2
    assert sch.tick().skipped == "no capacity"


def test_pause_quota_and_sync_failure_block_dispatch(engine):
    seed_problems(engine, ["00000000001"])
    sch, rs, sp = make(engine, cfg())
    rs.set_pause(Pause.drain)
    assert sch.tick().skipped == "pause drain"
    sch2, _, sp2 = make(engine, cfg(), gate=Gate({"glm"}))
    assert sch2.tick().skipped == "glm quota: weekly remaining 1%"

    def boom():
        raise RuntimeError("git fetch failed")

    sch3, _, sp3 = make(engine, cfg(), sync=boom)
    assert sch3.tick().skipped == "sync failed"
    assert not (sp.workers or sp2.workers or sp3.workers)
    with session_scope(engine) as s:
        assert s.query(Event).filter_by(type="sync_failed").count() >= 1


def test_resumable_tasks_reserve_capacity_and_triage_takes_a_slot(engine):
    seed_problems(engine, ["00000000001", "00000000002", "00000000003"])
    tid = new_task(engine, "00000000001")
    force_state(engine, tid, "PAUSED_QUOTA", resume_stage="PROVING", resume_after=None)
    sch, rs, sp = make(engine, cfg(max_parallel=2, triage=True))
    rep = sch.tick()
    assert rep.triage_spawned and rep.dispatched == [] and sp.triage == 1
    rs.acquire_lock("triage", "other", 60)
    assert sch.tick().skipped == "no capacity"
    assert sp.triage == 1


def test_triage_enabled_waits_for_triage_before_dispatching(engine):
    seed_problems(engine, ["00000000001", "00000000002", "00000000003"])
    sch, rs, sp = make(engine, cfg(max_parallel=4, triage=True))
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


def test_per_role_quota_gates_triage_and_prover_independently(engine):
    seed_problems(engine, ["00000000001", "00000000002"])
    with session_scope(engine) as s:
        s.get(Problem, "00000000001").triage_score = 0.8

    sch1, _, sp1 = make(engine, cfg(max_parallel=4, triage=True), gate=Gate({"triage"}))
    rep1 = sch1.tick()
    assert not rep1.triage_spawned and len(rep1.dispatched) == 1 and sp1.triage == 0 and len(sp1.workers) == 1

    sch2, _, sp2 = make(engine, cfg(max_parallel=4, triage=True), gate=Gate({"prover"}))
    rep2 = sch2.tick()
    assert rep2.triage_spawned and rep2.dispatched == [] and sp2.triage == 1 and sp2.workers == []
