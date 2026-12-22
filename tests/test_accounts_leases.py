import uuid
from datetime import UTC, datetime

import fakeredis

from tlmc.accounts.leases import AccountLeaseStore
from tlmc.redis_state import RedisState


def test_atomic_lease_cap_renewal_and_stale_pruning():
    store = AccountLeaseStore(RedisState(fakeredis.FakeRedis()))
    aid = uuid.uuid4()

    l1 = store.try_acquire(aid, max_concurrent=2, now_ts=1000.0, stale_s=120)
    l2 = store.try_acquire(aid, max_concurrent=2, now_ts=1005.0, stale_s=120)
    assert l1 is not None and l2 is not None
    assert store.active_count(aid, now_ts=1010.0, stale_s=120) == 2

    # Third concurrent lease is rejected at max_concurrent=2
    assert store.try_acquire(aid, max_concurrent=2, now_ts=1010.0, stale_s=120) is None

    # Renew l2, let l1 go stale past 1000 + 120 = 1120
    assert store.renew(aid, l2, now_ts=1100.0) is True
    l3 = store.try_acquire(aid, max_concurrent=2, now_ts=1130.0, stale_s=120)
    assert l3 is not None
    assert store.active_count(aid, now_ts=1130.0, stale_s=120) == 2

    store.release(aid, l2)
    assert store.active_count(aid, now_ts=1131.0, stale_s=120) == 1


def test_daily_and_weekly_usage_counters_and_hydration():
    store = AccountLeaseStore(RedisState(fakeredis.FakeRedis()))
    aid = uuid.uuid4()
    now = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)

    # Cache miss hydrates from callback
    d_tok, w_tok, d_req = store.get_usage(aid, now, hydrate_fn=lambda: (1000, 5000, 2))
    assert (d_tok, w_tok, d_req) == (1000, 5000, 2)

    store.record_usage(aid, now, tokens=450, requests=1)
    assert store.get_usage(aid, now) == (1450, 5450, 3)
