import pytest

from tests.helpers import force_state, new_task, seed_problems
from tlmc.config import load_settings, repo_root
from tlmc.db.models import Problem, Rejection, Submission
from tlmc.db.session import session_scope
from tlmc.rework.repo import create_rework_task, effective_limit, submission_count, unlock

pytestmark = pytest.mark.integration
PID = "00000000001"


def _seed_closed_submission(engine) -> int:
    seed_problems(engine, [PID])
    tid = new_task(engine, PID)
    force_state(engine, tid, "SUBMITTED")
    with session_scope(engine) as s:
        sub = Submission(
            task_id=tid,
            problem_id=PID,
            branch=f"submission-{PID}",
            submission_dir="solutions/x",
            pr_number=1,
            pr_url="https://github.com/o/r/pull/1",
            pr_state="closed",
        )
        s.add(sub)
        s.get(Problem, PID).local_status = "pr_closed"
        s.flush()
        return sub.id


def test_count_limit_and_create_task(engine):
    prev_id = _seed_closed_submission(engine)
    settings = load_settings(repo_root() / "config.example.json")
    with session_scope(engine) as s:
        assert submission_count(s, PID) == 1
        assert effective_limit(settings, s.get(Problem, PID)) == 10
        s.get(Problem, PID).rework_max_submissions = 2
        assert effective_limit(settings, s.get(Problem, PID)) == 2
        t = create_rework_task(s, PID, prev_id, "ctx")
        assert t.state == "QUEUED"
        assert t.rework_of_submission_id == prev_id
        assert t.rework_context == "ctx"
        assert s.get(Problem, PID).local_status == "in_progress"
    with session_scope(engine) as s, pytest.raises(ValueError):
        create_rework_task(s, PID, prev_id, "ctx")


def test_unlock_resets_exhausted(engine):
    prev_id = _seed_closed_submission(engine)
    with session_scope(engine) as s:
        p = s.get(Problem, PID)
        p.local_status = "resubmit_exhausted"
        p.rework_max_submissions = 1
        s.add(Rejection(submission_id=prev_id, problem_id=PID, kind="closed", raw={}, status="exhausted"))
    with session_scope(engine) as s:
        new_lim = unlock(s, PID)
        assert new_lim == 2
        p = s.get(Problem, PID)
        assert p.rework_max_submissions == 2
        assert p.local_status == "pr_closed"
        rej = s.query(Rejection).filter_by(submission_id=prev_id).one()
        assert rej.status == "pending"
