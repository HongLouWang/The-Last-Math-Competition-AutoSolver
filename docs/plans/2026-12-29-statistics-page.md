# Statistics Page Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship a read-only statistics surface (problem-outcome snapshot + time-filtered AI usage, including new per-run LLM-call / tool-call counts) available identically through `tlmc stats`, the `stats` control action, the Dashboard API and MCP tool, the Web Frontend, and the Terminal.

**Architecture:** A pure query module `tlmc.stats` projects small columns from PostgreSQL and aggregates in Python (portable to SQLite for tests). A `stats` control action wraps it with a 60 s Redis cache; Dashboard-Server forwards `GET /api/v1/stats` and the `stats` MCP tool to that action; Frontend and Terminal only render. The archiver records `agent_runs.llm_calls` / `tool_calls`; Alembic `0009` adds the columns, an index, and backfills history.

**Tech Stack:** Python 3.12, SQLAlchemy 2, Alembic, pydantic 2, Typer + Rich, fakeredis/pytest; Django (Dashboard-Server); React 19 + TypeScript + Vite + Vitest + Tailwind 4 (Frontend); Textual + Rich + respx/pytest-asyncio (Terminal).

**Spec:** `docs/design/2026-12-29-statistics-page-design.md` (and `.zh-CN.md`)

## Global Constraints

- Repository content (code, comments, commit messages) in English; user-facing zh-CN strings only in i18n catalogs and `*.zh-CN.md`.
- No secrets, private hostnames/IPs, or absolute home paths in any committed file. Test IPs must reuse the existing fixtures (`10.0.0.8`, etc.).
- Safe defaults unchanged: `dry_run: true`, `submit.mode: "manual"`.
- Never call the z.ai `POST /api/v1/coding-plan/reset/status` endpoint.
- Outcomes are a full snapshot; only the `usage` section is filtered by `agent_runs.started_at`.
- `total_tokens = input_tokens + output_tokens`; cache token classes are never added to it.
- Cost is the recorded `agent_runs.cost_usd`; no re-pricing.
- Redis cache TTL is exactly 60 s; `fresh=true` bypasses the cache read but still writes the result.
- `llm_calls` / `tool_calls` NULL means unknown; `0` is a real zero.
- No new frontend dependency; charts are in-repo inline SVG.
- Control actions 70 → 71 (facade actions 69 → 70), MCP tools 76 → 77 (reads 36 → 37).
- Every PostgreSQL schema change goes through Alembic; migrations must be idempotent because `0001` builds the latest ORM schema on fresh databases.

## File Map

| Repository | File | Responsibility |
|---|---|---|
| AutoSolver | `src/tlmc/db/models.py` (modify) | `AgentRun.llm_calls`, `AgentRun.tool_calls`, `ix_agent_runs_started_at` |
| AutoSolver | `migrations/versions/0009_agent_run_call_counts.py` (create) | columns, index, backfill |
| AutoSolver | `src/tlmc/archiver/steps.py` (modify) | `StepList`, `count_assistant_blocks`, zcode/agy turn counts |
| AutoSolver | `src/tlmc/archiver/codex.py`, `src/tlmc/archiver/extra_agents.py` (modify) | codex/opencode/mcode/claudecode turn counts |
| AutoSolver | `src/tlmc/archiver/service.py` (modify) | persist counts in `archive_run` |
| AutoSolver | `src/tlmc/stats.py` (create) | `compute_stats`, `compute_outcomes`, `compute_usage`, `resolve_window` |
| AutoSolver | `src/tlmc/stats_render.py` (create) | Rich rendering for `tlmc stats` |
| AutoSolver | `src/tlmc/control/stats_ops.py` (create), `src/tlmc/control/__init__.py` (modify) | `stats` action + cache |
| AutoSolver | `src/tlmc/cli.py` (modify) | `tlmc stats` command |
| AutoSolver | `pyproject.toml`, `requirements.txt` (modify) | `tzdata` dependency |
| AutoSolver | tests: `test_migration_0009_call_counts.py`, `test_archiver_call_counts.py`, `test_stats_outcomes.py`, `test_stats_usage.py`, `test_control_stats.py`, `test_cli_stats.py` (create); `test_control_handlers.py`, `test_db_routing_schema_and_0008.py` (modify) | |
| Dashboard-Server | `dashboard/facade.py`, `dashboard/mcp/tools.py`, `dashboard/mcp/views.py`, README(s) (modify); `dashboard/tests/test_facade_stats.py` (create); `test_mcp_tools.py`, `test_mcp_transport.py` (modify) | route + MCP tool |
| Frontend | `src/features/stats/{types.ts,statsQuery.ts,charts.tsx,sections.tsx,StatsPage.tsx}` (create), `src/pages/Stats.tsx` (create), `src/App.tsx`, `src/app/AppShell.tsx`, `src/i18n/messages/{en,zh}.ts` (modify); tests `statsQuery.test.ts`, `charts.test.tsx`, `StatsPage.test.tsx` (create) | page |
| Terminal | `src/tlmc_terminal/ui/views/stats.py` (create), `src/tlmc_terminal/ui/modals/stats_range_modal.py` (create), `src/tlmc_terminal/ui/shell.py`, `src/tlmc_terminal/i18n/{en,zh}.py` (modify); `tests/test_tui_stats.py` (create) | view |
| AutoSolver | docs (`AGENTS*.md`, `README*.md`, `docs/operations*.md`, `docs/design/*`), submodule pointers | rollout |

Run backend tests with `.venv/bin/pytest` from the AutoSolver root (no PostgreSQL needed for any test in this plan).

---

### Task 1: Schema columns, index, and migration `0009` with backfill

**Files:**
- Modify: `src/tlmc/db/models.py` (class `AgentRun`)
- Create: `migrations/versions/0009_agent_run_call_counts.py`
- Create: `tests/test_migration_0009_call_counts.py`
- Modify: `tests/test_db_routing_schema_and_0008.py` (revision list near line 338)

**Interfaces:**
- Produces: `AgentRun.llm_calls: int | None`, `AgentRun.tool_calls: int | None`; migration module functions `count_assistant_blocks(rows: Iterable[tuple[str, str | None]]) -> int` and `backfill_counts(bind: Connection) -> int`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_migration_0009_call_counts.py`:

```python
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
        s.add(AgentStep(agent_run_id=run_id, step_idx=i, kind=kind, content=content,
                        input_tokens=inp, output_tokens=out))


def test_module_metadata():
    mod = _load()
    assert (mod.revision, mod.down_revision) == ("0009", "0008")


def test_count_assistant_blocks():
    mod = _load()
    rows = [("thinking", "plan"), ("tool_call", "bash ls"), ("tool_result", "a"),
            ("text", "Done"), ("text", "[user] hi"), ("text", "next")]
    assert mod.count_assistant_blocks(rows) == 3
    assert mod.count_assistant_blocks([]) == 0


def test_backfill_paths(eng):
    mod = _load()
    with session_scope(eng) as s:
        usage_run = _run(s)
        _steps(s, usage_run, [("thinking", "t", 10, None), ("tool_call", "bash", None, None),
                              ("tool_result", "ok", None, None), ("text", "done", None, 5)])
        block_run = _run(s, agent="claudecode")
        _steps(s, block_run, [("thinking", "t", None, None), ("tool_call", "bash", None, None),
                              ("tool_result", "ok", None, None), ("text", "done", None, None)])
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_migration_0009_call_counts.py -v`
Expected: FAIL (`FileNotFoundError` for the migration file / `TypeError: 'llm_calls' is an invalid keyword argument`).

- [ ] **Step 3: Add ORM columns and index**

In `src/tlmc/db/models.py`, change `AgentRun.__table_args__` and add two columns after `cost_usd`:

```python
class AgentRun(Base):
    __tablename__ = "agent_runs"
    __table_args__ = (
        Index("ix_agent_runs_account_started_at", "account_id", "started_at"),
        Index("ix_agent_runs_started_at", "started_at"),
    )
    ...
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0, server_default=text("0.0"))
    llm_calls: Mapped[int | None] = mapped_column(Integer)
    tool_calls: Mapped[int | None] = mapped_column(Integer)
    started_at: Mapped[datetime] = mapped_column(TS)
```

- [ ] **Step 4: Create the migration**

Create `migrations/versions/0009_agent_run_call_counts.py`:

```python
"""Add agent_runs.llm_calls / tool_calls, index agent_runs.started_at, and backfill from agent_steps.

Revision ID: 0009
Revises: 0008
"""

from __future__ import annotations

from collections.abc import Iterable
from itertools import groupby

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

SCHEMA = "tlmc"
_INDEX = "ix_agent_runs_started_at"
_NEW_COLS = ("llm_calls", "tool_calls")
_BATCH = 500


def _schema(bind) -> str | None:
    return SCHEMA if bind.dialect.name == "postgresql" else None


def _table(bind, name: str) -> str:
    return f"{SCHEMA}.{name}" if bind.dialect.name == "postgresql" else name


def _cols(bind) -> set[str]:
    return {c["name"] for c in sa.inspect(bind).get_columns("agent_runs", schema=_schema(bind))}


def _indexes(bind) -> set[str]:
    return {i["name"] for i in sa.inspect(bind).get_indexes("agent_runs", schema=_schema(bind))}


def count_assistant_blocks(rows: Iterable[tuple[str, str | None]]) -> int:
    """Count maximal runs of assistant-side steps; rows are (kind, first chars of content)."""
    blocks = 0
    inside = False
    for kind, head in rows:
        assistant = kind in ("thinking", "tool_call") or (
            kind == "text" and not (head or "").startswith("[user] ")
        )
        if assistant and not inside:
            blocks += 1
        inside = assistant
    return blocks


def backfill_counts(bind) -> int:
    """Fill llm_calls/tool_calls for archived runs that have neither value. Returns rows updated."""
    runs_t = _table(bind, "agent_runs")
    steps_t = _table(bind, "agent_steps")
    pending = {
        row[0]
        for row in bind.execute(
            sa.text(f"SELECT id FROM {runs_t} WHERE archived = :t AND llm_calls IS NULL AND tool_calls IS NULL"),
            {"t": True},
        )
    }
    if not pending:
        return 0
    stream = sa.text(
        f"SELECT agent_run_id, kind, substr(content, 1, 7) AS head, "
        f"CASE WHEN input_tokens IS NOT NULL OR output_tokens IS NOT NULL THEN 1 ELSE 0 END AS has_usage "
        f"FROM {steps_t} ORDER BY agent_run_id, step_idx"
    ).execution_options(stream_results=True, yield_per=2000)
    updates: list[dict] = []
    seen: set[int] = set()
    for run_id, grp in groupby(bind.execute(stream), key=lambda r: r[0]):
        if run_id not in pending:
            continue
        items = [(r[1], r[2], int(r[3])) for r in grp]
        usage_steps = sum(u for _, _, u in items)
        llm = usage_steps if usage_steps else count_assistant_blocks((k, h) for k, h, _ in items)
        tools = sum(1 for k, _, _ in items if k == "tool_call")
        updates.append({"id": run_id, "llm": llm, "tools": tools})
        seen.add(run_id)
    for run_id in sorted(pending - seen):
        updates.append({"id": run_id, "llm": None, "tools": 0})
    stmt = sa.text(f"UPDATE {runs_t} SET llm_calls = :llm, tool_calls = :tools WHERE id = :id")
    for i in range(0, len(updates), _BATCH):
        bind.execute(stmt, updates[i : i + _BATCH])
    return len(updates)


def upgrade() -> None:
    bind = op.get_bind()
    schema = _schema(bind)
    existing = _cols(bind)
    for name in _NEW_COLS:
        if name not in existing:
            op.add_column("agent_runs", sa.Column(name, sa.Integer(), nullable=True), schema=schema)
    if _INDEX not in _indexes(bind):
        op.create_index(_INDEX, "agent_runs", ["started_at"], schema=schema)
    backfill_counts(bind)


def downgrade() -> None:
    bind = op.get_bind()
    schema = _schema(bind)
    if _INDEX in _indexes(bind):
        op.drop_index(_INDEX, table_name="agent_runs", schema=schema)
    existing = _cols(bind)
    for name in reversed(_NEW_COLS):
        if name in existing:
            op.drop_column("agent_runs", name, schema=schema)
```

- [ ] **Step 5: Extend the sequential-migration test**

In `tests/test_db_routing_schema_and_0008.py`, append `"0009",` after `"0008",` in the revision list used by `test_fresh_db_sequential_migrations_0001_to_0008`, and after the existing `run_cols` assertions add:

```python
        assert {"llm_calls", "tool_calls"} <= run_cols
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_migration_0009_call_counts.py tests/test_db_routing_schema_and_0008.py tests/test_db_schema.py -v`
Expected: PASS. If `downgrade()` fails on SQLite with a DROP COLUMN error, wrap the two drops in `with op.batch_alter_table("agent_runs", schema=schema) as batch: batch.drop_column(name)` (batch mode is a no-op wrapper on PostgreSQL).

- [ ] **Step 7: Commit**

```bash
git add src/tlmc/db/models.py migrations/versions/0009_agent_run_call_counts.py tests/test_migration_0009_call_counts.py tests/test_db_routing_schema_and_0008.py
git commit -m "feat(db): add agent_runs llm_calls/tool_calls with 0009 backfill"
```

---

### Task 2: Archiver LLM-call and tool-call counting

**Files:**
- Modify: `src/tlmc/archiver/steps.py`, `src/tlmc/archiver/codex.py`, `src/tlmc/archiver/extra_agents.py`, `src/tlmc/archiver/service.py`
- Create: `tests/test_archiver_call_counts.py`

**Interfaces:**
- Consumes: `AgentRun.llm_calls`, `AgentRun.tool_calls` (Task 1).
- Produces: `StepList(list)` with attribute `llm_calls: int | None`; every `*_steps()` parser returns `StepList`; `count_assistant_blocks(steps: list[Step]) -> int` in `tlmc.archiver.steps`; `archive_run` writes both counts. Existing callers (`live.py`, tests) keep working because `StepList` is a `list`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_archiver_call_counts.py`:

```python
from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

from sqlalchemy import create_engine

from tlmc.archiver.codex import codex_steps
from tlmc.archiver.extra_agents import claudecode_steps, mcode_steps, opencode_steps
from tlmc.archiver.service import ArchiveRoots, archive_run
from tlmc.archiver.steps import Step, agy_steps, count_assistant_blocks, zcode_steps
from tlmc.db.models import AgentRun, Base
from tlmc.db.session import session_scope, utcnow


def _jsonl(path: Path, events: list[dict]) -> Path:
    path.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
    return path


def test_count_assistant_blocks_on_steps():
    steps = [Step("thinking", "a"), Step("tool_call", "b"), Step("tool_result", "c"),
             Step("text", "d"), Step("text", "[user] e"), Step("text", "f")]
    assert count_assistant_blocks(steps) == 3


def test_zcode_counts_step_finish():
    parts = [
        {"data": {"type": "step-start"}, "time_created": 1000},
        {"data": {"type": "reasoning", "text": "think"}, "time_created": 1001},
        {"data": {"type": "tool", "tool": "bash", "state": {"input": {"cmd": "ls"}, "output": "a"}}, "time_created": 1002},
        {"data": {"type": "step-finish", "tokens": {"input": 10, "output": 2}}, "time_created": 1003},
        {"data": {"type": "step-start"}, "time_created": 1004},
        {"data": {"type": "text", "text": "done"}, "time_created": 1005},
        {"data": {"type": "step-finish", "tokens": {"input": 12, "output": 3}}, "time_created": 1006},
    ]
    steps = zcode_steps(parts)
    assert steps.llm_calls == 2
    assert sum(s.kind == "tool_call" for s in steps) == 1


def test_agy_counts_planner_responses(tmp_path: Path):
    tr = _jsonl(tmp_path / "t.jsonl", [
        {"type": "USER_INPUT", "content": "go", "created_at": "2026-12-29T00:00:00Z"},
        {"type": "PLANNER_RESPONSE", "thinking": "t", "content": "", "tool_calls": [{"name": "run", "args": {}}],
         "created_at": "2026-12-29T00:00:01Z"},
        {"type": "TOOL", "content": "out", "created_at": "2026-12-29T00:00:02Z"},
        {"type": "PLANNER_RESPONSE", "content": "done", "created_at": "2026-12-29T00:00:03Z"},
    ])
    assert agy_steps(tr).llm_calls == 2


def test_codex_counts_turn_completed(tmp_path: Path):
    tr = _jsonl(tmp_path / "codex.out", [
        {"type": "item.completed", "item": {"type": "agent_message", "text": "a"}},
        {"type": "turn.completed", "usage": {"input_tokens": 1, "output_tokens": 1}},
        {"type": "item.completed", "item": {"type": "agent_message", "text": "b"}},
        {"type": "turn.completed", "usage": {"input_tokens": 1, "output_tokens": 1}},
    ])
    steps = codex_steps(tr)
    assert steps.llm_calls == 2
    assert [s.content for s in steps] == ["a", "b"]


def test_opencode_jsonl_counts_step_finish(tmp_path: Path):
    tr = _jsonl(tmp_path / "oc.out", [
        {"type": "step_start"},
        {"type": "reasoning", "part": {"type": "reasoning", "text": "r"}},
        {"type": "tool_use", "part": {"type": "tool", "tool": "bash", "state": {"input": {}, "output": "ok"}}},
        {"type": "step_finish", "part": {"type": "step-finish"}},
        {"type": "step_start"},
        {"type": "text", "part": {"type": "text", "text": "done"}},
        {"type": "step_finish", "part": {"type": "step-finish"}},
    ])
    assert opencode_steps(tr).llm_calls == 2


def test_claudecode_session_counts_distinct_message_ids(tmp_path: Path):
    tr = _jsonl(tmp_path / "s.jsonl", [
        {"type": "user", "message": {"role": "user", "content": "go"}},
        {"type": "assistant", "message": {"role": "assistant", "id": "m1", "content": [{"type": "thinking", "thinking": "t"}]}},
        {"type": "assistant", "message": {"role": "assistant", "id": "m1", "content": [{"type": "tool_use", "name": "Bash", "input": {}}]}},
        {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": "ok"}]}},
        {"type": "assistant", "message": {"role": "assistant", "id": "m2", "content": [{"type": "text", "text": "a"}]}},
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "b"}]}},
    ])
    assert claudecode_steps(tr).llm_calls == 3


def test_claudecode_single_result_uses_num_turns(tmp_path: Path):
    a = tmp_path / "a.out"
    a.write_text(json.dumps({"result": "ok", "num_turns": 4, "session_id": "s"}), encoding="utf-8")
    b = tmp_path / "b.out"
    b.write_text(json.dumps({"result": "ok", "session_id": "s"}), encoding="utf-8")
    assert claudecode_steps(a).llm_calls == 4
    assert claudecode_steps(b).llm_calls is None


def test_mcode_counts_blocks(tmp_path: Path):
    tr = _jsonl(tmp_path / "mc.out", [
        {"type": "reasoning", "text": "Check"},
        {"type": "command_execution", "command": "lake build", "aggregated_output": "built"},
        {"type": "agent_message", "text": "Finished"},
    ])
    assert mcode_steps(tr).llm_calls == 2


def _sqlite():
    e = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})
    Base.metadata.create_all(e)
    return e


def _roots(tmp_path: Path) -> ArchiveRoots:
    return ArchiveRoots(archive=tmp_path / "archive", zcode_cli=tmp_path / "zcli", agy_home=tmp_path / "agy",
                        codex_home=tmp_path / ".codex")


def test_archive_run_persists_counts(tmp_path: Path):
    eng = _sqlite()
    ws = tmp_path / "ws"
    logs = ws / ".tlmc" / "logs"
    logs.mkdir(parents=True)
    _jsonl(logs / "codex-prover-20261229T000000.out", [
        {"type": "item.completed", "item": {"type": "command_execution", "command": "lake build", "aggregated_output": "ok"}},
        {"type": "turn.completed", "usage": {"input_tokens": 1, "output_tokens": 1}},
    ])
    with session_scope(eng) as s:
        # One day back: SQLite returns naive datetimes and copy_codex_run's mtime cutoff uses .timestamp(),
        # so keep a margin larger than any UTC offset.
        run = AgentRun(agent="codex", role="prover", command=[], cwd=str(ws), session_id="thr_1",
                       started_at=utcnow() - timedelta(days=1))
        s.add(run)
        s.flush()
        run_id = run.id
    archive_run(eng, run_id, _roots(tmp_path))
    with session_scope(eng) as s:
        r = s.get(AgentRun, run_id)
        assert (r.archived, r.llm_calls, r.tool_calls) == (True, 1, 1)


def test_archive_run_unknown_agent_leaves_counts_null(tmp_path: Path):
    eng = _sqlite()
    with session_scope(eng) as s:
        run = AgentRun(agent="fake", role="prover", command=[], started_at=utcnow())
        s.add(run)
        s.flush()
        run_id = run.id
    archive_run(eng, run_id, _roots(tmp_path))
    with session_scope(eng) as s:
        r = s.get(AgentRun, run_id)
        assert (r.llm_calls, r.tool_calls) == (None, None)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_archiver_call_counts.py -v`
