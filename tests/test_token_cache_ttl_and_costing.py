from __future__ import annotations

import pytest

from tlmc.agents.base import (
    ModelPricing,
    TokenUsage,
    TokenUsageAccumulator,
    _parse_ttl_seconds,
    compute_model_cost_usd,
    parse_usage_tokens,
)
from tlmc.archiver.steps import zcode_steps


def test_parse_ttl_seconds_variants():
    assert _parse_ttl_seconds(300) == 300
    assert _parse_ttl_seconds(1800) == 1800
    assert _parse_ttl_seconds(3600.0) == 3600
    assert _parse_ttl_seconds("5m") == 300
    assert _parse_ttl_seconds("15m") == 900
    assert _parse_ttl_seconds("30m") == 1800
    assert _parse_ttl_seconds("1h") == 3600
    assert _parse_ttl_seconds("12h") == 43200
    assert _parse_ttl_seconds("24h") == 86400
    assert _parse_ttl_seconds("1800s") == 1800
    assert _parse_ttl_seconds(" 30M ") == 1800
    assert _parse_ttl_seconds(True) is None
    assert _parse_ttl_seconds(None) is None
    assert _parse_ttl_seconds("invalid") is None


def test_parse_usage_tokens_explicit_30m_and_12h_cache_writes():
    # Anthropic / gateway payload with 5m (<=30m) and 1h (>30m -> 12h bucket) ephemeral creation breakdown
    usage = {
        "input_tokens": 100_000,
        "output_tokens": 50_000,
        "cache_read_input_tokens": 400_000,
        "cache_creation_input_tokens": 300_000,
        "cache_creation": {
            "ephemeral_5m_input_tokens": 100_000,
            "ephemeral_1h_input_tokens": 200_000,
        },
    }
    tok = parse_usage_tokens(usage, input_includes_cache=False)
    assert tok.cache_miss_tokens == 100_000  # pure uncached non-write input (no double counting!)
    assert tok.cache_hit_tokens == 400_000
    assert tok.cache_write_30m_tokens == 100_000
    assert tok.cache_write_12h_tokens == 200_000
    assert tok.input_tokens == 800_000
    assert tok.output_tokens == 50_000


def test_parse_usage_tokens_unclassified_cache_write_defaults_to_12h():
    usage = {
        "input_tokens": 50_000,
        "output_tokens": 10_000,
        "cache": {"read": 200_000, "write": 150_000},
    }
    tok = parse_usage_tokens(usage, input_includes_cache=False)
    assert tok.cache_miss_tokens == 50_000
    assert tok.cache_hit_tokens == 200_000
    assert tok.cache_write_30m_tokens == 0
    assert tok.cache_write_12h_tokens == 150_000
    assert tok.input_tokens == 400_000


def test_parse_usage_tokens_partial_ttl_breakdown_assigns_remainder_to_12h():
    usage = {
        "input_tokens": 20_000,
        "output_tokens": 5_000,
        "cache_read_input_tokens": 10_000,
        "cache_creation_input_tokens": 100_000,
        "cache_creation": {
            "ephemeral_5m_input_tokens": 25_000,
        },
    }
    tok = parse_usage_tokens(usage, input_includes_cache=False)
    assert tok.cache_miss_tokens == 20_000
    assert tok.cache_hit_tokens == 10_000
    assert tok.cache_write_30m_tokens == 25_000
    assert tok.cache_write_12h_tokens == 75_000
    assert tok.input_tokens == 130_000


def test_parse_usage_tokens_inclusive_subtracts_hit_and_writes():
    usage = {
        "input_tokens": 500_000,
        "output_tokens": 20_000,
        "cache_read_input_tokens": 200_000,
        "cache_write_30m_tokens": 50_000,
        "cache_write_12h_tokens": 100_000,
    }
    tok = parse_usage_tokens(usage, input_includes_cache=True)
    assert tok.input_tokens == 500_000
    assert tok.cache_hit_tokens == 200_000
    assert tok.cache_write_30m_tokens == 50_000
    assert tok.cache_write_12h_tokens == 100_000
    assert tok.cache_miss_tokens == 150_000


