"""Decouple CodingAgent from AccountProvider and record agent_profile / thinking_effort.

Revision ID: 0005
Revises: 0004
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

SCHEMA = "tlmc"


def _schema(bind) -> str | None:
    return SCHEMA if bind.dialect.name == "postgresql" else None


def _cols(bind, table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(bind).get_columns(table, schema=_schema(bind))}


def _is_postgres(bind) -> bool:
    return bind.dialect.name == "postgresql"


def upgrade() -> None:
    bind = op.get_bind()
    if "provider" not in _cols(bind, "accounts"):
        # Fresh DB already materialized with the 0008+ ORM metadata by 0001_initial.
        return

    if _is_postgres(bind):
        op.alter_column("accounts", "provider", type_=sa.String(32), schema=SCHEMA)
        op.alter_column("quota_snapshots", "provider", type_=sa.String(32), schema=SCHEMA)
        op.alter_column("tasks", "prover_provider", type_=sa.String(32), schema=SCHEMA)
        op.alter_column("tasks", "prover_model", type_=sa.String(128), schema=SCHEMA)
        op.alter_column("rounds", "reviewer_provider", type_=sa.String(32), schema=SCHEMA)
        op.alter_column("rounds", "reviewer_model", type_=sa.String(128), schema=SCHEMA)

    task_cols = _cols(bind, "tasks")
    if "prover_agent_profile" not in task_cols:
        op.add_column("tasks", sa.Column("prover_agent_profile", sa.String(64), nullable=True), schema=SCHEMA)
    if "prover_coding_agent" not in task_cols:
        op.add_column("tasks", sa.Column("prover_coding_agent", sa.String(16), nullable=True), schema=SCHEMA)
    if "prover_thinking_effort" not in task_cols:
        op.add_column("tasks", sa.Column("prover_thinking_effort", sa.String(24), nullable=True), schema=SCHEMA)

    round_cols = _cols(bind, "rounds")
    if "reviewer_agent_profile" not in round_cols:
        op.add_column("rounds", sa.Column("reviewer_agent_profile", sa.String(64), nullable=True), schema=SCHEMA)
    if "reviewer_coding_agent" not in round_cols:
        op.add_column("rounds", sa.Column("reviewer_coding_agent", sa.String(16), nullable=True), schema=SCHEMA)
    if "reviewer_thinking_effort" not in round_cols:
        op.add_column("rounds", sa.Column("reviewer_thinking_effort", sa.String(24), nullable=True), schema=SCHEMA)

    run_cols = _cols(bind, "agent_runs")
    if "account_provider" not in run_cols:
        op.add_column("agent_runs", sa.Column("account_provider", sa.String(32), nullable=True), schema=SCHEMA)
    if "agent_profile" not in run_cols:
        op.add_column("agent_runs", sa.Column("agent_profile", sa.String(64), nullable=True), schema=SCHEMA)
    if "model" not in run_cols:
        op.add_column("agent_runs", sa.Column("model", sa.String(128), nullable=True), schema=SCHEMA)
    if "thinking_effort" not in run_cols:
        op.add_column("agent_runs", sa.Column("thinking_effort", sa.String(24), nullable=True), schema=SCHEMA)

    # Backfill coding_agent columns before remapping provider values
    op.execute(
        sa.text(
            f"UPDATE {SCHEMA}.tasks SET prover_coding_agent = prover_provider "
            "WHERE prover_coding_agent IS NULL "
            "AND prover_provider IN ('zcode','agy','codex','opencode','mcode','claudecode')"
        )
    )
    op.execute(
        sa.text(
            f"UPDATE {SCHEMA}.rounds SET reviewer_coding_agent = reviewer_provider "
            "WHERE reviewer_coding_agent IS NULL "
            "AND reviewer_provider IN ('zcode','agy','codex','opencode','mcode','claudecode')"
        )
    )

    if _is_postgres(bind):
        # Disable legacy codex/claudecode API-key accounts before renaming provider
        op.execute(
            sa.text(
                f"UPDATE {SCHEMA}.accounts "
                "SET status = 'disabled', "
                "status_reason = 'api_key mode unsupported for subscription-only agent' "
                "WHERE provider IN ('codex', 'claudecode') "
                "AND COALESCE(metadata_json->>'auth_mode', '') IN ('apikey', 'api_key')"
            )
        )
        # Disable legacy opencode OAuth-only accounts; migrate opencode api_key to openai_compat
        op.execute(
            sa.text(
                f"UPDATE {SCHEMA}.accounts "
                "SET status = 'disabled', "
                "status_reason = 'legacy opencode oauth account requires re-onboarding under explicit upstream provider' "
                "WHERE provider = 'opencode' "
                "AND COALESCE(metadata_json->>'auth_mode', '') NOT IN ('apikey', 'api_key')"
            )
        )

    for old_prov, new_prov in (
        ("zcode", "zai"),
        ("mcode", "minimax"),
        ("codex", "codex_sub"),
        ("claudecode", "claude_sub"),
        ("opencode", "openai_compat"),
    ):
        op.execute(
            sa.text(f"UPDATE {SCHEMA}.accounts SET provider = :new WHERE provider = :old").bindparams(
                old=old_prov, new=new_prov
            )
        )
        op.execute(
            sa.text(f"UPDATE {SCHEMA}.tasks SET prover_provider = :new WHERE prover_provider = :old").bindparams(
                old=old_prov, new=new_prov
            )
        )
        op.execute(
            sa.text(f"UPDATE {SCHEMA}.rounds SET reviewer_provider = :new WHERE reviewer_provider = :old").bindparams(
                old=old_prov, new=new_prov
            )
        )
        op.execute(
            sa.text(f"UPDATE {SCHEMA}.quota_snapshots SET provider = :new WHERE provider = :old").bindparams(
                old=old_prov, new=new_prov
            )
        )


def downgrade() -> None:
    bind = op.get_bind()
    for table, cols in (
        ("agent_runs", ("thinking_effort", "model", "agent_profile", "account_provider")),
        ("rounds", ("reviewer_thinking_effort", "reviewer_coding_agent", "reviewer_agent_profile")),
        ("tasks", ("prover_thinking_effort", "prover_coding_agent", "prover_agent_profile")),
    ):
        existing = _cols(bind, table)
        for col in cols:
            if col in existing:
                op.drop_column(table, col, schema=SCHEMA)
