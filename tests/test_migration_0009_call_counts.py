from __future__ import annotations

import importlib.util

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine

from tlmc.config import repo_root
from tlmc.db.models import AgentRun, AgentStep, Base
from tlmc.db.session import session_scope, utcnow


def _load():
    path = repo_root() / "migrations" / "versions" / "0009_agent_run_call_counts.py"
    spec = importlib.util.spec_from_file_location("mig0009", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def eng():
    e = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})
    Base.metadata.create_all(e)
    return e


def _run(s, **kw) -> int:
    defaults = {"agent": "zcode", "role": "prover", "command": [], "started_at": utcnow(), "archived": True}
    defaults.update(kw)
    r = AgentRun(**defaults)
    s.add(r)
    s.flush()
    return r.id


def _steps(s, run_id: int, rows: list[tuple[str, str, int | None, int | None]]) -> None:
    for i, (kind, content, inp, out) in enumerate(rows):
        s.add(
            AgentStep(
                agent_run_id=run_id,
                step_idx=i,
                kind=kind,
                content=content,
                input_tokens=inp,
                output_tokens=out,
            )
        )


def test_module_metadata():
    mod = _load()
    assert (mod.revision, mod.down_revision) == ("0009", "0008")


def test_count_assistant_blocks():
    mod = _load()
    rows = [
        ("thinking", "plan"),
        ("tool_call", "bash ls"),
        ("tool_result", "a"),
        ("text", "Done"),
        ("text", "[user] hi"),
        ("text", "next"),
    ]
    assert mod.count_assistant_blocks(rows) == 3
    assert mod.count_assistant_blocks([]) == 0


def test_backfill_paths(eng):
    mod = _load()
    with session_scope(eng) as s:
        usage_run = _run(s)
        _steps(
            s,
            usage_run,
            [
                ("thinking", "t", 10, None),
                ("tool_call", "bash", None, None),
                ("tool_result", "ok", None, None),
                ("text", "done", None, 5),
            ],
        )
        block_run = _run(s, agent="claudecode")
        _steps(
            s,
            block_run,
            [
                ("thinking", "t", None, None),
                ("tool_call", "bash", None, None),
                ("tool_result", "ok", None, None),
                ("text", "done", None, None),
            ],
        )
        unarchived = _run(s, archived=False)
        _steps(s, unarchived, [("tool_call", "bash", None, None)])
        empty_run = _run(s)
        preset = _run(s, llm_calls=7, tool_calls=3)
        _steps(s, preset, [("tool_call", "bash", None, None)])
    with eng.begin() as conn:
        updated = mod.backfill_counts(conn)
    assert updated == 3
    with session_scope(eng) as s:
        got = {r.id: (r.llm_calls, r.tool_calls) for r in s.query(AgentRun)}
    assert got[usage_run] == (2, 1)
    assert got[block_run] == (2, 1)
    assert got[unarchived] == (None, None)
    assert got[empty_run] == (None, 0)
    assert got[preset] == (7, 3)
    with eng.begin() as conn:
        assert mod.backfill_counts(conn) == 0  # idempotent


def test_upgrade_downgrade_roundtrip(eng):
    mod = _load()
    with eng.begin() as conn:
        ctx = MigrationContext.configure(conn)
        with Operations.context(ctx):
            mod.upgrade()  # columns already exist on a fresh 0001 schema: must be a no-op
            mod.downgrade()
            cols = {c["name"] for c in sa.inspect(conn).get_columns("agent_runs")}
            idx = {i["name"] for i in sa.inspect(conn).get_indexes("agent_runs")}
            assert "llm_calls" not in cols and "tool_calls" not in cols
            assert "ix_agent_runs_started_at" not in idx
            mod.upgrade()
            cols = {c["name"] for c in sa.inspect(conn).get_columns("agent_runs")}
            idx = {i["name"] for i in sa.inspect(conn).get_indexes("agent_runs")}
            assert {"llm_calls", "tool_calls"} <= cols
            assert "ix_agent_runs_started_at" in idx
