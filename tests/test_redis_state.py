import fakeredis
import pytest

from tlmc.pause import effective_pause
from tlmc.redis_state import RedisState
from tlmc.states import Pause


@pytest.fixture
def rs():
    return RedisState(fakeredis.FakeRedis())


def test_pause_roundtrip_and_strictest_wins(rs):
    assert rs.get_pause() == Pause.none
    rs.set_pause(Pause.drain)
    assert rs.get_pause() == Pause.drain
    assert effective_pause("stop", Pause.drain) == Pause.stop
    assert effective_pause("none", Pause.drain) == Pause.drain


def test_heartbeat(rs):
    assert not rs.is_alive("t1")
    rs.heartbeat("t1", ttl=30)
    assert rs.is_alive("t1")
    rs.clear_heartbeat("t1")
    assert not rs.is_alive("t1")


def test_lock_is_exclusive(rs):
    assert rs.acquire_lock("scheduler", "a", 60)
    assert not rs.acquire_lock("scheduler", "b", 60)
    assert rs.acquire_lock("scheduler", "a", 60)  # owner refresh
    rs.release_lock("scheduler", "a")
    assert rs.acquire_lock("scheduler", "b", 60)


def test_lake_semaphore_limits_concurrency(rs):
    with rs.lake_slot(limit=1):
        with pytest.raises(TimeoutError):
            with rs.lake_slot(limit=1, wait_s=0.2):
                pass
    with rs.lake_slot(limit=1, wait_s=0.2):
        pass


def test_adaptive_concurrency(rs):
    assert rs.effective_concurrency(8) == 8
    assert rs.on_rate_limited(8, now=1000.0) == 4
    assert rs.on_rate_limited(8, now=1001.0) == 2
    assert rs.maybe_recover(8, now=1001.0 + 60) == 2
    assert rs.maybe_recover(8, now=1001.0 + 1801) == 3


def test_archive_queue_and_pr_rate(rs):
    rs.archive_enqueue({"agent_run_id": 1})
    assert rs.archive_pop(timeout=1) == {"agent_run_id": 1}
    assert rs.archive_pop(timeout=1) is None
    assert all(rs.pr_rate_allow(2, now=100.0 + i) for i in range(2))
    assert not rs.pr_rate_allow(2, now=103.0)
    assert rs.pr_rate_allow(2, now=100.0 + 3601)


def test_cache(rs):
    rs.cache_set("quota:glm", {"x": 1}, ttl=60)
    assert rs.cache_get("quota:glm") == {"x": 1}
    assert rs.cache_get("quota:gemini") is None


def test_lock_held(rs):
    assert not rs.lock_held("triage")
    rs.acquire_lock("triage", "a", 60)
    assert rs.lock_held("triage")
