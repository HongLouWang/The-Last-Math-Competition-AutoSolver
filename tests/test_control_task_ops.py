import uuid
from types import SimpleNamespace

import fakeredis
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.schema import CreateIndex, CreateTable

from tlmc.config import load_settings, repo_root
from tlmc.control import register_all
from tlmc.control.registry import ACTIONS, ControlError
from tlmc.db.models import Account, Base, Event, Problem, Rejection, Submission, Task
from tlmc.db.session import session_scope, utcnow
from tlmc.redis_state import RedisState
from tlmc.states import LocalStatus, TaskState

_TEST_TABLES = [t for t in Base.metadata.sorted_tables if t.name != "agent_steps"]


class _FakeSpawner:
    def __init__(self):
        self.spawned: list[str] = []

    def spawn_worker(self, task_id: str) -> int:
        self.spawned.append(task_id)
        return 4242


@pytest.fixture
def ops_ctx():
    register_all()
    engine = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})
    with engine.begin() as conn:
        for table in _TEST_TABLES:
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
    r = fakeredis.FakeRedis()
    rs = RedisState(r)
    settings = load_settings(repo_root() / "config.example.json")
    spawner = _FakeSpawner()
    return SimpleNamespace(engine=engine, redis_state=rs, settings=settings, settings_fn=lambda: settings, spawner=spawner)


def _seed_problem(s, pid: str = "00000000001") -> None:
    s.add(
        Problem(
            id=pid,
            statement_md="x",
            statement_sha256="a" * 64,
            local_status=LocalStatus.in_progress,
            last_synced_at=utcnow(),
        )
    )


def test_resume_rebind_and_prs_has_rejection(ops_ctx):
    tid = uuid.uuid4()
    tid_no_rej = uuid.uuid4()
    aid = uuid.uuid4()
    with session_scope(ops_ctx.engine) as s:
        _seed_problem(s, "00000000001")
        _seed_problem(s, "00000000002")
        s.add(
            Account(
                id=aid,
                name="codex-2",
                provider="codex",
                roles=["prover"],
                encrypted_credentials="enc",
                credentials_sha256="0" * 64,
            )
        )
        s.add(
            Task(
                id=tid,
                problem_id="00000000001",
                state=TaskState.PAUSED_MANUAL,
                resume_stage=TaskState.PROVING,
                prover_provider="zcode",
                prover_model="glm-4",
                prover_session_id="sess-old",
                zcode_session_id="z-old",
                resume_after=utcnow(),
            )
        )
        s.add(Task(id=tid_no_rej, problem_id="00000000002", state=TaskState.SUBMITTED, finished_at=utcnow()))
        sub1 = Submission(
            task_id=tid,
            problem_id="00000000001",
            branch="b1",
            submission_dir="submissions/1",
            pr_state="closed",
            attempt_no=1,
        )
        sub2 = Submission(
            task_id=tid_no_rej,
            problem_id="00000000002",
            branch="b2",
            submission_dir="submissions/2",
            pr_state="open",
            attempt_no=1,
        )
        s.add_all([sub1, sub2])
        s.flush()
        s.add(Rejection(submission_id=sub1.id, problem_id="00000000001", kind="closed", status="pending"))

    # Rebind to codex-2
    rebound = ACTIONS["tasks.rebind_account"].handler(
        ops_ctx,
        ACTIONS["tasks.rebind_account"].model(task_id=str(tid), account="codex-2", auto=False),
        "session-1",
    )
    assert rebound == {"task_id": str(tid), "account": "codex-2", "prover_provider": "codex"}

    with session_scope(ops_ctx.engine) as s:
        t = s.get(Task, tid)
        assert t.prover_account_id == aid
        assert t.prover_provider == "codex"
        assert t.prover_model is None
        assert t.prover_session_id is None
        assert t.zcode_session_id is None
        assert t.resume_after is None

    # Resume paused task spawns worker and stores pid
    res = ACTIONS["tasks.resume"].handler(ops_ctx, ACTIONS["tasks.resume"].model(task_id=str(tid)), "session-1")
    assert res == {"task_id": str(tid), "state": "PAUSED_MANUAL", "result": "started"}
    assert ops_ctx.spawner.spawned == [str(tid)]

    with session_scope(ops_ctx.engine) as s:
        t = s.get(Task, tid)
        assert t.pid == 4242
        event_types = [e.type for e in s.scalars(select(Event).where(Event.task_id == tid))]
        assert "task_account_rebound" in event_types
        assert "ctl_tasks_rebind_account" in event_types
        assert "ctl_tasks_resume" in event_types

    # Live task refuses resume and rebind with 409
    ops_ctx.redis_state.heartbeat(str(tid))
    with pytest.raises(ControlError) as exc_rebind:
        ACTIONS["tasks.rebind_account"].handler(
            ops_ctx, ACTIONS["tasks.rebind_account"].model(task_id=str(tid), auto=True), "session-1"
        )
    assert exc_rebind.value.status == 409

    with pytest.raises(ControlError) as exc_resume:
        ACTIONS["tasks.resume"].handler(ops_ctx, ACTIONS["tasks.resume"].model(task_id=str(tid)), "session-1")
    assert exc_resume.value.status == 409

    # prs.list has_rejection filter
    all_prs = ACTIONS["prs.list"].handler(ops_ctx, ACTIONS["prs.list"].model(), "session-1")
    assert all_prs["total"] == 2
    rej_prs = ACTIONS["prs.list"].handler(ops_ctx, ACTIONS["prs.list"].model(has_rejection=True), "session-1")
    assert rej_prs["total"] == 1
    assert rej_prs["items"][0]["problem_id"] == "00000000001"
    no_rej = ACTIONS["prs.list"].handler(ops_ctx, ACTIONS["prs.list"].model(has_rejection=False), "session-1")
    assert no_rej["total"] == 1
    assert no_rej["items"][0]["problem_id"] == "00000000002"