Expected: FAIL (`ImportError: cannot import name 'count_assistant_blocks'`).

- [ ] **Step 3: Add `StepList`, `count_assistant_blocks`, and zcode/agy counts in `steps.py`**

Add after the `Step` dataclass:

```python
class StepList(list):
    """A list[Step] that also carries the parser's LLM-call (assistant turn) count; None means unknown."""

    def __init__(self, steps=(), llm_calls: int | None = None) -> None:
        super().__init__(steps)
        self.llm_calls = llm_calls


def count_assistant_blocks(steps: list[Step]) -> int:
    """Approximate assistant turns as maximal runs of thinking / tool_call / non-user text steps."""
    blocks = 0
    inside = False
    for st in steps:
        assistant = st.kind in ("thinking", "tool_call") or (st.kind == "text" and not st.content.startswith("[user] "))
        if assistant and not inside:
            blocks += 1
        inside = assistant
    return blocks
```

Change `_finish` to accept and carry the count:

```python
def _finish(steps: list[Step], llm_calls: int | None = None) -> StepList:
    out: list[Step] = []
    ...  # body unchanged
    return StepList(out, llm_calls)
```

In `zcode_steps`: add `turns = 0` before the loop, add `turns += 1` as the first statement of the `elif kind == "step-finish":` branch, and end with `return _finish(steps, turns)`. Change the return annotation to `-> StepList`.

In `agy_steps`: add `turns = 0` before the `for idx, (d, ts)` loop, add `turns += 1` as the first statement of the `elif typ == "PLANNER_RESPONSE":` branch, and end with `return _finish(steps, turns)`. Return annotation `-> StepList`.

- [ ] **Step 4: Codex turn counting**

In `src/tlmc/archiver/codex.py`, import `StepList` from `tlmc.archiver.steps` and change `codex_steps`:

```python
def codex_steps(jsonl_path: Path) -> StepList:
    steps: list[Step] = []
    turns = 0
    for line in jsonl_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.lstrip().startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("type") == "turn.completed":
            turns += 1
            continue
        if ev.get("type") != "item.completed" or not isinstance(ev.get("item"), dict):
            continue
        ...  # item handling unchanged
    return _finish(steps, turns)
```

- [ ] **Step 5: opencode / mcode / claudecode counting**

In `src/tlmc/archiver/extra_agents.py`, import `StepList` and `count_assistant_blocks` from `tlmc.archiver.steps`, add the module constant `_STEP_FINISH = ("step_finish", "step-finish")`, then:

`opencode_steps` (JSONL branch): add `turns = 0` before the loop; right after `ptyp = part.get("type")` insert

```python
        if typ in _STEP_FINISH or ptyp in _STEP_FINISH:
            turns += 1
            continue
```

and end with `return _finish(steps, turns)`. Annotate `-> StepList`.

`mcode_steps`: replace `return []` with `return StepList()`, and replace both `return _finish(steps)` with

```python
                out = _finish(steps)
                out.llm_calls = count_assistant_blocks(out)
                return out
```

(the second occurrence at function end has one indentation level). Annotate `-> StepList`.

`claudecode_steps`: replace `return []` with `return StepList()`. In the single-object branch replace `return _finish(steps)` with

```python
                num = obj.get("num_turns")
                calls = num if isinstance(num, int) and not isinstance(num, bool) else None
                return _finish(steps, calls)
```

In the JSONL branch add `ids: set[str] = set()` and `anon = 0` before the line loop; immediately after `content = msg.get("content")` insert

```python
        if role == "assistant":
            mid = msg.get("id")
            if isinstance(mid, str) and mid:
                ids.add(mid)
            else:
                anon += 1
```

and end with `return _finish(steps, len(ids) + anon)`. Annotate `-> StepList`.

- [ ] **Step 6: Persist counts in `archive_run`**

In `src/tlmc/archiver/service.py`, import `StepList` alongside `Step`, add the module helper

```python
def _sum_calls(parts: list[int | None]) -> int | None:
    known = [p for p in parts if p is not None]
    return sum(known) if known else None
```

Inside `archive_run`, right after `steps: list[Step] = []`, add

```python
    call_parts: list[int | None] = []

    def _take(parsed: StepList) -> None:
        steps.extend(parsed)
        call_parts.append(parsed.llm_calls)
```

and replace every parser use:
- `steps = zcode_steps(export_zcode_session(db, run.session_id, run.started_at, out))` → `_take(zcode_steps(export_zcode_session(db, run.session_id, run.started_at, out)))`
- `steps = agy_steps(transcript)` → `_take(agy_steps(transcript))`
- `steps += codex_steps(tr)` → `_take(codex_steps(tr))`
- `steps += opencode_steps(out / "parts.jsonl", db_parts=db_parts)` → `_take(opencode_steps(out / "parts.jsonl", db_parts=db_parts))`
- `steps += opencode_steps(tr)` → `_take(opencode_steps(tr))`
- `steps += mcode_steps(tr)` → `_take(mcode_steps(tr))`
- `steps += claudecode_steps(tr)` → `_take(claudecode_steps(tr))`

At the end of the DB block replace `r.archived, r.archive_path = True, str(base)` with

```python
        r.archived, r.archive_path = True, str(base)
        r.llm_calls = _sum_calls(call_parts)
        r.tool_calls = sum(1 for st in steps if st.kind == "tool_call") if call_parts else None
```

- [ ] **Step 7: Run the archiver suites**

Run: `.venv/bin/pytest tests/test_archiver_call_counts.py tests/test_archiver_codex.py tests/test_archiver_extra_agents.py tests/test_archiver_sources.py tests/test_live_trace.py tests/test_token_cache_ttl_and_costing.py -v`
Expected: PASS (existing tests compare `[(s.kind, s.content) for s in steps]`, unaffected by the list subclass).

- [ ] **Step 8: Commit**

```bash
git add src/tlmc/archiver tests/test_archiver_call_counts.py
git commit -m "feat(archiver): record per-run llm_calls and tool_calls"
```

---

### Task 3: `tlmc.stats` window resolution and outcomes section

**Files:**
- Create: `src/tlmc/stats.py`
- Create: `tests/test_stats_outcomes.py`
- Modify: `pyproject.toml` (add `"tzdata>=2024.1",` to `dependencies`), `requirements.txt` (add `tzdata==2026.6               # >=2024.1` after the `typer` line, aligned like neighbours)

**Interfaces:**
- Produces: `StatsParams(range: str = "all", since: datetime | None = None, until: datetime | None = None, tz: str = "UTC")`; `StatsParamError(code: str, detail: str)` (subclass of `ValueError`, attributes `.code`, `.detail`); `Window(range, since, until, tz: ZoneInfo)`; `resolve_window(params, now) -> Window`; `compute_outcomes(session) -> dict`; `compute_stats(session, params, *, now=None) -> dict` (completed in Task 4, which adds `compute_usage`). Constants `TOKEN_FIELDS`, `DIMENSIONS`, `UNKNOWN = "unknown"`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_stats_outcomes.py`:

```python
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine

from tlmc.db.models import Base, Event, Problem, Rejection, Round, Submission, Task
from tlmc.db.session import session_scope
from tlmc.stats import StatsParamError, StatsParams, compute_outcomes, resolve_window

NOW = datetime(2026, 12, 29, 8, 0, tzinfo=UTC)


@pytest.fixture
def eng():
    e = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})
    Base.metadata.create_all(e)
    return e


def _problem(s, n: int, **kw) -> str:
    pid = f"{n:011d}"
    s.add(Problem(id=pid, statement_md="x", statement_sha256="0" * 64, last_synced_at=NOW, **kw))
    s.flush()
    return pid


def _task(s, pid, state, outcome=None, *, minutes_ago=0, round_=1, model=None, agent=None) -> Task:
    t = Task(id=uuid.uuid4(), problem_id=pid, state=state, outcome=outcome, round=round_,
             created_at=NOW - timedelta(minutes=minutes_ago), last_prover_model=model,
             last_prover_coding_agent=agent)
    s.add(t)
    s.flush()
    return t


def test_resolve_window_validation():
    assert resolve_window(StatsParams(), NOW).since is None
    w = resolve_window(StatsParams(range="7d", tz="Asia/Shanghai"), NOW)
    assert (w.since, w.until, w.tz.key) == (NOW - timedelta(days=7), NOW, "Asia/Shanghai")
    for params, code in [
        (StatsParams(range="1y"), "invalid_range"),
        (StatsParams(range="custom"), "invalid_range"),
        (StatsParams(range="custom", since=NOW, until=NOW), "invalid_range"),
        (StatsParams(tz="Mars/Base"), "invalid_tz"),
    ]:
        with pytest.raises(StatsParamError) as ei:
            resolve_window(params, NOW)
        assert ei.value.code == code
    naive = resolve_window(StatsParams(range="custom", since=datetime(2026, 12, 1)), NOW)
    assert naive.since == datetime(2026, 12, 1, tzinfo=UTC) and naive.until == NOW


def test_outcome_classes_dedup_and_success(eng):
    with session_scope(eng) as s:
        p1 = _problem(s, 1)
        _task(s, p1, "FAILED_BUDGET", minutes_ago=60, model="glm-5", agent="zcode")
        _task(s, p1, "SUBMITTED", "proved", minutes_ago=10, model="glm-5", agent="zcode")
        _task(s, _problem(s, 2), "SUBMITTED", "disproved", model="glm-5", agent="zcode")
        _task(s, _problem(s, 3, unprovable_category="ill_defined"), "UNPROVABLE", "unprovable", model="gpt-5", agent="codex")
        _task(s, _problem(s, 4), "UNPROVABLE", "unprovable")
        _task(s, _problem(s, 5), "ABORTED", model="gpt-5", agent="codex")
        _task(s, _problem(s, 6), "PROVING")
        _problem(s, 7)
    with session_scope(eng) as s:
        out = compute_outcomes(s)
    assert (out["problems_total"], out["problems_attempted"], out["problems_never_attempted"]) == (7, 6, 1)
    bp = out["by_problem"]
    assert {k: bp[k] for k in ("proved", "disproved", "unprovable", "no_conclusion", "in_progress")} == {
        "proved": 1, "disproved": 1, "unprovable": 2, "no_conclusion": 1, "in_progress": 1}
    assert bp["unprovable_by_category"]["ill_defined"] == 1
    assert bp["unprovable_by_category"]["unknown"] == 1
    assert out["by_task"]["no_conclusion"] == 2
    by_model = out["success"]["by_model"]
    assert [r["key"] for r in by_model] == ["glm-5", "gpt-5", "unknown"]
    assert by_model[0] == {"key": "glm-5", "tasks": 3, "proved": 1, "disproved": 1, "unprovable": 0,
                           "no_conclusion": 1, "success_rate": 0.6667}
    assert by_model[1]["success_rate"] == 0.0
    assert {r["key"]: r["tasks"] for r in out["success"]["by_agent"]} == {"zcode": 3, "codex": 2, "unknown": 1}


def test_triage_counts_and_histogram(eng):
    with session_scope(eng) as s:
        _problem(s, 1, triage_score=0.05, triage_notes={"score": 0.05})
        _problem(s, 2, triage_score=0.3, triage_notes={"score": 0.3})
        _problem(s, 3, triage_score=1.0, triage_notes={"score": 1.0})
        _problem(s, 4, triage_score=0.0, triage_notes={"missing": True})
        _problem(s, 5)
        for typ in ("triage_batch", "triage_batch", "triage_failed", "triage_unparseable", "other"):
            s.add(Event(type=typ, payload={}))
    with session_scope(eng) as s:
        tri = compute_outcomes(s)["triage"]
    assert (tri["scored"], tri["missing"], tri["untriaged"]) == (3, 1, 1)
    assert (tri["batches"], tri["failed_batches"]) == (2, 2)
    assert [b["count"] for b in tri["histogram"]] == [1, 0, 0, 1, 0, 0, 0, 0, 0, 1]
    assert tri["histogram"][0] == {"lo": 0.0, "hi": 0.1, "count": 1}


def test_review_rates_and_rounds(eng):
    with session_scope(eng) as s:
        a = _task(s, _problem(s, 1), "SUBMITTED", "proved", round_=2)
        b = _task(s, _problem(s, 2), "FAILED_BUDGET", round_=3)
        c = _task(s, _problem(s, 3), "PROVING", round_=1)
        s.add_all([
            Round(task_id=a.id, n=1, status="rejected", review_verdict={"pass": False}),
            Round(task_id=a.id, n=2, status="accepted", review_verdict={"pass": True}),
            Round(task_id=b.id, n=1, status="rejected", review_verdict={"pass": False}),
            Round(task_id=c.id, n=1, status="proving"),
        ])
    with session_scope(eng) as s:
        rv = compute_outcomes(s)["review"]
    assert rv == {"reviewed_rounds": 3, "accepted_rounds": 1, "round_pass_rate": 0.3333,
                  "reviewed_tasks": 2, "accepted_tasks": 1, "task_pass_rate": 0.5,
                  "avg_rounds_to_accept": 2.0, "avg_rounds_all": 2.5}


def test_empty_db_rates_are_null(eng):
    with session_scope(eng) as s:
        out = compute_outcomes(s)
    assert out["review"]["round_pass_rate"] is None
    assert out["review"]["avg_rounds_all"] is None
    assert out["success"] == {"by_model": [], "by_agent": []}


