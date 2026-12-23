"""Redis Streams RPC client for the AutoResolver control channel."""

from __future__ import annotations

import json
import secrets
import time
import uuid
from collections.abc import Callable
from typing import Any

import redis

from tlmc.control import protocol as P
from tlmc.control.server import REPLY_PREFIX, STREAM_KEY


class ControlCallError(Exception):
    def __init__(self, status: int, code: str, detail: str):
        super().__init__(f"{status} {code}: {detail}")
        self.status = status
        self.code = code
        self.detail = detail


class ControlClient:
    def __init__(
        self,
        redis_client: redis.Redis,
        key: bytes,
        *,
        stream_maxlen: int = 10000,
        clock: Callable[[], float] = time.time,
    ):
        if len(key) < 16:
            raise ValueError("control HMAC key must be at least 16 bytes")
        self.r = redis_client
        self.key = key
        self.stream_maxlen = stream_maxlen
        self._clock = clock

    def call(
        self,
        action: str,
        body: dict[str, Any] | None = None,
        *,
        actor: str,
        timeout_s: float = 10.0,
    ) -> dict[str, Any]:
        req_id = str(uuid.uuid4())
        ts_ms = int(self._clock() * 1000)
        nonce = secrets.token_hex(16)
        body_str = P.canonical_json(body or {})
        sig = P.sign_request(
            self.key,
            v="1",
            id=req_id,
            action=action,
            ts=ts_ms,
            nonce=nonce,
            actor=actor,
            body=body_str,
        )
        fields = {
            "v": "1",
            "id": req_id,
            "action": action,
            "ts": str(ts_ms),
            "nonce": nonce,
            "actor": actor,
            "body": body_str,
            "sig": sig,
        }
        try:
            self.r.xadd(STREAM_KEY, fields, maxlen=self.stream_maxlen, approximate=True)
            item = self.r.blpop(REPLY_PREFIX + req_id, timeout=timeout_s)
        except redis.RedisError as exc:
            raise ControlCallError(503, "redis_unavailable", "control channel unavailable") from exc

        if item is None:
            raise ControlCallError(504, "timeout", f"control action {action} timed out")

        _, raw_reply = item
        if isinstance(raw_reply, bytes):
            raw_reply = raw_reply.decode("utf-8", errors="replace")
        try:
            reply = json.loads(raw_reply)
        except json.JSONDecodeError as exc:
            raise ControlCallError(502, "bad_reply", "malformed reply JSON") from exc

        if not isinstance(reply, dict) or reply.get("id") != req_id or not P.verify_reply(self.key, reply):
            raise ControlCallError(502, "bad_reply_signature", "reply signature verification failed")

        status = int(reply.get("status", 500))
        if status != 200:
            err = reply.get("error") or {}
            raise ControlCallError(status, str(err.get("code", "error")), str(err.get("detail", "")))
        return reply["data"]
