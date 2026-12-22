"""Alembic environment: URL comes from SK/sk.json, never from alembic.ini."""

from alembic import context
from sqlalchemy import text

from tlmc.config import load_secrets
from tlmc.db.models import SCHEMA, Base
from tlmc.db.session import make_engine

target_metadata = Base.metadata


def run_migrations_online() -> None:
    engine = make_engine(load_secrets().pg_url.get_secret_value(), schema=SCHEMA)
    with engine.connect() as conn:
        conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{SCHEMA}"'))
        conn.commit()
        context.configure(connection=conn, target_metadata=target_metadata, version_table_schema=SCHEMA)
        with context.begin_transaction():
            context.run_migrations()


run_migrations_online()
