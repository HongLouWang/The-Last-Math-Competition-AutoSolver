import json
import shutil
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import fakeredis
import pytest

from tlmc.config import load_settings, repo_root
from tlmc.control import register_all
from tlmc.control.client import ControlCallError, ControlClient
from tlmc.control.registry import ACTIONS
from tlmc.control.server import ControlServer
from tlmc.redis_state import RedisState
from tlmc.states import Pause

KEY = bytes.fromhex("44" * 32)


def test_all_expected_actions_are_registered():
    register_all()
    expected_reads = {
        "status",
        "quota",
        "system.health",
        "sync_runs.list",
        "routing.capabilities",
        "routing.revisions",
        "routing.export",
        "providers.list",
        "profiles.list",
        "roles.list",
        "github.list",
        "accounts.list",
        "accounts.get",
        "accounts.login.status",
        "problems.list",
        "problems.get",
        "problems.unprovable_report",
        "tasks.list",
        "tasks.get",
        "artifacts.list",
        "artifacts.read_text",
        "artifacts.read_pdf_chunk",
        "ctx.runs",
        "ctx.steps",
        "ctx.search",
        "prs.list",
        "prs.get",
        "events.list",
        "config.get",
        "config.schema",
        "config.revisions",
        "rework.settings",
    }
    expected_writes = {
        "config.patch",
        "pause.set",
        "problems.reset",
        "submissions.approve",
        "tasks.resume",
        "tasks.pin",
        "tasks.unpin",
        "providers.create",
        "providers.update",
        "providers.delete",
        "providers.discover_models",
        "providers.upsert_model",
        "providers.delete_model",
        "profiles.create",
        "profiles.update",
        "profiles.delete",
        "roles.update",
        "routing.import",
        "github.create",
        "github.update",
        "github.enable",
        "github.disable",
        "github.test",
        "github.remove",
        "accounts.enable",
        "accounts.disable",
        "accounts.refresh",
        "accounts.refresh_all",
        "accounts.import_ambient",
        "accounts.create",
        "accounts.update",
        "accounts.test_connection",
        "accounts.login.start",
        "accounts.login.input",
        "accounts.login.cancel",
        "accounts.remove",
        "rework.unlock",
        "rework.set_limit",
    }
    assert expected_reads <= set(ACTIONS)
    assert expected_writes <= set(ACTIONS)
    for name in expected_reads:
        assert ACTIONS[name].kind == "read"
    for name in expected_writes:
        assert ACTIONS[name].kind == "write"


def test_config_and_pause_over_redis_channel(tmp_path: Path):
    register_all()
    cfg_path = tmp_path / "config.json"
    shutil.copy(repo_root() / "config.example.json", cfg_path)
    r = fakeredis.FakeRedis()
    rs = RedisState(r)
    ctx = SimpleNamespace(
        engine=None,
        redis_state=rs,
        settings=load_settings(cfg_path),
        settings_fn=lambda: load_settings(cfg_path),
        config_path=cfg_path,
    )
    server = ControlServer(ctx, KEY, consumer="test")
    client = ControlClient(r, KEY)
    stop = threading.Event()
    t = threading.Thread(target=server.run, args=(stop,), daemon=True)
    t.start()
    time.sleep(0.05)
    try:
        schema = client.call("config.schema", {}, actor="session-1", timeout_s=2)
        assert "max_parallel" in schema["editable"]

        cur = client.call("config.get", {}, actor="session-1", timeout_s=2)
        assert cur["max_parallel"] == 4
        assert "control_hmac_key" not in json.dumps(cur)

        patched = client.call("config.patch", {"patch": {"max_parallel": 6, "dry_run": False}}, actor="session-1", timeout_s=2)
        assert patched["changed"]["max_parallel"] == [4, 6]
        assert patched["changed"]["dry_run"] == [True, False]
        assert load_settings(cfg_path).max_parallel == 6
        assert load_settings(cfg_path).dry_run is False

        with pytest.raises(ControlCallError) as exc:
            client.call("config.patch", {"patch": {"isolation.enabled": False}}, actor="session-1", timeout_s=2)
        assert exc.value.status == 400 and exc.value.code == "confirm_required"

        p_out = client.call("pause.set", {"level": "drain"}, actor="session-1", timeout_s=2)
        assert p_out == {"level": "drain"} and rs.get_pause() == Pause.drain

        with pytest.raises(ControlCallError) as exc2:
            client.call("pause.set", {"level": "bogus"}, actor="session-1", timeout_s=2)
        assert exc2.value.status == 422
    finally:
        stop.set()
        t.join(timeout=3)