def test_parse_usage_tokens_ttl_tagged_entries():
    usage = {
        "input_tokens": 10_000,
        "output_tokens": 1_000,
        "cache_creation": [
            {"ttl": "15m", "tokens": 3_000},
            {"ttl": "30m", "input_tokens": 2_000},
            {"cache_ttl": "12h", "tokens": 7_000},
            {"ttl": 86400, "tokens": 4_000},
        ],
    }
    tok = parse_usage_tokens(usage, input_includes_cache=False)
    assert tok.cache_write_30m_tokens == 5_000
    assert tok.cache_write_12h_tokens == 11_000
    assert tok.cache_miss_tokens == 10_000
    assert tok.input_tokens == 26_000


def test_compute_model_cost_usd_explicit_zero_vs_null_fallbacks():
    tok = TokenUsage(
        input_tokens=1_000_000,
        output_tokens=100_000,
        cache_miss_tokens=200_000,
        cache_hit_tokens=500_000,
        cache_write_30m_tokens=100_000,
        cache_write_12h_tokens=200_000,
    )
    # Explicit 0.0 on cache_write_30m means FREE ($0), whereas None on cache_miss falls back to input ($2.0)
    pricing = ModelPricing(
        input_per_1m_usd=2.0,
        output_per_1m_usd=10.0,
        cache_hit_per_1m_usd=0.2,
        cache_miss_per_1m_usd=None,         # -> falls back to 2.0
        cache_write_30m_per_1m_usd=0.0,     # -> explicit FREE (0.0)
        cache_write_12h_per_1m_usd=4.0,     # -> 4.0
    )
    # miss: 0.2M * 2.0 = 0.40
    # hit:  0.5M * 0.2 = 0.10
    # w30m: 0.1M * 0.0 = 0.00
    # w12h: 0.2M * 4.0 = 0.80
    # out:  0.1M * 10.0 = 1.00  => total = $2.30
    assert compute_model_cost_usd(pricing, tok) == pytest.approx(2.30)

    # When both write rates are None, w12h falls back to eff_miss (2.0) and w30m falls back to eff_w12h (2.0)
    fallback_pricing = ModelPricing(input_per_1m_usd=2.0, output_per_1m_usd=10.0, cache_hit_per_1m_usd=0.0)
    # miss: 0.2M * 2.0 = 0.40; hit: 0.5M * 0.0 = 0.00; w30m: 0.1M * 2.0 = 0.20; w12h: 0.2M * 2.0 = 0.40; out: 1.00 => $2.00
    assert compute_model_cost_usd(fallback_pricing, tok) == pytest.approx(2.00)

    # Explicit 0.0 on w12h cascades to w30m when w30m is None
    zero_write_pricing = ModelPricing(
        input_per_1m_usd=2.0,
        output_per_1m_usd=10.0,
        cache_write_12h_per_1m_usd=0.0,
    )
    # miss: 0.2M*2=0.4, hit->miss: 0.5M*2=1.0, w30m->w12h: 0, w12h: 0, out: 1.0 => $2.40
    assert compute_model_cost_usd(zero_write_pricing, tok) == pytest.approx(2.40)


def test_compute_model_cost_usd_without_cache_breakdown_and_null_pricing():
    tok_plain = TokenUsage(input_tokens=500_000, output_tokens=250_000)
    pricing = ModelPricing(input_per_1m_usd=1.0, output_per_1m_usd=4.0)
    assert compute_model_cost_usd(pricing, tok_plain) == pytest.approx(1.50)
    assert compute_model_cost_usd(None, tok_plain) == 0.0
    assert compute_model_cost_usd(ModelPricing(), tok_plain) == 0.0


def test_accumulator_sums_30m_and_12h_cache_writes():
    acc = TokenUsageAccumulator()
    acc.add({"input_tokens": 10_000, "output_tokens": 2_000, "cache_write_30m_tokens": 5_000}, input_includes_cache=False)
    acc.add({"input_tokens": 20_000, "output_tokens": 3_000, "cache_creation_input_tokens": 15_000}, input_includes_cache=False)
    res = acc.result()
    assert res.cache_miss_tokens == 30_000
    assert res.cache_write_30m_tokens == 5_000
    assert res.cache_write_12h_tokens == 15_000
    assert res.input_tokens == 50_000
    assert res.output_tokens == 5_000