def test_pr_funnel(eng):
    with session_scope(eng) as s:
        p1, p2 = _problem(s, 1), _problem(s, 2)
        t1 = _task(s, p1, "SUBMITTED", "proved")
        t2 = _task(s, p2, "SUBMITTED", "proved", minutes_ago=30)
        t3 = _task(s, p2, "SUBMITTED", "proved")
        s.add_all([
            Submission(id=1, task_id=t1.id, problem_id=p1, branch="b1", submission_dir="d", pr_state="merged"),
            Submission(id=2, task_id=t2.id, problem_id=p2, branch="b2", submission_dir="d", pr_state="closed"),
            Submission(id=3, task_id=t3.id, problem_id=p2, branch="b3", submission_dir="d", pr_state="open",
                       attempt_no=2, rework_of_submission_id=2),
        ])
        s.flush()
        s.add(Rejection(submission_id=2, problem_id=p2, kind="closed"))
    with session_scope(eng) as s:
        prs = compute_outcomes(s)["prs"]
    assert prs == {"submitted": 3, "open": 1, "merged": 1, "closed": 1, "rework_submissions": 1,
                   "rejections": 1, "problems_merged": 1}
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_stats_outcomes.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'tlmc.stats'`).

- [ ] **Step 3: Add `tzdata` and install**

Edit `pyproject.toml` (`dependencies` list, after `"cryptography>=43.0",`) and `requirements.txt` as listed under **Files**, then run `.venv/bin/pip install -e '.[dev]'`.

- [ ] **Step 4: Implement `src/tlmc/stats.py` (window + outcomes)**

```python
"""Read-only statistics aggregation (docs/design/2026-12-29-statistics-page-design.md).

Small projections are fetched with SQLAlchemy and aggregated in Python so the module runs
identically on PostgreSQL and on SQLite in unit tests.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tlmc.db.models import AgentRun, Event, Problem, Rejection, Round, Submission, Task
from tlmc.states import COMPLETED_STATES, UnprovableCategory

RANGES = ("all", "24h", "7d", "30d", "custom")
_RANGE_DELTAS = {"24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30)}
FAILED_STATES = frozenset({"FAILED_BUDGET", "FAILED_CRASH", "ABORTED"})
OUTCOME_CLASSES = ("proved", "disproved", "unprovable", "no_conclusion", "in_progress")
UNKNOWN = "unknown"
UNPROVABLE_KEYS = (*(c.value for c in UnprovableCategory), UNKNOWN)
TOKEN_FIELDS = (
    "input_tokens",
    "output_tokens",
    "cache_hit_tokens",
    "cache_miss_tokens",
    "cache_write_30m_tokens",
    "cache_write_12h_tokens",
)
DIMENSIONS = {
    "model": "model",
    "coding_agent": "agent",
    "role": "role",
    "provider": "provider_id",
    "account": "account_name_snapshot",
    "agent_profile": "agent_profile",
}
_TRIAGE_EVENTS = ("triage_batch", "triage_failed", "triage_unparseable")


class StatsParamError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class StatsParams:
    range: str = "all"
    since: datetime | None = None
    until: datetime | None = None
    tz: str = "UTC"


@dataclass(frozen=True)
class Window:
    range: str
    since: datetime | None
    until: datetime | None
    tz: ZoneInfo


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _iso(dt: datetime | None) -> str | None:
    aware = _aware(dt)
    return aware.isoformat().replace("+00:00", "Z") if aware else None


def _rate(num: float, den: float) -> float | None:
    return round(num / den, 4) if den else None


def _avg(total: float, n: int, digits: int = 2) -> float | None:
    return round(total / n, digits) if n else None


def resolve_window(params: StatsParams, now: datetime) -> Window:
    if params.range not in RANGES:
        raise StatsParamError("invalid_range", f"unknown range {params.range!r}")
    try:
        tz = ZoneInfo(params.tz)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise StatsParamError("invalid_tz", f"unknown time zone {params.tz!r}") from exc
    now = _aware(now)
    if params.range == "all":
        return Window("all", None, None, tz)
    if params.range == "custom":
        since = _aware(params.since)
        until = _aware(params.until) or now
        if since is None:
            raise StatsParamError("invalid_range", "range=custom requires since")
        if since >= until:
            raise StatsParamError("invalid_range", "since must be earlier than until")
        return Window("custom", since, until, tz)
    return Window(params.range, now - _RANGE_DELTAS[params.range], now, tz)


# ----------------------------------------------------------------------------- outcomes
def _classify(state: str, outcome: str | None) -> str:
    if outcome in ("proved", "disproved", "unprovable"):
        return outcome
    return "no_conclusion" if state in FAILED_STATES else "in_progress"


def _empty_classes() -> dict[str, Any]:
    out: dict[str, Any] = dict.fromkeys(OUTCOME_CLASSES, 0)
    out["unprovable_by_category"] = dict.fromkeys(UNPROVABLE_KEYS, 0)
    return out


def _bump(bucket: dict[str, Any], cls: str, category: str | None) -> None:
    bucket[cls] += 1
    if cls == "unprovable":
        cats = bucket["unprovable_by_category"]
        cats[category if category in cats else UNKNOWN] += 1


def _triage(session: Session, problems: list[Any]) -> dict[str, Any]:
    scored = missing = untriaged = 0
    bins = [0] * 10
    for p in problems:
        if p.triage_score is None:
            untriaged += 1
            continue
        if isinstance(p.triage_notes, dict) and p.triage_notes.get("missing") is True:
            missing += 1
            continue
        scored += 1
        score = min(max(float(p.triage_score), 0.0), 1.0)
        bins[min(int(round(score * 10, 9)), 9)] += 1
    counts = dict(
        session.execute(
            select(Event.type, func.count()).where(Event.type.in_(_TRIAGE_EVENTS)).group_by(Event.type)
        ).all()
    )
    return {
        "scored": scored,
        "missing": missing,
        "untriaged": untriaged,
        "batches": counts.get("triage_batch", 0),
        "failed_batches": counts.get("triage_failed", 0) + counts.get("triage_unparseable", 0),
        "histogram": [{"lo": round(i / 10, 1), "hi": round((i + 1) / 10, 1), "count": bins[i]} for i in range(10)],
    }


def _review(session: Session, tasks: list[Any]) -> dict[str, Any]:
    reviewed = accepted = 0
    reviewed_tasks: set[Any] = set()
    accepted_tasks: set[Any] = set()
    for task_id, status, verdict in session.execute(select(Round.task_id, Round.status, Round.review_verdict)):
        if verdict is None:
            continue
        reviewed += 1
        reviewed_tasks.add(task_id)
        if status == "accepted":
            accepted += 1
            accepted_tasks.add(task_id)
    round_of = {t.id: t.round for t in tasks}
    to_accept = [round_of[t] for t in accepted_tasks if t in round_of]
    finished = [t.round for t in tasks if t.state in COMPLETED_STATES]
    return {
        "reviewed_rounds": reviewed,
        "accepted_rounds": accepted,
        "round_pass_rate": _rate(accepted, reviewed),
        "reviewed_tasks": len(reviewed_tasks),
        "accepted_tasks": len(accepted_tasks),
        "task_pass_rate": _rate(len(accepted_tasks), len(reviewed_tasks)),
        "avg_rounds_to_accept": _avg(sum(to_accept), len(to_accept)),
        "avg_rounds_all": _avg(sum(finished), len(finished)),
    }


def _prs(session: Session) -> dict[str, Any]:
    subs = session.execute(select(Submission.problem_id, Submission.pr_state, Submission.attempt_no)).all()
    return {
        "submitted": len(subs),
        "open": sum(1 for s in subs if s.pr_state == "open"),
        "merged": sum(1 for s in subs if s.pr_state == "merged"),
        "closed": sum(1 for s in subs if s.pr_state == "closed"),
        "rework_submissions": sum(1 for s in subs if (s.attempt_no or 1) > 1),
        "rejections": session.scalar(select(func.count()).select_from(Rejection)) or 0,
        "problems_merged": len({s.problem_id for s in subs if s.pr_state == "merged"}),
    }


def _success(tasks: list[Any]) -> dict[str, list[dict[str, Any]]]:
    def table(attr: str) -> list[dict[str, Any]]:
        acc: dict[str, dict[str, int]] = defaultdict(
            lambda: {"tasks": 0, "proved": 0, "disproved": 0, "unprovable": 0, "no_conclusion": 0}
        )
        for t in tasks:
            if t.outcome is None and t.state not in FAILED_STATES:
                continue
            row = acc[getattr(t, attr) or UNKNOWN]
            row["tasks"] += 1
            row[_classify(t.state, t.outcome)] += 1
        rows = [
            {"key": k, **v, "success_rate": _rate(v["proved"] + v["disproved"], v["tasks"])} for k, v in acc.items()
        ]
        return sorted(rows, key=lambda r: (-r["tasks"], r["key"]))

    return {"by_model": table("last_prover_model"), "by_agent": table("last_prover_coding_agent")}


def compute_outcomes(session: Session) -> dict[str, Any]:
    problems = session.execute(
        select(Problem.id, Problem.unprovable_category, Problem.triage_score, Problem.triage_notes)
    ).all()
    category = {p.id: p.unprovable_category for p in problems}
    tasks = session.execute(
        select(
            Task.id,
            Task.problem_id,
            Task.state,
            Task.outcome,
            Task.round,
            Task.created_at,
            Task.last_prover_model,
            Task.last_prover_coding_agent,
        )
    ).all()
    latest: dict[str, Any] = {}
    for t in tasks:
        cur = latest.get(t.problem_id)
        if cur is None or (_aware(t.created_at), str(t.id)) > (_aware(cur.created_at), str(cur.id)):
            latest[t.problem_id] = t
    by_problem = _empty_classes()
    by_task = _empty_classes()
    for t in latest.values():
        _bump(by_problem, _classify(t.state, t.outcome), category.get(t.problem_id))
    for t in tasks:
        _bump(by_task, _classify(t.state, t.outcome), category.get(t.problem_id))
    return {
        "problems_total": len(problems),
        "problems_attempted": len(latest),
        "problems_never_attempted": len(problems) - len(latest),
        "by_problem": by_problem,
        "by_task": by_task,
        "triage": _triage(session, problems),
        "review": _review(session, tasks),
        "prs": _prs(session),
        "success": _success(tasks),
    }
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_stats_outcomes.py -v`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add src/tlmc/stats.py tests/test_stats_outcomes.py pyproject.toml requirements.txt
git commit -m "feat(stats): add outcome snapshot aggregation"
```

---

### Task 4: `tlmc.stats` usage section and `compute_stats`

**Files:**
- Modify: `src/tlmc/stats.py`
- Create: `tests/test_stats_usage.py`

**Interfaces:**
- Consumes: Task 3 helpers; `AgentRun.llm_calls` / `tool_calls` (Task 1).
- Produces: `compute_usage(session, window: Window, now: datetime) -> dict`; `compute_stats(session, params: StatsParams, *, now: datetime | None = None) -> dict` with top-level keys `generated_at`, `cached` (always `False` here), `window`, `outcomes`, `usage` (shape per spec §8).

- [ ] **Step 1: Write the failing tests**

Create `tests/test_stats_usage.py`:

```python
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine

from tlmc.db.models import AgentRun, Base, Problem, Task
from tlmc.db.session import session_scope
from tlmc.stats import StatsParams, compute_stats, compute_usage, resolve_window

NOW = datetime(2026, 12, 29, 8, 0, tzinfo=UTC)


@pytest.fixture
def eng():
    e = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})
    Base.metadata.create_all(e)
    with session_scope(e) as s:
        s.add(Problem(id="00000000001", statement_md="x", statement_sha256="0" * 64, last_synced_at=NOW))
        s.flush()
        t1 = Task(id=uuid.uuid4(), problem_id="00000000001", state="PROVING")
        s.add(t1)
        s.flush()
        s.add_all([
            AgentRun(task_id=t1.id, agent="zcode", role="prover", model="glm-5", provider_id="zai_sub",
                     account_name_snapshot="z1", agent_profile="p-glm", command=[],
                     input_tokens=100, output_tokens=20, cache_hit_tokens=50, cache_miss_tokens=5,
                     cache_write_30m_tokens=1, cache_write_12h_tokens=2, cost_usd=0.5, llm_calls=3, tool_calls=2,
                     started_at=NOW - timedelta(hours=1), ended_at=NOW - timedelta(minutes=50)),
            AgentRun(task_id=t1.id, agent="codex", role="reviewer", model="gpt-5", provider_id="codex_sub",
                     account_name_snapshot="c1", command=[], input_tokens=200, output_tokens=30, cost_usd=0.0,
                     started_at=NOW - timedelta(days=2)),
            AgentRun(agent="agy", role="triage", provider_id="agy", command=[], cost_usd=0.0,
                     llm_calls=1, tool_calls=0, started_at=NOW - timedelta(days=40),
                     ended_at=NOW - timedelta(days=40) + timedelta(seconds=60)),
        ])
    return e


def _usage(eng, **kw):
    with session_scope(eng) as s:
        return compute_usage(s, resolve_window(StatsParams(**kw), NOW), NOW)


def test_totals_all_time(eng):
    t = _usage(eng)["totals"]
    assert t == {"runs": 3, "input_tokens": 300, "output_tokens": 50, "cache_hit_tokens": 50,
                 "cache_miss_tokens": 5, "cache_write_30m_tokens": 1, "cache_write_12h_tokens": 2,
                 "total_tokens": 350, "cost_usd": 0.5, "llm_calls": 4, "tool_calls": 2, "duration_s": 660.0,
                 "runs_without_call_counts": 1, "runs_without_tokens": 1}


def test_per_task_excludes_triage(eng):
    pt = _usage(eng)["per_task"]
    assert pt == {"tasks": 1, "avg_total_tokens": 350.0, "avg_cost_usd": 0.5, "avg_duration_s": 600.0,
                  "avg_llm_calls": 3.0, "avg_tool_calls": 2.0}


def test_breakdowns(eng):
    b = _usage(eng)["breakdowns"]
    assert set(b) == {"model", "coding_agent", "role", "provider", "account", "agent_profile"}
    assert [r["key"] for r in b["model"]] == ["gpt-5", "glm-5", "unknown"]
    assert {r["key"] for r in b["role"]} == {"prover", "reviewer", "triage"}
    assert {r["key"]: r["runs"] for r in b["agent_profile"]} == {"p-glm": 1, "unknown": 2}
    assert {r["key"]: r["runs"] for r in b["account"]} == {"z1": 1, "c1": 1, "unknown": 1}


@pytest.mark.parametrize(("rng", "runs"), [("24h", 1), ("7d", 2), ("30d", 2), ("all", 3)])
def test_ranges(eng, rng, runs):
    assert _usage(eng, range=rng)["totals"]["runs"] == runs


def test_daily_zero_fill_7d(eng):
    daily = _usage(eng, range="7d")["daily"]
    assert [d["day"] for d in daily][0] == "2026-12-22"
    assert [d["day"] for d in daily][-1] == "2026-12-29"
    assert len(daily) == 8
    assert {d["day"]: d["runs"] for d in daily if d["runs"]} == {"2026-12-27": 1, "2026-12-29": 1}
    assert daily[-1] == {"day": "2026-12-29", "runs": 1, "total_tokens": 120, "cache_hit_tokens": 50, "cost_usd": 0.5}


def test_daily_respects_timezone():
    e = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})
    Base.metadata.create_all(e)
    with session_scope(e) as s:
        s.add(AgentRun(agent="zcode", role="prover", command=[], started_at=datetime(2026, 12, 28, 20, 0, tzinfo=UTC)))
    params = StatsParams(range="custom", since=datetime(2026, 12, 28, tzinfo=UTC),
                         until=datetime(2026, 12, 30, tzinfo=UTC), tz="Asia/Shanghai")
    with session_scope(e) as s:
        daily = compute_usage(s, resolve_window(params, NOW), NOW)["daily"]
    assert [(d["day"], d["runs"]) for d in daily] == [("2026-12-28", 0), ("2026-12-29", 1), ("2026-12-30", 0)]


def test_compute_stats_envelope(eng):
    with session_scope(eng) as s:
        out = compute_stats(s, StatsParams(range="7d", tz="UTC"), now=NOW)
    assert out["generated_at"] == "2026-12-29T08:00:00Z"
    assert out["cached"] is False
    assert out["window"] == {"range": "7d", "since": "2026-12-22T08:00:00Z", "until": "2026-12-29T08:00:00Z", "tz": "UTC"}
    assert out["outcomes"]["problems_total"] == 1
    assert out["usage"]["totals"]["runs"] == 2


def test_empty_usage():
    e = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})
    Base.metadata.create_all(e)
    with session_scope(e) as s:
        u = compute_usage(s, resolve_window(StatsParams(), NOW), NOW)
    assert u["totals"]["runs"] == 0
    assert u["per_task"]["avg_total_tokens"] is None
    assert u["daily"] == []
    assert all(rows == [] for rows in u["breakdowns"].values())
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_stats_usage.py -v`
Expected: FAIL (`ImportError: cannot import name 'compute_usage'`).

- [ ] **Step 3: Implement usage aggregation and `compute_stats`**

Append to `src/tlmc/stats.py`:

```python
# ----------------------------------------------------------------------------- usage
class _Acc:
    __slots__ = ("runs", "tokens", "cost", "llm_calls", "tool_calls", "duration_s",
                 "runs_without_call_counts", "runs_without_tokens")

    def __init__(self) -> None:
        self.runs = 0
        self.tokens = dict.fromkeys(TOKEN_FIELDS, 0)
        self.cost = 0.0
        self.llm_calls = 0
        self.tool_calls = 0
        self.duration_s = 0.0
        self.runs_without_call_counts = 0
        self.runs_without_tokens = 0

    def add(self, r: Any) -> None:
        self.runs += 1
        for f in TOKEN_FIELDS:
            self.tokens[f] += getattr(r, f) or 0
        if r.input_tokens is None and r.output_tokens is None:
            self.runs_without_tokens += 1
        self.cost += r.cost_usd or 0.0
        if r.llm_calls is None:
            self.runs_without_call_counts += 1
        else:
            self.llm_calls += r.llm_calls
        self.tool_calls += r.tool_calls or 0
        if r.ended_at is not None:
            self.duration_s += max(0.0, (_aware(r.ended_at) - _aware(r.started_at)).total_seconds())

    def to_dict(self) -> dict[str, Any]:
        return {
            "runs": self.runs,
            **self.tokens,
            "total_tokens": self.tokens["input_tokens"] + self.tokens["output_tokens"],
            "cost_usd": round(self.cost, 6),
            "llm_calls": self.llm_calls,
            "tool_calls": self.tool_calls,
            "duration_s": round(self.duration_s, 3),
            "runs_without_call_counts": self.runs_without_call_counts,
            "runs_without_tokens": self.runs_without_tokens,
        }


_USAGE_COLUMNS = (
    AgentRun.task_id,
    AgentRun.model,
    AgentRun.agent,
    AgentRun.role,
    AgentRun.provider_id,
    AgentRun.account_name_snapshot,
    AgentRun.agent_profile,
    *(getattr(AgentRun, f) for f in TOKEN_FIELDS),
    AgentRun.cost_usd,
    AgentRun.llm_calls,
    AgentRun.tool_calls,
    AgentRun.started_at,
    AgentRun.ended_at,
)


def _daily_series(daily: dict, window: Window, now: datetime) -> list[dict[str, Any]]:
    if window.since is not None:
        start = window.since.astimezone(window.tz).date()
    elif daily:
        start = min(daily)
    else:
        return []
    if window.until is not None:
        end = (window.until - timedelta(microseconds=1)).astimezone(window.tz).date()
    else:
        end = now.astimezone(window.tz).date()
    if daily:
        end = max(end, max(daily))
    out: list[dict[str, Any]] = []
    day = start
    while day <= end:
        d = (daily.get(day) or _Acc()).to_dict()
        out.append({"day": day.isoformat(), "runs": d["runs"], "total_tokens": d["total_tokens"],
                    "cache_hit_tokens": d["cache_hit_tokens"], "cost_usd": d["cost_usd"]})
        day += timedelta(days=1)
    return out


def compute_usage(session: Session, window: Window, now: datetime) -> dict[str, Any]:
    q = select(*_USAGE_COLUMNS)
    if window.since is not None:
        q = q.where(AgentRun.started_at >= window.since)
    if window.until is not None:
        q = q.where(AgentRun.started_at < window.until)
    totals, per_task = _Acc(), _Acc()
    task_ids: set[Any] = set()
    groups: dict[str, dict[str, _Acc]] = {dim: defaultdict(_Acc) for dim in DIMENSIONS}
    daily: dict[Any, _Acc] = defaultdict(_Acc)
    for r in session.execute(q):
        totals.add(r)
        for dim, col in DIMENSIONS.items():
            groups[dim][getattr(r, col) or UNKNOWN].add(r)
        if r.task_id is not None:
            task_ids.add(r.task_id)
            per_task.add(r)
        daily[_aware(r.started_at).astimezone(window.tz).date()].add(r)
    n = len(task_ids)
    pt = per_task.to_dict()
    return {
        "totals": totals.to_dict(),
        "per_task": {
            "tasks": n,
            "avg_total_tokens": _avg(pt["total_tokens"], n),
            "avg_cost_usd": _avg(pt["cost_usd"], n, 6),
            "avg_duration_s": _avg(pt["duration_s"], n),
            "avg_llm_calls": _avg(pt["llm_calls"], n),
            "avg_tool_calls": _avg(pt["tool_calls"], n),
        },
        "breakdowns": {
            dim: sorted(({"key": k, **acc.to_dict()} for k, acc in g.items()),
                        key=lambda d: (-d["total_tokens"], d["key"]))
            for dim, g in groups.items()
        },
        "daily": _daily_series(daily, window, now),
    }


def compute_stats(session: Session, params: StatsParams, *, now: datetime | None = None) -> dict[str, Any]:
    now = _aware(now or datetime.now(UTC))
    window = resolve_window(params, now)
    return {
        "generated_at": _iso(now),
        "cached": False,
        "window": {"range": window.range, "since": _iso(window.since), "until": _iso(window.until), "tz": params.tz},
        "outcomes": compute_outcomes(session),
        "usage": compute_usage(session, window, now),
    }
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_stats_outcomes.py tests/test_stats_usage.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tlmc/stats.py tests/test_stats_usage.py
git commit -m "feat(stats): add time-filtered usage aggregation"
```

---

### Task 5: `stats` control action with Redis cache

**Files:**
- Create: `src/tlmc/control/stats_ops.py`
- Modify: `src/tlmc/control/__init__.py` (add `stats_ops` to the import list in `register_all`)
- Modify: `tests/test_control_handlers.py` (add `"stats"` to `expected_reads`)
- Create: `tests/test_control_stats.py`

**Interfaces:**
- Consumes: `compute_stats`, `StatsParams`, `StatsParamError` (Tasks 3–4); `RedisState.cache_get(key)` / `cache_set(key, value, ttl)`.
- Produces: control action `stats` (kind `read`) with body `StatsBody{range, since, until, tz, fresh}`; reply = `compute_stats` payload with `cached: true` on cache hits. Errors: `ControlError(400, "invalid_range" | "invalid_tz", detail)`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_control_stats.py`:

```python
from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import fakeredis
import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine

from tlmc.control import register_all
from tlmc.control.registry import ACTIONS, ControlError
from tlmc.db.models import Base, Problem
from tlmc.db.session import session_scope
from tlmc.redis_state import RedisState


@pytest.fixture
def ctx():
    register_all()
    eng = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})
    Base.metadata.create_all(eng)
    return SimpleNamespace(engine=eng, redis_state=RedisState(fakeredis.FakeRedis()))


def _add_problem(ctx, n: int) -> None:
    with session_scope(ctx.engine) as s:
        s.add(Problem(id=f"{n:011d}", statement_md="x", statement_sha256="0" * 64,
                      last_synced_at=datetime(2026, 12, 29, tzinfo=UTC)))


def _call(ctx, **body):
    action = ACTIONS["stats"]
    return action.handler(ctx, action.model.model_validate(body), "test")


def test_registered_as_read():
    register_all()
    assert ACTIONS["stats"].kind == "read"


def test_cache_hit_and_fresh_bypass(ctx):
    _add_problem(ctx, 1)
    first = _call(ctx, range="7d")
    assert first["cached"] is False and first["outcomes"]["problems_total"] == 1
    _add_problem(ctx, 2)
    hit = _call(ctx, range="7d")
    assert hit["cached"] is True and hit["outcomes"]["problems_total"] == 1
    other_key = _call(ctx, range="30d")
    assert other_key["cached"] is False and other_key["outcomes"]["problems_total"] == 2
    fresh = _call(ctx, range="7d", fresh=True)
    assert fresh["cached"] is False and fresh["outcomes"]["problems_total"] == 2
    assert _call(ctx, range="7d")["outcomes"]["problems_total"] == 2  # fresh result was cached


def test_param_errors(ctx):
    with pytest.raises(ControlError) as ei:
        _call(ctx, range="custom")
    assert (ei.value.status, ei.value.code) == (400, "invalid_range")
    with pytest.raises(ControlError) as ei:
        _call(ctx, tz="Mars/Base")
    assert ei.value.code == "invalid_tz"
    with pytest.raises(ValidationError):
        ACTIONS["stats"].model.model_validate({"range": "1y"})
    with pytest.raises(ValidationError):
        ACTIONS["stats"].model.model_validate({"bogus": 1})
```

In `tests/test_control_handlers.py`, add `"stats",` to the `expected_reads` set (e.g. after `"quota",`).

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_control_stats.py tests/test_control_handlers.py::test_all_expected_actions_are_registered -v`
Expected: FAIL (`KeyError: 'stats'`).

- [ ] **Step 3: Implement the action**

Create `src/tlmc/control/stats_ops.py`:

```python
"""Control action `stats`: statistics page payload with a short Redis cache."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from tlmc.control.registry import ControlError, register
from tlmc.db.session import session_scope
from tlmc.stats import StatsParamError, StatsParams, compute_stats

