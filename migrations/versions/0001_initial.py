"""Initial schema.

Revision ID: 0001
Revises:
Note: this initial revision materializes the models as of Plan 1. Every later schema change
must be a new revision with explicit `op.*` calls (never edit this file).
"""
from alembic import op

from tlmc.db.models import Base

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    Base.metadata.create_all(op.get_bind())


def downgrade() -> None:
    Base.metadata.drop_all(op.get_bind())