def test_zcode_steps_propagates_30m_and_12h_cache_writes():
    parts = [
        {"time_created": 1000, "role": "assistant", "data": {"type": "step-start"}},
        {"time_created": 1100, "role": "assistant", "data": {"type": "text", "text": "hello"}},
        {
            "time_created": 2000,
            "role": "assistant",
            "data": {
                "type": "step-finish",
                "tokens": {
                    "input": 1000,
                    "output": 200,
                    "cache": {"read": 500, "write_30m": 300, "write_12h": 400},
                },
            },
        },
    ]
    steps = zcode_steps(parts)
    assert len(steps) == 1
    assert steps[0].cache_write_30m_tokens == 300
    assert steps[0].cache_write_12h_tokens == 400
    assert steps[0].cache_hit_tokens == 500
    assert steps[0].cache_miss_tokens == 1000


def test_live_trace_and_archive_run_persist_30m_and_12h_cache_writes(tmp_path):
    import json
    import sqlite3
    import uuid
    from datetime import timedelta

    from sqlalchemy import create_engine, select

    from tlmc.archiver.live import read_live_trace
    from tlmc.archiver.service import ArchiveRoots, archive_run
    from tlmc.db.models import AgentRun, AgentStep, Base, Problem, Task
    from tlmc.db.session import session_scope, utcnow

    eng = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})
    Base.metadata.create_all(eng)

    now = utcnow()
    tid = uuid.uuid4()
    ws = tmp_path / "ws"
    db_path = ws / ".tlmc" / "zcode-db.sqlite"
    db_path.parent.mkdir(parents=True)

    conn = sqlite3.connect(db_path)
    conn.execute("create table session (id text, directory text, time_updated integer)")
    conn.execute("create table message (id text, session_id text, time_created integer, data text)")
    conn.execute("create table part (id text, message_id text, session_id text, time_created integer, data text)")
    now_ms = int(now.timestamp() * 1000)
    conn.execute("insert into session values (?, ?, ?)", ("sess-cw", str(ws), now_ms))
    conn.execute(
        "insert into message values (?, ?, ?, ?)",
        ("m1", "sess-cw", now_ms, json.dumps({"role": "assistant"})),
    )
    conn.execute(
        "insert into part values (?, ?, ?, ?, ?)",
        ("p1", "m1", "sess-cw", now_ms, json.dumps({"type": "step-start"})),
    )
    conn.execute(
        "insert into part values (?, ?, ?, ?, ?)",
        ("p2", "m1", "sess-cw", now_ms + 10, json.dumps({"type": "text", "text": "proof step"})),
    )
    conn.execute(
        "insert into part values (?, ?, ?, ?, ?)",
        (
            "p3",
            "m1",
            "sess-cw",
            now_ms + 20,
            json.dumps({
                "type": "step-finish",
                "tokens": {
                    "input": 100,
                    "output": 40,
                    "cache": {"read": 200, "write_30m": 50, "write_12h": 150},
                },
            }),
        ),
    )
    conn.commit()
    conn.close()

    with session_scope(eng) as s:
        s.add(Problem(id="00000000001", statement_md="s", statement_sha256="a" * 64, last_synced_at=now))
        s.add(Task(id=tid, problem_id="00000000001", state="PROVING", workspace_path=str(ws)))
        run = AgentRun(
            task_id=tid,
            round_n=1,
            agent="zcode",
            provider_id="zai_sub",
            role="prover",
            session_id="sess-cw",
            command=["zcode"],
            cwd=str(ws),
            started_at=now - timedelta(seconds=1),
        )
        s.add(run)
        s.flush()
        run_id = run.id

    roots = ArchiveRoots(archive=tmp_path / "arch", zcode_cli=tmp_path / "zcli", agy_home=tmp_path / "agy")
    with session_scope(eng) as s:
        lt = read_live_trace(s.get(AgentRun, run_id), roots)
    assert lt.cache_write_30m_tokens == 50
    assert lt.cache_write_12h_tokens == 150
    assert lt.steps[0].cache_write_30m_tokens == 50
    assert lt.steps[0].cache_write_12h_tokens == 150

    archive_run(eng, run_id, roots)
    with session_scope(eng) as s:
        steps = list(s.scalars(select(AgentStep).where(AgentStep.agent_run_id == run_id)))
    assert len(steps) == 1
    assert steps[0].cache_write_30m_tokens == 50
    assert steps[0].cache_write_12h_tokens == 150
    assert steps[0].cache_hit_tokens == 200
    assert steps[0].cache_miss_tokens == 100
