import json
from pathlib import Path

import fakeredis
import pytest

from tests.helpers import make_test_pool, seed_problems
from tlmc.agents.base import FailureKind
from tlmc.agents.fake import FakeAgentRunner, fail_result, ok_result
from tlmc.config import load_settings, repo_root
from tlmc.db.models import AgentRun, Event, Problem
from tlmc.db.session import session_scope
from tlmc.redis_state import RedisState
from tlmc.triage import has_unscored, run_triage_batch

pytestmark = pytest.mark.integration
IDS = ["00000000001", "00000000002", "00000000003"]


def test_triage_batch_scores_problems(engine, tmp_path: Path):
    seed_problems(engine, IDS)

    def step(req):
        assert sorted(p.stem for p in (req.cwd / "problems").glob("*.md")) == IDS
        assert "triage.json" in (req.cwd / "AGENTS.md").read_text()
        (req.cwd / "triage.json").write_text(json.dumps([
            {"id": IDS[0], "well_defined": True, "likely_false": True, "small_counterexample_hint": "n=7",
             "est_difficulty": "easy", "score": 0.9},
            {"id": IDS[1], "well_defined": False, "likely_false": False, "est_difficulty": "very_hard", "score": 0.05},
            {"id": "99999999999", "well_defined": True, "likely_false": True, "est_difficulty": "easy", "score": 1.0},
            {"id": IDS[2], "score": "bad"},
        ]))
        return ok_result("zcode", session_id="sess_t")

    rs = RedisState(fakeredis.FakeRedis())
    settings = load_settings(repo_root() / "config.example.json")
    pool, _, _ = make_test_pool(engine, settings, rs, tmp_path)
    runner = FakeAgentRunner("zcode", [step])
    assert (
        run_triage_batch(
            engine,
            settings,
            rs,
            tmp_path / "triage",
            account_pool=pool,
            runner_factory=lambda _lease, **_kw: runner,
        )
        == 2
    )
    with session_scope(engine) as s:
        p1 = s.get(Problem, IDS[0])
        assert p1.triage_score == 0.9 and p1.triage_notes["small_counterexample_hint"] == "n=7"
        p3 = s.get(Problem, IDS[2])
        assert p3.triage_score == 0.0 and p3.triage_notes["missing"] is True
        assert s.get(Problem, "99999999999") is None
        run = s.query(AgentRun).filter_by(role="triage").one()
        assert run.task_id is None and run.session_id == "sess_t"
        assert not has_unscored(s)
        run_id = run.id
    assert rs.archive_pop(timeout=1) == {"agent_run_id": run_id}


def test_triage_failure_leaves_scores_empty(engine, tmp_path: Path):
    seed_problems(engine, IDS[:1])
    runner = FakeAgentRunner("zcode", [lambda r: fail_result("zcode", FailureKind.quota, "1310")])
    settings = load_settings(repo_root() / "config.example.json")
    rs = RedisState(fakeredis.FakeRedis())
    pool, _, _ = make_test_pool(engine, settings, rs, tmp_path)
    assert (
        run_triage_batch(
            engine,
            settings,
            rs,
            tmp_path / "t",
            account_pool=pool,
            runner_factory=lambda _lease, **_kw: runner,
        )
        == 0
    )
    with session_scope(engine) as s:
        assert s.get(Problem, IDS[0]).triage_score is None
        assert s.query(Event).filter_by(type="triage_failed").count() == 1
