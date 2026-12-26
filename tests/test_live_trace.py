"""Tests for live AgentRun creation in worker and read-only live trace in ctx.runs/ctx.steps."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.schema import CreateIndex, CreateTable

from tlmc.agents.base import AgentRequest, AgentResult
from tlmc.archiver.service import ArchiveRoots
from tlmc.config import load_settings, repo_root
from tlmc.control import register_all
from tlmc.control.registry import ACTIONS
from tlmc.db.models import AgentRun, Base, Problem, Task
from tlmc.db.session import session_scope, utcnow
from tlmc.states import LocalStatus, TaskState
from tlmc.worker import Worker, WorkerDeps

_NON_STEP_TABLES = [t for t in Base.metadata.sorted_tables if t.name != "agent_steps"]


@pytest.fixture
def live_env(tmp_path: Path):
    register_all()
    engine = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})
    with engine.begin() as conn:
        for table in _NON_STEP_TABLES:
            ddl = (
                str(CreateTable(table).compile(engine))
                .replace("::jsonb", "")
                .replace("tlmc.", "")
                .replace("id BIGINT NOT NULL", "id INTEGER NOT NULL")
            )
            conn.exec_driver_sql(ddl)
            for idx in table.indexes:
                idx_ddl = str(CreateIndex(idx).compile(engine)).replace("tlmc.", "")
                conn.exec_driver_sql(idx_ddl)
        conn.exec_driver_sql(
            """
            CREATE TABLE agent_steps (
                id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
                agent_run_id INTEGER NOT NULL REFERENCES agent_runs(id),
                step_idx INTEGER NOT NULL,
                kind VARCHAR(16) NOT NULL,
                content TEXT NOT NULL,
                ts DATETIME,
                duration_ms INTEGER,
                input_tokens INTEGER,
                output_tokens INTEGER,
                cache_hit_tokens INTEGER,
                cache_miss_tokens INTEGER,
                cache_write_30m_tokens INTEGER,
                cache_write_12h_tokens INTEGER,
                tsv TEXT
            )
            """
        )
        conn.exec_driver_sql("CREATE INDEX ix_agent_steps_run_idx ON agent_steps (agent_run_id, step_idx)")
    settings = load_settings(repo_root() / "config.example.json")
    roots = ArchiveRoots(
        archive=tmp_path / "archive",
        zcode_cli=tmp_path / "zcode" / "cli",
        agy_home=tmp_path / "agy",
        accounts_base=tmp_path / "accounts",
    )
    return SimpleNamespace(engine=engine, settings=settings, settings_fn=lambda: settings, archive_roots=roots)


def _create_zcode_db(db_path: Path, session_id: str, cwd: Path, now_ms: int) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as c:
        c.execute("create table session (id text primary key, directory text, time_updated integer)")
        c.execute("create table message (id text primary key, session_id text, time_created integer, data text)")
        c.execute(
            "create table part (id text primary key, message_id text, session_id text, time_created integer, data text)"
        )
        c.execute("insert into session values (?, ?, ?)", (session_id, str(cwd), now_ms))
        c.execute(
            "insert into message values (?, ?, ?, ?)",
            ("m1", session_id, now_ms, json.dumps({"role": "assistant"})),
        )
        c.execute(
            "insert into part values (?, ?, ?, ?, ?)",
            ("p0", "m1", session_id, now_ms, json.dumps({"type": "step-start"})),
        )
        c.execute(
            "insert into part values (?, ?, ?, ?, ?)",
            (
                "p1",
                "m1",
                session_id,
                now_ms + 10,
                json.dumps({"type": "reasoning", "text": "Checking Lean lemma", "time": {"start": now_ms + 10, "end": now_ms + 1510}}),
            ),
        )
        c.execute(
            "insert into part values (?, ?, ?, ?, ?)",
            (
                "p2",
                "m1",
                session_id,
                now_ms + 1520,
                json.dumps(
                    {
                        "type": "tool",
                        "tool": "bash",
                        "state": {
                            "input": {"cmd": "lake build"},
                            "output": "Build completed",
                            "time": {"start": now_ms + 1520, "end": now_ms + 2320},
                        },
                    }
                ),
            ),
        )
        c.execute(
            "insert into part values (?, ?, ?, ?, ?)",
            (
                "p3",
                "m1",
                session_id,
                now_ms + 2330,
                json.dumps({"type": "step-finish", "tokens": {"input": 120, "output": 45, "cache": {"read": 80, "write": 0}}}),
            ),
        )


def test_ctx_live_zcode_trace_discovers_session_and_streams_steps(live_env, tmp_path: Path):
    now = utcnow()
    tid = uuid.uuid4()
    ws = tmp_path / "runs" / "000000000060" / str(tid)
    ws.mkdir(parents=True)
    _create_zcode_db(ws / ".tlmc" / "zcode-db.sqlite", "sess-live-1", ws, int(now.timestamp() * 1000))

    with session_scope(live_env.engine) as s:
        s.add(
            Problem(
                id="000000000060",
                statement_md="stmt",
                statement_sha256="a" * 64,
                local_status=LocalStatus.in_progress,
                last_synced_at=now,
            )
        )
        s.add(Task(id=tid, problem_id="000000000060", state=TaskState.PROVING, workspace_path=str(ws)))
        s.add(
            AgentRun(
                id=49,
                task_id=tid,
                round_n=1,
                agent="zcode",
                role="prover",
                session_id=None,
                command=[],
                cwd=str(ws),
                exit_code=None,
                started_at=now - timedelta(seconds=1),
                ended_at=None,
                archived=False,
            )
        )

    runs_action = ACTIONS["ctx.runs"]
    runs_resp = runs_action.handler(live_env, runs_action.model(task_id=str(tid)), "test")
    assert len(runs_resp["items"]) == 1
    run_item = runs_resp["items"][0]
    assert run_item["running"] is True
    assert run_item["live"] is True
    assert run_item["session_id"] == "sess-live-1"
    assert run_item["step_count"] == 3
    assert run_item["input_tokens"] == 120
    assert run_item["output_tokens"] == 45

    steps_action = ACTIONS["ctx.steps"]
    steps_resp = steps_action.handler(live_env, steps_action.model(run_id=49), "test")
    assert steps_resp["total"] == 3
    assert steps_resp["run"]["running"] is True
    assert steps_resp["run"]["live"] is True
    assert [st["kind"] for st in steps_resp["items"]] == ["thinking", "tool_call", "tool_result"]
    assert "Checking Lean lemma" in steps_resp["items"][0]["content"]
    assert steps_resp["items"][0]["duration_ms"] == 1500
    assert steps_resp["items"][0]["input_tokens"] == 120
    assert steps_resp["items"][0]["output_tokens"] == 45
    assert steps_resp["items"][0]["cache_hit_tokens"] == 80
    assert steps_resp["items"][0]["cache_miss_tokens"] == 40
    assert steps_resp["items"][2]["duration_ms"] == 800
    assert steps_resp["items"][2]["input_tokens"] is None

    filtered = steps_action.handler(live_env, steps_action.model(run_id=49, kind="tool_call"), "test")
    assert filtered["total"] == 1
    assert filtered["items"][0]["step_idx"] == 1


def test_ctx_live_codex_trace_reads_streaming_stdout_log(live_env, tmp_path: Path):
    now = utcnow()
    tid = uuid.uuid4()
    ws = tmp_path / "runs" / "000000000061" / str(tid)
    logs = ws / ".tlmc" / "logs"
    logs.mkdir(parents=True)
    (logs / "codex-prover-20261226T140000.out").write_text(
        "\n".join(
            [
                json.dumps({"type": "item.completed", "item": {"type": "reasoning", "text": "Plan proof"}}),
                json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "Done"}}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    with session_scope(live_env.engine) as s:
        s.add(
            Problem(
                id="000000000061",
                statement_md="stmt",
                statement_sha256="b" * 64,
                local_status=LocalStatus.in_progress,
                last_synced_at=now,
            )
        )
        s.add(Task(id=tid, problem_id="000000000061", state=TaskState.PROVING, workspace_path=str(ws)))
        s.add(
            AgentRun(
                id=50,
                task_id=tid,
                round_n=1,
                agent="codex",
                role="prover",
                session_id=None,
                command=[],
                cwd=str(ws),
                exit_code=None,
                started_at=now - timedelta(seconds=2),
                ended_at=None,
                archived=False,
            )
        )

    steps_action = ACTIONS["ctx.steps"]
    resp = steps_action.handler(live_env, steps_action.model(run_id=50), "test")
    assert resp["total"] == 2
    assert [st["kind"] for st in resp["items"]] == ["thinking", "text"]


def test_worker_creates_active_run_before_agent_finishes(live_env, tmp_path: Path):
    now = utcnow()
    tid = uuid.uuid4()
    ws = tmp_path / "runs" / "000000000062" / str(tid)
    ws.mkdir(parents=True)
    observed_during_run: list[tuple[int, bool]] = []

    class ObservingProver:
        name = "zcode"

        def run(self, req: AgentRequest) -> AgentResult:
            with session_scope(live_env.engine) as s:
                active_runs = list(s.scalars(select(AgentRun).where(AgentRun.task_id == tid)))
                for r in active_runs:
                    observed_during_run.append((r.id, r.ended_at is None))
            return AgentResult(
                agent="zcode",
                command=["zcode", "-p", "..."],
                exit_code=0,
                session_id="sess-obs",
                failure=None,
                failure_code=None,
                reset_at=None,
                output_text="ok",
                started_at=now,
                ended_at=utcnow(),
                input_tokens=10,
                output_tokens=5,
            )

    class FakeRedis:
        def __init__(self):
            self.enqueued: list[dict] = []

        def archive_enqueue(self, payload: dict) -> None:
            self.enqueued.append(payload)

        def pause_level(self) -> str:
            return "none"

        def set_heartbeat(self, *_a, **_kw) -> None:
            pass

        def clear_heartbeat(self, *_a, **_kw) -> None:
            pass

    class FakePool:
        routing_cache = SimpleNamespace(
            get=lambda: SimpleNamespace(
                resolve_role=lambda _r: (SimpleNamespace(timeout_hours=48.0, extra_options={}), [])
            )
        )

        def acquire_agent(self, role, **_kw):
            acct = SimpleNamespace(id=None, name="fake-zcode", provider_id="zai_sub", auth_method="cli_oauth")
            lease = SimpleNamespace(
                lease_id="l1",
                account=acct,
                provider_id="zai_sub",
                provider_kind="subscription",
                coding_agent="zcode",
                agent_profile="zcode-glm-max",
                model="GLM-5.4",
                thinking_effort="max",
                sandbox_home=None,
                env_overrides={},
                credentials={},
                resume_session=None,
                model_pricing=None,
                runtime_overlay=None,
            )
            return lease, None, None

        def release_agent(self, *_a, **_kw) -> None:
            pass

        def renew_lease(self, *_a, **_kw) -> bool:
            return True

    with session_scope(live_env.engine) as s:
        s.add(
            Problem(
                id="000000000062",
                statement_md="stmt",
                statement_sha256="c" * 64,
                local_status=LocalStatus.in_progress,
                last_synced_at=now,
            )
        )
        s.add(Task(id=tid, problem_id="000000000062", state=TaskState.PROVING, workspace_path=str(ws)))

    redis_fake = FakeRedis()
    prover = ObservingProver()
    deps = WorkerDeps(
        engine=live_env.engine,
        settings_fn=live_env.settings_fn,
        redis_state=redis_fake,
        account_pool=FakePool(),
        runner_factory=lambda _lease, **_kw: prover,
        checker=lambda *_a: SimpleNamespace(ok=True, to_dict=lambda: {}, feedback=lambda: ""),
        submitter=None,
        lean_template=tmp_path / "tpl",
        runs_base=tmp_path / "runs",
        reviews_base=tmp_path / "reviews",
        archive_base=tmp_path / "archive",
        rules_md="",
    )
    worker = Worker(tid, deps)
    with session_scope(live_env.engine) as s:
        task = s.get(Task, tid)
    worker._prove(task)

    assert len(observed_during_run) == 1
    run_id, was_running = observed_during_run[0]
    assert was_running is True

    with session_scope(live_env.engine) as s:
        finished = s.get(AgentRun, run_id)
        assert finished is not None
        assert finished.ended_at is not None
        assert finished.exit_code == 0
        assert finished.session_id == "sess-obs"
        assert finished.input_tokens == 10
    assert redis_fake.enqueued == [{"agent_run_id": run_id}]


def test_ctx_runs_does_not_mark_orphaned_run_running_or_leak_live_trace(live_env, tmp_path: Path):
    now = utcnow()
    tid = uuid.uuid4()
    ws = tmp_path / "runs" / "000000000063" / str(tid)
    ws.mkdir(parents=True)
    new_start = now + timedelta(minutes=3)
    _create_zcode_db(ws / ".tlmc" / "zcode-db.sqlite", "sess-new-run", ws, int(new_start.timestamp() * 1000))

    with session_scope(live_env.engine) as s:
        s.add(
            Problem(
                id="000000000063",
                statement_md="stmt",
                statement_sha256="d" * 64,
                local_status=LocalStatus.in_progress,
                last_synced_at=now,
            )
        )
        s.add(Task(id=tid, problem_id="000000000063", state=TaskState.PROVING, workspace_path=str(ws)))
        orphan = AgentRun(
            task_id=tid,
            round_n=1,
            agent="zcode",
            role="prover",
            session_id=None,
            command=[],
            cwd=str(ws),
            started_at=now,
            ended_at=None,
            archived=False,
        )
        active = AgentRun(
            task_id=tid,
            round_n=1,
            agent="zcode",
            role="prover",
            session_id=None,
            command=[],
            cwd=str(ws),
            started_at=new_start,
            ended_at=None,
            archived=False,
        )
        s.add_all([orphan, active])
        s.flush()
        orphan_id, active_id = orphan.id, active.id

    runs_spec = ACTIONS["ctx.runs"]
    runs_out = runs_spec.handler(live_env, runs_spec.model(task_id=str(tid)), "tester")
    by_id = {item["id"]: item for item in runs_out["items"]}

    assert by_id[active_id]["running"] is True
    assert by_id[active_id]["live"] is True
    assert by_id[active_id]["step_count"] > 0
    assert by_id[active_id]["input_tokens"] == 120

    assert by_id[orphan_id]["running"] is False
    assert by_id[orphan_id]["live"] is False
    assert by_id[orphan_id]["step_count"] == 0
    assert by_id[orphan_id]["input_tokens"] is None

    steps_spec = ACTIONS["ctx.steps"]
    orphan_steps = steps_spec.handler(live_env, steps_spec.model(run_id=orphan_id), "tester")
    assert orphan_steps["run"]["running"] is False
    assert orphan_steps["items"] == []

    # Once the task finishes, no run should be reported as running even if ended_at is NULL.
    with session_scope(live_env.engine) as s:
        t = s.get(Task, tid)
        t.state = TaskState.UNPROVABLE
        t.finished_at = new_start + timedelta(minutes=2)

    runs_after = runs_spec.handler(live_env, runs_spec.model(task_id=str(tid)), "tester")
    assert all(item["running"] is False for item in runs_after["items"])


def test_worker_closes_orphaned_run_and_clips_long_failure_code(live_env, tmp_path: Path):
    from tlmc.agents.base import FailureKind

    now = utcnow()
    tid = uuid.uuid4()
    ws = tmp_path / "runs" / "000000000064" / str(tid)
    ws.mkdir(parents=True)

    long_code = "unknown_parameter_" + ("x" * 80)

    class FailingProver:
        name = "zcode"

        def run(self, req: AgentRequest) -> AgentResult:
            return AgentResult(
                agent="zcode",
                command=["zcode", "-p", "..."],
                exit_code=1,
                session_id="sess-fail",
                failure=FailureKind.crash,
                failure_code=long_code,
                reset_at=None,
                output_text="",
                started_at=now,
                ended_at=utcnow(),
            )

    class FakeRedis:
        def __init__(self):
            self.enqueued: list[dict] = []

        def archive_enqueue(self, payload: dict) -> None:
            self.enqueued.append(payload)

    class FakePool:
        routing_cache = SimpleNamespace(
            get=lambda: SimpleNamespace(
                resolve_role=lambda _r: (SimpleNamespace(timeout_hours=48.0, extra_options={}), [])
            )
        )

        def acquire_agent(self, role, **_kw):
            acct = SimpleNamespace(id=None, name="fake-zcode", provider_id="zai_sub", auth_method="cli_oauth")
            lease = SimpleNamespace(
                lease_id="l1",
                account=acct,
                provider_id="zai_sub",
                provider_kind="subscription",
                coding_agent="zcode",
                agent_profile="zcode-glm-max",
                model="GLM-5.4",
                thinking_effort="max",
                sandbox_home=None,
                env_overrides={},
                credentials={},
                resume_session=None,
                model_pricing=None,
                runtime_overlay=None,
            )
            return lease, None, None

        def release_agent(self, *_a, **_kw) -> None:
            pass

        def renew_lease(self, *_a, **_kw) -> bool:
            return True

    with session_scope(live_env.engine) as s:
        s.add(
            Problem(
                id="000000000064",
                statement_md="stmt",
                statement_sha256="e" * 64,
                local_status=LocalStatus.in_progress,
                last_synced_at=now,
            )
        )
        s.add(Task(id=tid, problem_id="000000000064", state=TaskState.PROVING, workspace_path=str(ws)))
        orphan = AgentRun(
            task_id=tid,
            round_n=1,
            agent="zcode",
            role="prover",
            session_id=None,
            command=[],
            cwd=str(ws),
            started_at=now - timedelta(minutes=5),
            ended_at=None,
            archived=False,
        )
        s.add(orphan)
        s.flush()
        orphan_id = orphan.id

    redis_fake = FakeRedis()
    prover = FailingProver()
    deps = WorkerDeps(
        engine=live_env.engine,
        settings_fn=live_env.settings_fn,
        redis_state=redis_fake,
        account_pool=FakePool(),
        runner_factory=lambda _lease, **_kw: prover,
        checker=lambda *_a: SimpleNamespace(ok=True, to_dict=lambda: {}, feedback=lambda: ""),
        submitter=None,
        lean_template=tmp_path / "tpl",
        runs_base=tmp_path / "runs",
        reviews_base=tmp_path / "reviews",
        archive_base=tmp_path / "archive",
        rules_md="",
    )
    worker = Worker(tid, deps)
    with session_scope(live_env.engine) as s:
        task = s.get(Task, tid)
    worker._prove(task)

    with session_scope(live_env.engine) as s:
        runs = list(s.scalars(select(AgentRun).where(AgentRun.task_id == tid).order_by(AgentRun.id.asc())))
    assert len(runs) == 2
    old_run, new_run = runs
    assert old_run.id == orphan_id
    assert old_run.ended_at is not None
    assert old_run.failure_kind == "crash"
    assert old_run.failure_code == "worker_lost"

    assert new_run.ended_at is not None
    assert new_run.failure_code == long_code[:64]
    assert len(new_run.failure_code) == 64
    assert redis_fake.enqueued == [{"agent_run_id": orphan_id}, {"agent_run_id": new_run.id}]


def test_resumer_detect_crashes_closes_orphaned_agent_runs(live_env, tmp_path: Path):
    from tlmc.services.resumer import Resumer, ResumerDeps

    now = utcnow()
    stale_time = now - timedelta(minutes=10)
    tid = uuid.uuid4()
    ws = tmp_path / "runs" / "000000000065" / str(tid)
    ws.mkdir(parents=True)

    with session_scope(live_env.engine) as s:
        s.add(
            Problem(
                id="000000000065",
                statement_md="stmt",
                statement_sha256="f" * 64,
                local_status=LocalStatus.in_progress,
                last_synced_at=stale_time,
            )
        )
        s.add(
            Task(
                id=tid,
                problem_id="000000000065",
                state=TaskState.PROVING,
                workspace_path=str(ws),
                updated_at=stale_time,
            )
        )
        orphan = AgentRun(
            task_id=tid,
            round_n=1,
            agent="zcode",
            role="prover",
            session_id=None,
            command=[],
            cwd=str(ws),
            started_at=stale_time,
            ended_at=None,
            archived=False,
        )
        s.add(orphan)
        s.flush()
        orphan_id = orphan.id

    class FakeRedis:
        def __init__(self):
            self.enqueued: list[dict] = []

        def is_alive(self, _tid: str) -> bool:
            return False

        def archive_enqueue(self, payload: dict) -> None:
            self.enqueued.append(payload)

    redis_fake = FakeRedis()
    resumer = Resumer(
        ResumerDeps(
            engine=live_env.engine,
            settings_fn=live_env.settings_fn,
            redis_state=redis_fake,
            spawner=None,
            account_pool=None,  # type: ignore[arg-type]
            clock=lambda: now,
            alive_fn=lambda *_a: False,
        )
    )
    rep = {"crashed": 0}
    resumer._detect_crashes(now, rep)

    assert rep["crashed"] == 1
    with session_scope(live_env.engine) as s:
        t = s.get(Task, tid)
        r = s.get(AgentRun, orphan_id)
        assert t.state == TaskState.CRASHED
        assert r.ended_at is not None
        assert r.failure_kind == "crash"
        assert r.failure_code == "worker_lost"
    assert redis_fake.enqueued == [{"agent_run_id": orphan_id}]
