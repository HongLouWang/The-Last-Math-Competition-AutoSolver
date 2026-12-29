from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine

from tlmc.db.models import AgentRun, Base, Problem, Task
from tlmc.db.session import session_scope
from tlmc.stats import StatsParams, compute_stats, compute_usage, resolve_window

NOW = datetime(2026, 12, 29, 8, 0, tzinfo=UTC)


def _engine():
    e = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})
    Base.metadata.create_all(e)
    return e


@pytest.fixture
def eng():
    e = _engine()
    with session_scope(e) as s:
        s.add(Problem(id="00000000001", statement_md="x", statement_sha256="0" * 64, last_synced_at=NOW))
        s.flush()
        t1 = Task(id=uuid.uuid4(), problem_id="00000000001", state="PROVING")
        s.add(t1)
        s.flush()
        s.add_all(
            [
                AgentRun(
                    task_id=t1.id,
                    agent="zcode",
                    role="prover",
                    model="glm-5",
                    provider_id="zai_sub",
                    account_name_snapshot="z1",
                    agent_profile="p-glm",
                    command=[],
                    input_tokens=100,
                    output_tokens=20,
                    cache_hit_tokens=50,
                    cache_miss_tokens=5,
                    cache_write_30m_tokens=1,
                    cache_write_12h_tokens=2,
                    cost_usd=0.5,
                    llm_calls=3,
                    tool_calls=2,
                    started_at=NOW - timedelta(hours=1),
                    ended_at=NOW - timedelta(minutes=50),
                ),
                AgentRun(
                    task_id=t1.id,
                    agent="codex",
                    role="reviewer",
                    model="gpt-5",
                    provider_id="codex_sub",
                    account_name_snapshot="c1",
                    command=[],
                    input_tokens=200,
                    output_tokens=30,
                    cost_usd=0.0,
                    started_at=NOW - timedelta(days=2),
                ),
                AgentRun(
                    agent="agy",
                    role="triage",
                    provider_id="agy",
                    command=[],
                    cost_usd=0.0,
                    llm_calls=1,
                    tool_calls=0,
                    started_at=NOW - timedelta(days=40),
                    ended_at=NOW - timedelta(days=40) + timedelta(seconds=60),
                ),
            ]
        )
    return e


def _usage(eng, **kw):
    with session_scope(eng) as s:
        return compute_usage(s, resolve_window(StatsParams(**kw), NOW), NOW)


def test_totals_all_time(eng):
    t = _usage(eng)["totals"]
    assert t == {
        "runs": 3,
        "input_tokens": 300,
        "output_tokens": 50,
        "cache_hit_tokens": 50,
        "cache_miss_tokens": 5,
        "cache_write_30m_tokens": 1,
        "cache_write_12h_tokens": 2,
        "total_tokens": 350,
        "cost_usd": 0.5,
        "llm_calls": 4,
        "tool_calls": 2,
        "duration_s": 660.0,
        "runs_without_call_counts": 1,
        "runs_without_tokens": 1,
    }


def test_total_tokens_never_includes_cache_tokens():
    e = _engine()
    with session_scope(e) as s:
        s.add(
            AgentRun(
                agent="zcode",
                role="prover",
                command=[],
                input_tokens=None,
                output_tokens=None,
                cache_hit_tokens=1000,
                cache_miss_tokens=1000,
                cache_write_30m_tokens=1000,
                cache_write_12h_tokens=1000,
                started_at=NOW - timedelta(hours=1),
            )
        )
    with session_scope(e) as s:
        u = compute_usage(s, resolve_window(StatsParams(), NOW), NOW)
    assert u["totals"]["total_tokens"] == 0
    assert u["totals"]["cache_hit_tokens"] == 1000
    assert u["totals"]["runs_without_tokens"] == 1
    assert u["breakdowns"]["model"][0]["total_tokens"] == 0
    assert u["daily"][-1]["total_tokens"] == 0


