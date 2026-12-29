from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, select

from tlmc.db.models import Base, Event, Problem, Rejection, Round, Submission, Task
from tlmc.db.session import session_scope
from tlmc.stats import StatsParamError, StatsParams, compute_outcomes, resolve_window

NOW = datetime(2026, 12, 29, 8, 0, tzinfo=UTC)


@pytest.fixture
def eng():
    e = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})
    Base.metadata.create_all(e)
    return e


def _problem(s, n: int, **kw) -> str:
    pid = f"{n:011d}"
    s.add(Problem(id=pid, statement_md="x", statement_sha256="0" * 64, last_synced_at=NOW, **kw))
    s.flush()
    return pid


def _task(s, pid, state, outcome=None, *, minutes_ago=0, round_=1, model=None, agent=None, task_id=None) -> Task:
    t = Task(
        id=task_id or uuid.uuid4(),
        problem_id=pid,
        state=state,
        outcome=outcome,
        round=round_,
        created_at=NOW - timedelta(minutes=minutes_ago),
        last_prover_model=model,
        last_prover_coding_agent=agent,
    )
    s.add(t)
    s.flush()
    return t


def test_resolve_window_validation():
    assert resolve_window(StatsParams(), NOW).since is None
    w = resolve_window(StatsParams(range="7d", tz="Asia/Shanghai"), NOW)
    assert (w.since, w.until, w.tz.key) == (NOW - timedelta(days=7), NOW, "Asia/Shanghai")
    for params, code in [
        (StatsParams(range="1y"), "invalid_range"),
        (StatsParams(range="custom"), "invalid_range"),
        (StatsParams(range="custom", since=NOW, until=NOW), "invalid_range"),
        (StatsParams(tz="Mars/Base"), "invalid_tz"),
        (StatsParams(tz=""), "invalid_tz"),
    ]:
        with pytest.raises(StatsParamError) as ei:
            resolve_window(params, NOW)
        assert ei.value.code == code
        assert isinstance(ei.value, ValueError)
    naive = resolve_window(StatsParams(range="custom", since=datetime(2026, 12, 1)), NOW)
    assert naive.since == datetime(2026, 12, 1, tzinfo=UTC) and naive.until == NOW


def test_outcome_classes_dedup_and_success(eng):
    with session_scope(eng) as s:
        p1 = _problem(s, 1)
        _task(s, p1, "FAILED_BUDGET", minutes_ago=60, model="glm-5", agent="zcode")
        _task(s, p1, "SUBMITTED", "proved", minutes_ago=10, model="glm-5", agent="zcode")
        _task(s, _problem(s, 2), "SUBMITTED", "disproved", model="glm-5", agent="zcode")
        _task(
            s, _problem(s, 3, unprovable_category="ill_defined"), "UNPROVABLE", "unprovable", model="gpt-5", agent="codex"
        )
        _task(s, _problem(s, 4), "UNPROVABLE", "unprovable")
        _task(s, _problem(s, 5), "ABORTED", model="gpt-5", agent="codex")
        _task(s, _problem(s, 6), "PROVING")
        _problem(s, 7)
    with session_scope(eng) as s:
        out = compute_outcomes(s)
    assert (out["problems_total"], out["problems_attempted"], out["problems_never_attempted"]) == (7, 6, 1)
    bp = out["by_problem"]
    assert {k: bp[k] for k in ("proved", "disproved", "unprovable", "no_conclusion", "in_progress")} == {
        "proved": 1,
        "disproved": 1,
        "unprovable": 2,
        "no_conclusion": 1,
        "in_progress": 1,
    }
    assert bp["unprovable_by_category"]["ill_defined"] == 1
    assert bp["unprovable_by_category"]["unknown"] == 1
    assert out["by_task"]["no_conclusion"] == 2
    by_model = out["success"]["by_model"]
    assert [r["key"] for r in by_model] == ["glm-5", "gpt-5", "unknown"]
    assert by_model[0] == {
        "key": "glm-5",
        "tasks": 3,
        "proved": 1,
        "disproved": 1,
        "unprovable": 0,
        "no_conclusion": 1,
        "success_rate": 0.6667,
    }
    assert by_model[1]["success_rate"] == 0.0
    assert {r["key"]: r["tasks"] for r in out["success"]["by_agent"]} == {"zcode": 3, "codex": 2, "unknown": 1}


def test_latest_task_tie_break_uses_id(eng):
    # Same created_at: the larger id wins (tasks.created_at DESC, id DESC), whatever the row order.
    with session_scope(eng) as s:
        p1, p2 = _problem(s, 1), _problem(s, 2)
        _task(s, p1, "SUBMITTED", "disproved", task_id=uuid.UUID("ffffffff-0000-0000-0000-000000000001"))
        _task(s, p1, "SUBMITTED", "proved", task_id=uuid.UUID("00000000-0000-0000-0000-000000000001"))
        _task(s, p2, "SUBMITTED", "proved", task_id=uuid.UUID("00000000-0000-0000-0000-000000000002"))
        _task(s, p2, "SUBMITTED", "disproved", task_id=uuid.UUID("ffffffff-0000-0000-0000-000000000002"))
    with session_scope(eng) as s:
        bp = compute_outcomes(s)["by_problem"]
    assert (bp["disproved"], bp["proved"]) == (2, 0)