def test_rebind_and_resume_error_cases(ops_ctx):
    tid_active = uuid.uuid4()
    tid_done = uuid.uuid4()
    aid_z1 = uuid.uuid4()
    aid_z2 = uuid.uuid4()
    with session_scope(ops_ctx.engine) as s:
        _seed_problem(s, "00000000001")
        _seed_problem(s, "00000000002")
        s.add_all(
            [
                Account(id=aid_z1, name="z-1", provider="zcode", roles=["prover"], encrypted_credentials="e", credentials_sha256="0" * 64),
                Account(id=aid_z2, name="z-2", provider="zcode", roles=["prover"], encrypted_credentials="e", credentials_sha256="1" * 64),
                Task(
                    id=tid_active,
                    problem_id="00000000001",
                    state=TaskState.PROVING,
                    prover_account_id=aid_z1,
                    prover_provider="zcode",
                    prover_model="glm-4.5",
                ),
                Task(id=tid_done, problem_id="00000000002", state=TaskState.SUBMITTED, finished_at=utcnow()),
            ]
        )

    # Same-provider rebind preserves prover_model
    res_same = ACTIONS["tasks.rebind_account"].handler(
        ops_ctx, ACTIONS["tasks.rebind_account"].model(task_id=str(tid_active), account="z-2"), "s1"
    )
    assert res_same["prover_provider"] == "zcode"
    with session_scope(ops_ctx.engine) as s:
        assert s.get(Task, tid_active).prover_model == "glm-4.5"

    # auto=True clears prover_account_id, prover_provider, prover_model
    res_auto = ACTIONS["tasks.rebind_account"].handler(
        ops_ctx, ACTIONS["tasks.rebind_account"].model(task_id=str(tid_active), auto=True), "s1"
    )
    assert res_auto == {"task_id": str(tid_active), "account": "auto", "prover_provider": None}
    with session_scope(ops_ctx.engine) as s:
        t = s.get(Task, tid_active)
        assert t.prover_account_id is None
        assert t.prover_provider is None
        assert t.prover_model is None

    # Invalid body (both/neither) -> 422
    for kwargs in ({"task_id": str(tid_active)}, {"task_id": str(tid_active), "account": "z-1", "auto": True}):
        with pytest.raises(ControlError) as exc:
            ACTIONS["tasks.rebind_account"].handler(ops_ctx, ACTIONS["tasks.rebind_account"].model(**kwargs), "s1")
        assert exc.value.status == 422

    # Missing task or missing account -> 404
    with pytest.raises(ControlError) as exc_missing_task:
        ACTIONS["tasks.rebind_account"].handler(
            ops_ctx, ACTIONS["tasks.rebind_account"].model(task_id=str(uuid.uuid4()), auto=True), "s1"
        )
    assert exc_missing_task.value.status == 404

    with pytest.raises(ControlError) as exc_missing_acct:
        ACTIONS["tasks.rebind_account"].handler(
            ops_ctx, ACTIONS["tasks.rebind_account"].model(task_id=str(tid_active), account="nope"), "s1"
        )
    assert exc_missing_acct.value.status == 404

    # Finished task refuses rebind with 409
    with pytest.raises(ControlError) as exc_done:
        ACTIONS["tasks.rebind_account"].handler(
            ops_ctx, ACTIONS["tasks.rebind_account"].model(task_id=str(tid_done), auto=True), "s1"
        )
    assert exc_done.value.status == 409

    # Non-resumable state -> 409; missing task -> 404
    with pytest.raises(ControlError) as exc_non_res:
        ACTIONS["tasks.resume"].handler(ops_ctx, ACTIONS["tasks.resume"].model(task_id=str(tid_active)), "s1")
    assert exc_non_res.value.status == 409

    with pytest.raises(ControlError) as exc_resume_404:
        ACTIONS["tasks.resume"].handler(ops_ctx, ACTIONS["tasks.resume"].model(task_id=str(uuid.uuid4())), "s1")
    assert exc_resume_404.value.status == 404

    # Invalid UUID -> 422
    for action_name in ("tasks.resume", "tasks.rebind_account"):
        assert ACTIONS[action_name].kind == "write"
        kwargs = {"task_id": "not-a-uuid"}
        if action_name == "tasks.rebind_account":
            kwargs["auto"] = True
        with pytest.raises(ControlError) as exc_bad_uuid:
            ACTIONS[action_name].handler(ops_ctx, ACTIONS[action_name].model(**kwargs), "s1")
        assert exc_bad_uuid.value.status == 422


