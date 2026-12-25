import fakeredis
import pytest
from typer.testing import CliRunner

import tlmc.cli as cli
from tests.helpers import ready_task, seed_problems
from tlmc.config import load_settings, repo_root
from tlmc.context import AppContext
from tlmc.db.models import Task
from tlmc.db.session import session_scope
from tlmc.redis_state import RedisState


def test_service_commands_are_registered():
    r = CliRunner()
    out = r.invoke(cli.app, ["run", "--help"])
    assert out.exit_code == 0
    for name in ("scheduler", "resumer", "pr-tracker", "pr-rework", "control", "archiver"):
        assert name in out.stdout
    assert "submit" in r.invoke(cli.app, ["--help"]).stdout
    assert "rework" in r.invoke(cli.app, ["--help"]).stdout
    assert "control" in r.invoke(cli.app, ["--help"]).stdout


@pytest.mark.integration
def test_submit_approves_and_spawns_worker(engine, tmp_path, monkeypatch):
    seed_problems(engine, ["00000000001"])
    tid = ready_task(engine, tmp_path, "00000000001")
    settings = load_settings(repo_root() / "config.example.json").model_copy(update={"dry_run": False})
    c = AppContext(settings, None, engine, RedisState(fakeredis.FakeRedis()), None, None)
    monkeypatch.setattr(cli, "build_context", lambda: c)
    spawned = []
    monkeypatch.setattr("tlmc.services.procs.Spawner.spawn_worker", lambda self, t: spawned.append(t) or 4242)
    out = CliRunner().invoke(cli.app, ["submit", str(tid)])
    assert out.exit_code == 0 and spawned == [str(tid)]
    with session_scope(engine) as s:
        assert s.get(Task, tid).submit_approved is True


def test_triage_batch_sets_nice_19(monkeypatch):
    import os
    from types import SimpleNamespace

    calls: list[tuple[int, int, int]] = []
    monkeypatch.setattr(os, "setpriority", lambda which, who, prio: calls.append((which, who, prio)))
    fake_ctx = SimpleNamespace(redis_state=SimpleNamespace(acquire_lock=lambda *a, **kw: False))
    monkeypatch.setattr(cli, "build_context", lambda: fake_ctx)
    out = CliRunner().invoke(cli.app, ["triage-batch"])
    assert out.exit_code == 0
    assert calls == [(os.PRIO_PROCESS, 0, 19)]
