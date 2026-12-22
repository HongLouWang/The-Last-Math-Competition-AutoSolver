"""Redis Lua atomic concurrency leases, credential mutex, and daily/weekly usage counters."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

from tlmc.redis_state import P, RedisState

_ACQUIRE_ACCT_LEASE = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', tonumber(ARGV[1]) - tonumber(ARGV[2]))
if redis.call('ZCARD', KEYS[1]) < tonumber(ARGV[3]) then
  redis.call('ZADD', KEYS[1], ARGV[1], ARGV[4])
  return 1
end
return 0
"""

_RENEW_ACCT_LEASE = """
if redis.call('ZSCORE', KEYS[1], ARGV[2]) then
  redis.call('ZADD', KEYS[1], ARGV[1], ARGV[2])
  return 1
end
return 0
"""


def _day_tag(ts: datetime) -> str:
    return ts.astimezone(UTC).strftime("%Y-%m-%d")


def _week_tag(ts: datetime) -> str:
    iso = ts.astimezone(UTC).isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


class AccountLeaseStore:
    def __init__(self, rs: RedisState):
        self.rs = rs
        self.r = rs.r
        self._acquire = self.r.register_script(_ACQUIRE_ACCT_LEASE)
        self._renew = self.r.register_script(_RENEW_ACCT_LEASE)

    @staticmethod
    def _lease_key(account_id: uuid.UUID) -> str:
        return f"{P}acct:leases:{account_id}"

    def try_acquire(
        self,
        account_id: uuid.UUID,
        max_concurrent: int,
        now_ts: float | None = None,
        stale_s: int = 120,
    ) -> str | None:
        if max_concurrent <= 0:
            return None
        now = time.time() if now_ts is None else now_ts
        lease_id = uuid.uuid4().hex
        ok = self._acquire(keys=[self._lease_key(account_id)], args=[now, stale_s, max_concurrent, lease_id])
        return lease_id if int(ok) == 1 else None

    def renew(self, account_id: uuid.UUID, lease_id: str, now_ts: float | None = None) -> bool:
        now = time.time() if now_ts is None else now_ts
        return int(self._renew(keys=[self._lease_key(account_id)], args=[now, lease_id])) == 1

    def release(self, account_id: uuid.UUID, lease_id: str) -> None:
        self.r.zrem(self._lease_key(account_id), lease_id)

    def active_count(self, account_id: uuid.UUID, now_ts: float | None = None, stale_s: int = 120) -> int:
        now = time.time() if now_ts is None else now_ts
        key = self._lease_key(account_id)
        self.r.zremrangebyscore(key, "-inf", now - stale_s)
        return int(self.r.zcard(key))

    @staticmethod
    def _day_key(account_id: uuid.UUID, ts: datetime) -> str:
        return f"{P}acct:usage:{account_id}:day:{_day_tag(ts)}"

    @staticmethod
    def _week_key(account_id: uuid.UUID, ts: datetime) -> str:
        return f"{P}acct:usage:{account_id}:week:{_week_tag(ts)}"

    def get_usage(
        self,
        account_id: uuid.UUID,
        ts: datetime,
        hydrate_fn: Callable[[], tuple[int, int, int]] | None = None,
    ) -> tuple[int, int, int]:
        dk, wk = self._day_key(account_id, ts), self._week_key(account_id, ts)
        if hydrate_fn is not None and (not self.r.exists(dk) or not self.r.exists(wk)):
            d_tok, w_tok, d_req = hydrate_fn()
            if not self.r.exists(dk):
                self.r.hset(dk, mapping={"tokens": d_tok, "requests": d_req})
                self.r.expire(dk, 48 * 3600)
            if not self.r.exists(wk):
                self.r.hset(wk, mapping={"tokens": w_tok})
                self.r.expire(wk, 10 * 86400)
        d_vals = self.r.hmget(dk, ["tokens", "requests"])
        w_val = self.r.hget(wk, "tokens")
        return (
            int(d_vals[0] or 0),
            int(w_val or 0),
            int(d_vals[1] or 0),
        )

    def record_usage(self, account_id: uuid.UUID, ts: datetime, tokens: int, requests: int = 1) -> None:
        dk, wk = self._day_key(account_id, ts), self._week_key(account_id, ts)
        tok = max(0, int(tokens))
        req = max(0, int(requests))
        pipe = self.r.pipeline()
        pipe.hincrby(dk, "tokens", tok)
        pipe.hincrby(dk, "requests", req)
        pipe.expire(dk, 48 * 3600)
        pipe.hincrby(wk, "tokens", tok)
        pipe.expire(wk, 10 * 86400)
        pipe.execute()

    @contextmanager
    def cred_lock(self, account_id: uuid.UUID, ttl_s: int = 30, wait_s: float = 10.0) -> Iterator[None]:
        name = f"acct-cred:{account_id}"
        owner = uuid.uuid4().hex
        deadline = time.monotonic() + wait_s
        while not self.rs.acquire_lock(name, owner, ttl_s):
            if time.monotonic() >= deadline:
                raise TimeoutError(f"timed out acquiring credential lock for account {account_id}")
            time.sleep(0.05)
        try:
            yield
        finally:
            self.rs.release_lock(name, owner)
