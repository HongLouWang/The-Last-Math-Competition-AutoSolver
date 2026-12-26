"""Tests for tasks.pin/unpin, v2 task & quota projections, and 6-bucket ctx_ops."""

from __future__ import annotations

import uuid
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import fakeredis
import pytest
from sqlalchemy import create_engine, event

from tlmc.config import load_settings, repo_root
from tlmc.control import register_all
from tlmc.control.registry import ACTIONS, ControlError
from tlmc.db.models import AgentRun, AgentStep, Base, Problem, Task
from tlmc.db.session import session_scope, utcnow
from tlmc.redis_state import RedisState
from tlmc.routing.cache import RoutingSnapshotCache
from tlmc.routing.presets import seed_builtin_routing
from tlmc.states import LocalStatus, TaskState


@pytest.fixture
def task_ctx(tmp_path: Path):
    register_all()
    eng = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})

    @event.listens_for(eng, "connect")
    def _fk(c, _):
        c.cursor().execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(eng)
    with session_scope(eng) as s:
        seed_builtin_routing(s)
    rs = RedisState(fakeredis.FakeRedis())
    settings = load_settings(repo_root() / "config.example.json")
    return SimpleNamespace(
        engine=eng,
        redis_state=rs,
        settings=settings,
        settings_fn=lambda: settings,
        routing_cache=RoutingSnapshotCache(eng, rs),
        secrets_path=tmp_path / "sk.json",
        sandboxes_dir=tmp_path / "accounts",
    )


def test_tasks_pin_unpin_and_running_guard(task_ctx):
    assert "tasks.rebind_account" not in ACTIONS
    assert "tasks.sync_policy" not in ACTIONS
    assert "tasks.pin" in ACTIONS
    assert "tasks.unpin" in ACTIONS

    # Create a custom provider, account, and profile
    p_create = ACTIONS["providers.create"]
    p_create.handler(
        task_ctx,
        p_create.model(
            id="deepseek",
            display_name="DeepSeek",
            protocol="openai_chat",
            base_url="https://api.deepseek.com/v1",
        ),
        "sess-1",
    )
    a_create = ACTIONS["accounts.create"]
    acct_ds = a_create.handler(
        task_ctx,
        a_create.model(name="ds-1", provider_id="deepseek", api_key="sk-ds-1"),
        "sess-1",
    )["account"]
    a_create.handler(
        task_ctx,
        a_create.model(
            name="zai-1",
            provider_id="zai_sub",
            auth_method="coding_plan_key",
            coding_plan_key="sk-zai-1",
        ),
        "sess-1",
    )
    prof_create = ACTIONS["profiles.create"]
    prof_create.handler(
        task_ctx,
        prof_create.model(
            name="ds-prover",
            coding_agent="opencode",
            provider_id="deepseek",
            model_id="deepseek-reasoner",
        ),
        "sess-1",
    )

    now = utcnow()
    tid = uuid.uuid4()
    with session_scope(task_ctx.engine) as s:
        s.add(
            Problem(
                id="000000000101",
                statement_md="stmt",
                statement_sha256="a" * 64,
                local_status=LocalStatus.in_progress,
                last_synced_at=now,
            )
        )
        s.add(
            Task(
                id=tid,
                problem_id="000000000101",
                state=TaskState.PAUSED_QUOTA,
                affinity_provider_id="zai_sub",
                affinity_coding_agent="zcode",
                affinity_session_id="sess-old",
                last_prover_provider_id="zai_sub",
                last_prover_coding_agent="zcode",
                last_prover_model="GLM-5.4",
            )
        )

    pin_act = ACTIONS["tasks.pin"]
    unpin_act = ACTIONS["tasks.unpin"]

    # Reject account from mismatched provider
    with pytest.raises(ControlError) as exc:
        pin_act.handler(
            task_ctx,
            pin_act.model(task_id=str(tid), profile_name="ds-prover", account_name="zai-1"),
            "sess-1",
        )
    assert exc.value.status == 422

    # Reject unknown profile
    with pytest.raises(ControlError) as exc:
        pin_act.handler(
            task_ctx,
            pin_act.model(task_id=str(tid), profile_name="nonexistent-prof"),
            "sess-1",
        )
    assert exc.value.status == 404

    # Reject when task is alive in Redis -> 409 task_running
    task_ctx.redis_state.heartbeat(str(tid), ttl=60)
    with pytest.raises(ControlError) as exc:
        pin_act.handler(
            task_ctx,
            pin_act.model(task_id=str(tid), profile_name="ds-prover", account_name="ds-1"),
            "sess-1",
        )
    assert exc.value.status == 409
    assert exc.value.code == "task_running"

    with pytest.raises(ControlError) as exc:
        unpin_act.handler(task_ctx, unpin_act.model(task_id=str(tid)), "sess-1")
    assert exc.value.status == 409
    assert exc.value.code == "task_running"

    # Clear heartbeat; pin succeeds
    task_ctx.redis_state.clear_heartbeat(str(tid))
    pinned = pin_act.handler(
        task_ctx,
        pin_act.model(task_id=str(tid), profile_name="ds-prover", account_name="ds-1"),
        "sess-1",
    )
    assert pinned["pinned_profile_name"] == "ds-prover"
    assert pinned["pinned_account_id"] == acct_ds["id"]

    # tasks.get & tasks.list project v2 fields
    tget = ACTIONS["tasks.get"]
    t_detail = tget.handler(task_ctx, tget.model(id=str(tid)), "sess-1")
    assert t_detail["pinned_profile_name"] == "ds-prover"
    assert t_detail["pinned_account_id"] == acct_ds["id"]
    assert t_detail["affinity_provider_id"] == "zai_sub"
    assert t_detail["affinity_coding_agent"] == "zcode"
    assert t_detail["affinity_session_id"] == "sess-old"
    assert t_detail["last_prover_provider_id"] == "zai_sub"
    assert t_detail["last_prover_coding_agent"] == "zcode"
    assert t_detail["last_prover_model"] == "GLM-5.4"

    tlist = ACTIONS["tasks.list"]
    t_items = tlist.handler(task_ctx, tlist.model(problem_id="000000000101"), "sess-1")["items"]
    assert len(t_items) == 1
    assert t_items[0]["pinned_profile_name"] == "ds-prover"
    assert t_items[0]["last_prover_model"] == "GLM-5.4"

    # unpin clears pinned fields
    unpinned = unpin_act.handler(task_ctx, unpin_act.model(task_id=str(tid)), "sess-1")
    assert unpinned["pinned_profile_name"] is None
    assert unpinned["pinned_account_id"] is None


