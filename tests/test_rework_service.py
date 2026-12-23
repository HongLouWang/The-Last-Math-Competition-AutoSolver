import fakeredis
import pytest

from tests.helpers import FakeSpawner, force_state, new_task, seed_problems
from tlmc.config import load_settings, repo_root
from tlmc.db.models import Problem, Rejection, Submission, Task
from tlmc.db.session import session_scope
from tlmc.redis_state import RedisState
from tlmc.rework.repo import unlock
from tlmc.rework.service import ReworkDeps, ReworkService
from tlmc.rework.summarizer import Summary
from tlmc.states import Pause

pytestmark = pytest.mark.integration
PID = "00000000001"


class _FakeGh:
    def __init__(self, views: dict[int, dict]):
        self.views = views

    def pr_view(self, repo, n):
        return self.views[n]

    def pr_inline_comments(self, repo, n):
        return []

    def pr_failed_log(self, repo, run_id):
        return ""


class _FixedSummarizer:
    def __init__(self, summary: Summary):
        self.summary = summary

    def summarize(self, raw: dict) -> Summary:
        return self.summary


def _seed_sub(engine, pid: str, pr_number: int, pr_state: str, *, attempt_no: int = 1, comments=None) -> int:
    tid = new_task(engine, pid)
    force_state(engine, tid, "SUBMITTED")
    with session_scope(engine) as s:
        sub = Submission(
            task_id=tid,
            problem_id=pid,
            branch=f"submission-{pid}-r{attempt_no}",
            submission_dir="solutions/x",
            pr_number=pr_number,
            pr_url=f"https://github.com/o/r/pull/{pr_number}",
            pr_state=pr_state,
            pr_comments=comments or [],
            attempt_no=attempt_no,
        )
        s.add(sub)
        s.get(Problem, pid).local_status = "pr_closed" if pr_state == "closed" else "submitted"
        s.flush()
        return sub.id


def _make_service(engine, settings, gh, summarizer):
    spawner = FakeSpawner()
    rs = RedisState(fakeredis.FakeRedis())
    svc = ReworkService(
        ReworkDeps(engine=engine, settings_fn=lambda: settings, redis_state=rs, gh=gh, spawner=spawner, summarizer=summarizer)
    )
    return svc, spawner, rs


def test_closed_pr_creates_rework_task_and_finishes(engine):
    seed_problems(engine, [PID])
    sub_id = _seed_sub(engine, PID, 10, "closed")
    settings = load_settings(repo_root() / "config.example.json")
    gh = _FakeGh({10: {"state": "CLOSED", "comments": [{"author": {"login": "m"}, "body": "uses sorry"}], "reviews": []}})
    svc, spawner, _ = _make_service(engine, settings, gh, _FixedSummarizer(Summary("lean_error", "sorry", ["fix"], True)))

    rep = svc.tick()
    assert rep["detected"] == 1 and rep["queued"] == 1
    assert len(spawner.workers) == 1
    with session_scope(engine) as s:
        rej = s.query(Rejection).filter_by(submission_id=sub_id).one()
        assert rej.status == "reworking"
        assert s.get(Problem, PID).local_status == "in_progress"

    # Mark rework task UNPROVABLE -> rejection becomes failed
    force_state(engine, spawner.workers[0], "UNPROVABLE")
    rep2 = svc.tick()
    assert rep2["finished"] == 1
    with session_scope(engine) as s:
        assert s.query(Rejection).filter_by(submission_id=sub_id).one().status == "failed"


def test_unknown_reason_does_not_spawn(engine):
    seed_problems(engine, [PID])
    _seed_sub(engine, PID, 11, "closed")
    settings = load_settings(repo_root() / "config.example.json")
    gh = _FakeGh({11: {"state": "CLOSED", "comments": [], "reviews": []}})
    svc, spawner, _ = _make_service(engine, settings, gh, _FixedSummarizer(Summary("unknown", "", [], False)))

    rep = svc.tick()
    assert rep["detected"] == 1 and rep["unknown"] == 1 and rep["queued"] == 0
    assert spawner.workers == []


def test_limit_exhaustion_and_unlock(engine):
    seed_problems(engine, [PID])
    _seed_sub(engine, PID, 12, "closed", attempt_no=1)
    settings = load_settings(repo_root() / "config.example.json")
    settings = settings.model_copy(update={"rework": settings.rework.model_copy(update={"max_submissions_per_problem": 1})})
    gh = _FakeGh({12: {"state": "CLOSED", "comments": [{"author": {"login": "m"}, "body": "fix"}], "reviews": []}})
    svc, spawner, _ = _make_service(engine, settings, gh, _FixedSummarizer(Summary("lean_error", "fix", ["a"], True)))

    rep = svc.tick()
    assert rep["exhausted"] == 1 and rep["queued"] == 0 and spawner.workers == []
    with session_scope(engine) as s:
        assert s.get(Problem, PID).local_status == "resubmit_exhausted"
        unlock(s, PID)

    rep2 = svc.tick()
    assert rep2["queued"] == 1 and len(spawner.workers) == 1


def test_pause_and_disabled_gate(engine):
    seed_problems(engine, [PID])
    _seed_sub(engine, PID, 13, "closed")
    settings = load_settings(repo_root() / "config.example.json")
    disabled = settings.model_copy(update={"rework": settings.rework.model_copy(update={"enabled": False})})
    gh = _FakeGh({13: {"state": "CLOSED", "comments": [{"author": {"login": "m"}, "body": "fix"}], "reviews": []}})
    svc, spawner, rs = _make_service(engine, disabled, gh, _FixedSummarizer(Summary("lean_error", "fix", ["a"], True)))
    assert svc.tick() == {}

    svc2, spawner2, rs2 = _make_service(engine, settings, gh, _FixedSummarizer(Summary("lean_error", "fix", ["a"], True)))
    rs2.set_pause(Pause.drain)
    rep = svc2.tick()
    assert rep["detected"] == 1 and rep["queued"] == 0 and spawner2.workers == []
