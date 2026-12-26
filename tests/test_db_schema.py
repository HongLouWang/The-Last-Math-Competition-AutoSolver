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


def test_accounts_table_and_foreign_key_columns_exist(engine):
    from sqlalchemy import inspect

    from tlmc.db.models import Account
    from tlmc.routing.presets import seed_builtin_routing

    with session_scope(engine) as s:
        seed_builtin_routing(s)
        acct = Account(
            name="glm-1",
            provider_id="zai_sub",
            auth_method="coding_plan_key",
            subject="user@z.ai",
            priority=10,
            max_concurrent=2,
            encrypted_credentials="v1:default:aa:bb",
            credentials_sha256="0" * 64,
        )
        s.add(acct)
        s.flush()
        assert acct.id is not None

    insp = inspect(engine)
    schema = engine.get_execution_options().get("schema_translate_map", {}).get("tlmc", "tlmc")
    task_cols = {c["name"] for c in insp.get_columns("tasks", schema=schema)}
    assert {
        "affinity_account_id",
        "affinity_provider_id",
        "affinity_coding_agent",
        "affinity_session_id",
        "pinned_profile_name",
        "pinned_account_id",
    } <= task_cols
    round_cols = {c["name"] for c in insp.get_columns("rounds", schema=schema)}
    assert {"reviewer_account_id", "reviewer_provider", "reviewer_model", "reviewer_session_id"} <= round_cols


def test_rework_schema_roundtrip(engine):
    from tests.helpers import new_task, seed_problems
    from tlmc.db.models import ConfigRevision, Rejection, Submission

    seed_problems(engine, ["00000000001"])
    tid = new_task(engine, "00000000001")
    with session_scope(engine) as s:
        s.get(Problem, "00000000001").rework_max_submissions = 3
        sub = Submission(task_id=tid, problem_id="00000000001", branch="b", submission_dir="d")
        s.add(sub)
        s.flush()
        assert sub.attempt_no == 1
        s.add(Rejection(submission_id=sub.id, problem_id="00000000001", kind="closed", raw={}))
        s.add(ConfigRevision(actor="test", diff={"max_parallel": [4, 6]}, snapshot={"max_parallel": 6}))
    with session_scope(engine) as s:
        r = s.scalars(select(Rejection)).one()
        assert r.status == "pending" and r.category is None
        rev = s.scalars(select(ConfigRevision)).one()
        assert rev.actor == "test" and rev.diff == {"max_parallel": [4, 6]}
