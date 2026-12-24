import socketserver
import tempfile
import threading
import time
import xmlrpc.server
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import fakeredis
import pytest
from sqlalchemy import create_engine

import tlmc.cli as cli
from tlmc.config import load_settings, repo_root
from tlmc.control import register_all
from tlmc.control.registry import ACTIONS
from tlmc.control.server import ControlServer
from tlmc.control.system_ops import _probe_supervisor
from tlmc.db.models import Base, SyncRun
from tlmc.db.session import session_scope
from tlmc.redis_state import RedisState
from tlmc.rework.service import run_pr_rework
from tlmc.services.account_manager import run_account_manager
from tlmc.services.loop import run_loop
from tlmc.services.scheduler import run_scheduler


@pytest.fixture
def sys_ctx():
    register_all()
    engine = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})
    Base.metadata.create_all(engine, tables=[SyncRun.__table__])
    r = fakeredis.FakeRedis()
    rs = RedisState(r)
    settings = load_settings(repo_root() / "config.example.json")
    return SimpleNamespace(engine=engine, redis_state=rs, settings=settings, settings_fn=lambda: settings)


def test_system_health_and_sync_runs_list(sys_ctx):
    rs: RedisState = sys_ctx.redis_state
    rs.service_heartbeat("scheduler", ttl=180)
    rs.acquire_lock("scheduler", "host:1", 120)
    rs.r.lpush("tlmc:archive:queue", '{"agent_run_id": 1}')

    now = datetime.now(UTC)
    with session_scope(sys_ctx.engine) as s:
        s.add(SyncRun(started_at=now, finished_at=now, upstream_sha="abc1234", new_problems=3))

    health_act = ACTIONS["system.health"]
    assert health_act.kind == "read"
    health = health_act.handler(sys_ctx, health_act.model(), "session-1")
    assert health["supervisor_available"] is False
    by_name = {d["name"]: d for d in health["daemons"]}
    assert set(by_name) == {
        "account-manager",
        "scheduler",
        "resumer",
        "pr-tracker",
        "pr-rework",
        "control",
        "archiver",
    }
    assert by_name["scheduler"]["alive"] is True
    assert by_name["scheduler"]["lock_held"] is True
    assert by_name["archiver"]["alive"] is False
    assert health["redis"]["archive_queue_len"] == 1
    assert health["redis"]["lake_slots_total"] == sys_ctx.settings.lean.build_semaphore
    assert health["redis"]["pr_rate_limit"] == sys_ctx.settings.submit.max_prs_per_hour
    assert health["redis"]["max_parallel"] == sys_ctx.settings.max_parallel

    sync_act = ACTIONS["sync_runs.list"]
    assert sync_act.kind == "read"
    runs = sync_act.handler(sys_ctx, sync_act.model(limit=20, offset=0), "session-1")
    assert runs["total"] == 1
    assert runs["limit"] == 20
    assert runs["offset"] == 0
    assert runs["items"][0]["upstream_sha"] == "abc1234"
    assert runs["items"][0]["new_problems"] == 3


def test_run_loop_heartbeat_error_does_not_kill_loop():
    stop = threading.Event()
    ticks = []

    def bad_hb() -> None:
        raise RuntimeError("redis temporarily unreachable")

    def tick() -> None:
        ticks.append(1)
        stop.set()

    run_loop("test-svc", tick, lambda: 0, stop, backoff_base=0.01, heartbeat_fn=bad_hb)
    assert ticks == [1]


def test_control_server_emits_service_heartbeat():
    r = fakeredis.FakeRedis()
    rs = RedisState(r)
    settings = load_settings(repo_root() / "config.example.json")
    ctx = SimpleNamespace(redis_state=rs, settings=settings, settings_fn=lambda: settings)
    server = ControlServer(ctx, bytes.fromhex("22" * 32), actions={}, consumer="ctl-test")
    stop = threading.Event()
    t = threading.Thread(target=server.run, args=(stop,), daemon=True)
    t.start()
    try:
        deadline = time.monotonic() + 2.0
        alive = False
        while time.monotonic() < deadline:
            hb = rs.read_service_heartbeats(["control"])["control"]
            if hb["alive"]:
                alive = True
                break
            time.sleep(0.02)
        assert alive is True
    finally:
        stop.set()
        t.join(timeout=3)


