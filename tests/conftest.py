import os
import uuid

import pytest
from sqlalchemy import text

from tlmc.db.session import create_schema, make_engine


@pytest.fixture
def engine():
    url = os.environ.get("TLMC_TEST_PG_URL")
    if not url:
        pytest.skip("TLMC_TEST_PG_URL not set")
    schema = f"tlmc_test_{uuid.uuid4().hex[:8]}"
    eng = make_engine(url, schema=schema)
    create_schema(eng, schema)
    yield eng
    with eng.begin() as conn:
        conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    eng.dispose()
