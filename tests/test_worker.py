import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

import fakeredis
import pytest

from tests.helpers import make_test_pool
from tlmc.agents.base import FailureKind
from tlmc.agents.fake import FakeAgentRunner, fail_result, ok_result
from tlmc.checker import CheckItem, CheckResult
from tlmc.config import load_settings, repo_root
from tlmc.db.models import AgentRun, Problem, Round, Task
from tlmc.db.repo import ProblemSnapshot, create_task, upsert_problems
from tlmc.db.session import session_scope, utcnow
from tlmc.redis_state import RedisState
from tlmc.states import Pause, TaskState
from tlmc.worker import Worker, WorkerDeps

pytestmark = pytest.mark.integration
GOOD = {"pass": True, "compiled": True, "semantic_match": True, "format_ok": True, "issues": [], "summary": "ok"}
BAD = dict(GOOD, issues=[{"severity": "major", "location": "Main.lean", "description": "weak", "fix_hint": "x"}])


def writes_result(verdict="disproved", unprovable_text=None):
    def step(req):
        data = {"verdict": verdict, "main_theorem": "TLMC.P1.main"}
        if verdict == "unprovable":
            data = {"verdict": "unprovable", "unprovable_category": "ill_defined"}
            (req.cwd / "UNPROVABLE.md").write_text(unprovable_text or "y" * 900)
        (req.cwd / "result.json").write_text(json.dumps(data))
        return ok_result("zcode", session_id="sess_1")
    return step


def review(verdict):
    return lambda req: ok_result("agy", session_id=f"conv-{uuid.uuid4().hex[:4]}", text=json.dumps(verdict))


@pytest.fixture
def setup(engine, tmp_path: Path):
    tpl = tmp_path / "tpl"
    (tpl / ".lake" / "packages" / "mathlib").mkdir(parents=True)
    for n in ("lean-toolchain", "lake-manifest.json", "lakefile.toml"):
        (tpl / n).write_text(n)
    with session_scope(engine) as s:
        upsert_problems(s, [ProblemSnapshot("00000000001", "# 00000000001", "a" * 64, "open", None, [])], utcnow())
        tid = create_task(s, "00000000001").id
    settings = load_settings(repo_root() / "config.example.json").model_copy(update={"dry_run": True})
    call_idx = 0

    def make(prover_steps, reviewer_steps, checks=None, blocked_providers=(), settings_obj=None):
        nonlocal call_idx
        call_idx += 1
        eff = settings_obj or settings
        rs = RedisState(fakeredis.FakeRedis())
        pool, _, _ = make_test_pool(
            engine,
            eff,
            rs,
            tmp_path / f"pool-{call_idx}",
            blocked_providers=blocked_providers,
            reset_at=datetime(2030, 1, 1, tzinfo=UTC),
        )
        prover_runner = FakeAgentRunner("zcode", prover_steps)
        reviewer_runner = FakeAgentRunner("agy", reviewer_steps)
        checks_list = list(checks or [CheckResult([CheckItem("lake_build", True)])])
        deps = WorkerDeps(
            engine=engine,
            settings_fn=lambda: eff,
            redis_state=rs,
            checker=lambda ws, thm: checks_list.pop(0),
            submitter=None,
            lean_template=tpl,
            runs_base=tmp_path / "runs",
            reviews_base=tmp_path / "reviews",
            archive_base=tmp_path / "archive",
            rules_md="## Rules\n",
            account_pool=pool,
            runner_factory=lambda _lease, *, role="prover", **_kw: reviewer_runner if role == "reviewer" else prover_runner,
            heartbeat_s=0.05,
        )
        w = Worker(tid, deps)
        w._prover_runner = prover_runner
        w._reviewer_runner = reviewer_runner
        return w

    return tid, make, settings


