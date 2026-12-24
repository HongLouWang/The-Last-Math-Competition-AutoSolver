"""Redis Streams consumer and dispatcher for the AutoResolver control channel."""

from __future__ import annotations

import json
import logging
import os
import socket
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import redis
from pydantic import ValidationError

from tlmc.config import ControlCfg, load_settings
from tlmc.control import protocol as P
from tlmc.control.registry import ACTIONS, Action, ControlError

log = logging.getLogger(__name__)

STREAM_KEY = "tlmc:ctl:req"
GROUP_NAME = "control"
REPLY_PREFIX = "tlmc:ctl:rep:"
NONCE_PREFIX = "tlmc:ctl:nonce:"
LOCK_NAME = "ctl:lock"
LOCK_TTL_S = 60
REPLY_TTL_S = 60
NONCE_TTL_S = 120


def _b2s(val: Any) -> str:
    if isinstance(val, bytes):
        return val.decode("utf-8", errors="replace")
    return str(val)


def _decode_fields(raw: dict[Any, Any]) -> dict[str, str]:
    return {_b2s(k): _b2s(v) for k, v in raw.items()}


class ControlServer:
    def __init__(
        self,
        ctx: Any,
        key: bytes,
        *,
        actions: dict[str, Action] | None = None,
        settings_fn: Callable[[], Any] | None = None,
        clock: Callable[[], float] = time.time,
        consumer: str | None = None,
    ):
        if len(key) < 16:
            raise ValueError("control HMAC key must be at least 16 bytes")
        self.ctx = ctx
        self.r: redis.Redis = ctx.redis_state.r
        self.key = key
        self.actions = ACTIONS if actions is None else actions
        self._settings_fn = settings_fn or (lambda: getattr(ctx, "settings", None) or load_settings())
        self._clock = clock
        self.consumer = consumer or f"{socket.gethostname()}:{os.getpid()}"
        self._pool: ThreadPoolExecutor | None = None

    def _ctl_cfg(self) -> ControlCfg:
        s = self._settings_fn()
        return getattr(s, "control", ControlCfg())

    def _ensure_group(self) -> None:
        try:
            self.r.xgroup_create(STREAM_KEY, GROUP_NAME, id="0", mkstream=True)
        except redis.ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    def _send_reply(self, req_id: str, status: int, payload: dict[str, Any]) -> None:
        cfg = self._ctl_cfg()
        ts_ms = int(self._clock() * 1000)

        def _encode(st: int, pl: dict[str, Any]) -> str:
            sig = P.sign_reply(self.key, id=req_id, status=st, ts=ts_ms, payload=pl)
            return P.canonical_json({"id": req_id, "status": st, "ts": ts_ms, "sig": sig, **pl})

        encoded = _encode(status, payload)
        if len(encoded.encode("utf-8")) > cfg.max_reply_bytes:
            encoded = _encode(413, {"error": {"code": "too_large", "detail": "reply exceeds size limit; paginate"}})
        rep_key = REPLY_PREFIX + req_id
        pipe = self.r.pipeline()
        pipe.rpush(rep_key, encoded)
        pipe.expire(rep_key, REPLY_TTL_S)
        pipe.execute()

    def _send_error(self, req_id: str, status: int, code: str, detail: str) -> None:
        self._send_reply(req_id, status, {"error": {"code": code, "detail": detail}})

    def _execute(self, req_id: str, action: Action, parsed_body: Any, actor: str) -> None:
        try:
            data = action.handler(self.ctx, parsed_body, actor)
            self._send_reply(req_id, 200, {"data": data})
        except ControlError as exc:
            self._send_error(req_id, exc.status, exc.code, exc.detail)
        except Exception:  # noqa: BLE001 - never leak internal exceptions
            log.exception("control action %s failed", action.name)
            self._send_error(req_id, 500, "internal", "internal error")

    def recover_pending(self) -> int:
        """Fail and ack any pending entries left by a prior crashed consumer (at-most-once)."""
        self._ensure_group()
        pending = self.r.xpending_range(STREAM_KEY, GROUP_NAME, min="-", max="+", count=1000)
        if not pending:
            return 0
        ids = [item["message_id"] for item in pending]
        claimed = self.r.xclaim(STREAM_KEY, GROUP_NAME, self.consumer, min_idle_time=0, message_ids=ids)
        count = 0
        for entry_id, raw_fields in claimed:
            fields = _decode_fields(raw_fields)
            req_id = fields.get("id", "")
            self.r.xack(STREAM_KEY, GROUP_NAME, entry_id)
            if req_id:
                self._send_error(req_id, 503, "interrupted", "request was interrupted by server restart; please retry")
            count += 1
        return count

    def _handle_entry(self, entry_id: Any, raw_fields: dict[Any, Any], pool: ThreadPoolExecutor | None) -> None:
        fields = _decode_fields(raw_fields)
        req_id = fields.get("id", "")
        cfg = self._ctl_cfg()

        if not req_id:
            self.r.xack(STREAM_KEY, GROUP_NAME, entry_id)
            log.warning("control request missing id, dropped")
            return

        if fields.get("v") != "1" or not P.verify_request(self.key, fields):
            self.r.xack(STREAM_KEY, GROUP_NAME, entry_id)
            self._send_error(req_id, 401, "bad_signature", "invalid request signature")
            return

        try:
            ts_ms = int(fields["ts"])
            P.check_freshness(ts_ms, int(self._clock() * 1000), cfg.clock_skew_seconds)
        except (KeyError, ValueError, P.ProtocolError):
            self.r.xack(STREAM_KEY, GROUP_NAME, entry_id)
            self._send_error(req_id, 408, "stale", "request timestamp outside allowed clock skew")
            return

        nonce = fields.get("nonce", "")
        if not nonce or not self.r.set(NONCE_PREFIX + nonce, "1", nx=True, ex=NONCE_TTL_S):
            self.r.xack(STREAM_KEY, GROUP_NAME, entry_id)
            self._send_error(req_id, 409, "replay", "duplicate or missing nonce")
            return

        action_name = fields.get("action", "")
        action = self.actions.get(action_name)
        if action is None:
            self.r.xack(STREAM_KEY, GROUP_NAME, entry_id)
            self._send_error(req_id, 404, "unknown_action", f"unknown action: {action_name}")
            return

        try:
            raw_body = json.loads(fields.get("body") or "{}")
            if not isinstance(raw_body, dict):
                raise ValueError("body must be a JSON object")
            parsed_body = action.model.model_validate(raw_body)
        except json.JSONDecodeError:
            self.r.xack(STREAM_KEY, GROUP_NAME, entry_id)
            self._send_error(req_id, 422, "invalid_body", "body is not valid JSON")
            return
        except ValidationError as exc:
            self.r.xack(STREAM_KEY, GROUP_NAME, entry_id)
            safe_detail = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
            self._send_error(req_id, 422, "invalid_body", safe_detail)
            return
        except ValueError as exc:
            self.r.xack(STREAM_KEY, GROUP_NAME, entry_id)
            self._send_error(req_id, 422, "invalid_body", str(exc))
            return

        actor = fields.get("actor") or "unknown"
        # Ack before executing so writes are at-most-once and never replayed after a crash.
        self.r.xack(STREAM_KEY, GROUP_NAME, entry_id)

        if action.kind == "read" and pool is not None:
            pool.submit(self._execute, req_id, action, parsed_body, actor)
        else:
            self._execute(req_id, action, parsed_body, actor)

    def poll_once(self, block_ms: int = 1000, *, pool: ThreadPoolExecutor | None = None) -> int:
        self._ensure_group()
        resp = self.r.xreadgroup(GROUP_NAME, self.consumer, {STREAM_KEY: ">"}, count=10, block=block_ms)
        if not resp:
            return 0
        handled = 0
        for _stream, entries in resp:
            for entry_id, raw_fields in entries:
                self._handle_entry(entry_id, raw_fields, pool)
                handled += 1
        return handled

    def _emit_heartbeat(self) -> None:
        try:
            self.ctx.redis_state.service_heartbeat("control")
        except Exception:  # noqa: BLE001 - heartbeat errors must never kill the control server
            log.exception("control service heartbeat failed")

    def run(self, stop: threading.Event) -> None:
        rs = self.ctx.redis_state
        if not rs.acquire_lock(LOCK_NAME, self.consumer, LOCK_TTL_S):
            log.warning("control lock is held by another instance; exiting")
            return
        try:
            recovered = self.recover_pending()
            if recovered:
                log.info("recovered %d interrupted pending control requests", recovered)
            self._emit_heartbeat()
            workers = self._ctl_cfg().read_workers
            last_refresh = self._clock()
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="ctl-read") as pool:
                while not stop.is_set():
                    if self._clock() - last_refresh >= LOCK_TTL_S / 3:
                        rs.acquire_lock(LOCK_NAME, self.consumer, LOCK_TTL_S)
                        self._emit_heartbeat()
                        last_refresh = self._clock()
                    try:
                        self.poll_once(block_ms=1000, pool=pool)
                    except Exception:  # noqa: BLE001 - keep loop alive across transient Redis hiccups
                        log.exception("control poll_once failed")
                        stop.wait(2.0)
        finally:
            rs.release_lock(LOCK_NAME, self.consumer)