CACHE_TTL_S = 60


class StatsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    range: Literal["all", "24h", "7d", "30d", "custom"] = "all"
    since: datetime | None = None
    until: datetime | None = None
    tz: str = Field(default="UTC", min_length=1, max_length=64)
    fresh: bool = False


def _cache_key(body: StatsBody) -> str:
    norm = json.dumps(
        {
            "range": body.range,
            "since": body.since.isoformat() if body.since else None,
            "until": body.until.isoformat() if body.until else None,
            "tz": body.tz,
        },
        sort_keys=True,
    )
    return "stats:" + hashlib.sha256(norm.encode("utf-8")).hexdigest()


@register("stats", "read", StatsBody)
def handle_stats(ctx: Any, body: StatsBody, _actor: str) -> dict[str, Any]:
    key = _cache_key(body)
    if not body.fresh:
        hit = ctx.redis_state.cache_get(key)
        if hit is not None:
            return {**hit, "cached": True}
    params = StatsParams(range=body.range, since=body.since, until=body.until, tz=body.tz)
    try:
        with session_scope(ctx.engine) as s:
            payload = compute_stats(s, params)
    except StatsParamError as exc:
        raise ControlError(400, exc.code, exc.detail) from exc
    ctx.redis_state.cache_set(key, payload, CACHE_TTL_S)
    return payload
```

In `src/tlmc/control/__init__.py`, add `stats_ops,` to the import tuple (alphabetically after `routing_ops,`).

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_control_stats.py tests/test_control_handlers.py tests/test_control_server.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tlmc/control/stats_ops.py src/tlmc/control/__init__.py tests/test_control_stats.py tests/test_control_handlers.py
git commit -m "feat(control): add cached stats read action"
```

---

### Task 6: `tlmc stats` CLI and AutoSolver docs

**Files:**
- Create: `src/tlmc/stats_render.py`
- Modify: `src/tlmc/cli.py` (new command after `status`)
- Create: `tests/test_cli_stats.py`
- Modify: `AGENTS.md`, `AGENTS.zh-CN.md` (Useful commands line), `README.md`, `README.zh-CN.md` (command list near `tlmc status`), `docs/operations.md`, `docs/operations.zh-CN.md` (add a "Statistics" subsection after the `tlmc quota` section)

**Interfaces:**
- Consumes: `compute_stats`, `StatsParams`, `StatsParamError`; `build_context().engine`.
- Produces: `render_stats(payload: dict, console: rich.console.Console | None = None) -> None`; CLI `tlmc stats [--range] [--since] [--until] [--tz] [--json]` (exit code 2 on parameter errors).

- [ ] **Step 1: Write the failing tests**

Create `tests/test_cli_stats.py`:

```python
from __future__ import annotations

import json
from types import SimpleNamespace

from sqlalchemy import create_engine
from typer.testing import CliRunner

import tlmc.cli as cli
from tlmc.db.models import Base


def _patch(monkeypatch):
    eng = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})
    Base.metadata.create_all(eng)
    monkeypatch.setattr(cli, "build_context", lambda: SimpleNamespace(engine=eng))


def test_stats_json(monkeypatch):
    _patch(monkeypatch)
    res = CliRunner().invoke(cli.app, ["stats", "--range", "7d", "--tz", "Asia/Shanghai", "--json"])
    assert res.exit_code == 0, res.output
    payload = json.loads(res.output)
    assert payload["window"]["range"] == "7d" and payload["window"]["tz"] == "Asia/Shanghai"
    assert set(payload) == {"generated_at", "cached", "window", "outcomes", "usage"}


def test_stats_since_implies_custom(monkeypatch):
    _patch(monkeypatch)
    res = CliRunner().invoke(cli.app, ["stats", "--since", "2026-12-01T00:00:00Z", "--json"])
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["window"]["range"] == "custom"


def test_stats_table_output_and_errors(monkeypatch):
    _patch(monkeypatch)
    res = CliRunner().invoke(cli.app, ["stats"])
    assert res.exit_code == 0, res.output
    assert "Problem outcomes" in res.output and "Usage" in res.output
    bad = CliRunner().invoke(cli.app, ["stats", "--tz", "Mars/Base"])
    assert bad.exit_code == 2 and "invalid_tz" in bad.output
    bad_dt = CliRunner().invoke(cli.app, ["stats", "--since", "yesterday"])
    assert bad_dt.exit_code == 2
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_cli_stats.py -v`
Expected: FAIL (`No such command 'stats'`).

- [ ] **Step 3: Implement the renderer**

Create `src/tlmc/stats_render.py`:

```python
"""Rich rendering of the statistics payload for `tlmc stats`."""

from __future__ import annotations

from typing import Any

from rich.console import Console
from rich.table import Table

_CLASSES = ("proved", "disproved", "unprovable", "no_conclusion", "in_progress")
_USAGE_COLS = ("runs", "total_tokens", "input_tokens", "output_tokens", "cache_hit_tokens", "cache_miss_tokens",
               "cache_write_30m_tokens", "cache_write_12h_tokens", "cost_usd", "llm_calls", "tool_calls")


def _pct(v: float | None) -> str:
    return "-" if v is None else f"{v * 100:.1f}%"


def _kv_table(title: str, rows: list[tuple[str, Any]]) -> Table:
    t = Table(title=title, show_header=False)
    t.add_column("metric")
    t.add_column("value", justify="right")
    for k, v in rows:
        t.add_row(k, "-" if v is None else str(v))
    return t


def render_stats(payload: dict[str, Any], console: Console | None = None) -> None:
    con = console or Console()
    o, u, w = payload["outcomes"], payload["usage"], payload["window"]
    con.print(f"Generated at {payload['generated_at']}  window={w['range']} since={w['since']} until={w['until']} tz={w['tz']}")

    t = Table(title="Problem outcomes (full snapshot)")
    t.add_column("class")
    t.add_column("problems", justify="right")
    t.add_column("tasks", justify="right")
    for c in _CLASSES:
        t.add_row(c, str(o["by_problem"][c]), str(o["by_task"][c]))
    con.print(t)
    con.print(_kv_table("Unprovable by category", list(o["by_problem"]["unprovable_by_category"].items())))
    con.print(_kv_table("Problems", [("total", o["problems_total"]), ("attempted", o["problems_attempted"]),
                                     ("never attempted", o["problems_never_attempted"])]))
    tri = o["triage"]
    con.print(_kv_table("Triage", [("scored", tri["scored"]), ("missing", tri["missing"]),
                                   ("untriaged", tri["untriaged"]), ("batches", tri["batches"]),
                                   ("failed batches", tri["failed_batches"])]
                        + [(f"score {b['lo']:.1f}-{b['hi']:.1f}", b["count"]) for b in tri["histogram"]]))
    rv = o["review"]
    con.print(_kv_table("Review", [("round pass rate", _pct(rv["round_pass_rate"])),
                                   ("task pass rate", _pct(rv["task_pass_rate"])),
                                   ("avg rounds to accept", rv["avg_rounds_to_accept"]),
                                   ("avg rounds (completed)", rv["avg_rounds_all"])]))
    con.print(_kv_table("Pull requests", list(o["prs"].items())))
    for label, rows in (("Prover success by model", o["success"]["by_model"]),
                        ("Prover success by agent", o["success"]["by_agent"])):
        st = Table(title=label)
        for col in ("key", "tasks", "proved", "disproved", "unprovable", "no_conclusion", "success"):
            st.add_column(col, justify="left" if col == "key" else "right")
        for r in rows:
            st.add_row(r["key"], str(r["tasks"]), str(r["proved"]), str(r["disproved"]), str(r["unprovable"]),
                       str(r["no_conclusion"]), _pct(r["success_rate"]))
        con.print(st)

    con.print(_kv_table(f"Usage ({w['range']})", list(u["totals"].items()) + list(u["per_task"].items())))
    for dim, rows in u["breakdowns"].items():
        bt = Table(title=f"Usage by {dim}")
        bt.add_column(dim)
        for col in _USAGE_COLS:
            bt.add_column(col, justify="right")
        for r in rows:
            bt.add_row(r["key"], *(str(r[c]) for c in _USAGE_COLS))
        con.print(bt)
```

- [ ] **Step 4: Implement the command**

In `src/tlmc/cli.py`, add after the `status` command:

```python
def _parse_cli_dt(raw: str | None) -> datetime | None:
    if raw is None:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise typer.BadParameter(f"not an ISO-8601 datetime: {raw!r}") from exc


@app.command("stats")
def stats_cmd(
    range_: str = typer.Option("all", "--range", help="all | 24h | 7d | 30d (ignored when --since is set)"),
    since: str | None = typer.Option(None, "--since", help="ISO-8601 start; implies a custom range"),
    until: str | None = typer.Option(None, "--until", help="ISO-8601 end (exclusive) for a custom range"),
    tz: str = typer.Option("UTC", "--tz", help="IANA time zone for daily buckets"),
    as_json: bool = typer.Option(False, "--json", help="Emit machine-readable JSON"),
) -> None:
    """Show problem outcome and AI usage statistics."""
    from tlmc.stats import StatsParamError, StatsParams, compute_stats
    from tlmc.stats_render import render_stats

    params = StatsParams(
        range="custom" if since else range_,
        since=_parse_cli_dt(since),
        until=_parse_cli_dt(until),
        tz=tz,
    )
    c = build_context()
    try:
        with session_scope(c.engine) as s:
            payload = compute_stats(s, params)
    except StatsParamError as exc:
        typer.echo(f"error: {exc.code}: {exc.detail}", err=True)
        raise typer.Exit(2) from exc
    if as_json:
        typer.echo(json.dumps(payload, indent=2))
        return
    render_stats(payload)
```

(`typer.BadParameter` already exits with code 2; `json`, `datetime`, `session_scope` are already imported in `cli.py`.) Note `CliRunner` mixes stderr into `output` by default in the installed Typer; if `bad.output` lacks `invalid_tz`, assert on `bad.stderr` instead.

- [ ] **Step 5: Run tests**

Run: `.venv/bin/pytest tests/test_cli_stats.py tests/test_cli.py tests/test_cli_json.py -v`
Expected: PASS.

- [ ] **Step 6: Update AutoSolver docs**

- `AGENTS.md` "Useful commands" line: insert `` `tlmc stats [--range all|24h|7d|30d] [--since ISO] [--json]`, `` after `` `tlmc quota`, ``. Same insertion in `AGENTS.zh-CN.md`.
- `AGENTS.md` / `AGENTS.zh-CN.md` process table, `control` row: change "76 1:1 tools" to "77 1:1 tools" (zh: the matching count).
- `README.md` / `README.zh-CN.md`: add `tlmc stats` next to `tlmc status` in the command block, and update any "76" MCP tool count to 77.
- `docs/operations.md` / `docs/operations.zh-CN.md`: add a section:

```markdown
### Statistics

`tlmc stats` prints problem outcomes (full snapshot: proved / disproved / unprovable by category / no conclusion / in progress, triage, review pass rates, PR funnel, prover success by model and agent) and AI usage for a time window (`--range all|24h|7d|30d`, or `--since/--until` for a custom window; `--tz` sets the daily bucket zone). `--json` emits the same payload served by the `stats` control action, `GET /api/v1/stats`, and the `stats` MCP tool. Dashboard/Terminal responses are cached in Redis for 60 s; the Refresh button bypasses the cache.

`llm_calls` counts assistant turns; codex counts only outer `turn.completed` turns, and mcode plus pre-0009 history for agents without per-step usage are approximations. Runs not yet archived show up as "runs without call counts".
```

(zh-CN file gets the translated section.) Also update the MCP tool count in `docs/operations*.md` from 76 to 77 wherever it appears (`git grep -n "76" docs/operations*.md`).

- [ ] **Step 7: Full backend test run and lint**

Run: `.venv/bin/ruff check src tests && .venv/bin/pytest -q`
Expected: no lint errors; all tests pass (PostgreSQL integration tests skip without `TLMC_TEST_PG_URL`).

- [ ] **Step 8: Commit**

```bash
git add src/tlmc/stats_render.py src/tlmc/cli.py tests/test_cli_stats.py AGENTS.md AGENTS.zh-CN.md README.md README.zh-CN.md docs/operations.md docs/operations.zh-CN.md
git commit -m "feat(cli): add tlmc stats command and document statistics"
```

---

### Task 7: Dashboard-Server facade route and MCP tool

Work inside `The-Last-Math-Competition-AutoSolver-Dashboard-Server/` (its own git repository). Run its tests with its own venv: `python manage.py test dashboard` (see its README "Development" section for the venv path).

**Files:**
- Modify: `dashboard/facade.py` (`ROUTES`, `_BOOL_QUERY_KEYS`)
- Modify: `dashboard/mcp/tools.py` (new `McpToolSpec` after `quota`; header comment counts)
- Modify: `dashboard/mcp/views.py` (any "76" count in server instructions/docstrings)
- Modify: `dashboard/tests/test_mcp_tools.py`, `dashboard/tests/test_mcp_transport.py` (counts)
- Create: `dashboard/tests/test_facade_stats.py`
- Modify: `README.md`, `README.zh-CN.md` (counts 76→77, 36 read→37, 69 facade actions→70)

**Interfaces:**
- Consumes: AutoSolver control action `stats` (Task 5).
- Produces: `GET /api/v1/stats?range=&since=&until=&tz=&fresh=` → control `stats`; MCP tool `stats` (read).

- [ ] **Step 1: Write the failing tests**

Create `dashboard/tests/test_facade_stats.py`:

```python
"""Tests for the /api/v1/stats facade route and the `stats` MCP tool."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from dashboard.auth import new_token, token_digest
from dashboard.mcp.auth import McpAuthContext
from dashboard.mcp.schemas import InvalidParamsError
from dashboard.mcp.tools import call_tool
from dashboard.models import Session


class _FakeClient:
    def __init__(self, response=None):
        self.calls: list[tuple[str, dict, str, float]] = []
        self.response = response if response is not None else {"cached": False}

    def call(self, action, body=None, *, actor, timeout_s=10.0):
        self.calls.append((action, dict(body or {}), actor, timeout_s))
        return self.response


class StatsFacadeTests(TestCase):
    def setUp(self) -> None:
        self.raw_token = new_token()
        now = timezone.now()
        self.session = Session.objects.create(
            token_digest=token_digest(self.raw_token), last_seen_at=now, expires_at=now + timedelta(days=10)
        )
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {self.raw_token}"}

    def test_get_stats_forwards_query(self) -> None:
        fake = _FakeClient()
        with patch("dashboard.facade.get_control_client", return_value=fake):
            r = self.client.get("/api/v1/stats?range=7d&tz=Asia/Shanghai&fresh=true", **self.auth)
        self.assertEqual(r.status_code, 200)
        action, body, _actor, timeout_s = fake.calls[0]
        self.assertEqual(action, "stats")
        self.assertEqual(body, {"range": "7d", "tz": "Asia/Shanghai", "fresh": True})
        self.assertEqual(timeout_s, 10.0)

    def test_post_not_allowed(self) -> None:
        fake = _FakeClient()
        with patch("dashboard.facade.get_control_client", return_value=fake):
            self.assertEqual(self.client.post("/api/v1/stats", **self.auth).status_code, 405)
        self.assertEqual(fake.calls, [])


class StatsMcpToolTests(TestCase):
    def setUp(self) -> None:
        self.auth = McpAuthContext(mode="access_key", session=None, actor="mcp:access-key", ip="10.0.0.9")

    def test_schema_rejects_bad_range(self) -> None:
        with self.assertRaises(InvalidParamsError):
            call_tool("stats", {"range": "1y"}, auth=self.auth)

    def test_call_dispatches_to_stats_action(self) -> None:
        fake = _FakeClient({"cached": True})
        with patch("dashboard.mcp.tools.get_control_client", return_value=fake):
            call_tool("stats", {"range": "custom", "since": "2026-12-01T00:00:00Z", "fresh": True}, auth=self.auth)
        action, body, actor, _ = fake.calls[0]
        self.assertEqual(action, "stats")
        self.assertEqual(body, {"range": "custom", "since": "2026-12-01T00:00:00Z", "fresh": True})
        self.assertEqual(actor, "mcp:access-key")
```

