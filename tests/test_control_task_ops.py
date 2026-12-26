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
from tlmc.routing.presets import seed_builtin_routing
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
    with session_scope(engine) as s:
        seed_builtin_routing(s)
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


def test_resume_pin_unpin_and_prs_has_rejection(ops_ctx):
    tid = uuid.uuid4()
    tid_no_rej = uuid.uuid4()
    aid = uuid.uuid4()
    with session_scope(ops_ctx.engine) as s:
        _seed_problem(s, "00000000001")
        _seed_problem(s, "00000000002")
        s.add(
            Account(
                id=aid,
                name="zai-2",
                provider_id="zai_sub",
                auth_method="cli_oauth",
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

    # Pin to zcode-glm-max + zai-2
    pinned = ACTIONS["tasks.pin"].handler(
        ops_ctx,
        ACTIONS["tasks.pin"].model(task_id=str(tid), profile_name="zcode-glm-max", account_name="zai-2"),
        "session-1",
    )
    assert pinned["pinned_profile_name"] == "zcode-glm-max"
    assert pinned["pinned_account_name"] == "zai-2"

    with session_scope(ops_ctx.engine) as s:
        t = s.get(Task, tid)
        assert t.pinned_profile_name == "zcode-glm-max"
        assert t.pinned_account_id == aid
        assert t.resume_after is None

    # Resume paused task spawns worker and stores pid
    res = ACTIONS["tasks.resume"].handler(ops_ctx, ACTIONS["tasks.resume"].model(task_id=str(tid)), "session-1")
    assert res == {"task_id": str(tid), "state": "PAUSED_MANUAL", "result": "started"}
    assert ops_ctx.spawner.spawned == [str(tid)]

    with session_scope(ops_ctx.engine) as s:
        t = s.get(Task, tid)
        assert t.pid == 4242
        event_types = [e.type for e in s.scalars(select(Event).where(Event.task_id == tid))]
        assert "task_pinned" in event_types
        assert "ctl_tasks_pin" in event_types
        assert "ctl_tasks_resume" in event_types

    # Live task refuses resume and pin/unpin with 409
    ops_ctx.redis_state.heartbeat(str(tid))
    with pytest.raises(ControlError) as exc_pin:
        ACTIONS["tasks.unpin"].handler(ops_ctx, ACTIONS["tasks.unpin"].model(task_id=str(tid)), "session-1")
    assert exc_pin.value.status == 409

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


def test_pin_unpin_and_resume_error_cases(ops_ctx):
    tid_active = uuid.uuid4()
    tid_done = uuid.uuid4()
    aid_agy = uuid.uuid4()
    with session_scope(ops_ctx.engine) as s:
        _seed_problem(s, "00000000001")
        _seed_problem(s, "00000000002")
        s.add_all(
            [
                Account(
                    id=aid_agy,
                    name="agy-1",
                    provider_id="agy",
                    auth_method="cli_oauth",
                    encrypted_credentials="e",
                    credentials_sha256="0" * 64,
                ),
                Task(id=tid_active, problem_id="00000000001", state=TaskState.PROVING),
                Task(id=tid_done, problem_id="00000000002", state=TaskState.SUBMITTED, finished_at=utcnow()),
            ]
        )

    # Provider mismatch between profile (zai_sub) and account (agy) -> 422
    with pytest.raises(ControlError) as exc_mismatch:
        ACTIONS["tasks.pin"].handler(
            ops_ctx,
            ACTIONS["tasks.pin"].model(task_id=str(tid_active), profile_name="zcode-glm-max", account_name="agy-1"),
            "s1",
        )
    assert exc_mismatch.value.status in (409, 422)

    # Missing task / profile / account -> 404
    with pytest.raises(ControlError) as exc_missing_task:
        ACTIONS["tasks.pin"].handler(
            ops_ctx,
            ACTIONS["tasks.pin"].model(task_id=str(uuid.uuid4()), profile_name="zcode-glm-max"),
            "s1",
        )
    assert exc_missing_task.value.status == 404

    with pytest.raises(ControlError) as exc_missing_prof:
        ACTIONS["tasks.pin"].handler(
            ops_ctx,
            ACTIONS["tasks.pin"].model(task_id=str(tid_active), profile_name="nope"),
            "s1",
        )
    assert exc_missing_prof.value.status == 404

    # Finished task refuses pin/unpin with 409
    with pytest.raises(ControlError) as exc_done:
        ACTIONS["tasks.unpin"].handler(ops_ctx, ACTIONS["tasks.unpin"].model(task_id=str(tid_done)), "s1")
    assert exc_done.value.status == 409

    # Non-resumable state -> 409; missing task -> 404
    with pytest.raises(ControlError) as exc_non_res:
        ACTIONS["tasks.resume"].handler(ops_ctx, ACTIONS["tasks.resume"].model(task_id=str(tid_active)), "s1")
    assert exc_non_res.value.status == 409

    with pytest.raises(ControlError) as exc_resume_404:
        ACTIONS["tasks.resume"].handler(ops_ctx, ACTIONS["tasks.resume"].model(task_id=str(uuid.uuid4())), "s1")
    assert exc_resume_404.value.status == 404

    # Invalid UUID -> 422
    for action_name, extra in (("tasks.resume", {}), ("tasks.unpin", {}), ("tasks.pin", {"profile_name": "zcode-glm-max"})):
        assert ACTIONS[action_name].kind == "write"
        with pytest.raises(ControlError) as exc_bad_uuid:
            ACTIONS[action_name].handler(ops_ctx, ACTIONS[action_name].model(task_id="not-a-uuid", **extra), "s1")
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
        s.add(
            Account(
                id=aid,
                name="acct-cli",
                provider_id="zai_sub",
                auth_method="cli_oauth",
                encrypted_credentials="e",
                credentials_sha256="0" * 64,
            )
        )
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
    cli_res = runner.invoke(app, ["task", "pin", str(tid_q), "--profile", "zcode-glm-max", "--account", "acct-cli"])
    assert cli_res.exit_code == 0, cli_res.output
    assert f"pinned task {tid_q}" in cli_res.stdout

    with session_scope(ops_ctx.engine) as s:
        t = s.get(Task, tid_q)
        assert t.pinned_profile_name == "zcode-glm-max"
        assert t.pinned_account_id == aid

    cli_unpin = runner.invoke(app, ["task", "unpin", str(tid_q)])
    assert cli_unpin.exit_code == 0, cli_unpin.output
    with session_scope(ops_ctx.engine) as s:
        assert s.get(Task, tid_q).pinned_profile_name is None

    cli_bad = runner.invoke(app, ["task", "pin", str(tid_q), "--profile", "missing-prof"])
    assert cli_bad.exit_code == 1
    assert "not found" in cli_bad.stdout
