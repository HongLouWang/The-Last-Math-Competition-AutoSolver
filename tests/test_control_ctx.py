import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.schema import CreateIndex, CreateTable

from tlmc.config import load_settings, repo_root
from tlmc.control import register_all
from tlmc.control.registry import ACTIONS, ControlError
from tlmc.db.models import Account, AgentRun, AgentStep, Base, Problem, Task
from tlmc.db.session import session_scope, utcnow
from tlmc.routing.presets import seed_builtin_routing
from tlmc.states import LocalStatus, TaskState

_NON_STEP_TABLES = [t for t in Base.metadata.sorted_tables if t.name != "agent_steps"]


@pytest.fixture
def ctx_env():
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
    return SimpleNamespace(engine=engine, settings=settings, settings_fn=lambda: settings)


def _seed_data(engine):
    tid1 = uuid.uuid4()
    tid2 = uuid.uuid4()
    aid = uuid.uuid4()
    now = utcnow()
    with session_scope(engine) as s:
        seed_builtin_routing(s)
        s.add(
            Problem(
                id="00000000001",
                statement_md="x",
                statement_sha256="a" * 64,
                local_status=LocalStatus.in_progress,
                last_synced_at=now,
            )
        )
        s.add(
            Problem(
                id="00000000002",
                statement_md="y",
                statement_sha256="b" * 64,
                local_status=LocalStatus.in_progress,
                last_synced_at=now,
            )
        )
        s.add(
            Account(
                id=aid,
                name="glm-1",
                provider_id="zai_sub",
                auth_method="cli_oauth",
                encrypted_credentials="enc",
                credentials_sha256="0" * 64,
            )
        )
        s.add(Task(id=tid1, problem_id="00000000001", state=TaskState.PROVING))
        s.add(Task(id=tid2, problem_id="00000000002", state=TaskState.REVIEWING))
        s.add(
            AgentRun(
                id=7,
                task_id=tid1,
                round_n=1,
                account_id=aid,
                agent="zcode",
                role="prover",
                session_id="sess-7",
                command=["zcode"],
                exit_code=0,
                input_tokens=100,
                output_tokens=50,
                cache_hit_tokens=80,
                cache_miss_tokens=20,
                started_at=now,
                ended_at=now,
                archived=True,
            )
        )
        s.add(
            AgentRun(
                id=8,
                task_id=tid2,
                round_n=1,
                account_id=None,
                agent="agy",
                role="reviewer",
                session_id="sess-8",
                command=["agy"],
                exit_code=0,
                input_tokens=40,
                output_tokens=20,
                cache_hit_tokens=0,
                cache_miss_tokens=40,
                started_at=now,
                ended_at=now,
                archived=True,
            )
        )
        s.flush()
        s.add_all(
            [
                AgentStep(
                    id=1,
                    agent_run_id=7,
                    step_idx=0,
                    kind="thinking",
                    content="Applying Schur inequality on symmetric sums to bound the cubic term.",
                    ts=now,
                ),
                AgentStep(
                    id=2,
                    agent_run_id=7,
                    step_idx=1,
                    kind="tool_call",
                    content="lake build",
                    ts=now,
                ),
                AgentStep(
                    id=3,
                    agent_run_id=7,
                    step_idx=2,
                    kind="tool_result",
                    content="Z" * 70_000,
                    ts=now,
                ),
                AgentStep(
                    id=4,
                    agent_run_id=8,
                    step_idx=0,
                    kind="text",
                    content="Schur bound verified cleanly.",
                    ts=now,
                ),
            ]
        )
    return tid1, tid2


def test_ctx_runs_filters_pagination_and_validation(ctx_env):
    tid1, tid2 = _seed_data(ctx_env.engine)

    assert ACTIONS["ctx.runs"].kind == "read"
    all_runs = ACTIONS["ctx.runs"].handler(ctx_env, ACTIONS["ctx.runs"].model(), "session-1")
    assert all_runs["total"] == 2
    assert [r["id"] for r in all_runs["items"]] == [8, 7]
    assert all_runs["items"][0]["account_name"] is None
    assert all_runs["items"][0]["step_count"] == 1
    assert (all_runs["items"][0]["cache_hit_tokens"], all_runs["items"][0]["cache_miss_tokens"]) == (0, 40)
    assert all_runs["items"][1]["account_name"] == "glm-1"
    assert all_runs["items"][1]["step_count"] == 3
    assert (all_runs["items"][1]["cache_hit_tokens"], all_runs["items"][1]["cache_miss_tokens"]) == (80, 20)

    by_task = ACTIONS["ctx.runs"].handler(ctx_env, ACTIONS["ctx.runs"].model(task_id=str(tid1)), "session-1")
    assert by_task["total"] == 1
    assert by_task["items"][0]["problem_id"] == "00000000001"

    by_prob = ACTIONS["ctx.runs"].handler(ctx_env, ACTIONS["ctx.runs"].model(problem_id="00000000002"), "session-1")
    assert by_prob["total"] == 1
    assert by_prob["items"][0]["task_id"] == str(tid2)

    by_role_agent = ACTIONS["ctx.runs"].handler(
        ctx_env, ACTIONS["ctx.runs"].model(role="reviewer", agent="agy"), "session-1"
    )
    assert by_role_agent["total"] == 1
    assert by_role_agent["items"][0]["id"] == 8

    paged = ACTIONS["ctx.runs"].handler(ctx_env, ACTIONS["ctx.runs"].model(limit=1, offset=1), "session-1")
    assert paged["total"] == 2
    assert paged["limit"] == 1
    assert paged["offset"] == 1
    assert [r["id"] for r in paged["items"]] == [7]

    with pytest.raises(ControlError) as exc:
        ACTIONS["ctx.runs"].handler(ctx_env, ACTIONS["ctx.runs"].model(task_id="not-a-uuid"), "session-1")
    assert exc.value.status == 422
    assert exc.value.code == "invalid_body"