In `dashboard/tests/test_mcp_tools.py`: `len(TOOLS)` and `len(payload)` 76 → 77, `len(reads)` 36 → 37, `len(facade_actions)` 69 → 70; update the module docstring "76-tool" → "77-tool" and the "69 facade control actions" comment. In `dashboard/tests/test_mcp_transport.py` line ~123: 76 → 77.

If the 405 test does not match the facade's behaviour for an unmatched method on a GET-only path, mirror the assertion used in `test_facade.py::test_invalid_path_and_method_rejected_before_rpc`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `python manage.py test dashboard.tests.test_facade_stats dashboard.tests.test_mcp_tools dashboard.tests.test_mcp_transport`
Expected: FAIL (404 for `/api/v1/stats`; unknown tool `stats`; count mismatch).

- [ ] **Step 3: Add the route and query coercion**

In `dashboard/facade.py`:

```python
_BOOL_QUERY_KEYS = frozenset({"has_rejection", "triaged", "fresh"})
...
ROUTES: tuple[_Route, ...] = (
    _Route("GET", re.compile(r"^status$"), "status", "read", {}),
    _Route("GET", re.compile(r"^quota$"), "quota", "read", {}),
    _Route("GET", re.compile(r"^stats$"), "stats", "read", {}),
    ...
```

- [ ] **Step 4: Add the MCP tool**

In `dashboard/mcp/tools.py`, insert after the `quota` spec (and bump the section comment "(7: 6 Read, 1 Write)" to "(8: 7 Read, 1 Write)"):

```python
    McpToolSpec(
        name="stats",
        description=(
            "Get problem outcome statistics (full snapshot: proved, disproved, unprovable, no conclusion, triage, "
            "review pass rates, PR funnel, prover success by model/agent) and AI usage for a time window "
            "(tokens, recorded cost, LLM calls, tool calls by model, agent, role, provider, account, profile)."
        ),
        kind="read",
        rpc_action="stats",
        input_schema=obj_schema(
            {
                "range": str_prop(description="Usage window", enum=("all", "24h", "7d", "30d", "custom")),
                "since": str_prop(description="ISO-8601 start; required when range=custom", max_length=64, nullable=True),
                "until": str_prop(description="ISO-8601 end (exclusive) for range=custom", max_length=64, nullable=True),
                "tz": str_prop(description="IANA time zone for daily buckets (default UTC)", min_length=1, max_length=64),
                "fresh": bool_prop(description="Bypass the 60 s cache and recompute"),
            }
        ),
        annotations=_ann_read(),
    ),
```

Update tool-count strings: `git grep -n "76" dashboard/mcp/views.py dashboard/mcp/tools.py README.md README.zh-CN.md` and change MCP tool totals 76 → 77, read tools 36 → 37, facade RPC actions 69 → 70 (do not touch unrelated numbers).

- [ ] **Step 5: Run the full Dashboard suite**

Run: `python manage.py test dashboard`
Expected: PASS.

- [ ] **Step 6: Commit (inside the submodule)**

```bash
git add dashboard/facade.py dashboard/mcp/tools.py dashboard/mcp/views.py dashboard/tests README.md README.zh-CN.md
git commit -m "feat(api): add stats facade route and MCP tool"
```

---

### Task 8: Web Frontend Statistics page

Work inside `The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/`. Commands: `npm test`, `npm run build`.

**Files:**
- Create: `src/features/stats/types.ts`, `src/features/stats/statsQuery.ts`, `src/features/stats/charts.tsx`, `src/features/stats/sections.tsx`, `src/features/stats/StatsPage.tsx`, `src/pages/Stats.tsx`
- Create tests: `src/features/stats/statsQuery.test.ts`, `src/features/stats/charts.test.tsx`, `src/features/stats/StatsPage.test.tsx`
- Modify: `src/App.tsx`, `src/app/AppShell.tsx`, `src/i18n/messages/en.ts`, `src/i18n/messages/zh.ts`

**Interfaces:**
- Consumes: `GET /api/v1/stats` (Task 7) via `api()` / `useResource()`.
- Produces: route `#/stats`; exports `StatsPage`, `buildStatsPath`, `parseRange`, `browserTimeZone`, `formatCompact`, `Histogram`, `TrendChart`, `FunnelBar`.

- [ ] **Step 1: Types**

Create `src/features/stats/types.ts`:

```ts
export type StatsRange = "all" | "24h" | "7d" | "30d" | "custom";
export type UsageDimension = "model" | "coding_agent" | "role" | "provider" | "account" | "agent_profile";
export const USAGE_DIMENSIONS: UsageDimension[] = ["model", "coding_agent", "role", "provider", "account", "agent_profile"];

export interface OutcomeClasses {
  proved: number;
  disproved: number;
  unprovable: number;
  no_conclusion: number;
  in_progress: number;
  unprovable_by_category: Record<string, number>;
}

export interface HistogramBin {
  lo: number;
  hi: number;
  count: number;
}

export interface SuccessRow {
  key: string;
  tasks: number;
  proved: number;
  disproved: number;
  unprovable: number;
  no_conclusion: number;
  success_rate: number | null;
}

export interface UsageMetrics {
  runs: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  cache_hit_tokens: number;
  cache_miss_tokens: number;
  cache_write_30m_tokens: number;
  cache_write_12h_tokens: number;
  cost_usd: number;
  llm_calls: number;
  tool_calls: number;
  duration_s: number;
  runs_without_call_counts: number;
  runs_without_tokens: number;
}

export interface UsageRow extends UsageMetrics {
  key: string;
}

export interface DailyPoint {
  day: string;
  runs: number;
  total_tokens: number;
  cache_hit_tokens: number;
  cost_usd: number;
}

export interface StatsPayload {
  generated_at: string;
  cached: boolean;
  window: { range: StatsRange; since: string | null; until: string | null; tz: string };
  outcomes: {
    problems_total: number;
    problems_attempted: number;
    problems_never_attempted: number;
    by_problem: OutcomeClasses;
    by_task: OutcomeClasses;
    triage: { scored: number; missing: number; untriaged: number; batches: number; failed_batches: number; histogram: HistogramBin[] };
    review: {
      reviewed_rounds: number;
      accepted_rounds: number;
      round_pass_rate: number | null;
      reviewed_tasks: number;
      accepted_tasks: number;
      task_pass_rate: number | null;
      avg_rounds_to_accept: number | null;
      avg_rounds_all: number | null;
    };
    prs: { submitted: number; open: number; merged: number; closed: number; rework_submissions: number; rejections: number; problems_merged: number };
    success: { by_model: SuccessRow[]; by_agent: SuccessRow[] };
  };
  usage: {
    totals: UsageMetrics;
    per_task: {
      tasks: number;
      avg_total_tokens: number | null;
      avg_cost_usd: number | null;
      avg_duration_s: number | null;
      avg_llm_calls: number | null;
      avg_tool_calls: number | null;
    };
    breakdowns: Record<UsageDimension, UsageRow[]>;
    daily: DailyPoint[];
  };
}
```

- [ ] **Step 2: Write failing tests for query helpers and charts**

Create `src/features/stats/statsQuery.test.ts`:

```ts
import { describe, expect, it } from "vitest";
import { buildStatsPath, formatCompact, parseRange } from "./statsQuery";

describe("statsQuery", () => {
  it("builds paths for preset and custom ranges", () => {
    expect(buildStatsPath({ range: "7d", tz: "Asia/Shanghai" })).toBe("stats?range=7d&tz=Asia%2FShanghai");
    expect(
      buildStatsPath({ range: "custom", since: "2026-12-01T00:00:00.000Z", until: null, tz: "UTC", fresh: true })
    ).toBe("stats?range=custom&since=2026-12-01T00%3A00%3A00.000Z&tz=UTC&fresh=true");
    expect(buildStatsPath({ range: "all", since: "ignored", tz: "UTC" })).toBe("stats?range=all&tz=UTC");
  });

  it("parses ranges defensively", () => {
    expect(parseRange("30d")).toBe("30d");
    expect(parseRange("1y")).toBe("all");
    expect(parseRange(null)).toBe("all");
  });

  it("formats compact numbers", () => {
    expect(formatCompact(950)).toBe("950");
    expect(formatCompact(12_300)).toBe("12.3K");
    expect(formatCompact(4_560_000)).toBe("4.56M");
    expect(formatCompact(7_000_000_000)).toBe("7B");
  });
});
```

Create `src/features/stats/charts.test.tsx`:

```tsx
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { FunnelBar, Histogram, TrendChart } from "./charts";

afterEach(cleanup);

describe("stats charts", () => {
  it("renders histogram bars with accessible labels", () => {
    render(<Histogram bins={[{ lo: 0, hi: 0.1, count: 2 }, { lo: 0.1, hi: 0.2, count: 0 }]} ariaLabel="hist" />);
    expect(screen.getByRole("img", { name: "hist" })).toBeTruthy();
    expect(screen.getByText("0.0–0.1: 2")).toBeTruthy();
  });

  it("renders empty states", () => {
    render(<TrendChart points={[]} ariaLabel="trend" emptyLabel="No data" />);
    expect(screen.getByText("No data")).toBeTruthy();
    render(<FunnelBar segments={[]} emptyLabel="Nothing" />);
    expect(screen.getByText("Nothing")).toBeTruthy();
  });

  it("renders a trend polyline for non-empty data", () => {
    const { container } = render(
      <TrendChart points={[{ label: "d1", value: 1 }, { label: "d2", value: 3 }]} ariaLabel="trend" emptyLabel="No data" />
    );
    expect(container.querySelector("polyline")?.getAttribute("points")).toBeTruthy();
  });
});
```

Run: `npm test -- src/features/stats`
Expected: FAIL (modules not found).

- [ ] **Step 3: Implement `statsQuery.ts`**

```ts
import type { StatsRange } from "./types";

export const STATS_RANGES: StatsRange[] = ["all", "24h", "7d", "30d", "custom"];

export interface StatsQuery {
  range: StatsRange;
  since?: string | null;
  until?: string | null;
  tz: string;
  fresh?: boolean;
}

export function parseRange(raw: string | null): StatsRange {
  return raw && (STATS_RANGES as string[]).includes(raw) ? (raw as StatsRange) : "all";
}

export function buildStatsPath(q: StatsQuery): string {
  const sp = new URLSearchParams();
  sp.set("range", q.range);
  if (q.range === "custom") {
    if (q.since) sp.set("since", q.since);
    if (q.until) sp.set("until", q.until);
  }
  sp.set("tz", q.tz);
  if (q.fresh) sp.set("fresh", "true");
  return `stats?${sp.toString()}`;
}

export function browserTimeZone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

function trim(n: number): string {
  return Number(n.toPrecision(3)).toString();
}

export function formatCompact(n: number): string {
  const abs = Math.abs(n);
  if (abs >= 1e9) return `${trim(n / 1e9)}B`;
  if (abs >= 1e6) return `${trim(n / 1e6)}M`;
  if (abs >= 1e3) return `${trim(n / 1e3)}K`;
  return String(n);
}

export function formatPercent(v: number | null): string {
  return v === null ? "–" : `${(v * 100).toFixed(1)}%`;
}

export function formatUsd(v: number | null): string {
  return v === null ? "–" : `$${v.toFixed(v < 1 ? 4 : 2)}`;
}
```

- [ ] **Step 4: Implement `charts.tsx`**

```tsx
export interface FunnelSegment {
  key: string;
  label: string;
  value: number;
  color: string;
}

export function FunnelBar({ segments, emptyLabel }: { segments: FunnelSegment[]; emptyLabel: string }) {
  const total = segments.reduce((acc, s) => acc + s.value, 0);
  if (total === 0) return <p className="m-0 text-[12px] text-[var(--fg-muted)]">{emptyLabel}</p>;
  return (
    <div>
      <div className="flex h-3 w-full overflow-hidden rounded-full bg-[var(--bg-subtle)]">
        {segments.map((s) =>
          s.value > 0 ? (
            <div key={s.key} title={`${s.label}: ${s.value}`} style={{ width: `${(s.value / total) * 100}%`, background: s.color }} />
          ) : null
        )}
      </div>
      <ul className="m-0 mt-2 flex list-none flex-wrap gap-3 p-0 text-[12px] text-[var(--fg-secondary)]">
        {segments.map((s) => (
          <li key={s.key} className="flex items-center gap-1">
            <span className="inline-block h-2 w-2 rounded-full" style={{ background: s.color }} />
            {s.label}: <span className="font-mono text-[var(--fg-primary)]">{s.value}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function Histogram({ bins, ariaLabel }: { bins: { lo: number; hi: number; count: number }[]; ariaLabel: string }) {
  const max = Math.max(1, ...bins.map((b) => b.count));
  const w = 24;
  const h = 80;
  const label = (b: { lo: number; hi: number; count: number }) => `${b.lo.toFixed(1)}–${b.hi.toFixed(1)}: ${b.count}`;
  return (
    <div>
      <svg role="img" aria-label={ariaLabel} viewBox={`0 0 ${bins.length * w} ${h + 14}`} className="w-full">
        {bins.map((b, i) => {
          const bh = (b.count / max) * h;
          return (
            <g key={i}>
              <rect x={i * w + 2} y={h - bh} width={w - 4} height={bh} fill="var(--accent-primary)" rx="2" />
              <text x={i * w + w / 2} y={h + 11} textAnchor="middle" fontSize="8" fill="var(--fg-muted)">
                {b.lo.toFixed(1)}
              </text>
            </g>
          );
        })}
      </svg>
      <ul className="sr-only">
        {bins.map((b, i) => (
          <li key={i}>{label(b)}</li>
        ))}
      </ul>
    </div>
  );
}

export function TrendChart({
  points,
  ariaLabel,
  emptyLabel,
  format = String,
}: {
  points: { label: string; value: number }[];
  ariaLabel: string;
  emptyLabel: string;
  format?: (v: number) => string;
}) {
  if (points.length === 0) return <p className="m-0 text-[12px] text-[var(--fg-muted)]">{emptyLabel}</p>;
  const w = 300;
  const h = 60;
  const max = Math.max(1, ...points.map((p) => p.value));
  const step = points.length > 1 ? w / (points.length - 1) : 0;
  const coords = points.map((p, i) => `${(i * step).toFixed(1)},${(h - (p.value / max) * h).toFixed(1)}`).join(" ");
  const last = points[points.length - 1];
  return (
    <figure className="m-0">
      <svg role="img" aria-label={ariaLabel} viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" className="h-16 w-full">
        <polyline points={coords} fill="none" stroke="var(--accent-primary)" strokeWidth="2" vectorEffect="non-scaling-stroke" />
      </svg>
      <figcaption className="mt-1 flex justify-between text-[11px] text-[var(--fg-muted)]">
        <span>{points[0].label}</span>
        <span>
          {last.label}: <span className="font-mono">{format(last.value)}</span>
        </span>
      </figcaption>
    </figure>
  );
}
```

The histogram's screen-reader list (outside the `<svg>`) is the only element carrying the `"0.0–0.1: 2"` text, so `getByText` finds exactly one match. Check that `sr-only` exists in the Tailwind build (it is a Tailwind core utility).

Run: `npm test -- src/features/stats/statsQuery.test.ts src/features/stats/charts.test.tsx`
Expected: PASS.

- [ ] **Step 5: i18n keys**

Add to `src/i18n/messages/en.ts` (after the `nav.activity` entry for `nav.stats`, and a new `// Statistics` block at the end of the object):

```ts
  "nav.stats": "Statistics",
  // Statistics
  "stats.title": "Statistics",
  "stats.range.all": "All time",
  "stats.range.24h": "24h",
  "stats.range.7d": "7 days",
  "stats.range.30d": "30 days",
  "stats.range.custom": "Custom",
  "stats.since": "From",
  "stats.until": "To",
  "stats.apply": "Apply",
  "stats.refresh": "Refresh",
  "stats.generatedAt": "Generated {at}",
  "stats.cached": "(cached)",
  "stats.outcomes.title": "Problem outcomes",
  "stats.outcomes.snapshotNote": "Full snapshot — not affected by the time range",
  "stats.outcomes.byProblem": "By problem",
  "stats.outcomes.byTask": "By task",
  "stats.outcome.proved": "Proved",
  "stats.outcome.disproved": "Disproved",
  "stats.outcome.unprovable": "Unprovable",
  "stats.outcome.no_conclusion": "No conclusion",
  "stats.outcome.in_progress": "In progress",
  "stats.outcomes.totals": "{attempted} attempted of {total} problems · {never} never attempted",
  "stats.unprovableBreakdown": "Unprovable by category",
  "stats.triage.title": "Triage",
  "stats.triage.scored": "Scored",
  "stats.triage.missing": "Score missing",
  "stats.triage.untriaged": "Not triaged",
  "stats.triage.batches": "Batches",
  "stats.triage.failedBatches": "Failed batches",
  "stats.triage.histogram": "Triage score distribution",
  "stats.review.title": "Review & PRs",
  "stats.review.roundPass": "Round pass rate",
  "stats.review.taskPass": "Task pass rate",
  "stats.review.avgToAccept": "Avg rounds to accept",
  "stats.review.avgAll": "Avg rounds (completed)",
  "stats.pr.submitted": "Submitted",
  "stats.pr.open": "Open",
  "stats.pr.merged": "Merged",
  "stats.pr.closed": "Closed",
  "stats.pr.rework": "Rework submissions",
  "stats.pr.rejections": "Rejections",
  "stats.success.title": "Prover success rate",
  "stats.success.byModel": "By model",
  "stats.success.byAgent": "By agent",
  "stats.col.key": "Name",
  "stats.col.tasks": "Tasks",
  "stats.col.success": "Success",
  "stats.usage.title": "Usage",
  "stats.usage.totalTokens": "Total tokens (in + out)",
  "stats.usage.input": "Input",
  "stats.usage.output": "Output",
  "stats.usage.cacheHit": "Cache hit",
  "stats.usage.cacheMiss": "Cache miss",
  "stats.usage.cacheWrite30m": "Cache write 30m",
  "stats.usage.cacheWrite12h": "Cache write 12h",
  "stats.usage.cost": "Recorded cost",
  "stats.usage.runs": "Runs",
  "stats.usage.llmCalls": "LLM calls",
  "stats.usage.toolCalls": "Tool calls",
  "stats.usage.perTask": "Per task ({n} tasks)",
  "stats.usage.avgTokens": "Avg tokens",
  "stats.usage.avgCost": "Avg cost",
  "stats.usage.avgDuration": "Avg duration (s)",
  "stats.usage.noCallCounts": "{n} runs have no call counts yet (not archived)",
  "stats.usage.noTokens": "{n} runs reported no token usage",
  "stats.usage.subscriptionNote": "Subscription providers record $0 cost",
  "stats.trend.title": "Daily trend",
  "stats.trend.tokens": "Tokens",
  "stats.trend.cost": "Cost",
  "stats.trend.runs": "Runs",
  "stats.trend.empty": "No runs in this window",
  "stats.breakdown.title": "Breakdown",
  "stats.dim.model": "Model",
  "stats.dim.coding_agent": "Coding agent",
  "stats.dim.role": "Role",
  "stats.dim.provider": "Provider",
  "stats.dim.account": "Account",
  "stats.dim.agent_profile": "Agent profile",
  "stats.empty": "No data",
```

