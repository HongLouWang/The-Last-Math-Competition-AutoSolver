"""Add cache_hit_tokens and cache_miss_tokens to agent_runs.

Revision ID: 0004
Revises: 0003
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

SCHEMA = "tlmc"


def _schema(bind) -> str | None:
    return SCHEMA if bind.dialect.name == "postgresql" else None


def _cols(bind, table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(bind).get_columns(table, schema=_schema(bind))}


def upgrade() -> None:
    bind = op.get_bind()
    schema = _schema(bind)
    run_cols = _cols(bind, "agent_runs")
    if "cache_hit_tokens" not in run_cols:
        op.add_column("agent_runs", sa.Column("cache_hit_tokens", sa.BigInteger(), nullable=True), schema=schema)
    if "cache_miss_tokens" not in run_cols:
        op.add_column("agent_runs", sa.Column("cache_miss_tokens", sa.BigInteger(), nullable=True), schema=schema)


def downgrade() -> None:
    bind = op.get_bind()
    run_cols = _cols(bind, "agent_runs")
    if "cache_miss_tokens" in run_cols:
        op.drop_column("agent_runs", "cache_miss_tokens", schema=SCHEMA)
    if "cache_hit_tokens" in run_cols:
        op.drop_column("agent_runs", "cache_hit_tokens", schema=SCHEMA)