def test_latest_task_naive_sqlite_datetimes(eng):
    # SQLite hands back naive datetimes; ordering must still follow created_at, not the id.
    with session_scope(eng) as s:
        pid = _problem(s, 1)
        _task(s, pid, "SUBMITTED", "proved", minutes_ago=5, task_id=uuid.UUID("ffffffff-0000-0000-0000-000000000001"))
        _task(s, pid, "SUBMITTED", "disproved", minutes_ago=1, task_id=uuid.UUID("00000000-0000-0000-0000-000000000001"))
    with session_scope(eng) as s:
        assert s.scalar(select(Task.created_at).limit(1)).tzinfo is None
        bp = compute_outcomes(s)["by_problem"]
    assert (bp["disproved"], bp["proved"]) == (1, 0)


def test_triage_counts_and_histogram(eng):
    with session_scope(eng) as s:
        _problem(s, 1, triage_score=0.05, triage_notes={"score": 0.05})
        _problem(s, 2, triage_score=0.3, triage_notes={"score": 0.3})
        _problem(s, 3, triage_score=1.0, triage_notes={"score": 1.0})
        _problem(s, 4, triage_score=0.0, triage_notes={"missing": True})
        _problem(s, 5)
        for typ in ("triage_batch", "triage_batch", "triage_failed", "triage_unparseable", "other"):
            s.add(Event(type=typ, payload={}))
    with session_scope(eng) as s:
        tri = compute_outcomes(s)["triage"]
    assert (tri["scored"], tri["missing"], tri["untriaged"]) == (3, 1, 1)
    assert (tri["batches"], tri["failed_batches"]) == (2, 2)
    assert [b["count"] for b in tri["histogram"]] == [1, 0, 0, 1, 0, 0, 0, 0, 0, 1]
    assert tri["histogram"][0] == {"lo": 0.0, "hi": 0.1, "count": 1}


def test_review_rates_and_rounds(eng):
    with session_scope(eng) as s:
        a = _task(s, _problem(s, 1), "SUBMITTED", "proved", round_=2)
        b = _task(s, _problem(s, 2), "FAILED_BUDGET", round_=3)
        c = _task(s, _problem(s, 3), "PROVING", round_=1)
        s.add_all(
            [
                Round(task_id=a.id, n=1, status="rejected", review_verdict={"pass": False}),
                Round(task_id=a.id, n=2, status="accepted", review_verdict={"pass": True}),
                Round(task_id=b.id, n=1, status="rejected", review_verdict={"pass": False}),
                Round(task_id=c.id, n=1, status="proving"),
            ]
        )
    with session_scope(eng) as s:
        rv = compute_outcomes(s)["review"]
    assert rv == {
        "reviewed_rounds": 3,
        "accepted_rounds": 1,
        "round_pass_rate": 0.3333,
        "reviewed_tasks": 2,
        "accepted_tasks": 1,
        "task_pass_rate": 0.5,
        "avg_rounds_to_accept": 2.0,
        "avg_rounds_all": 2.5,
    }


def test_empty_db_rates_are_null(eng):
    with session_scope(eng) as s:
        out = compute_outcomes(s)
    assert out["review"]["round_pass_rate"] is None
    assert out["review"]["task_pass_rate"] is None
    assert out["review"]["avg_rounds_to_accept"] is None
    assert out["review"]["avg_rounds_all"] is None
    assert out["success"] == {"by_model": [], "by_agent": []}
    assert out["problems_total"] == 0


def test_pr_funnel(eng):
    with session_scope(eng) as s:
        p1, p2 = _problem(s, 1), _problem(s, 2)
        t1 = _task(s, p1, "SUBMITTED", "proved")
        t2 = _task(s, p2, "SUBMITTED", "proved", minutes_ago=30)
        t3 = _task(s, p2, "SUBMITTED", "proved")
        s.add_all(
            [
                Submission(id=1, task_id=t1.id, problem_id=p1, branch="b1", submission_dir="d", pr_state="merged"),
                Submission(id=2, task_id=t2.id, problem_id=p2, branch="b2", submission_dir="d", pr_state="closed"),
                Submission(
                    id=3,
                    task_id=t3.id,
                    problem_id=p2,
                    branch="b3",
                    submission_dir="d",
                    pr_state="open",
                    attempt_no=2,
                    rework_of_submission_id=2,
                ),
            ]
        )
        s.flush()
        s.add(Rejection(submission_id=2, problem_id=p2, kind="closed"))
    with session_scope(eng) as s:
        prs = compute_outcomes(s)["prs"]
    assert prs == {
        "submitted": 3,
        "open": 1,
        "merged": 1,
        "closed": 1,
        "rework_submissions": 1,
        "rejections": 1,
        "problems_merged": 1,
    }
