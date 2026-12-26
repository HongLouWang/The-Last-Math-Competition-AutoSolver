from datetime import timedelta

import fakeredis
import pytest

from tests.helpers import FakeSpawner, force_state, make_test_pool, new_task, ready_task, seed_problems
from tlmc.config import load_settings, repo_root
from tlmc.db.models import Problem, Task
from tlmc.db.session import session_scope, utcnow
from tlmc.redis_state import RedisState
from tlmc.services.resumer import Resumer, ResumerDeps
from tlmc.states import Pause

pytestmark = pytest.mark.integration
OLD = timedelta(hours=1)
P1, P2 = "00000000001", "00000000002"


def cfg(**kw):
    s = load_settings(repo_root() / "config.example.json")
    # Pin auto submission so the test does not depend on the mode currently set in config.json.
    return s.model_copy(update={"submit": s.submit.model_copy(update={"mode": "auto"}), **kw})


def make(engine, tmp_path, settings_obj=None, blocked_providers=()):
    rs = RedisState(fakeredis.FakeRedis())
    sp = FakeSpawner()
    eff = settings_obj or cfg()
    pool, _, _ = make_test_pool(engine, eff, rs, tmp_path, blocked_providers=blocked_providers)
    deps = ResumerDeps(
        engine=engine,
        settings_fn=lambda: eff,
        redis_state=rs,
        spawner=sp,
        account_pool=pool,
        alive_fn=lambda pid, marker=None: False,
    )
    return Resumer(deps), rs, sp


def test_dead_worker_is_marked_crashed_and_respawned(engine, tmp_path):
    seed_problems(engine, [P1])
    tid = new_task(engine, P1)
    force_state(engine, tid, "PROVING", updated_ago=OLD, pid=999999)
    r, rs, sp = make(engine, tmp_path)
    rep = r.tick()
    assert (rep["crashed"], rep["resumed"]) == (1, 1) and sp.workers == [str(tid)]
    with session_scope(engine) as s:
        t = s.get(Task, tid)
        assert (t.state, t.resume_stage, t.crash_count, t.pid) == ("CRASHED", "PROVING", 1, 4242)


def test_heartbeat_or_recent_update_is_not_a_crash(engine, tmp_path):
    seed_problems(engine, [P1, P2])
    t1, t2 = new_task(engine, P1), new_task(engine, P2)
    force_state(engine, t1, "PROVING", updated_ago=OLD)
    force_state(engine, t2, "REVIEWING")
    r, rs, sp = make(engine, tmp_path)
    rs.heartbeat(str(t1))
    assert r.tick()["crashed"] == 0


def test_crash_budget_exhausted(engine, tmp_path):
    seed_problems(engine, [P1])
    tid = new_task(engine, P1)
    force_state(engine, tid, "CRASHED", resume_stage="PROVING", crash_count=4)
    r, rs, sp = make(engine, tmp_path)
    assert r.tick()["failed"] == 1 and sp.workers == []
    with session_scope(engine) as s:
        assert s.get(Task, tid).state == "FAILED_CRASH"
        p = s.get(Problem, P1)
        assert (p.local_status, p.unprovable_category) == ("unprovable", "other")


def test_quota_paused_resume_respects_gate(engine, tmp_path):
    seed_problems(engine, [P1])
    tid = new_task(engine, P1)
    force_state(engine, tid, "PAUSED_QUOTA", resume_stage="REVIEWING", resume_after=utcnow() - timedelta(minutes=1))
    r, rs, sp = make(engine, tmp_path / "blocked", blocked_providers={"agy"})
    rep = r.tick()
    assert (rep["deferred"], rep["resumed"]) == (1, 0) and sp.workers == []
    with session_scope(engine) as s:
        assert s.get(Task, tid).resume_after > utcnow()
    force_state(engine, tid, "PAUSED_QUOTA", resume_stage="REVIEWING", resume_after=utcnow() - timedelta(minutes=1))
    r2, _, sp2 = make(engine, tmp_path / "open")
    assert r2.tick()["resumed"] == 1 and sp2.workers == [str(tid)]


def test_manual_pause_and_parked_submission(engine, tmp_path):
    seed_problems(engine, [P1, P2])
    t1 = new_task(engine, P1)
    force_state(engine, t1, "PAUSED_MANUAL", resume_stage="PROVING")
    t2 = ready_task(engine, tmp_path, P2)
    r, rs, sp = make(engine, tmp_path / "r1", cfg(dry_run=False))
    rs.set_pause(Pause.stop)
    assert r.tick()["resumed"] == 0 and sp.workers == []
    rs.set_pause(Pause.none)
    rep = r.tick()
    assert (rep["resumed"], rep["submits"]) == (1, 1) and set(sp.workers) == {str(t1), str(t2)}
    r3, _, sp3 = make(engine, tmp_path / "r3", cfg(dry_run=True))
    assert r3.tick()["submits"] == 0
