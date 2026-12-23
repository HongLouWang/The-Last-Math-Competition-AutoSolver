import fakeredis
import pytest
from typer.testing import CliRunner

import tlmc.cli as cli
from tests.helpers import new_task, seed_problems
from tlmc import ctx
from tlmc.config import load_settings, repo_root
from tlmc.context import AppContext
from tlmc.db.models import AgentRun, AgentStep, Artifact, Round
from tlmc.db.session import session_scope, utcnow
from tlmc.redis_state import RedisState

pytestmark = pytest.mark.integration
PID = "00000000001"


def seed(engine):
    seed_problems(engine, [PID])
    tid = new_task(engine, PID)
    with session_scope(engine) as s:
        s.add(Round(task_id=tid, n=1, status="rejected_review", check_result={"ok": True, "items": []},
                    review_verdict={"pass": False, "compiled": True, "semantic_match": False, "format_ok": True,
                                    "issues": [{"severity": "major", "location": "Main.lean",
                                                "description": "statement is weaker", "fix_hint": "quantify over all n"}],
                                    "summary": "weak statement"}))
        run = AgentRun(task_id=tid, round_n=1, agent="zcode", role="prover", session_id="sess_1",
                       command=["zcode"], started_at=utcnow())
        s.add(run)
        s.flush()
        s.add_all([AgentStep(agent_run_id=run.id, step_idx=0, kind="thinking", content="Try a counterexample with n = 7"),
                   AgentStep(agent_run_id=run.id, step_idx=1, kind="text", content="The counterexample works")])
        s.add(Artifact(task_id=tid, agent_run_id=run.id, kind="transcript", path="/var/archive/x/parts.jsonl",
                       sha256="0" * 64, bytes=1))
        rid = run.id
    return tid, rid


def test_search_show_history_files(engine):
    tid, rid = seed(engine)
    with session_scope(engine) as s:
        hits = ctx.search(s, "counterexample", problem=PID)
        assert {h.step_idx for h in hits} == {0, 1}
        assert all("<<counterexample>>" in h.snippet.lower() for h in hits)
        assert [h.step_idx for h in ctx.search(s, "counterexample", kind="thinking")] == [0]
        assert ctx.search(s, "counterexample", agent="agy") == []
        assert ctx.search(s, "counterexample", task=str(tid))[0].problem_id == PID
        run, steps = ctx.show(s, rid, *ctx.parse_range("1..1"))
        assert run.session_id == "sess_1" and [x.step_idx for x in steps] == [1]
        h = ctx.history(s, PID)
        assert "rejected_review" in h and "[major] Main.lean: statement is weaker" in h
        assert f"#{rid} prover/zcode" in h
        h_redacted = ctx.history(s, PID, redact_external=True)
        assert "rejected_review" in h_redacted and "[major] Main.lean: statement is weaker" in h_redacted
        assert [a.kind for a in ctx.files(s, str(tid))] == ["transcript"]
    assert ctx.parse_range("..5") == (None, 5) and ctx.parse_range(None) == (None, None)


def test_ctx_cli(engine, monkeypatch):
    tid, rid = seed(engine)
    c = AppContext(load_settings(repo_root() / "config.example.json"), None, engine, RedisState(fakeredis.FakeRedis()),
                   None, None)
    monkeypatch.setattr(cli, "build_context", lambda: c)
    r = CliRunner()
    out = r.invoke(cli.app, ["ctx", "search", "counterexample", "--problem", PID])
    assert out.exit_code == 0 and f"run {rid} step 0" in out.stdout
    assert "Try a counterexample" in r.invoke(cli.app, ["ctx", "show", str(rid)]).stdout
    assert "History of conjecture" in r.invoke(cli.app, ["ctx", "history", PID]).stdout
    assert "parts.jsonl" in r.invoke(cli.app, ["ctx", "files", str(tid)]).stdout
