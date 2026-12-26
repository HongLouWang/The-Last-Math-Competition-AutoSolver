"""Widen agent_runs.failure_code from VARCHAR(16) to VARCHAR(64).

Revision ID: 0007
Revises: 0006
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

SCHEMA = "tlmc"


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    op.alter_column(
        "agent_runs",
        "failure_code",
        existing_type=sa.String(16),
        type_=sa.String(64),
        existing_nullable=True,
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            f"UPDATE {SCHEMA}.agent_runs "
            "SET failure_code = LEFT(failure_code, 16) "
            "WHERE failure_code IS NOT NULL AND LENGTH(failure_code) > 16"
        )
    )
    op.alter_column(
        "agent_runs",
        "failure_code",
        existing_type=sa.String(64),
        type_=sa.String(16),
        existing_nullable=True,
        schema=SCHEMA,
    )
