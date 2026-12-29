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
    pending_sql = f"SELECT id FROM {runs_t} WHERE archived = :t AND llm_calls IS NULL AND tool_calls IS NULL"
    pending = {row[0] for row in bind.execute(sa.text(pending_sql), {"t": True})}
    if not pending:
        return 0
    # Only stream steps of pending runs, ordered so each run's steps form one contiguous group.
    stream = sa.text(
        f"SELECT agent_run_id, kind, substr(content, 1, 7) AS head, "
        f"CASE WHEN input_tokens IS NOT NULL OR output_tokens IS NOT NULL THEN 1 ELSE 0 END AS has_usage "
        f"FROM {steps_t} WHERE agent_run_id IN ({pending_sql}) ORDER BY agent_run_id, step_idx"
    ).execution_options(stream_results=True, yield_per=2000)
    updates: list[dict] = []
    seen: set[int] = set()
    for run_id, grp in groupby(bind.execute(stream, {"t": True}), key=lambda r: r[0]):
        if run_id not in pending:
            continue
        items = [(r[1], r[2], int(r[3])) for r in grp]
        usage_steps = sum(u for _, _, u in items)
        llm = usage_steps if usage_steps else count_assistant_blocks((k, h) for k, h, _ in items)
        tools = sum(1 for k, _, _ in items if k == "tool_call")
        updates.append({"id": run_id, "llm": llm, "tools": tools})
        seen.add(run_id)
    for run_id in sorted(pending - seen):
        # Archived but no steps: tool calls are a real zero, LLM calls are unknown.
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
