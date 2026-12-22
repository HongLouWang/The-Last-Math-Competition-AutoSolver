from datetime import timedelta
from pathlib import Path

import fakeredis
import pytest

from tests.helpers import make_agy_home, make_zcode_home, new_task, seed_problems
from tlmc.archiver.service import ArchiveRoots, archive_run, archiver_tick, backfill
from tlmc.db.models import AgentRun, AgentStep, Artifact, Round, Task
from tlmc.db.session import session_scope, utcnow
from tlmc.redis_state import RedisState

pytestmark = pytest.mark.integration
PID = "00000000001"
KINDS = ["text", "thinking", "tool_call", "tool_result", "text"]


def test_archive_zcode_and_agy_runs(engine, tmp_path: Path):
    start = utcnow() - timedelta(minutes=1)
    seed_problems(engine, [PID])
    tid = new_task(engine, PID)
    ws = tmp_path / "runs" / PID / str(tid)
    (ws / "submission" / "lean" / ".lake").mkdir(parents=True)
    (ws / "submission" / "lean" / "Main.lean").write_text("theorem x : True := trivial")
    (ws / "result.json").write_text("{}")
    (ws / ".tlmc" / "logs").mkdir(parents=True)
    (ws / ".tlmc" / "logs" / "zcode-prover-1.out").write_text("{}")
    sb = tmp_path / "reviews" / str(tid) / "round-1"
    sb.mkdir(parents=True)
    (sb.parent / "logs-1").mkdir()
    (sb.parent / "logs-1" / "agy.out").write_text("{}")
    roots = ArchiveRoots(tmp_path / "archive", make_zcode_home(tmp_path / "zc", "sess_1", ws, start),
                         make_agy_home(tmp_path / "agy", "conv-1"))
    with session_scope(engine) as s:
        s.get(Task, tid).workspace_path = str(ws)
        s.add(Round(task_id=tid, n=1, status="accepted", check_result={"ok": True, "items": []},
                    review_verdict={"pass": True}))
        z = AgentRun(task_id=tid, round_n=1, agent="zcode", role="prover", session_id="sess_1", command=["zcode"],
                     cwd=str(ws), started_at=start, ended_at=utcnow())
        a = AgentRun(task_id=tid, round_n=1, agent="agy", role="reviewer", session_id="conv-1", command=["agy"],
                     cwd=str(sb), started_at=start, ended_at=utcnow())
        s.add_all([z, a])
        s.flush()
        zid, aid = z.id, a.id
    assert archive_run(engine, zid, roots) > 0
    assert archive_run(engine, aid, roots) > 0
    n_again = archive_run(engine, zid, roots)
    with session_scope(engine) as s:
        zsteps = s.query(AgentStep).filter_by(agent_run_id=zid).order_by(AgentStep.step_idx).all()
        assert [x.kind for x in zsteps] == KINDS
        asteps = s.query(AgentStep).filter_by(agent_run_id=aid).order_by(AgentStep.step_idx).all()
        assert [x.kind for x in asteps] == KINDS
        zkinds = {x.kind for x in s.query(Artifact).filter_by(agent_run_id=zid)}
        assert {"transcript", "rollout", "memory", "agent_log", "workspace_snapshot", "review"} <= zkinds
        assert s.query(Artifact).filter_by(agent_run_id=zid).count() == n_again
        akinds = {x.kind for x in s.query(Artifact).filter_by(agent_run_id=aid)}
        assert {"transcript", "agent_state", "agent_log", "review"} <= akinds
        run = s.get(AgentRun, zid)
        assert run.archived and run.archive_path.endswith(f"{PID}/{tid}/round-1")
    assert (roots.archive / PID / str(tid) / "round-1" / "workspace" / f"run-{zid}.tar.zst").exists()


def test_archiver_tick_and_backfill(engine, tmp_path: Path):
    seed_problems(engine, [PID])
    tid = new_task(engine, PID)
    with session_scope(engine) as s:
        run = AgentRun(task_id=tid, round_n=1, agent="zcode", role="prover", command=["zcode"],
                       started_at=utcnow() - timedelta(hours=2), ended_at=utcnow() - timedelta(hours=1))
        s.add(run)
        s.flush()
        rid = run.id
    rs = RedisState(fakeredis.FakeRedis())
    assert backfill(engine, rs) == 1
    roots = ArchiveRoots(tmp_path / "archive", tmp_path / "zc", tmp_path / "agy")
    assert archiver_tick(engine, rs, roots, timeout=1) is True
    assert archiver_tick(engine, rs, roots, timeout=1) is False
    with session_scope(engine) as s:
        assert s.get(AgentRun, rid).archived
