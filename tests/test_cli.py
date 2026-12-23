import json

import fakeredis
import pytest
from typer.testing import CliRunner

import tlmc.cli as cli
from tlmc.config import load_settings, repo_root
from tlmc.context import AppContext
from tlmc.db.repo import ProblemSnapshot, set_unprovable, upsert_problems
from tlmc.db.session import session_scope, utcnow
from tlmc.redis_state import RedisState

pytestmark = pytest.mark.integration


@pytest.fixture
def ctx(engine, monkeypatch):
    c = AppContext(load_settings(repo_root() / "config.example.json"), None, engine,
                   RedisState(fakeredis.FakeRedis()), None, None)
    monkeypatch.setattr(cli, "build_context", lambda: c)
    with session_scope(engine) as s:
        upsert_problems(s, [ProblemSnapshot("00000000001", "# 1", "a" * 64, "open", None, [])], utcnow())
        set_unprovable(s, "00000000001", "ill_defined", "/var/archive/x/UNPROVABLE.md")
    return c


def test_status_problem_and_pause(ctx):
    r = CliRunner()
    out = r.invoke(cli.app, ["status"])
    assert out.exit_code == 0 and "unprovable" in out.stdout
    out = r.invoke(cli.app, ["problem", "show", "00000000001"])
    assert "ill_defined" in out.stdout and "UNPROVABLE.md" in out.stdout
    assert r.invoke(cli.app, ["problem", "reset", "00000000001"]).exit_code == 0
    assert r.invoke(cli.app, ["pause", "drain"]).exit_code == 0
    assert ctx.redis_state.get_pause() == "drain"
    assert "effective pause: drain" in r.invoke(cli.app, ["status"]).stdout
    j_status = r.invoke(cli.app, ["status", "--json"])
    assert j_status.exit_code == 0
    assert json.loads(j_status.stdout)["effective_pause"] == "drain"
    j_prob = r.invoke(cli.app, ["problem", "show", "00000000001", "--json"])
    assert j_prob.exit_code == 0
    assert json.loads(j_prob.stdout)["id"] == "00000000001"
