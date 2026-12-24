"""All Redis keys used by TLMC live here (prefix `tlmc:`)."""

from __future__ import annotations

import json
import os
import socket
import time
import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import Any

import redis

from tlmc.states import Pause

P = "tlmc:"
RECOVER_AFTER_S = 1800

_ACQUIRE_SEM = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', tonumber(ARGV[1]) - tonumber(ARGV[2]))
if redis.call('ZCARD', KEYS[1]) < tonumber(ARGV[3]) then
  redis.call('ZADD', KEYS[1], ARGV[1], ARGV[4])
  return 1
end
return 0
"""


class RedisState:
    def __init__(self, r: redis.Redis, prefix: str = P):
        self.r = r
        self.p = prefix
        self._acquire_sem = r.register_script(_ACQUIRE_SEM)

    # --- pause -------------------------------------------------------------
    def get_pause(self) -> Pause:
        v = self.r.get(self.p + "pause")
        return Pause(v.decode()) if v else Pause.none

    def set_pause(self, p: Pause) -> None:
        self.r.set(self.p + "pause", p.value)

    # --- heartbeats ----------------------------------------------------------
    def heartbeat(self, task_id: str, ttl: int = 90) -> None:
        self.r.set(f"{self.p}hb:{task_id}", str(time.time()), ex=ttl)

    def is_alive(self, task_id: str) -> bool:
        return bool(self.r.exists(f"{self.p}hb:{task_id}"))

    def clear_heartbeat(self, task_id: str) -> None:
        self.r.delete(f"{self.p}hb:{task_id}")

    # --- service heartbeats & watermarks -------------------------------------
    def service_heartbeat(self, name: str, ttl: int = 180) -> None:
        """Record a daemon liveness heartbeat with a bounded TTL."""
        payload = json.dumps({"pid": os.getpid(), "ts": time.time(), "host": socket.gethostname()})
        self.r.set(f"{self.p}svc:hb:{name}", payload, ex=ttl)

    def read_service_heartbeats(self, names: Iterable[str]) -> dict[str, dict[str, Any]]:
        """Read liveness status and metadata for the named daemons."""
        now = time.time()
        out: dict[str, dict[str, Any]] = {}
        for name in names:
            raw = self.r.get(f"{self.p}svc:hb:{name}")
            if not raw:
                out[name] = {"alive": False, "ts": None, "pid": None, "host": None, "age_seconds": None}
                continue
            try:
                data = json.loads(raw)
                ts = float(data["ts"])
                out[name] = {
                    "alive": True,
                    "ts": ts,
                    "pid": data.get("pid"),
                    "host": data.get("host"),
                    "age_seconds": max(0, int(now - ts)),
                }
            except (ValueError, KeyError, TypeError):
                out[name] = {"alive": True, "ts": None, "pid": None, "host": None, "age_seconds": None}
        return out

    def watermarks(self, max_parallel: int, lake_limit: int, max_prs_per_hour: int) -> dict[str, Any]:
        """Return current Redis semaphore, queue, rate-limit, concurrency, and pause watermarks."""
        now = time.time()
        lake_key = self.p + "sem:lake"
        self.r.zremrangebyscore(lake_key, "-inf", now - 14400)
        pr_key = self.p + "pr:rate"
        self.r.zremrangebyscore(pr_key, "-inf", now - 3600)
        return {
            "lake_slots_used": int(self.r.zcard(lake_key)),
            "lake_slots_total": lake_limit,
            "archive_queue_len": int(self.r.llen(self.p + "archive:queue")),
            "pr_rate_last_hour": int(self.r.zcard(pr_key)),
            "pr_rate_limit": max_prs_per_hour,
            "effective_concurrency": self.effective_concurrency(max_parallel),
            "max_parallel": max_parallel,
            "pause": str(self.get_pause()),
        }

    # --- locks ---------------------------------------------------------------
    def acquire_lock(self, name: str, owner: str, ttl: int) -> bool:
        key = f"{self.p}lock:{name}"
        if self.r.set(key, owner, nx=True, ex=ttl):
            return True
        current = self.r.get(key)
        if current is not None and current.decode() == owner:
            self.r.expire(key, ttl)
            return True
        return False

    def release_lock(self, name: str, owner: str) -> None:
        key = f"{self.p}lock:{name}"
        current = self.r.get(key)
        if current is not None and current.decode() == owner:
            self.r.delete(key)

    def lock_held(self, name: str) -> bool:
        return bool(self.r.exists(f"{self.p}lock:{name}"))

    # --- build semaphore -------------------------------------------------------
    @contextmanager
    def lake_slot(self, limit: int, wait_s: float = 3600, stale_s: int = 14400) -> Iterator[None]:
        key = self.p + "sem:lake"
        member = uuid.uuid4().hex
        deadline = time.monotonic() + wait_s
        while not self._acquire_sem(keys=[key], args=[time.time(), stale_s, limit, member]):
            if time.monotonic() >= deadline:
                raise TimeoutError("timed out waiting for a lake build slot")
            time.sleep(0.1)
        try:
            yield
        finally:
            self.r.zrem(key, member)

    # --- adaptive concurrency ----------------------------------------------------
    def effective_concurrency(self, max_parallel: int) -> int:
        v = self.r.get(self.p + "concurrency:effective")
        return min(int(v), max_parallel) if v else max_parallel

    def on_rate_limited(self, max_parallel: int, now: float) -> int:
        new = max(1, self.effective_concurrency(max_parallel) // 2)
        self.r.set(self.p + "concurrency:effective", new)
        self.r.set(self.p + "concurrency:last_change", now)
        return new

    def maybe_recover(self, max_parallel: int, now: float) -> int:
        cur = self.effective_concurrency(max_parallel)
        last = self.r.get(self.p + "concurrency:last_change")
        if cur < max_parallel and last is not None and now - float(last) >= RECOVER_AFTER_S:
            cur += 1
            self.r.set(self.p + "concurrency:effective", cur)
            self.r.set(self.p + "concurrency:last_change", now)
        return cur

    # --- archive queue -------------------------------------------------------------
    def archive_enqueue(self, job: dict) -> None:
        self.r.lpush(self.p + "archive:queue", json.dumps(job))

    def archive_pop(self, timeout: int) -> dict | None:
        item = self.r.brpop([self.p + "archive:queue"], timeout=timeout)
        return json.loads(item[1]) if item else None

    # --- PR rate limit --------------------------------------------------------------
    def pr_rate_allow(self, max_per_hour: int, now: float) -> bool:
        key = self.p + "pr:rate"
        self.r.zremrangebyscore(key, "-inf", now - 3600)
        if self.r.zcard(key) >= max_per_hour:
            return False
        self.r.zadd(key, {f"{now}:{uuid.uuid4().hex}": now})
        return True

    # --- generic JSON cache ---------------------------------------------------------
    def cache_get(self, key: str) -> dict | None:
        v = self.r.get(f"{self.p}cache:{key}")
        return json.loads(v) if v else None

    def cache_set(self, key: str, value: dict, ttl: int) -> None:
        if ttl > 0:
            self.r.set(f"{self.p}cache:{key}", json.dumps(value), ex=ttl)
