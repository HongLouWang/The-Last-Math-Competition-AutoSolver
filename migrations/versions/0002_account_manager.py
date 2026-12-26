"""Add accounts table and per-account tracking columns.

Revision ID: 0002
Revises: 0001
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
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
    if insp.has_table("accounts", schema=schema) and "provider_id" in _cols(bind, "accounts"):
        # Fresh DB already materialized with the 0008+ ORM metadata by 0001_initial.
        return
    if not insp.has_table("accounts", schema=schema):
        op.create_table(
            "accounts",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
            sa.Column("name", sa.String(64), nullable=False, unique=True),
            sa.Column("provider", sa.String(16), nullable=False),
            sa.Column("subject", sa.String(128), nullable=True),
            sa.Column("roles", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column("priority", sa.Integer(), nullable=False, server_default="100"),
            sa.Column("status", sa.String(24), nullable=False, server_default="active"),
            sa.Column("status_reason", sa.Text(), nullable=True),
            sa.Column("cooldown_until", sa.DateTime(timezone=True), nullable=True),
            sa.Column("consecutive_rate_limits", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("max_concurrent", sa.Integer(), nullable=False, server_default="2"),
            sa.Column("weekly_min", sa.Float(), nullable=True),
            sa.Column("five_hour_min", sa.Float(), nullable=True),
            sa.Column("daily_token_limit", sa.BigInteger(), nullable=True),
            sa.Column("weekly_token_limit", sa.BigInteger(), nullable=True),
            sa.Column("daily_request_limit", sa.Integer(), nullable=True),
            sa.Column("encrypted_credentials", sa.Text(), nullable=False),
            sa.Column("credentials_sha256", sa.String(64), nullable=False),
            sa.Column("credentials_version", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_refreshed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_quota_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("metadata_json", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            schema=SCHEMA,
        )
        op.create_index("ix_tlmc_accounts_name", "accounts", ["name"], unique=True, schema=SCHEMA)
        op.create_index("ix_tlmc_accounts_provider", "accounts", ["provider"], schema=SCHEMA)
        op.create_index("ix_tlmc_accounts_status", "accounts", ["status"], schema=SCHEMA)

    task_cols = _cols(bind, "tasks")
    for col_name, col_type in (
        ("prover_account_id", postgresql.UUID(as_uuid=True)),
        ("prover_provider", sa.String(16)),
        ("prover_model", sa.String(64)),
        ("prover_session_id", sa.String(64)),
    ):
        if col_name not in task_cols:
            op.add_column("tasks", sa.Column(col_name, col_type, nullable=True), schema=SCHEMA)
            if col_name == "prover_account_id":
                op.create_foreign_key("fk_tasks_prover_account", "tasks", "accounts", ["prover_account_id"], ["id"],
                                      source_schema=SCHEMA, referent_schema=SCHEMA)
                op.create_index("ix_tlmc_tasks_prover_account_id", "tasks", ["prover_account_id"], schema=SCHEMA)

    round_cols = _cols(bind, "rounds")
    for col_name, col_type in (
        ("reviewer_account_id", postgresql.UUID(as_uuid=True)),
        ("reviewer_provider", sa.String(16)),
        ("reviewer_model", sa.String(64)),
        ("reviewer_session_id", sa.String(64)),
    ):
        if col_name not in round_cols:
            op.add_column("rounds", sa.Column(col_name, col_type, nullable=True), schema=SCHEMA)
            if col_name == "reviewer_account_id":
                op.create_foreign_key("fk_rounds_reviewer_account", "rounds", "accounts", ["reviewer_account_id"],
                                      ["id"], source_schema=SCHEMA, referent_schema=SCHEMA)

    for tbl, idx in (("agent_runs", True), ("quota_snapshots", True), ("submissions", False)):
        if "account_id" not in _cols(bind, tbl):
            op.add_column(tbl, sa.Column("account_id", postgresql.UUID(as_uuid=True), nullable=True), schema=SCHEMA)
            op.create_foreign_key(f"fk_{tbl}_account", tbl, "accounts", ["account_id"], ["id"],
                                  source_schema=SCHEMA, referent_schema=SCHEMA)
            if idx:
                op.create_index(f"ix_tlmc_{tbl}_account_id", tbl, ["account_id"], schema=SCHEMA)


def downgrade() -> None:
    for tbl in ("submissions", "quota_snapshots", "agent_runs"):
        op.drop_column(tbl, "account_id", schema=SCHEMA)
    for col in ("reviewer_session_id", "reviewer_model", "reviewer_provider", "reviewer_account_id"):
        op.drop_column("rounds", col, schema=SCHEMA)
    for col in ("prover_session_id", "prover_model", "prover_provider", "prover_account_id"):
        op.drop_column("tasks", col, schema=SCHEMA)
    op.drop_table("accounts", schema=SCHEMA)
