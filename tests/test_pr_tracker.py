import pytest

from tests.helpers import force_state, new_task, seed_problems
from tlmc import hooks
from tlmc.db.models import Problem, Submission
from tlmc.db.session import session_scope
from tlmc.gh import GhError
from tlmc.services.pr_tracker import poll_once

pytestmark = pytest.mark.integration
IDS = ["00000000001", "00000000002", "00000000003"]


class FakeGh:
    def __init__(self, views):
        self.views = views

    def pr_view(self, repo, number):
        v = self.views[number]
        if isinstance(v, Exception):
            raise v
        return v


def seed(engine):
    seed_problems(engine, IDS)
    with session_scope(engine) as s:
        pass
    for n, pid in enumerate(IDS, start=1):
        tid = new_task(engine, pid)
        force_state(engine, tid, "SUBMITTED")
        with session_scope(engine) as s:
            s.add(Submission(task_id=tid, problem_id=pid, branch=f"submission-{pid}", submission_dir="solutions/x",
                             pr_number=n, pr_url=f"u{n}", pr_state="open"))
            s.get(Problem, pid).local_status = "submitted"


def test_poll_updates_states_and_fires_hooks(engine):
    seed(engine)
    merged, closed = [], []
    views = {
        1: {"state": "MERGED", "mergedAt": "2026-12-23T00:00:00Z",
            "comments": [{"author": {"login": "lidangzzz"}, "body": "LGTM", "createdAt": "2026-12-22T23:00:00Z"}],
            "reviews": []},
        2: {"state": "CLOSED", "closedAt": "2026-12-23T01:00:00Z", "comments": [],
            "reviews": [{"author": {"login": "x"}, "state": "CHANGES_REQUESTED", "body": "wrong",
                         "submittedAt": "2026-12-23T00:30:00Z"}]},
        3: GhError("api down"),
    }
    rep = poll_once(engine, FakeGh(views), "RSI-Labs/x", merged_hook=merged.append, closed_hook=closed.append)
    assert rep == {"polled": 2, "merged": 1, "closed": 1, "errors": 1}
    assert [m.pr_number for m in merged] == [1] and [c.pr_number for c in closed] == [2]
    with session_scope(engine) as s:
        s1 = s.query(Submission).filter_by(pr_number=1).one()
        assert s1.pr_state == "merged" and s1.merged_at is not None and s1.pr_comments[0]["body"] == "LGTM"
        s2 = s.query(Submission).filter_by(pr_number=2).one()
        assert s2.pr_state == "closed" and s2.pr_comments[0]["state"] == "CHANGES_REQUESTED"
        assert s.get(Problem, IDS[0]).local_status == "merged"
        assert s.get(Problem, IDS[1]).local_status == "pr_closed"
        assert s.query(Submission).filter_by(pr_number=3).one().last_polled_at is None
    views[3] = {"state": "OPEN", "comments": [], "reviews": []}
    rep = poll_once(engine, FakeGh(views), "RSI-Labs/x", merged_hook=merged.append, closed_hook=closed.append)
    assert rep == {"polled": 1, "merged": 0, "closed": 0, "errors": 0}


def test_default_hooks_are_noops():
    assert hooks.on_pr_merged(object()) is None
    assert hooks.on_pr_closed(object()) is None
