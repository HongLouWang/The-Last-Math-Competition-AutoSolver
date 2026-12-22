"""Engine/session helpers. Tests remap schema `tlmc` with schema_translate_map."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session

from tlmc.db.models import SCHEMA, Base


def utcnow() -> datetime:
    return datetime.now(UTC)


def normalize_url(url: str) -> str:
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


def make_engine(url: str, schema: str | None = None) -> Engine:
    schema = schema or os.environ.get("TLMC_DB_SCHEMA", SCHEMA)
    eng = create_engine(normalize_url(url), pool_pre_ping=True, pool_size=5, max_overflow=5)
    if schema != SCHEMA:
        eng = eng.execution_options(schema_translate_map={SCHEMA: schema})
    return eng


@contextmanager
def session_scope(engine: Engine) -> Iterator[Session]:
    with Session(engine, expire_on_commit=False) as s:
        try:
            yield s
            s.commit()
        except BaseException:
            s.rollback()
            raise


def create_schema(engine: Engine, schema: str) -> None:
    """Create the schema and all tables (used by tests and the initial migration)."""
    with engine.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))
        Base.metadata.create_all(conn)