Add the same keys to `src/i18n/messages/zh.ts` with these values (same order): `"nav.stats": "统计"`, `"stats.title": "统计"`, `"stats.range.all": "全部时间"`, `"stats.range.24h": "24 小时"`, `"stats.range.7d": "7 天"`, `"stats.range.30d": "30 天"`, `"stats.range.custom": "自定义"`, `"stats.since": "开始"`, `"stats.until": "结束"`, `"stats.apply": "应用"`, `"stats.refresh": "刷新"`, `"stats.generatedAt": "生成于 {at}"`, `"stats.cached": "（缓存）"`, `"stats.outcomes.title": "命题结果"`, `"stats.outcomes.snapshotNote": "全量快照，不受时间筛选影响"`, `"stats.outcomes.byProblem": "按命题"`, `"stats.outcomes.byTask": "按 task"`, `"stats.outcome.proved": "证明"`, `"stats.outcome.disproved": "证否"`, `"stats.outcome.unprovable": "无法证明证否"`, `"stats.outcome.no_conclusion": "未得出结论"`, `"stats.outcome.in_progress": "进行中"`, `"stats.outcomes.totals": "共 {total} 个命题，已尝试 {attempted} 个，未尝试 {never} 个"`, `"stats.unprovableBreakdown": "无法证明证否的类别"`, `"stats.triage.title": "Triage"`, `"stats.triage.scored": "已打分"`, `"stats.triage.missing": "打分缺失"`, `"stats.triage.untriaged": "未 triage"`, `"stats.triage.batches": "批次数"`, `"stats.triage.failedBatches": "失败批次"`, `"stats.triage.histogram": "Triage 分数分布"`, `"stats.review.title": "评审与 PR"`, `"stats.review.roundPass": "按轮次通过率"`, `"stats.review.taskPass": "按 task 通过率"`, `"stats.review.avgToAccept": "通过所需平均轮次"`, `"stats.review.avgAll": "平均轮次（已完成）"`, `"stats.pr.submitted": "已提交"`, `"stats.pr.open": "进行中"`, `"stats.pr.merged": "已合并"`, `"stats.pr.closed": "已关闭"`, `"stats.pr.rework": "Rework 提交"`, `"stats.pr.rejections": "被拒次数"`, `"stats.success.title": "Prover 成功率"`, `"stats.success.byModel": "按模型"`, `"stats.success.byAgent": "按 agent"`, `"stats.col.key": "名称"`, `"stats.col.tasks": "Task 数"`, `"stats.col.success": "成功率"`, `"stats.usage.title": "用量"`, `"stats.usage.totalTokens": "总 token（输入 + 输出）"`, `"stats.usage.input": "输入"`, `"stats.usage.output": "输出"`, `"stats.usage.cacheHit": "缓存命中"`, `"stats.usage.cacheMiss": "缓存未命中"`, `"stats.usage.cacheWrite30m": "缓存写入 30m"`, `"stats.usage.cacheWrite12h": "缓存写入 12h"`, `"stats.usage.cost": "已记录费用"`, `"stats.usage.runs": "运行次数"`, `"stats.usage.llmCalls": "LLM 调用"`, `"stats.usage.toolCalls": "工具调用"`, `"stats.usage.perTask": "每个 task（共 {n} 个）"`, `"stats.usage.avgTokens": "平均 token"`, `"stats.usage.avgCost": "平均费用"`, `"stats.usage.avgDuration": "平均耗时（秒）"`, `"stats.usage.noCallCounts": "{n} 次运行尚无调用计数（未归档）"`, `"stats.usage.noTokens": "{n} 次运行没有上报 token 用量"`, `"stats.usage.subscriptionNote": "订阅类 provider 记录的费用为 $0"`, `"stats.trend.title": "按天趋势"`, `"stats.trend.tokens": "Token"`, `"stats.trend.cost": "费用"`, `"stats.trend.runs": "运行次数"`, `"stats.trend.empty": "该时间段内没有运行"`, `"stats.breakdown.title": "拆分"`, `"stats.dim.model": "模型"`, `"stats.dim.coding_agent": "Coding agent"`, `"stats.dim.role": "角色"`, `"stats.dim.provider": "Provider"`, `"stats.dim.account": "账号"`, `"stats.dim.agent_profile": "Agent profile"`, `"stats.empty": "暂无数据"`.

- [ ] **Step 6: Write the failing page test**

Create `src/features/stats/StatsPage.test.tsx`:

```tsx
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { resetResourceCacheForTests } from "../../api/useResource";
import { setToken } from "../../auth/token";
import { ToastProvider } from "../../components/ui/ToastProvider";
import { I18nProvider } from "../../i18n/I18nContext";
import { StatsPage } from "./StatsPage";
import type { StatsPayload } from "./types";

afterEach(() => {
  cleanup();
  resetResourceCacheForTests();
  window.localStorage.clear();
  window.location.hash = "";
  vi.restoreAllMocks();
});

const metrics = {
  runs: 2, input_tokens: 300, output_tokens: 50, total_tokens: 350, cache_hit_tokens: 50, cache_miss_tokens: 5,
  cache_write_30m_tokens: 1, cache_write_12h_tokens: 2, cost_usd: 0.5, llm_calls: 4, tool_calls: 2, duration_s: 600,
  runs_without_call_counts: 1, runs_without_tokens: 0,
};
const classes = { proved: 3, disproved: 2, unprovable: 1, no_conclusion: 1, in_progress: 0, unprovable_by_category: { ill_defined: 1 } };

function payload(overrides: Partial<StatsPayload> = {}): StatsPayload {
  return {
    generated_at: "2026-12-29T08:00:00Z",
    cached: false,
    window: { range: "all", since: null, until: null, tz: "UTC" },
    outcomes: {
      problems_total: 10, problems_attempted: 7, problems_never_attempted: 3,
      by_problem: classes, by_task: { ...classes, no_conclusion: 4 },
      triage: { scored: 8, missing: 1, untriaged: 1, batches: 2, failed_batches: 0,
        histogram: Array.from({ length: 10 }, (_, i) => ({ lo: i / 10, hi: (i + 1) / 10, count: i === 9 ? 8 : 0 })) },
      review: { reviewed_rounds: 4, accepted_rounds: 2, round_pass_rate: 0.5, reviewed_tasks: 3, accepted_tasks: 2,
        task_pass_rate: 0.6667, avg_rounds_to_accept: 1.5, avg_rounds_all: 2 },
      prs: { submitted: 3, open: 1, merged: 1, closed: 1, rework_submissions: 1, rejections: 1, problems_merged: 1 },
      success: { by_model: [{ key: "glm-5", tasks: 5, proved: 3, disproved: 1, unprovable: 1, no_conclusion: 0, success_rate: 0.8 }], by_agent: [] },
    },
    usage: {
      totals: metrics,
      per_task: { tasks: 1, avg_total_tokens: 350, avg_cost_usd: 0.5, avg_duration_s: 600, avg_llm_calls: 4, avg_tool_calls: 2 },
      breakdowns: { model: [{ key: "glm-5", ...metrics }], coding_agent: [], role: [], provider: [], account: [], agent_profile: [] },
      daily: [{ day: "2026-12-29", runs: 2, total_tokens: 350, cache_hit_tokens: 50, cost_usd: 0.5 }],
    },
    ...overrides,
  };
}

function renderPage() {
  return render(
    <I18nProvider initialLocale="en">
      <ToastProvider>
        <StatsPage />
      </ToastProvider>
    </I18nProvider>
  );
}

describe("StatsPage", () => {
  it("loads, renders outcome cards, switches range and refreshes with fresh=true", async () => {
    setToken("t1");
    const urls: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      urls.push(String(input));
      return new Response(JSON.stringify(payload()), { status: 200, headers: { "Content-Type": "application/json" } });
    });
    renderPage();
    await waitFor(() => expect(screen.getByText("Proved")).toBeTruthy());
    expect(screen.getByTestId("stats-outcome-proved").textContent).toContain("3");
    expect(urls[0]).toContain("/api/v1/stats?range=all&tz=");

    fireEvent.click(screen.getByRole("button", { name: "7 days" }));
    await waitFor(() => expect(urls.some((u) => u.includes("range=7d"))).toBe(true));
    expect(window.location.hash).toContain("range=7d");

    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(urls.some((u) => u.includes("range=7d") && u.includes("fresh=true"))).toBe(true));
  });

  it("toggles to task-level counts and shows error state", async () => {
    setToken("t1");
    let fail = false;
    vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      fail
        ? new Response(JSON.stringify({ error: "internal", detail: "boom" }), { status: 500 })
        : new Response(JSON.stringify(payload()), { status: 200 })
    );
    renderPage();
    await waitFor(() => expect(screen.getByText("Proved")).toBeTruthy());
    fireEvent.click(screen.getByRole("button", { name: "By task" }));
    expect(screen.getByTestId("stats-outcome-no_conclusion").textContent).toContain("4");
    fail = true;
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(screen.getByText(/boom|Request failed/)).toBeTruthy());
  });
});
```

Run: `npm test -- src/features/stats/StatsPage.test.tsx`
Expected: FAIL (module `./StatsPage` not found).

- [ ] **Step 7: Implement `sections.tsx`**

```tsx
import { useState } from "react";
import { Card, CardBody, CardHeader } from "../../components/ui/Card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../../components/ui/Tabs";
import { useI18n } from "../../i18n/I18nContext";
import type { MessageKey } from "../../i18n/messages/en";
import { FunnelBar, Histogram, TrendChart } from "./charts";
import { formatCompact, formatPercent, formatUsd } from "./statsQuery";
import { USAGE_DIMENSIONS, type StatsPayload, type SuccessRow, type UsageRow } from "./types";

const OUTCOME_KEYS = ["proved", "disproved", "unprovable", "no_conclusion", "in_progress"] as const;

function Stat({ label, value, testId }: { label: string; value: string | number; testId?: string }) {
  return (
    <div className="rounded-md border border-[var(--border-subtle)] px-3 py-2" data-testid={testId}>
      <div className="text-[11px] text-[var(--fg-secondary)]">{label}</div>
      <div className="font-mono text-[18px] text-[var(--fg-primary)]">{value}</div>
    </div>
  );
}

export function OutcomesCard({ data }: { data: StatsPayload["outcomes"] }) {
  const { t } = useI18n();
  const [level, setLevel] = useState<"problem" | "task">("problem");
  const counts = level === "problem" ? data.by_problem : data.by_task;
  return (
    <Card>
      <CardHeader
        title={t("stats.outcomes.title")}
        subtitle={t("stats.outcomes.snapshotNote")}
        actions={
          <div className="flex gap-1">
            {(["problem", "task"] as const).map((lv) => (
              <button
                key={lv}
                type="button"
                aria-pressed={level === lv}
                onClick={() => setLevel(lv)}
                className={`rounded px-2 py-1 text-[12px] ${level === lv ? "bg-[var(--bg-subtle)] text-[var(--fg-primary)]" : "text-[var(--fg-secondary)]"}`}
              >
                {t(lv === "problem" ? "stats.outcomes.byProblem" : "stats.outcomes.byTask")}
              </button>
            ))}
          </div>
        }
      />
      <CardBody>
        <div className="grid grid-cols-2 gap-2 md:grid-cols-5">
          {OUTCOME_KEYS.map((k) => (
            <Stat key={k} label={t(`stats.outcome.${k}` as MessageKey)} value={counts[k]} testId={`stats-outcome-${k}`} />
          ))}
        </div>
        <p className="m-0 mt-3 text-[12px] text-[var(--fg-secondary)]">
          {t("stats.outcomes.totals", { attempted: data.problems_attempted, total: data.problems_total, never: data.problems_never_attempted })}
        </p>
        <details className="mt-2 text-[12px]">
          <summary className="cursor-pointer text-[var(--fg-secondary)]">{t("stats.unprovableBreakdown")}</summary>
          <ul className="m-0 mt-1 list-none p-0">
            {Object.entries(counts.unprovable_by_category).map(([cat, n]) => (
              <li key={cat} className="flex justify-between font-mono">
                <span>{cat}</span>
                <span>{n}</span>
              </li>
            ))}
          </ul>
        </details>
      </CardBody>
    </Card>
  );
}

export function TriageCard({ data }: { data: StatsPayload["outcomes"]["triage"] }) {
  const { t } = useI18n();
  return (
    <Card>
      <CardHeader title={t("stats.triage.title")} />
      <CardBody>
        <div className="grid grid-cols-2 gap-2 md:grid-cols-5">
          <Stat label={t("stats.triage.scored")} value={data.scored} />
          <Stat label={t("stats.triage.missing")} value={data.missing} />
          <Stat label={t("stats.triage.untriaged")} value={data.untriaged} />
          <Stat label={t("stats.triage.batches")} value={data.batches} />
          <Stat label={t("stats.triage.failedBatches")} value={data.failed_batches} />
        </div>
        <div className="mt-3">
          <Histogram bins={data.histogram} ariaLabel={t("stats.triage.histogram")} />
        </div>
      </CardBody>
    </Card>
  );
}

export function ReviewPrCard({ review, prs }: { review: StatsPayload["outcomes"]["review"]; prs: StatsPayload["outcomes"]["prs"] }) {
  const { t } = useI18n();
  return (
    <Card>
      <CardHeader title={t("stats.review.title")} />
      <CardBody>
        <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
          <Stat label={t("stats.review.roundPass")} value={formatPercent(review.round_pass_rate)} />
          <Stat label={t("stats.review.taskPass")} value={formatPercent(review.task_pass_rate)} />
          <Stat label={t("stats.review.avgToAccept")} value={review.avg_rounds_to_accept ?? "–"} />
          <Stat label={t("stats.review.avgAll")} value={review.avg_rounds_all ?? "–"} />
        </div>
        <div className="mt-3">
          <FunnelBar
            emptyLabel={t("stats.empty")}
            segments={[
              { key: "open", label: t("stats.pr.open"), value: prs.open, color: "var(--status-info-fg)" },
              { key: "merged", label: t("stats.pr.merged"), value: prs.merged, color: "var(--accent-primary)" },
              { key: "closed", label: t("stats.pr.closed"), value: prs.closed, color: "var(--status-warn-fg)" },
            ]}
          />
        </div>
        <p className="m-0 mt-2 text-[12px] text-[var(--fg-secondary)]">
          {t("stats.pr.submitted")}: {prs.submitted} · {t("stats.pr.rework")}: {prs.rework_submissions} · {t("stats.pr.rejections")}: {prs.rejections}
        </p>
      </CardBody>
    </Card>
  );
}

function SuccessTable({ rows }: { rows: SuccessRow[] }) {
  const { t } = useI18n();
  if (rows.length === 0) return <p className="m-0 text-[12px] text-[var(--fg-muted)]">{t("stats.empty")}</p>;
  return (
    <table className="w-full text-[12px]">
      <thead>
        <tr className="text-left text-[var(--fg-secondary)]">
          <th>{t("stats.col.key")}</th>
          <th className="text-right">{t("stats.col.tasks")}</th>
          <th className="text-right">{t("stats.outcome.proved")}</th>
          <th className="text-right">{t("stats.outcome.disproved")}</th>
          <th className="text-right">{t("stats.outcome.unprovable")}</th>
          <th className="text-right">{t("stats.outcome.no_conclusion")}</th>
          <th className="text-right">{t("stats.col.success")}</th>
        </tr>
      </thead>
      <tbody className="font-mono">
        {rows.map((r) => (
          <tr key={r.key}>
            <td>{r.key}</td>
            <td className="text-right">{r.tasks}</td>
            <td className="text-right">{r.proved}</td>
            <td className="text-right">{r.disproved}</td>
            <td className="text-right">{r.unprovable}</td>
            <td className="text-right">{r.no_conclusion}</td>
            <td className="text-right">{formatPercent(r.success_rate)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function SuccessCard({ data }: { data: StatsPayload["outcomes"]["success"] }) {
  const { t } = useI18n();
  return (
    <Card>
      <CardHeader title={t("stats.success.title")} />
      <CardBody className="grid gap-4 md:grid-cols-2">
        <div>
          <h3 className="m-0 mb-2 text-[12px] font-semibold">{t("stats.success.byModel")}</h3>
          <SuccessTable rows={data.by_model} />
        </div>
        <div>
          <h3 className="m-0 mb-2 text-[12px] font-semibold">{t("stats.success.byAgent")}</h3>
          <SuccessTable rows={data.by_agent} />
        </div>
      </CardBody>
    </Card>
  );
}

export function UsageCard({ usage }: { usage: StatsPayload["usage"] }) {
  const { t } = useI18n();
  const tot = usage.totals;
  const pt = usage.per_task;
  return (
    <Card>
      <CardHeader title={t("stats.usage.title")} subtitle={t("stats.usage.subscriptionNote")} />
      <CardBody>
        <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
          <Stat label={t("stats.usage.totalTokens")} value={formatCompact(tot.total_tokens)} testId="stats-total-tokens" />
          <Stat label={t("stats.usage.input")} value={formatCompact(tot.input_tokens)} />
          <Stat label={t("stats.usage.output")} value={formatCompact(tot.output_tokens)} />
          <Stat label={t("stats.usage.cost")} value={formatUsd(tot.cost_usd)} />
          <Stat label={t("stats.usage.cacheHit")} value={formatCompact(tot.cache_hit_tokens)} />
          <Stat label={t("stats.usage.cacheMiss")} value={formatCompact(tot.cache_miss_tokens)} />
          <Stat label={t("stats.usage.cacheWrite30m")} value={formatCompact(tot.cache_write_30m_tokens)} />
          <Stat label={t("stats.usage.cacheWrite12h")} value={formatCompact(tot.cache_write_12h_tokens)} />
          <Stat label={t("stats.usage.runs")} value={tot.runs} />
          <Stat label={t("stats.usage.llmCalls")} value={formatCompact(tot.llm_calls)} />
          <Stat label={t("stats.usage.toolCalls")} value={formatCompact(tot.tool_calls)} />
        </div>
        <h3 className="m-0 mt-4 mb-2 text-[12px] font-semibold">{t("stats.usage.perTask", { n: pt.tasks })}</h3>
        <div className="grid grid-cols-2 gap-2 md:grid-cols-5">
          <Stat label={t("stats.usage.avgTokens")} value={pt.avg_total_tokens === null ? "–" : formatCompact(pt.avg_total_tokens)} />
          <Stat label={t("stats.usage.avgCost")} value={formatUsd(pt.avg_cost_usd)} />
          <Stat label={t("stats.usage.avgDuration")} value={pt.avg_duration_s ?? "–"} />
          <Stat label={t("stats.usage.llmCalls")} value={pt.avg_llm_calls ?? "–"} />
          <Stat label={t("stats.usage.toolCalls")} value={pt.avg_tool_calls ?? "–"} />
        </div>
        <ul className="m-0 mt-3 list-none p-0 text-[11px] text-[var(--fg-muted)]">
          {tot.runs_without_call_counts > 0 ? <li>{t("stats.usage.noCallCounts", { n: tot.runs_without_call_counts })}</li> : null}
          {tot.runs_without_tokens > 0 ? <li>{t("stats.usage.noTokens", { n: tot.runs_without_tokens })}</li> : null}
        </ul>
      </CardBody>
    </Card>
  );
}

export function TrendCard({ daily }: { daily: StatsPayload["usage"]["daily"] }) {
  const { t } = useI18n();
  const series = (pick: (d: (typeof daily)[number]) => number) => daily.map((d) => ({ label: d.day, value: pick(d) }));
  return (
    <Card>
      <CardHeader title={t("stats.trend.title")} />
      <CardBody className="grid gap-4 md:grid-cols-3">
        <TrendChart points={series((d) => d.total_tokens)} ariaLabel={t("stats.trend.tokens")} emptyLabel={t("stats.trend.empty")} format={formatCompact} />
        <TrendChart points={series((d) => d.cost_usd)} ariaLabel={t("stats.trend.cost")} emptyLabel={t("stats.trend.empty")} format={(v) => formatUsd(v)} />
        <TrendChart points={series((d) => d.runs)} ariaLabel={t("stats.trend.runs")} emptyLabel={t("stats.trend.empty")} />
      </CardBody>
    </Card>
  );
}

function BreakdownTable({ rows }: { rows: UsageRow[] }) {
  const { t } = useI18n();
  if (rows.length === 0) return <p className="m-0 text-[12px] text-[var(--fg-muted)]">{t("stats.empty")}</p>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-[12px]">
        <thead>
          <tr className="text-left text-[var(--fg-secondary)]">
            <th>{t("stats.col.key")}</th>
            <th className="text-right">{t("stats.usage.runs")}</th>
            <th className="text-right">{t("stats.usage.totalTokens")}</th>
            <th className="text-right">{t("stats.usage.input")}</th>
            <th className="text-right">{t("stats.usage.output")}</th>
            <th className="text-right">{t("stats.usage.cacheHit")}</th>
            <th className="text-right">{t("stats.usage.cacheMiss")}</th>
            <th className="text-right">{t("stats.usage.cacheWrite30m")}</th>
            <th className="text-right">{t("stats.usage.cacheWrite12h")}</th>
            <th className="text-right">{t("stats.usage.cost")}</th>
            <th className="text-right">{t("stats.usage.llmCalls")}</th>
            <th className="text-right">{t("stats.usage.toolCalls")}</th>
          </tr>
        </thead>
        <tbody className="font-mono">
          {rows.map((r) => (
            <tr key={r.key}>
              <td>{r.key}</td>
              <td className="text-right">{r.runs}</td>
              <td className="text-right">{formatCompact(r.total_tokens)}</td>
              <td className="text-right">{formatCompact(r.input_tokens)}</td>
              <td className="text-right">{formatCompact(r.output_tokens)}</td>
              <td className="text-right">{formatCompact(r.cache_hit_tokens)}</td>
              <td className="text-right">{formatCompact(r.cache_miss_tokens)}</td>
              <td className="text-right">{formatCompact(r.cache_write_30m_tokens)}</td>
              <td className="text-right">{formatCompact(r.cache_write_12h_tokens)}</td>
              <td className="text-right">{formatUsd(r.cost_usd)}</td>
              <td className="text-right">{formatCompact(r.llm_calls)}</td>
              <td className="text-right">{formatCompact(r.tool_calls)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function BreakdownCard({ breakdowns }: { breakdowns: StatsPayload["usage"]["breakdowns"] }) {
  const { t } = useI18n();
  return (
    <Card>
      <CardHeader title={t("stats.breakdown.title")} />
      <CardBody>
        <Tabs defaultValue="model">
          <TabsList>
            {USAGE_DIMENSIONS.map((d) => (
              <TabsTrigger key={d} value={d}>
                {t(`stats.dim.${d}` as MessageKey)}
              </TabsTrigger>
            ))}
          </TabsList>
          {USAGE_DIMENSIONS.map((d) => (
            <TabsContent key={d} value={d}>
              <BreakdownTable rows={breakdowns[d] ?? []} />
            </TabsContent>
          ))}
        </Tabs>
      </CardBody>
    </Card>
  );
}
```