def test_ctx_steps_ordering_truncation_and_404(ctx_env):
    _seed_data(ctx_env.engine)

    assert ACTIONS["ctx.steps"].kind == "read"
    steps = ACTIONS["ctx.steps"].handler(ctx_env, ACTIONS["ctx.steps"].model(run_id=7), "session-1")
    assert steps["run"]["id"] == 7
    assert steps["run"]["account_name"] == "glm-1"
    assert (steps["run"]["cache_hit_tokens"], steps["run"]["cache_miss_tokens"]) == (80, 20)
    assert steps["total"] == 3
    assert [s["step_idx"] for s in steps["items"]] == [0, 1, 2]
    assert steps["items"][0]["truncated"] is False
    assert steps["items"][2]["truncated"] is True
    assert len(steps["items"][2]["content"]) == 65_536

    thinking_only = ACTIONS["ctx.steps"].handler(
        ctx_env, ACTIONS["ctx.steps"].model(run_id=7, kind="thinking"), "session-1"
    )
    assert thinking_only["total"] == 1
    assert "Schur" in thinking_only["items"][0]["content"]

    with pytest.raises(ControlError) as exc:
        ACTIONS["ctx.steps"].handler(ctx_env, ACTIONS["ctx.steps"].model(run_id=999), "session-1")
    assert exc.value.status == 404
    assert exc.value.code == "not_found"


def test_ctx_search_sqlite_fallback_and_filters(ctx_env):
    tid1, _ = _seed_data(ctx_env.engine)

    assert ACTIONS["ctx.search"].kind == "read"
    hits = ACTIONS["ctx.search"].handler(
        ctx_env, ACTIONS["ctx.search"].model(q="schur inequality", problem_id="00000000001"), "session-1"
    )
    assert len(hits["items"]) == 1
    hit = hits["items"][0]
    assert hit["run_id"] == 7
    assert hit["step_idx"] == 0
    assert hit["kind"] == "thinking"
    assert hit["agent"] == "zcode"
    assert hit["role"] == "prover"
    assert hit["problem_id"] == "00000000001"
    assert hit["task_id"] == str(tid1)
    assert hit["round_n"] == 1
    assert "<<Schur>>" in hit["snippet"]
    assert "<<inequality>>" in hit["snippet"]

    by_agent = ACTIONS["ctx.search"].handler(
        ctx_env, ACTIONS["ctx.search"].model(q="schur", agent="agy"), "session-1"
    )
    assert len(by_agent["items"]) == 1
    assert by_agent["items"][0]["run_id"] == 8

    by_kind = ACTIONS["ctx.search"].handler(
        ctx_env, ACTIONS["ctx.search"].model(q="schur", kind="tool_call"), "session-1"
    )
    assert by_kind["items"] == []

    with pytest.raises(ControlError) as exc:
        ACTIONS["ctx.search"].handler(ctx_env, ACTIONS["ctx.search"].model(q="schur", task_id="bad"), "session-1")
    assert exc.value.status == 422
    assert exc.value.code == "invalid_body"


def test_ctx_search_delegates_to_tlmc_ctx_on_postgresql(ctx_env, monkeypatch):
    from tlmc import ctx as tlmc_ctx

    _seed_data(ctx_env.engine)
    called: list[tuple] = []

    def fake_pg_search(s, query, problem=None, task=None, agent=None, kind=None, limit=20):
        called.append((query, problem, task, agent, kind, limit))
        return [
            tlmc_ctx.Hit(
                run_id=7,
                step_idx=0,
                kind="thinking",
                agent="zcode",
                role="prover",
                problem_id="00000000001",
                task_id="00000000-0000-0000-0000-000000000007",
                round_n=1,
                snippet="<<Schur>>",
            )
        ]

    monkeypatch.setattr(tlmc_ctx, "search", fake_pg_search)
    monkeypatch.setattr(ctx_env.engine.dialect, "name", "postgresql")
    res = ACTIONS["ctx.search"].handler(
        ctx_env,
        ACTIONS["ctx.search"].model(q="Schur", problem_id="00000000001", agent="zcode", kind="thinking", limit=10),
        "session-1",
    )
    assert called == [("Schur", "00000000001", None, "zcode", "thinking", 10)]
    assert res["items"][0]["snippet"] == "<<Schur>>"