def test_problems_list_triaged_filter_sqlite():
    from sqlalchemy import create_engine, text

    from tlmc.control.queries import ProblemsListBody, handle_problems_list
    from tlmc.db.models import Problem
    from tlmc.db.session import session_scope, utcnow

    eng = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})
    with eng.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE problems (
                    id VARCHAR(11) PRIMARY KEY,
                    statement_md TEXT NOT NULL,
                    statement_sha256 VARCHAR(64) NOT NULL,
                    upstream_status VARCHAR(16) NOT NULL,
                    first_solver VARCHAR(100),
                    foreign_open_prs JSON NOT NULL DEFAULT '[]',
                    local_status VARCHAR(24) NOT NULL,
                    unprovable_category VARCHAR(40),
                    unprovable_report_path TEXT,
                    triage_score FLOAT,
                    triage_notes JSON,
                    rework_max_submissions INTEGER,
                    last_synced_at DATETIME NOT NULL,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE submissions (
                    id INTEGER PRIMARY KEY,
                    problem_id VARCHAR(11) NOT NULL
                )
                """
            )
        )
    now = utcnow()
    with session_scope(eng) as s:
        s.add(
            Problem(
                id="00000000001",
                statement_md="s1",
                statement_sha256="a" * 64,
                triage_score=0.75,
                last_synced_at=now,
            )
        )
        s.add(
            Problem(
                id="00000000002",
                statement_md="s2",
                statement_sha256="b" * 64,
                triage_score=None,
                last_synced_at=now,
            )
        )
    ctx = SimpleNamespace(engine=eng)

    all_res = handle_problems_list(ctx, ProblemsListBody(), "test")
    assert all_res["total"] == 2

    triaged_res = handle_problems_list(ctx, ProblemsListBody(triaged=True), "test")
    assert [it["id"] for it in triaged_res["items"]] == ["00000000001"]
    assert triaged_res["total"] == 1

    untriaged_res = handle_problems_list(ctx, ProblemsListBody(triaged=False), "test")
    assert [it["id"] for it in untriaged_res["items"]] == ["00000000002"]
    assert untriaged_res["total"] == 1


@pytest.mark.integration
def test_db_read_and_write_actions(engine, tmp_path: Path):
    from tests.helpers import FakeSpawner, force_state, new_task, ready_task, seed_problems
    from tlmc.db.models import Problem, Rejection, Submission
    from tlmc.db.session import session_scope

    register_all()
    cfg_path = tmp_path / "config.json"
    shutil.copy(repo_root() / "config.example.json", cfg_path)
    seed_problems(engine, ["00000000001", "00000000002"])
    with session_scope(engine) as s:
        p1 = s.get(Problem, "00000000001")
        p1.triage_score = 0.85
        p1.triage_notes = {"est_difficulty": "easy"}
        p1.statement_md = "x" * 120_000
    t_ready = ready_task(engine, tmp_path, "00000000002")
    t_sub = new_task(engine, "00000000001")
    force_state(engine, t_sub, "SUBMITTED")
    with session_scope(engine) as s:
        sub = Submission(task_id=t_sub, problem_id="00000000001", branch="b", submission_dir="d", pr_number=9, pr_state="closed")
        s.add(sub)
        s.flush()
        s.add(Rejection(submission_id=sub.id, problem_id="00000000001", kind="closed", raw={}, status="exhausted"))
        s.get(Problem, "00000000001").local_status = "resubmit_exhausted"

    r = fakeredis.FakeRedis()
    rs = RedisState(r)
    spawner = FakeSpawner()
    ctx = SimpleNamespace(
        engine=engine,
        redis_state=rs,
        settings=load_settings(cfg_path),
        settings_fn=lambda: load_settings(cfg_path),
        config_path=cfg_path,
        spawner=spawner,
    )
    server = ControlServer(ctx, KEY, consumer="int")
    client = ControlClient(r, KEY)
    stop = threading.Event()
    t = threading.Thread(target=server.run, args=(stop,), daemon=True)
    t.start()
    time.sleep(0.05)
    try:
        plist = client.call("problems.list", {"min_triage": 0.5}, actor="s1", timeout_s=3)
        assert plist["total"] == 1 and plist["items"][0]["id"] == "00000000001"

        plist_triaged = client.call("problems.list", {"triaged": True}, actor="s1", timeout_s=3)
        assert plist_triaged["total"] == 1 and plist_triaged["items"][0]["id"] == "00000000001"

        plist_untriaged = client.call("problems.list", {"triaged": False}, actor="s1", timeout_s=3)
        assert plist_untriaged["total"] == 1 and plist_untriaged["items"][0]["id"] == "00000000002"

        pget = client.call("problems.get", {"id": "00000000001"}, actor="s1", timeout_s=3)
        assert pget["statement_truncated"] is True and len(pget["statement_md"]) == 100_000

        prs = client.call("prs.list", {}, actor="s1", timeout_s=3)
        assert prs["total"] == 1 and prs["items"][0]["rejection"]["status"] == "exhausted"

        u = client.call("rework.unlock", {"problem_id": "00000000001", "limit": 5}, actor="s1", timeout_s=3)
        assert u["limit"] == 5

        lim = client.call("rework.set_limit", {"problem_id": "00000000001", "limit": 8}, actor="s1", timeout_s=3)
        assert lim["limit"] == 8

        app_res = client.call("submissions.approve", {"task_id": str(t_ready)}, actor="s1", timeout_s=3)
        assert app_res["result"] == "dry_run"

        evs = client.call("events.list", {"after_id": 0}, actor="s1", timeout_s=3)
        assert any(e["type"] == "ctl_rework_unlock" for e in evs["items"])
    finally:
        stop.set()
        t.join(timeout=3)
