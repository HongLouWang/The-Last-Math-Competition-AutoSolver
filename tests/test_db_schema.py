import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from tlmc.db.models import AgentRun, AgentStep, Problem, Task
from tlmc.db.session import session_scope, utcnow

pytestmark = pytest.mark.integration


def _problem(pid: str) -> Problem:
    return Problem(id=pid, statement_md="# x", statement_sha256="0" * 64, last_synced_at=utcnow())


def test_full_text_search_column(engine):
    with session_scope(engine) as s:
        s.add(_problem("00000000001"))
        s.flush()
        t = Task(problem_id="00000000001", state="QUEUED")
        s.add(t)
        s.flush()
        run = AgentRun(task_id=t.id, agent="zcode", role="prover", command=["zcode"], started_at=utcnow())
        s.add(run)
        s.flush()
        s.add(AgentStep(agent_run_id=run.id, step_idx=0, kind="thinking", content="Try a counterexample with n = 7"))
    with session_scope(engine) as s:
        hits = s.scalars(
            select(AgentStep.content).where(AgentStep.tsv.op("@@")(func.plainto_tsquery("simple", "counterexample")))
        ).all()
        assert hits == ["Try a counterexample with n = 7"]


def test_only_one_open_task_per_problem(engine):
    with session_scope(engine) as s:
        s.add(_problem("00000000002"))
        s.flush()
        s.add(Task(problem_id="00000000002", state="PROVING"))
    with pytest.raises(IntegrityError):
        with session_scope(engine) as s:
            s.add(Task(problem_id="00000000002", state="QUEUED"))
    with session_scope(engine) as s:
        s.add(Task(id=uuid.uuid4(), problem_id="00000000002", state="ABORTED"))  # completed tasks are fine