def test_control_server_survives_heartbeat_error(monkeypatch):
    r = fakeredis.FakeRedis()
    rs = RedisState(r)
    monkeypatch.setattr(rs, "service_heartbeat", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("hb down")))
    settings = load_settings(repo_root() / "config.example.json")
    ctx = SimpleNamespace(redis_state=rs, settings=settings, settings_fn=lambda: settings)
    server = ControlServer(ctx, bytes.fromhex("22" * 32), actions={}, consumer="ctl-err")
    stop = threading.Event()
    t = threading.Thread(target=server.run, args=(stop,), daemon=True)
    t.start()
    try:
        time.sleep(0.05)
        assert t.is_alive()
    finally:
        stop.set()
        t.join(timeout=3)


class _UnixXMLRPCHandler(xmlrpc.server.SimpleXMLRPCRequestHandler):
    disable_nagle_algorithm = False

    def address_string(self) -> str:
        return "unix-client"


class _UnixXMLRPCServer(socketserver.UnixStreamServer, xmlrpc.server.SimpleXMLRPCDispatcher):
    logRequests = False

    def __init__(self, addr: str):
        xmlrpc.server.SimpleXMLRPCDispatcher.__init__(self, allow_none=True, encoding="utf-8")
        socketserver.UnixStreamServer.__init__(self, addr, _UnixXMLRPCHandler)


def test_probe_supervisor_missing_broken_and_live(tmp_path, monkeypatch, sys_ctx):
    missing = tmp_path / "missing.sock"
    assert _probe_supervisor(str(missing)) == (False, {})

    broken = tmp_path / "broken.sock"
    broken.write_text("not a socket")
    assert _probe_supervisor(str(broken)) == (False, {})

    with tempfile.TemporaryDirectory(dir="/tmp", prefix="tlmcsup-") as td:
        live = Path(td) / "sup.sock"
        srv = _UnixXMLRPCServer(str(live))
        srv.register_function(
            lambda: [{"name": "resumer", "statename": "RUNNING", "pid": 9876, "description": "pid 9876"}],
            "supervisor.getAllProcessInfo",
        )
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            ok, info = _probe_supervisor(str(live))
            assert ok is True
            assert info["resumer"]["statename"] == "RUNNING"
            assert info["resumer"]["pid"] == 9876

            monkeypatch.setattr("tlmc.control.system_ops._probe_supervisor", lambda: (ok, info))
            act = ACTIONS["system.health"]
            health = act.handler(sys_ctx, act.model(), "session-1")
            assert health["supervisor_available"] is True
            by_name = {d["name"]: d for d in health["daemons"]}
            assert by_name["resumer"]["alive"] is True
            assert by_name["resumer"]["supervisor_state"] == "RUNNING"
            assert by_name["resumer"]["pid"] == 9876
        finally:
            srv.shutdown()
            srv.server_close()


def test_watermarks_prune_stale_and_sync_runs_pagination(sys_ctx):
    rs: RedisState = sys_ctx.redis_state
    now = time.time()
    rs.r.zadd("tlmc:sem:lake", {"stale": now - 15000, "fresh": now - 10})
    rs.r.zadd("tlmc:pr:rate", {"old": now - 4000, "recent": now - 10})

    wm = rs.watermarks(max_parallel=4, lake_limit=3, max_prs_per_hour=6)
    assert wm["lake_slots_used"] == 1
    assert wm["pr_rate_last_hour"] == 1

    base = datetime.now(UTC)
    with session_scope(sys_ctx.engine) as s:
        s.add(SyncRun(started_at=base - timedelta(minutes=2), finished_at=base - timedelta(minutes=1), upstream_sha="sha1"))
        s.add(SyncRun(started_at=base, finished_at=base, upstream_sha="sha2", error="minor"))

    sync_act = ACTIONS["sync_runs.list"]
    page = sync_act.handler(sys_ctx, sync_act.model(limit=1, offset=0), "session-1")
    assert page["total"] == 2
    assert page["items"][0]["upstream_sha"] == "sha2"
    assert page["items"][0]["error"] == "minor"
    page2 = sync_act.handler(sys_ctx, sync_act.model(limit=1, offset=1), "session-1")
    assert page2["items"][0]["upstream_sha"] == "sha1"