(If `TabsList` / `TabsTrigger` / `TabsContent` in `src/components/ui/Tabs.tsx` require extra props, match their signatures as used in `features/activity/ActivityPage.tsx`.)

- [ ] **Step 8: Implement `StatsPage.tsx` and the page export**

```tsx
import { BarChart3, RefreshCw } from "lucide-react";
import { useRef, useState } from "react";
import { api } from "../../api/client";
import { useResource } from "../../api/useResource";
import { useHashRoute } from "../../app/router";
import { Button } from "../../components/ui/Button";
import { Card, CardBody } from "../../components/ui/Card";
import { Skeleton } from "../../components/ui/Skeleton";
import { useI18n } from "../../i18n/I18nContext";
import type { MessageKey } from "../../i18n/messages/en";
import { formatLocalTimestamp } from "../../utils/time";
import { BreakdownCard, OutcomesCard, ReviewPrCard, SuccessCard, TrendCard, TriageCard, UsageCard } from "./sections";
import { STATS_RANGES, browserTimeZone, buildStatsPath, parseRange } from "./statsQuery";
import type { StatsPayload, StatsRange } from "./types";

function toIso(local: string): string | null {
  if (!local) return null;
  const d = new Date(local);
  return Number.isNaN(d.getTime()) ? null : d.toISOString();
}

export function StatsPage() {
  const { t } = useI18n();
  const { searchParams, setQueryParams } = useHashRoute();
  const range = parseRange(searchParams.get("range"));
  const since = searchParams.get("since");
  const until = searchParams.get("until");
  const [tz] = useState(browserTimeZone);
  const [draftSince, setDraftSince] = useState("");
  const [draftUntil, setDraftUntil] = useState("");
  const freshRef = useRef(false);

  const ready = range !== "custom" || Boolean(since);
  const query = { range, since, until, tz };
  const res = useResource<StatsPayload>(ready ? buildStatsPath(query) : null, {
    fetcher: () => {
      const fresh = freshRef.current;
      freshRef.current = false;
      return api<StatsPayload>("GET", buildStatsPath({ ...query, fresh }));
    },
  });

  const selectRange = (r: StatsRange) =>
    setQueryParams(r === "custom" ? { range: r } : { range: r, since: null, until: null });
  const applyCustom = () => setQueryParams({ range: "custom", since: toIso(draftSince), until: toIso(draftUntil) });
  const refresh = () => {
    freshRef.current = true;
    res.reload();
  };

  const data = res.data;
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="m-0 flex items-center gap-2 text-[18px] font-semibold">
          <BarChart3 className="h-5 w-5" /> {t("stats.title")}
        </h1>
        <div className="flex flex-wrap items-center gap-2">
          {STATS_RANGES.map((r) => (
            <Button key={r} size="sm" variant={r === range ? "primary" : "secondary"} aria-pressed={r === range} onClick={() => selectRange(r)}>
              {t(`stats.range.${r}` as MessageKey)}
            </Button>
          ))}
          <Button size="sm" variant="ghost" onClick={refresh} disabled={res.isRefreshing}>
            <RefreshCw className="h-4 w-4" /> {t("stats.refresh")}
          </Button>
        </div>
      </div>

      {range === "custom" ? (
        <div className="flex flex-wrap items-end gap-2 text-[12px]">
          <label className="flex flex-col gap-1">
            {t("stats.since")}
            <input type="datetime-local" value={draftSince} onChange={(e) => setDraftSince(e.target.value)} />
          </label>
          <label className="flex flex-col gap-1">
            {t("stats.until")}
            <input type="datetime-local" value={draftUntil} onChange={(e) => setDraftUntil(e.target.value)} />
          </label>
          <Button size="sm" onClick={applyCustom} disabled={!draftSince}>
            {t("stats.apply")}
          </Button>
        </div>
      ) : null}

      {data ? (
        <p className="m-0 text-[12px] text-[var(--fg-muted)]">
          {t("stats.generatedAt", { at: formatLocalTimestamp(data.generated_at) })} {data.cached ? t("stats.cached") : null}
        </p>
      ) : null}

      {res.error ? (
        <Card>
          <CardBody>
            <p className="m-0 text-[13px] text-[var(--status-err-fg)]">
              {t("common.errorTitle")}: {res.error.detail || res.error.message}
            </p>
          </CardBody>
        </Card>
      ) : null}

      {res.initialLoading && !data ? <Skeleton className="h-64" /> : null}

      {data ? (
        <>
          <OutcomesCard data={data.outcomes} />
          <div className="grid gap-4 lg:grid-cols-2">
            <TriageCard data={data.outcomes.triage} />
            <ReviewPrCard review={data.outcomes.review} prs={data.outcomes.prs} />
          </div>
          <SuccessCard data={data.outcomes.success} />
          <UsageCard usage={data.usage} />
          <TrendCard daily={data.usage.daily} />
          <BreakdownCard breakdowns={data.usage.breakdowns} />
        </>
      ) : null}
    </div>
  );
}
```

(`ApiError` exposes `status`, `code`, `detail`; `useHashRoute()` returns `{ hash, pathname, searchParams, setQueryParams, navigate }`; `Skeleton` accepts `className`.)

Create `src/pages/Stats.tsx`:

```tsx
export { StatsPage } from "../features/stats/StatsPage";
```

- [ ] **Step 9: Wire route, nav, breadcrumb**

- `src/App.tsx`: `import { StatsPage } from "./pages/Stats";` and add `else if (pathname === "/stats") page = <StatsPage />;` after the `/activity` branch.
- `src/app/AppShell.tsx`: import `BarChart3` from `lucide-react`; append to `MONITOR_NAV` after the activity item: `{ hash: "#/stats", pathname: "/stats", labelKey: "nav.stats", icon: BarChart3 },`; in `getBreadcrumb` add `if (pathname === "/stats") return { section: t("nav.stats") };` after the activity line.
- Add a router/nav assertion to `src/app/router.test.tsx` or `src/pages/Pages.test.tsx` following their existing pattern (e.g. the nav renders a link with text "Statistics" pointing to `#/stats`).

- [ ] **Step 10: Run tests and build**

Run: `npm test && npm run build`
Expected: all Vitest suites pass; `tsc -b` and `vite build` succeed (fails on any missing zh key because `zhMessages` is typed `Record<MessageKey, string>`).

- [ ] **Step 11: Commit (inside the submodule)**

```bash
git add src/features/stats src/pages/Stats.tsx src/App.tsx src/app/AppShell.tsx src/i18n/messages src/app/router.test.tsx src/pages/Pages.test.tsx
git commit -m "feat(stats): add Statistics page"
```

---

### Task 9: Terminal Statistics view

Work inside `The-Last-Math-Competition-AutoSolver-Terminal/`. Commands: `.venv/bin/pytest` (see its README for setup).

**Files:**
- Create: `src/tlmc_terminal/ui/views/stats.py`, `src/tlmc_terminal/ui/modals/stats_range_modal.py`
- Modify: `src/tlmc_terminal/ui/shell.py` (`PRIMARY_ROUTES`, `BINDINGS`, view factory), `src/tlmc_terminal/i18n/en.py`, `src/tlmc_terminal/i18n/zh.py`
- Create: `tests/test_tui_stats.py`

**Interfaces:**
- Consumes: `GET /api/v1/stats` via `self.tlmc_app.api_client.api_json("GET", path)`.
- Produces: route `stats` (nav key `s`), `StatsView(initial_state: dict | None)`, helpers `build_stats_path(range_: str, tz: str, since: str | None = None, until: str | None = None, fresh: bool = False) -> str`, `sparkline(values: list[float]) -> str`, `local_tz_name() -> str`. View keys: `a` all, `h` 24h, `w` 7d, `m` 30d, `c` custom; global `r` refresh → `fresh=true`.

- [ ] **Step 1: Write failing tests**

Create `tests/test_tui_stats.py`:

```python
from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx

from tests.test_tui_overview_and_prs import _seed_authed_app
from tlmc_terminal.ui.views.stats import build_stats_path, sparkline

_METRICS = {"runs": 2, "input_tokens": 300, "output_tokens": 50, "total_tokens": 350, "cache_hit_tokens": 50,
            "cache_miss_tokens": 5, "cache_write_30m_tokens": 1, "cache_write_12h_tokens": 2, "cost_usd": 0.5,
            "llm_calls": 4, "tool_calls": 2, "duration_s": 600.0, "runs_without_call_counts": 1, "runs_without_tokens": 0}
_CLASSES = {"proved": 3, "disproved": 2, "unprovable": 1, "no_conclusion": 1, "in_progress": 0,
            "unprovable_by_category": {"ill_defined": 1}}
PAYLOAD = {
    "generated_at": "2026-12-29T08:00:00Z", "cached": False,
    "window": {"range": "all", "since": None, "until": None, "tz": "UTC"},
    "outcomes": {
        "problems_total": 10, "problems_attempted": 7, "problems_never_attempted": 3,
        "by_problem": _CLASSES, "by_task": _CLASSES,
        "triage": {"scored": 8, "missing": 1, "untriaged": 1, "batches": 2, "failed_batches": 0,
                   "histogram": [{"lo": i / 10, "hi": (i + 1) / 10, "count": 1} for i in range(10)]},
        "review": {"reviewed_rounds": 4, "accepted_rounds": 2, "round_pass_rate": 0.5, "reviewed_tasks": 3,
                   "accepted_tasks": 2, "task_pass_rate": 0.6667, "avg_rounds_to_accept": 1.5, "avg_rounds_all": 2.0},
        "prs": {"submitted": 3, "open": 1, "merged": 1, "closed": 1, "rework_submissions": 1, "rejections": 1,
                "problems_merged": 1},
        "success": {"by_model": [{"key": "glm-5", "tasks": 5, "proved": 3, "disproved": 1, "unprovable": 1,
                                  "no_conclusion": 0, "success_rate": 0.8}], "by_agent": []},
    },
    "usage": {
        "totals": _METRICS,
        "per_task": {"tasks": 1, "avg_total_tokens": 350.0, "avg_cost_usd": 0.5, "avg_duration_s": 600.0,
                     "avg_llm_calls": 4.0, "avg_tool_calls": 2.0},
        "breakdowns": {"model": [{"key": "glm-5", **_METRICS}], "coding_agent": [], "role": [], "provider": [],
                       "account": [], "agent_profile": []},
        "daily": [{"day": "2026-12-28", "runs": 0, "total_tokens": 0, "cache_hit_tokens": 0, "cost_usd": 0.0},
                  {"day": "2026-12-29", "runs": 2, "total_tokens": 350, "cache_hit_tokens": 50, "cost_usd": 0.5}],
    },
}


def test_helpers():
    assert build_stats_path("7d", "Asia/Shanghai") == "stats?range=7d&tz=Asia%2FShanghai"
    assert build_stats_path("custom", "UTC", since="2026-12-01T00:00:00Z", fresh=True) == (
        "stats?range=custom&since=2026-12-01T00%3A00%3A00Z&tz=UTC&fresh=true"
    )
    assert build_stats_path("all", "UTC", since="x") == "stats?range=all&tz=UTC"
    assert sparkline([0, 1, 2, 4]) == "▁▂▄█"
    assert sparkline([0, 0]) == "▁▁"
    assert sparkline([]) == ""


@pytest.mark.asyncio
async def test_stats_view_ranges_and_refresh(tmp_path: Path) -> None:
    app = _seed_authed_app(tmp_path)
    with respx.mock(assert_all_called=False) as router:
        router.get("https://10.0.0.8/api/auth/me").mock(return_value=httpx.Response(200, json={"ok": True}))
        router.get("https://10.0.0.8/healthz").mock(return_value=httpx.Response(
            200, json={"status": "ok", "service": "tlmc-autosolver-dashboard-server", "timestamp_utc": "2026-12-29T08:00:00Z"}))
        router.get("https://10.0.0.8/api/v1/status").mock(return_value=httpx.Response(
            200, json={"effective_pause": "none", "config_pause": "none", "redis_pause": "none", "dry_run": True,
                       "problems": {}, "tasks": {}, "running": []}))
        router.get("https://10.0.0.8/api/v1/quota").mock(return_value=httpx.Response(200, json={"mode": "managed", "slots": {}, "accounts": []}))
        router.get("https://10.0.0.8/api/v1/events").mock(return_value=httpx.Response(200, json={"items": [], "next_after_id": 0}))
        stats_route = router.get(url__regex=r"https://10\.0\.0\.8/api/v1/stats\?.*").mock(
            return_value=httpx.Response(200, json=PAYLOAD))

        async with app.run_test(size=(160, 50)) as pilot:
            await pilot.pause()
            await pilot.press("s")
            await pilot.pause(0.3)
            assert stats_route.called
            assert "range=all" in str(stats_route.calls.last.request.url)
            outcomes = app.screen.query_one("#stats-outcomes").render()
            assert "Proved" in str(outcomes) and "3" in str(outcomes)

            await pilot.press("w")
            await pilot.pause(0.3)
            assert "range=7d" in str(stats_route.calls.last.request.url)

            await pilot.press("r")
            await pilot.pause(0.3)
            last = str(stats_route.calls.last.request.url)
            assert "range=7d" in last and "fresh=true" in last
```

(`str(widget.render())` is the accessor existing TUI tests use for `Static` content.)

Run: `.venv/bin/pytest tests/test_tui_stats.py -v`
Expected: FAIL (`ModuleNotFoundError: tlmc_terminal.ui.views.stats`).

- [ ] **Step 2: i18n keys**

Add to `src/tlmc_terminal/i18n/en.py` (`"nav.stats"` next to `"nav.activity"`, the rest in a new `# Statistics` block):

