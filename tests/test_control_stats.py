from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import fakeredis
import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine

from tlmc.control import register_all
from tlmc.control.registry import ACTIONS, ControlError
from tlmc.db.models import Base, Problem
from tlmc.db.session import session_scope
from tlmc.redis_state import RedisState


@pytest.fixture
def ctx():
    register_all()
    eng = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})
    Base.metadata.create_all(eng)
    return SimpleNamespace(engine=eng, redis_state=RedisState(fakeredis.FakeRedis()))


def _add_problem(ctx, n: int) -> None:
    with session_scope(ctx.engine) as s:
        s.add(
            Problem(
                id=f"{n:011d}",
                statement_md="x",
                statement_sha256="0" * 64,
                last_synced_at=datetime(2026, 12, 29, tzinfo=UTC),
            )
        )


def _call(ctx, **body):
    action = ACTIONS["stats"]
    return action.handler(ctx, action.model.model_validate(body), "test")


def test_registered_as_read():
    register_all()
    assert ACTIONS["stats"].kind == "read"


def test_cache_hit_and_fresh_bypass(ctx):
    _add_problem(ctx, 1)
    first = _call(ctx, range="7d")
    assert first["cached"] is False and first["outcomes"]["problems_total"] == 1
    _add_problem(ctx, 2)
    hit = _call(ctx, range="7d")
    assert hit["cached"] is True and hit["outcomes"]["problems_total"] == 1
    other_key = _call(ctx, range="30d")
    assert other_key["cached"] is False and other_key["outcomes"]["problems_total"] == 2
    fresh = _call(ctx, range="7d", fresh=True)
    assert fresh["cached"] is False and fresh["outcomes"]["problems_total"] == 2
    assert _call(ctx, range="7d")["outcomes"]["problems_total"] == 2  # fresh result was cached


def test_cache_ttl_is_60s(ctx):
    _call(ctx, range="24h")
    keys = ctx.redis_state.r.keys("*cache:stats:*")
    assert len(keys) == 1
    assert 0 < ctx.redis_state.r.ttl(keys[0]) <= 60


def test_param_errors(ctx):
    with pytest.raises(ControlError) as ei:
        _call(ctx, range="custom")
    assert (ei.value.status, ei.value.code) == (400, "invalid_range")
    with pytest.raises(ControlError) as ei:
        _call(ctx, tz="Mars/Base")
    assert (ei.value.status, ei.value.code) == (400, "invalid_tz")
    with pytest.raises(ValidationError):
        ACTIONS["stats"].model.model_validate({"range": "1y"})
    with pytest.raises(ValidationError):
        ACTIONS["stats"].model.model_validate({"bogus": 1})
    assert ctx.redis_state.r.keys("*cache:stats:*") == []  # errors are never cached