def test_service_runners_wire_heartbeats(monkeypatch):
    r = fakeredis.FakeRedis()
    rs = RedisState(r)
    settings = load_settings(repo_root() / "config.example.json")

    stop = threading.Event()
    sched = SimpleNamespace(
        d=SimpleNamespace(redis_state=rs, spawner=SimpleNamespace(reap=lambda: None)),
        tick=lambda: stop.set() or "ok",
    )
    run_scheduler(sched, stop)
    assert rs.read_service_heartbeats(["scheduler"])["scheduler"]["alive"] is True

    stop2 = threading.Event()
    rework_svc = SimpleNamespace(
        d=SimpleNamespace(redis_state=rs, spawner=SimpleNamespace(reap=lambda: None)),
        tick=lambda: stop2.set() or {},
    )
    monkeypatch.setattr("tlmc.rework.service.load_settings", lambda: settings)
    run_pr_rework(rework_svc, stop2)
    assert rs.read_service_heartbeats(["pr-rework"])["pr-rework"]["alive"] is True

    stop3 = threading.Event()
    acct_svc = SimpleNamespace(
        pool=SimpleNamespace(rs=rs),
        _settings_fn=lambda: settings,
        tick=lambda: stop3.set() or {},
    )
    run_account_manager(acct_svc, stop3)
    assert rs.read_service_heartbeats(["account-manager"])["account-manager"]["alive"] is True

    # Verify CLI service entry points wire heartbeats for resumer, pr-tracker, and archiver
    ctx = SimpleNamespace(engine=None, gh=None, redis_state=rs, settings=settings)
    for cmd_fn, svc_name, patch_target in (
        (cli.run_resumer_cmd, "resumer", ("tlmc.services.runtime.build_resumer", "tlmc.services.runtime.build_spawner")),
        (cli.run_pr_tracker_cmd, "pr-tracker", ("tlmc.services.pr_tracker.poll_once", "tlmc.wiring.build_account_pool")),
        (cli.run_archiver_cmd, "archiver", ("tlmc.archiver.service.archiver_tick", "tlmc.archiver.service.backfill")),
    ):
        s_ev = threading.Event()
        monkeypatch.setattr(cli, "_service_setup", lambda ev=s_ev: (ctx, ev))
        monkeypatch.setattr("tlmc.config.load_settings", lambda: settings)
        if svc_name == "resumer":
            monkeypatch.setattr(patch_target[0], lambda _c, _sp, ev=s_ev: SimpleNamespace(tick=lambda ev=ev: ev.set() or {}))
            monkeypatch.setattr(patch_target[1], lambda: SimpleNamespace(reap=lambda: None))
        elif svc_name == "pr-tracker":
            monkeypatch.setattr(patch_target[0], lambda *a, ev=s_ev, **kw: ev.set() or {})
            monkeypatch.setattr(patch_target[1], lambda _c: None)
        else:
            monkeypatch.setattr("tlmc.services.runtime.archive_roots", lambda: None)
            monkeypatch.setattr(patch_target[1], lambda *a, **kw: 0)
            monkeypatch.setattr(patch_target[0], lambda *a, ev=s_ev, **kw: ev.set() or False)
        cmd_fn()
        assert rs.read_service_heartbeats([svc_name])[svc_name]["alive"] is True
