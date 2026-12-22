import pytest
from sqlalchemy import select

from tlmc.db.models import Event, Problem
from tlmc.db.repo import (
    IllegalTransition,
    ProblemSnapshot,
    create_task,
    reset_problem,
    select_candidates,
    set_unprovable,
    transition,
    upsert_problems,
)
from tlmc.db.session import session_scope, utcnow
from tlmc.states import TaskState

pytestmark = pytest.mark.integration


def snap(pid, status="open", sha="a" * 64, prs=None):
    return ProblemSnapshot(pid, f"# {pid}", sha, status, None, prs or [])


def test_upsert_counts_and_statuses(engine):
    with session_scope(engine) as s:
        c = upsert_problems(s, [snap("00000000001"), snap("00000000002", "proven")], utcnow())
        assert (c.new, c.newly_solved) == (2, 0)
    with session_scope(engine) as s:
        c = upsert_problems(
            s, [snap("00000000001", "disproven", sha="b" * 64), snap("00000000002", "proven")], utcnow()
        )
        assert (c.new, c.newly_solved, c.statement_changed) == (0, 1, 1)
        p1 = s.get(Problem, "00000000001")
        assert p1.local_status == "solved_upstream"
        assert s.get(Problem, "00000000002").local_status == "solved_upstream"


def test_candidates_exclude_unavailable_and_foreign_prs(engine):
    with session_scope(engine) as s:
        upsert_problems(
            s,
            [
                snap("00000000002"),
                snap("00000000003"),
                snap("00000000004", prs=[{"number": 9}]),
                snap("00000000005"),
                snap("00000000006"),
            ],
            utcnow(),
        )
        s.get(Problem, "00000000002").triage_score = 0.4
        s.get(Problem, "00000000005").triage_score = 0.9
        set_unprovable(s, "00000000006", "ill_defined", "/x/UNPROVABLE.md")
    with session_scope(engine) as s:
        assert select_candidates(s, 10, "id") == ["00000000002", "00000000003", "00000000005"]
        assert select_candidates(s, 10, "triage") == ["00000000005", "00000000002"]


def test_task_transitions_write_events(engine):
    with session_scope(engine) as s:
        upsert_problems(s, [snap("00000000007")], utcnow())
        t = create_task(s, "00000000007")
        tid = t.id
        assert s.get(Problem, "00000000007").local_status == "in_progress"
    with session_scope(engine) as s:
        transition(s, tid, TaskState.PROVING)
        with pytest.raises(IllegalTransition):
            transition(s, tid, TaskState.SUBMITTED)
    with session_scope(engine) as s:
        types = s.scalars(select(Event.type).where(Event.task_id == tid)).all()
        assert types.count("transition") == 2  # QUEUED creation + PROVING


def test_reset_problem(engine):
    with session_scope(engine) as s:
        upsert_problems(s, [snap("00000000008")], utcnow())
        set_unprovable(s, "00000000008", "beyond_budget", None)
    with session_scope(engine) as s:
        reset_problem(s, "00000000008")
        p = s.get(Problem, "00000000008")
        assert (p.local_status, p.unprovable_category) == ("available", None)