```python
    "nav.stats": "Statistics",
    "stats.title": "Statistics",
    "stats.window": "Window: {range} · since {since} · until {until} · tz {tz} · generated {at}{cached}",
    "stats.cached": " (cached)",
    "stats.keys": "[a] all  [h] 24h  [w] 7d  [m] 30d  [c] custom  [r] refresh",
    "stats.outcomes": "Problem outcomes (full snapshot, not affected by the time range)",
    "stats.outcome.proved": "Proved",
    "stats.outcome.disproved": "Disproved",
    "stats.outcome.unprovable": "Unprovable",
    "stats.outcome.no_conclusion": "No conclusion",
    "stats.outcome.in_progress": "In progress",
    "stats.problems": "{attempted} attempted / {total} problems · {never} never attempted",
    "stats.triage": "Triage: scored {scored} · missing {missing} · not triaged {untriaged} · batches {batches} (failed {failed})",
    "stats.review": "Review: round pass {round} · task pass {task} · avg rounds to accept {to_accept} · avg rounds {all}",
    "stats.prs": "PRs: submitted {submitted} · open {open} · merged {merged} · closed {closed} · rework {rework} · rejections {rejections}",
    "stats.usage": "Usage: total {total} (in {input} / out {output}) · cache hit {hit} miss {miss} w30m {w30} w12h {w12} · cost ${cost} · runs {runs} · LLM calls {llm} · tool calls {tools}",
    "stats.perTask": "Per task ({n}): tokens {tokens} · cost ${cost} · duration {dur}s · LLM {llm} · tools {tools}",
    "stats.footnote": "{nocalls} runs without call counts · {notokens} runs without token usage",
    "stats.daily": "Daily  tokens {tokens}  cost {cost}  runs {runs}",
    "stats.successModel": "Prover success by model",
    "stats.successAgent": "Prover success by agent",
    "stats.dim.model": "Model",
    "stats.dim.coding_agent": "Agent",
    "stats.dim.role": "Role",
    "stats.dim.provider": "Provider",
    "stats.dim.account": "Account",
    "stats.dim.agent_profile": "Profile",
    "stats.custom.title": "Custom range (ISO-8601)",
    "stats.custom.since": "Since",
    "stats.custom.until": "Until (optional)",
    "stats.custom.apply": "Apply",
```

and to `zh.py` the same keys: `"nav.stats": "统计"`, `"stats.title": "统计"`, `"stats.window": "时间窗口：{range} · 起 {since} · 止 {until} · 时区 {tz} · 生成于 {at}{cached}"`, `"stats.cached": "（缓存）"`, `"stats.keys": "[a] 全部  [h] 24h  [w] 7 天  [m] 30 天  [c] 自定义  [r] 刷新"`, `"stats.outcomes": "命题结果（全量快照，不受时间筛选影响）"`, `"stats.outcome.proved": "证明"`, `"stats.outcome.disproved": "证否"`, `"stats.outcome.unprovable": "无法证明证否"`, `"stats.outcome.no_conclusion": "未得出结论"`, `"stats.outcome.in_progress": "进行中"`, `"stats.problems": "共 {total} 个命题，已尝试 {attempted} 个，未尝试 {never} 个"`, `"stats.triage": "Triage：已打分 {scored} · 打分缺失 {missing} · 未 triage {untriaged} · 批次 {batches}（失败 {failed}）"`, `"stats.review": "评审：按轮次通过率 {round} · 按 task 通过率 {task} · 通过平均轮次 {to_accept} · 平均轮次 {all}"`, `"stats.prs": "PR：已提交 {submitted} · 进行中 {open} · 已合并 {merged} · 已关闭 {closed} · rework {rework} · 被拒 {rejections}"`, `"stats.usage": "用量：总 token {total}（输入 {input} / 输出 {output}）· 缓存命中 {hit} 未命中 {miss} 写入30m {w30} 写入12h {w12} · 费用 ${cost} · 运行 {runs} · LLM 调用 {llm} · 工具调用 {tools}"`, `"stats.perTask": "每个 task（{n} 个）：token {tokens} · 费用 ${cost} · 耗时 {dur}s · LLM {llm} · 工具 {tools}"`, `"stats.footnote": "{nocalls} 次运行无调用计数 · {notokens} 次运行无 token 用量"`, `"stats.daily": "按天  token {tokens}  费用 {cost}  运行 {runs}"`, `"stats.successModel": "按模型的 prover 成功率"`, `"stats.successAgent": "按 agent 的 prover 成功率"`, `"stats.dim.model": "模型"`, `"stats.dim.coding_agent": "Agent"`, `"stats.dim.role": "角色"`, `"stats.dim.provider": "Provider"`, `"stats.dim.account": "账号"`, `"stats.dim.agent_profile": "Profile"`, `"stats.custom.title": "自定义区间（ISO-8601）"`, `"stats.custom.since": "开始"`, `"stats.custom.until": "结束（可选）"`, `"stats.custom.apply": "应用"`.

(`Translator.t` uses `str.format`, so literal `$` is fine and placeholders use `{name}`.)

- [ ] **Step 3: Implement the custom-range modal**

Create `src/tlmc_terminal/ui/modals/stats_range_modal.py`:

```python
"""Modal collecting an ISO-8601 custom range for the Statistics view."""

from __future__ import annotations

from datetime import datetime

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Static


def _valid_iso(raw: str) -> bool:
    try:
        datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


class StatsRangeModal(ModalScreen[tuple[str, str | None] | None]):
    def __init__(self, translator) -> None:
        super().__init__()
        self._tr = translator

    def compose(self) -> ComposeResult:
        with Vertical(classes="card"):
            yield Static(self._tr.t("stats.custom.title"), classes="section-title")
            yield Input(placeholder=self._tr.t("stats.custom.since"), id="stats-since")
            yield Input(placeholder=self._tr.t("stats.custom.until"), id="stats-until")
            with Horizontal(classes="row gap-1"):
                yield Button(self._tr.t("stats.custom.apply"), id="stats-apply", variant="primary")
                yield Button(self._tr.t("common.cancel"), id="stats-cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "stats-cancel":
            self.dismiss(None)
            return
        since = self.query_one("#stats-since", Input).value.strip()
        until = self.query_one("#stats-until", Input).value.strip() or None
        if not since or not _valid_iso(since) or (until is not None and not _valid_iso(until)):
            self.app.notify("Invalid ISO-8601 datetime", severity="error")
            return
        self.dismiss((since, until))
```

(`common.cancel` already exists in both Terminal catalogs.)

- [ ] **Step 4: Implement the view**

Create `src/tlmc_terminal/ui/views/stats.py`:

```python
"""StatsView: problem outcome snapshot and AI usage statistics."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.widgets import DataTable, Static, TabbedContent, TabPane

from tlmc_terminal.api.client import ApiError
from tlmc_terminal.ui.modals.stats_range_modal import StatsRangeModal
from tlmc_terminal.utils.formatting import format_compact_tokens

if TYPE_CHECKING:
    from tlmc_terminal.ui.app import TlmcTerminalApp

RANGES = ("all", "24h", "7d", "30d", "custom")
DIMENSIONS = ("model", "coding_agent", "role", "provider", "account", "agent_profile")
OUTCOMES = ("proved", "disproved", "unprovable", "no_conclusion", "in_progress")
_SPARK = "▁▂▃▄▅▆▇█"


def build_stats_path(range_: str, tz: str, since: str | None = None, until: str | None = None, fresh: bool = False) -> str:
    params: list[tuple[str, str]] = [("range", range_)]
    if range_ == "custom":
        if since:
            params.append(("since", since))
        if until:
            params.append(("until", until))
    params.append(("tz", tz))
    if fresh:
        params.append(("fresh", "true"))
    return "stats?" + urlencode(params)


def sparkline(values: list[float]) -> str:
    if not values:
        return ""
    top = max(values)
    if top <= 0:
        return _SPARK[0] * len(values)
    return "".join(_SPARK[min(len(_SPARK) - 1, int(v / top * (len(_SPARK) - 1)))] for v in values)


def local_tz_name() -> str:
    env = os.environ.get("TZ", "")
    if "/" in env:
        return env.lstrip(":")
    try:
        target = os.path.realpath("/etc/localtime")
    except OSError:
        return "UTC"
    return target.split("zoneinfo/", 1)[1] if "zoneinfo/" in target else "UTC"


def _pct(v: float | None) -> str:
    return "-" if v is None else f"{v * 100:.1f}%"


def _num(v: Any) -> str:
    return "-" if v is None else str(v)


class StatsView(Vertical):
    BINDINGS = [
        Binding("a", "set_range('all')", "All"),
        Binding("h", "set_range('24h')", "24h"),
        Binding("w", "set_range('7d')", "7d"),
        Binding("m", "set_range('30d')", "30d"),
        Binding("c", "custom_range", "Custom"),
    ]

    def __init__(self, initial_state: dict | None = None) -> None:
        super().__init__(id="stats-view")
        st = initial_state or {}
        self._range = st.get("range") if st.get("range") in RANGES else "all"
        self._since: str | None = st.get("since")
        self._until: str | None = st.get("until")
        self._tz = local_tz_name()

    @property
    def tlmc_app(self) -> TlmcTerminalApp:
        return self.app  # type: ignore[return-value]

    def compose(self) -> ComposeResult:
        tr = self.tlmc_app.translator
        yield Static(tr.t("stats.title"), classes="section-title")
        yield Static(tr.t("stats.keys"), id="stats-keys")
        yield Static("", id="stats-window")
        with VerticalScroll():
            yield Static("", id="stats-outcomes")
            yield Static("", id="stats-triage")
            yield Static("", id="stats-review")
            yield Static(tr.t("stats.successModel"), classes="section-title")
            yield DataTable(id="stats-success-model")
            yield Static(tr.t("stats.successAgent"), classes="section-title")
            yield DataTable(id="stats-success-agent")
            yield Static("", id="stats-usage")
            yield Static("", id="stats-daily")
            with TabbedContent(id="stats-dims"):
                for dim in DIMENSIONS:
                    with TabPane(tr.t(f"stats.dim.{dim}"), id=f"stats-dim-{dim}"):
                        yield DataTable(id=f"stats-table-{dim}")

    def on_mount(self) -> None:
        for tid in ("#stats-success-model", "#stats-success-agent"):
            self.query_one(tid, DataTable).add_columns("key", "tasks", "proved", "disproved", "unprovable", "no_conclusion", "success")
        for dim in DIMENSIONS:
            self.query_one(f"#stats-table-{dim}", DataTable).add_columns(
                dim, "runs", "total", "input", "output", "cache_hit", "cache_miss", "cw30m", "cw12h", "cost_usd", "llm", "tools"
            )
        # Focus inside the view so its a/h/w/m/c bindings receive key presses (bindings bubble from focus).
        self.query_one("#stats-success-model", DataTable).focus()
        self._load(fresh=False)

    # Shell's global `r` calls refresh_data(): always bypass the server cache.
    def refresh_data(self) -> None:
        self._load(fresh=True)

    def action_set_range(self, range_: str) -> None:
        self._range = range_
        self._since = self._until = None
        self._load(fresh=False)

    def action_custom_range(self) -> None:
        def _done(result: tuple[str, str | None] | None) -> None:
            if result is None:
                return
            self._range, (self._since, self._until) = "custom", result
            self._load(fresh=False)

        self.app.push_screen(StatsRangeModal(self.tlmc_app.translator), _done)

    @work(exclusive=True)
    async def _load(self, fresh: bool) -> None:
        client = self.tlmc_app.api_client
        if client is None:
            return
        path = build_stats_path(self._range, self._tz, self._since, self._until, fresh)
        try:
            payload = await client.api_json("GET", path)
        except ApiError as exc:
            self.app.notify(f"Statistics: {exc.code}: {exc.detail}", severity="error")
            return
        self._render(payload)

    def _render(self, p: dict[str, Any]) -> None:
        tr = self.tlmc_app.translator
        w, o, u = p["window"], p["outcomes"], p["usage"]
        self.query_one("#stats-window", Static).update(tr.t(
            "stats.window", range=w["range"], since=w["since"] or "-", until=w["until"] or "-", tz=w["tz"],
            at=p["generated_at"], cached=tr.t("stats.cached") if p.get("cached") else ""))
        bp = o["by_problem"]
        lines = [tr.t("stats.outcomes")]
        lines += [f"  {tr.t(f'stats.outcome.{k}'):<16} {bp[k]:>6}   (tasks {o['by_task'][k]})" for k in OUTCOMES]
        lines.append("  " + ", ".join(f"{k}={v}" for k, v in bp["unprovable_by_category"].items() if v))
        lines.append("  " + tr.t("stats.problems", attempted=o["problems_attempted"], total=o["problems_total"],
                                 never=o["problems_never_attempted"]))
        self.query_one("#stats-outcomes", Static).update("\n".join(lines))
        tri = o["triage"]
        self.query_one("#stats-triage", Static).update(
            tr.t("stats.triage", scored=tri["scored"], missing=tri["missing"], untriaged=tri["untriaged"],
                 batches=tri["batches"], failed=tri["failed_batches"])
            + "\n  " + sparkline([b["count"] for b in tri["histogram"]]) + "  (0.0 → 1.0)")
        rv, prs = o["review"], o["prs"]
        self.query_one("#stats-review", Static).update(
            tr.t("stats.review", round=_pct(rv["round_pass_rate"]), task=_pct(rv["task_pass_rate"]),
                 to_accept=_num(rv["avg_rounds_to_accept"]), all=_num(rv["avg_rounds_all"]))
            + "\n" + tr.t("stats.prs", submitted=prs["submitted"], open=prs["open"], merged=prs["merged"],
                          closed=prs["closed"], rework=prs["rework_submissions"], rejections=prs["rejections"]))
        for tid, rows in (("#stats-success-model", o["success"]["by_model"]), ("#stats-success-agent", o["success"]["by_agent"])):
            table = self.query_one(tid, DataTable)
            table.clear()
            for r in rows:
                table.add_row(r["key"], str(r["tasks"]), str(r["proved"]), str(r["disproved"]), str(r["unprovable"]),
                              str(r["no_conclusion"]), _pct(r["success_rate"]))
        t, pt = u["totals"], u["per_task"]
        self.query_one("#stats-usage", Static).update(
            tr.t("stats.usage", total=format_compact_tokens(t["total_tokens"]), input=format_compact_tokens(t["input_tokens"]),
                 output=format_compact_tokens(t["output_tokens"]), hit=format_compact_tokens(t["cache_hit_tokens"]),
                 miss=format_compact_tokens(t["cache_miss_tokens"]), w30=format_compact_tokens(t["cache_write_30m_tokens"]),
                 w12=format_compact_tokens(t["cache_write_12h_tokens"]), cost=f"{t['cost_usd']:.4f}", runs=t["runs"],
                 llm=t["llm_calls"], tools=t["tool_calls"])
            + "\n" + tr.t("stats.perTask", n=pt["tasks"], tokens=_num(pt["avg_total_tokens"]), cost=_num(pt["avg_cost_usd"]),
                          dur=_num(pt["avg_duration_s"]), llm=_num(pt["avg_llm_calls"]), tools=_num(pt["avg_tool_calls"]))
            + "\n" + tr.t("stats.footnote", nocalls=t["runs_without_call_counts"], notokens=t["runs_without_tokens"]))
        daily = u["daily"]
        self.query_one("#stats-daily", Static).update(tr.t(
            "stats.daily", tokens=sparkline([d["total_tokens"] for d in daily]),
            cost=sparkline([d["cost_usd"] for d in daily]), runs=sparkline([d["runs"] for d in daily])))
        for dim in DIMENSIONS:
            table = self.query_one(f"#stats-table-{dim}", DataTable)
            table.clear()
            for r in u["breakdowns"].get(dim, []):
                table.add_row(r["key"], str(r["runs"]), format_compact_tokens(r["total_tokens"]),
                              format_compact_tokens(r["input_tokens"]), format_compact_tokens(r["output_tokens"]),
                              format_compact_tokens(r["cache_hit_tokens"]), format_compact_tokens(r["cache_miss_tokens"]),
                              format_compact_tokens(r["cache_write_30m_tokens"]), format_compact_tokens(r["cache_write_12h_tokens"]),
                              f"{r['cost_usd']:.4f}", str(r["llm_calls"]), str(r["tool_calls"]))
```

- [ ] **Step 5: Register the route**

In `src/tlmc_terminal/ui/shell.py`:
- `PRIMARY_ROUTES`: add `("s", "stats", "nav.stats", "monitor"),` after the activity tuple.
- `BINDINGS`: add `("s", "nav('stats')", "Statistics"),` after the activity binding.
- View factory (after the `activity` branch near line 408):

```python
        if route == "stats":
            from tlmc_terminal.ui.views.stats import StatsView

            return StatsView(initial_state=params)
```

- If the help sheet (`ui/modals/help_sheet.py`) hard-codes the nav keys, add `s → Statistics` there too (`grep -n "activity" src/tlmc_terminal/ui/modals/help_sheet.py`).

- [ ] **Step 6: Run the Terminal suite**

Run: `.venv/bin/pytest -q`
Expected: PASS (including existing shell tests that iterate `PRIMARY_ROUTES`; if one asserts the exact route count, bump it by one).

- [ ] **Step 7: Commit (inside the submodule)**

```bash
git add src/tlmc_terminal/ui/views/stats.py src/tlmc_terminal/ui/modals/stats_range_modal.py src/tlmc_terminal/ui/shell.py src/tlmc_terminal/i18n tests/test_tui_stats.py
git commit -m "feat(tui): add Statistics view"
```

---

### Task 10: Parent repository rollout

**Files:**
- Modify: submodule pointers (`The-Last-Math-Competition-AutoSolver-Dashboard-Server`, `-Dashboard-Server-Frontend`, `-Terminal`)
- Modify: `docs/design/2026-12-29-statistics-page-design.md` / `.zh-CN.md` (status → "Implemented (Current)"), `docs/design/README.md` / `README.zh-CN.md` (status column), `docs/design/2026-12-27-dashboard-mcp-server-design*.md` (append a one-line note that the catalog grew to 77 tools with `stats`)

- [ ] **Step 1: Verify each repository is green**

Run (AutoSolver root): `.venv/bin/ruff check src tests && .venv/bin/pytest -q`
Run (Dashboard-Server): `python manage.py test dashboard`
Run (Frontend): `npm test && npm run build`
Run (Terminal): `.venv/bin/pytest -q`
Expected: all pass.

- [ ] **Step 2: Secret / IP hygiene check**

Run: `git diff origin/main --stat && git diff origin/main | grep -nE "/Users/|/home/[a-z]|[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}" || true`
Expected: only existing test fixture IPs (`10.0.0.x`), no home paths.

- [ ] **Step 3: Update spec status and bump submodules**

Edit the status lines, then:

```bash
git add The-Last-Math-Competition-AutoSolver-Dashboard-Server The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend The-Last-Math-Competition-AutoSolver-Terminal docs/design
git commit -m "chore(submodules): bump Dashboard, Frontend, and Terminal for statistics page"
```

- [ ] **Step 4: Deployment note (operator, not automated)**

On the server: `tlmc db upgrade` (runs `0009` backfill), then `supervisorctl -c docker/supervisord.conf restart tlmc:*` (restarts `control` and `archiver` so the new action and counting take effect; running workers are not killed), then redeploy Dashboard-Server and the Frontend build. Push to remotes only when the user asks.