def test_resume_supports_paused_quota_and_crashed_and_cli_delegates(ops_ctx, monkeypatch):
    from typer.testing import CliRunner

    from tlmc.cli import app

    tid_q = uuid.uuid4()
    tid_c = uuid.uuid4()
    aid = uuid.uuid4()
    with session_scope(ops_ctx.engine) as s:
        _seed_problem(s, "00000000001")
        _seed_problem(s, "00000000002")
        s.add(Account(id=aid, name="acct-cli", provider="zcode", roles=["prover"], encrypted_credentials="e", credentials_sha256="0" * 64))
        s.add_all(
            [
                Task(id=tid_q, problem_id="00000000001", state=TaskState.PAUSED_QUOTA, resume_after=utcnow()),
                Task(id=tid_c, problem_id="00000000002", state=TaskState.CRASHED, resume_after=utcnow()),
            ]
        )

    res_q = ACTIONS["tasks.resume"].handler(ops_ctx, ACTIONS["tasks.resume"].model(task_id=str(tid_q)), "s1")
    assert res_q == {"task_id": str(tid_q), "state": "PAUSED_QUOTA", "result": "started"}

    res_c = ACTIONS["tasks.resume"].handler(ops_ctx, ACTIONS["tasks.resume"].model(task_id=str(tid_c)), "s1")
    assert res_c == {"task_id": str(tid_c), "state": "CRASHED", "result": "started"}

    monkeypatch.setattr("tlmc.cli.build_context", lambda: ops_ctx)
    runner = CliRunner()
    cli_res = runner.invoke(app, ["task", "rebind-account", str(tid_q), "--account", "acct-cli"])
    assert cli_res.exit_code == 0
    assert f"task {tid_q} rebound to acct-cli" in cli_res.stdout

    with session_scope(ops_ctx.engine) as s:
        assert s.get(Task, tid_q).prover_account_id == aid

    cli_bad = runner.invoke(app, ["task", "rebind-account", str(tid_q), "--account", "missing-acct"])
    assert cli_bad.exit_code == 1
    assert "not found" in cli_bad.stdout