def test_quota_query_managed_slots_and_ctx_six_bucket_cost(task_ctx):
    q_act = ACTIONS["quota"]
    q_res = q_act.handler(task_ctx, q_act.model(), "sess-1")
    assert q_res["mode"] == "managed"
    assert set(q_res["slots"].keys()) == {"triage", "prover", "reviewer", "rework"}

    now = utcnow()
    tid = uuid.uuid4()
    with session_scope(task_ctx.engine) as s:
        s.add(
            Problem(
                id="000000000102",
                statement_md="stmt",
                statement_sha256="b" * 64,
                local_status=LocalStatus.in_progress,
                last_synced_at=now,
            )
        )
        s.add(Task(id=tid, problem_id="000000000102", state=TaskState.PROVING))
        s.flush()
        run = AgentRun(
            task_id=tid,
            round_n=1,
            account_name_snapshot="ds-key-snap",
            provider_id="deepseek",
            agent="opencode",
            agent_profile="ds-prover",
            model="deepseek-reasoner",
            thinking_effort="max",
            role="prover",
            session_id="sess-ctx-1",
            command=["opencode"],
            exit_code=0,
            input_tokens=1000,
            output_tokens=200,
            cache_hit_tokens=300,
            cache_miss_tokens=400,
            cache_write_30m_tokens=100,
            cache_write_12h_tokens=200,
            cost_usd=0.012345,
            started_at=now - timedelta(seconds=10),
            ended_at=now,
            archived=True,
        )
        s.add(run)
        s.flush()
        run_id = run.id
        s.add(
            AgentStep(
                agent_run_id=run_id,
                step_idx=0,
                kind="thinking",
                content="Evaluating theorem",
                ts=now,
                duration_ms=500,
                input_tokens=1000,
                output_tokens=200,
                cache_hit_tokens=300,
                cache_miss_tokens=400,
                cache_write_30m_tokens=100,
                cache_write_12h_tokens=200,
            )
        )

    runs_act = ACTIONS["ctx.runs"]
    runs_out = runs_act.handler(task_ctx, runs_act.model(task_id=str(tid)), "sess-1")
    assert len(runs_out["items"]) == 1
    r_item = runs_out["items"][0]
    assert r_item["account_name_snapshot"] == "ds-key-snap"
    assert r_item["provider_id"] == "deepseek"
    assert r_item["cache_write_30m_tokens"] == 100
    assert r_item["cache_write_12h_tokens"] == 200
    assert r_item["cost_usd"] == pytest.approx(0.012345)

    steps_act = ACTIONS["ctx.steps"]
    steps_out = steps_act.handler(task_ctx, steps_act.model(run_id=run_id), "sess-1")
    assert steps_out["run"]["cost_usd"] == pytest.approx(0.012345)
    assert steps_out["run"]["provider_id"] == "deepseek"
    assert steps_out["run"]["account_name_snapshot"] == "ds-key-snap"
    assert len(steps_out["items"]) == 1
    st = steps_out["items"][0]
    assert st["cache_write_30m_tokens"] == 100
    assert st["cache_write_12h_tokens"] == 200
