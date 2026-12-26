"""Add PR rework tracking, submission attempts, and config revisions.

Revision ID: 0003
Revises: 0002
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003"
down_revision = "0002"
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
    insp = sa.inspect(bind)

    if "rework_max_submissions" not in _cols(bind, "problems"):
        op.add_column("problems", sa.Column("rework_max_submissions", sa.Integer(), nullable=True), schema=schema)

    task_cols = _cols(bind, "tasks")
    if "rework_of_submission_id" not in task_cols:
        op.add_column("tasks", sa.Column("rework_of_submission_id", sa.Integer(), nullable=True), schema=schema)
    if "rework_context" not in task_cols:
        op.add_column("tasks", sa.Column("rework_context", sa.Text(), nullable=True), schema=schema)

    sub_cols = _cols(bind, "submissions")
    if "attempt_no" not in sub_cols:
        op.add_column(
            "submissions",
            sa.Column("attempt_no", sa.Integer(), nullable=False, server_default="1"),
            schema=schema,
        )
    if "rework_of_submission_id" not in sub_cols:
        op.add_column("submissions", sa.Column("rework_of_submission_id", sa.Integer(), nullable=True), schema=schema)

    if not insp.has_table("rejections", schema=schema):
        op.create_table(
            "rejections",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("submission_id", sa.Integer(), nullable=False, unique=True),
            sa.Column("problem_id", sa.String(11), nullable=False),
            sa.Column("kind", sa.String(24), nullable=False),
            sa.Column("raw", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("category", sa.String(32), nullable=True),
            sa.Column("summary", sa.Text(), nullable=True),
            sa.Column("action_items", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
            sa.Column("detected_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["submission_id"], [f"{SCHEMA}.submissions.id"]),
            sa.ForeignKeyConstraint(["problem_id"], [f"{SCHEMA}.problems.id"]),
            schema=SCHEMA,
        )
        op.create_index("ix_tlmc_rejections_problem_id", "rejections", ["problem_id"], schema=SCHEMA)
        op.create_index("ix_tlmc_rejections_status", "rejections", ["status"], schema=SCHEMA)

    if not insp.has_table("config_revisions", schema=schema):
        op.create_table(
            "config_revisions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("ts", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("actor", sa.String(64), nullable=False),
            sa.Column("diff", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("snapshot", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
            schema=SCHEMA,
        )


def downgrade() -> None:
    op.drop_table("config_revisions", schema=SCHEMA)
    op.drop_table("rejections", schema=SCHEMA)
    op.drop_column("submissions", "rework_of_submission_id", schema=SCHEMA)
    op.drop_column("submissions", "attempt_no", schema=SCHEMA)
    op.drop_column("tasks", "rework_context", schema=SCHEMA)
    op.drop_column("tasks", "rework_of_submission_id", schema=SCHEMA)
    op.drop_column("problems", "rework_max_submissions", schema=SCHEMA)