def test_sync_tasks_policy_clears_pinned_non_running_tasks(ops_ctx):
    tid_pinned = uuid.uuid4()
    tid_auto = uuid.uuid4()
    tid_running = uuid.uuid4()
    tid_done = uuid.uuid4()
    aid = uuid.uuid4()
    with session_scope(ops_ctx.engine) as s:
        for pid in ("00000000001", "00000000002", "00000000003", "00000000004"):
            _seed_problem(s, pid)
        s.add(
            Account(
                id=aid,
                name="zai-1",
                provider="zai",
                roles=["prover"],
                encrypted_credentials="e",
                credentials_sha256="2" * 64,
            )
        )
        s.add_all(
            [
                Task(
                    id=tid_pinned,
                    problem_id="00000000001",
                    state=TaskState.PAUSED_MANUAL,
                    prover_account_id=aid,
                    prover_agent_profile="old-prof",
                    prover_coding_agent="zcode",
                    prover_provider="zai",
                    prover_model="GLM-5.4",
                    prover_thinking_effort="high",
                    prover_session_id="sess-1",
                    zcode_session_id="sess-1",
                    resume_after=utcnow(),
                ),
                Task(
                    id=tid_auto,
                    problem_id="00000000002",
                    state=TaskState.PAUSED_QUOTA,
                    resume_after=utcnow(),
                ),
                Task(
                    id=tid_running,
                    problem_id="00000000003",
                    state=TaskState.PROVING,
                    prover_account_id=aid,
                    prover_provider="zai",
                    prover_model="GLM-5.4",
                ),
                Task(
                    id=tid_done,
                    problem_id="00000000004",
                    state=TaskState.SUBMITTED,
                    prover_account_id=aid,
                    prover_provider="zai",
                    prover_model="GLM-5.4",
                    finished_at=utcnow(),
                ),
            ]
        )

    ops_ctx.redis_state.heartbeat(str(tid_running))

    res = ACTIONS["tasks.sync_policy"].handler(ops_ctx, ACTIONS["tasks.sync_policy"].model(), "session-1")
    assert res == {
        "synced": 1,
        "already_auto": 1,
        "skipped_running": 1,
        "task_ids": [str(tid_pinned)],
    }

    with session_scope(ops_ctx.engine) as s:
        t_pinned = s.get(Task, tid_pinned)
        assert t_pinned.prover_account_id is None
        assert t_pinned.prover_agent_profile is None
        assert t_pinned.prover_coding_agent is None
        assert t_pinned.prover_provider is None
        assert t_pinned.prover_model is None
        assert t_pinned.prover_thinking_effort is None
        assert t_pinned.prover_session_id is None
        assert t_pinned.zcode_session_id is None
        assert t_pinned.resume_after is None

        t_auto = s.get(Task, tid_auto)
        assert t_auto.resume_after is None

        t_running = s.get(Task, tid_running)
        assert t_running.prover_account_id == aid
        assert t_running.prover_provider == "zai"

        t_done = s.get(Task, tid_done)
        assert t_done.prover_account_id == aid
        assert t_done.prover_provider == "zai"
