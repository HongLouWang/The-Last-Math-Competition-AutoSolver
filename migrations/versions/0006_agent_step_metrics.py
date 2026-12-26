"""Add duration_ms and per-step token usage columns to agent_steps.

Revision ID: 0006
Revises: 0005
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

SCHEMA = "tlmc"

_NEW_COLS = (
    ("duration_ms", sa.Integer()),
    ("input_tokens", sa.BigInteger()),
    ("output_tokens", sa.BigInteger()),
    ("cache_hit_tokens", sa.BigInteger()),
    ("cache_miss_tokens", sa.BigInteger()),
)


def _schema(bind) -> str | None:
    return SCHEMA if bind.dialect.name == "postgresql" else None


def _cols(bind, table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(bind).get_columns(table, schema=_schema(bind))}


def upgrade() -> None:
    bind = op.get_bind()
    schema = _schema(bind)
    existing = _cols(bind, "agent_steps")
    for name, col_type in _NEW_COLS:
        if name not in existing:
            op.add_column("agent_steps", sa.Column(name, col_type, nullable=True), schema=schema)


def downgrade() -> None:
    bind = op.get_bind()
    existing = _cols(bind, "agent_steps")
    for name, _ in reversed(_NEW_COLS):
        if name in existing:
            op.drop_column("agent_steps", name, schema=SCHEMA)