def test_per_task_excludes_triage(eng):
    pt = _usage(eng)["per_task"]
    assert pt == {
        "tasks": 1,
        "avg_total_tokens": 350.0,
        "avg_cost_usd": 0.5,
        "avg_duration_s": 600.0,
        "avg_llm_calls": 3.0,
        "avg_tool_calls": 2.0,
    }


def test_breakdowns(eng):
    b = _usage(eng)["breakdowns"]
    assert set(b) == {"model", "coding_agent", "role", "provider", "account", "agent_profile"}
    assert [r["key"] for r in b["model"]] == ["gpt-5", "glm-5", "unknown"]
    assert {r["key"] for r in b["role"]} == {"prover", "reviewer", "triage"}
    assert {r["key"]: r["runs"] for r in b["agent_profile"]} == {"p-glm": 1, "unknown": 2}
    assert {r["key"]: r["runs"] for r in b["account"]} == {"z1": 1, "c1": 1, "unknown": 1}


@pytest.mark.parametrize(("rng", "runs"), [("24h", 1), ("7d", 2), ("30d", 2), ("all", 3)])
def test_ranges(eng, rng, runs):
    assert _usage(eng, range=rng)["totals"]["runs"] == runs


def test_daily_zero_fill_7d(eng):
    daily = _usage(eng, range="7d")["daily"]
    assert [d["day"] for d in daily][0] == "2026-12-22"
    assert [d["day"] for d in daily][-1] == "2026-12-29"
    assert len(daily) == 8
    assert {d["day"]: d["runs"] for d in daily if d["runs"]} == {"2026-12-27": 1, "2026-12-29": 1}
    assert daily[-1] == {"day": "2026-12-29", "runs": 1, "total_tokens": 120, "cache_hit_tokens": 50, "cost_usd": 0.5}


def test_daily_all_starts_at_first_run(eng):
    daily = _usage(eng)["daily"]
    assert daily[0]["day"] == "2026-11-19"
    assert daily[-1]["day"] == "2026-12-29"
    assert len(daily) == 41


def test_daily_respects_timezone():
    e = _engine()
    with session_scope(e) as s:
        s.add(AgentRun(agent="zcode", role="prover", command=[], started_at=datetime(2026, 12, 28, 20, 0, tzinfo=UTC)))
    params = StatsParams(
        range="custom",
        since=datetime(2026, 12, 28, tzinfo=UTC),
        until=datetime(2026, 12, 30, tzinfo=UTC),
        tz="Asia/Shanghai",
    )
    with session_scope(e) as s:
        daily = compute_usage(s, resolve_window(params, NOW), NOW)["daily"]
    assert [(d["day"], d["runs"]) for d in daily] == [("2026-12-28", 0), ("2026-12-29", 1), ("2026-12-30", 0)]


def test_compute_stats_envelope(eng):
    with session_scope(eng) as s:
        out = compute_stats(s, StatsParams(range="7d", tz="UTC"), now=NOW)
    assert out["generated_at"] == "2026-12-29T08:00:00Z"
    assert out["cached"] is False
    assert out["window"] == {
        "range": "7d",
        "since": "2026-12-22T08:00:00Z",
        "until": "2026-12-29T08:00:00Z",
        "tz": "UTC",
    }
    assert out["outcomes"]["problems_total"] == 1
    assert out["usage"]["totals"]["runs"] == 2


def test_compute_stats_all_window_is_null(eng):
    with session_scope(eng) as s:
        out = compute_stats(s, StatsParams(), now=NOW)
    assert out["window"] == {"range": "all", "since": None, "until": None, "tz": "UTC"}
    assert out["usage"]["totals"]["runs"] == 3


def test_empty_usage():
    e = _engine()
    with session_scope(e) as s:
        u = compute_usage(s, resolve_window(StatsParams(), NOW), NOW)
    assert u["totals"]["runs"] == 0
    assert u["totals"]["cost_usd"] == 0.0
    assert u["per_task"]["tasks"] == 0
    assert u["per_task"]["avg_total_tokens"] is None
    assert u["daily"] == []
    assert all(rows == [] for rows in u["breakdowns"].values())