def test_happy_path_reaches_ready_to_submit(setup, engine):
    tid, make, _ = setup
    assert make([writes_result()], [review(GOOD)]).run() == TaskState.READY_TO_SUBMIT
    with session_scope(engine) as s:
        t = s.get(Task, tid)
        assert (t.outcome, t.affinity_session_id) == ("disproved", "sess_1")
        assert s.get(Problem, "00000000001").local_status == "ready_to_submit"
        assert s.query(AgentRun).filter_by(task_id=tid).count() == 2


def test_check_failure_then_review_rejection_then_pass(setup, engine):
    tid, make, _ = setup
    w = make(
        [writes_result(), writes_result(), writes_result()],
        [review(BAD), review(GOOD)],
        checks=[
            CheckResult([CheckItem("lake_build", False, "error: x")]),
            CheckResult([CheckItem("lake_build", True)]),
            CheckResult([CheckItem("lake_build", True)]),
        ],
    )
    assert w.run() == TaskState.READY_TO_SUBMIT
    reqs = w._prover_runner.requests
    assert "[check]" in reqs[1].prompt and "[review]" in reqs[2].prompt and reqs[1].resume_session == "sess_1"
    sb_prior = w._reviewer_runner.requests[1].cwd / "PRIOR_REVIEW.json"
    assert sb_prior.exists()
    with session_scope(engine) as s:
        assert s.get(Task, tid).round == 3
        assert s.query(Round).filter_by(task_id=tid).count() == 3


def test_unprovable_records_report(setup, engine):
    tid, make, _ = setup
    assert make([writes_result("unprovable")], []).run() == TaskState.UNPROVABLE
    with session_scope(engine) as s:
        p = s.get(Problem, "00000000001")
        assert p.local_status == "unprovable" and p.unprovable_category == "ill_defined"
        assert Path(p.unprovable_report_path).read_text() == "y" * 900


def test_round_budget_exhaustion(setup, engine):
    tid, make, settings = setup
    tight = settings.model_copy(update={"review": settings.review.model_copy(update={"max_rounds": 2})})
    w = make(
        [writes_result(), writes_result()],
        [],
        checks=[CheckResult([CheckItem("lake_build", False, "e")]), CheckResult([CheckItem("lake_build", False, "e")])],
        settings_obj=tight,
    )
    assert w.run() == TaskState.FAILED_BUDGET
    with session_scope(engine) as s:
        assert s.get(Problem, "00000000001").unprovable_category == "beyond_budget"


def test_quota_pause_from_gate_and_from_agent(setup, engine):
    tid, make, _ = setup
    assert make([], [], blocked_providers={"zai_sub"}).run() == TaskState.PAUSED_QUOTA
    with session_scope(engine) as s:
        t = s.get(Task, tid)
        assert (t.resume_stage, t.resume_after.year) == ("PROVING", 2030)
    reset = datetime(2031, 1, 1, tzinfo=UTC)
    w = make([lambda r: fail_result("zcode", FailureKind.quota, "1310", reset)], [])
    assert w.run() == TaskState.PAUSED_QUOTA  # worker resumes PAUSED_QUOTA -> PROVING first
    with session_scope(engine) as s:
        assert s.get(Task, tid).resume_after == reset


def test_crash_increments_counter(setup, engine):
    tid, make, _ = setup
    assert make([lambda r: fail_result("zcode", FailureKind.crash, "exit_1")], []).run() == TaskState.CRASHED
    with session_scope(engine) as s:
        assert s.get(Task, tid).crash_count == 1


def test_stop_pause_interrupts(setup, engine):
    tid, make, _ = setup
    w = make([], [])
    w.deps.redis_state.set_pause(Pause.stop)
    assert w.run() == TaskState.PAUSED_MANUAL


def test_upstream_solved_aborts(setup, engine):
    tid, make, _ = setup
    with session_scope(engine) as s:
        s.get(Problem, "00000000001").upstream_status = "disproven"
    assert make([], []).run() == TaskState.ABORTED
    with session_scope(engine) as s:
        assert s.get(Problem, "00000000001").local_status == "solved_upstream"
