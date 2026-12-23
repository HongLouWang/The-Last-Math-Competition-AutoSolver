"""Pure HMAC-SHA256 signing and verification for the Redis control channel (design §10)."""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any


class ProtocolError(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code
        self.detail = detail or code


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _hmac_hex(key: bytes, message: str) -> str:
    return hmac.new(key, message.encode("utf-8"), hashlib.sha256).hexdigest()


def sign_request(
    key: bytes,
    *,
    id: str,
    action: str,
    ts: int | str,
    nonce: str,
    actor: str,
    body: str,
    v: str = "1",
) -> str:
    msg = "\n".join([str(v), str(id), str(action), str(ts), str(nonce), str(actor), str(body)])
    return _hmac_hex(key, msg)


def verify_request(key: bytes, fields: dict[str, Any]) -> bool:
    try:
        sig = str(fields["sig"])
        expected = sign_request(
            key,
            v=str(fields["v"]),
            id=str(fields["id"]),
            action=str(fields["action"]),
            ts=str(fields["ts"]),
            nonce=str(fields["nonce"]),
            actor=str(fields["actor"]),
            body=str(fields["body"]),
        )
    except (KeyError, TypeError, ValueError):
        return False
    return hmac.compare_digest(sig, expected)


def sign_reply(key: bytes, *, id: str, status: int, ts: int | str, payload: dict[str, Any]) -> str:
    msg = "\n".join([str(id), str(int(status)), str(ts), canonical_json(payload)])
    return _hmac_hex(key, msg)


def verify_reply(key: bytes, reply: dict[str, Any]) -> bool:
    try:
        sig = str(reply["sig"])
        if "data" in reply and "error" not in reply:
            payload = {"data": reply["data"]}
        elif "error" in reply and "data" not in reply:
            payload = {"error": reply["error"]}
        else:
            return False
        expected = sign_reply(key, id=str(reply["id"]), status=int(reply["status"]), ts=reply["ts"], payload=payload)
    except (KeyError, TypeError, ValueError):
        return False
    return hmac.compare_digest(sig, expected)


def check_freshness(ts_ms: int, now_ms: int, skew_s: int) -> None:
    if abs(int(now_ms) - int(ts_ms)) > int(skew_s) * 1000:
        raise ProtocolError("stale", "request timestamp outside allowed clock skew")
