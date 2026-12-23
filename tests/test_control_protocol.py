import json
import pathlib

import pytest

from tlmc.control import protocol as P

KEY = bytes.fromhex("00" * 32)


def test_request_roundtrip_and_tamper():
    fields = dict(id="i1", action="status", ts="1000", nonce="n1", actor="session-1", body="{}")
    sig = P.sign_request(KEY, id="i1", action="status", ts=1000, nonce="n1", actor="session-1", body="{}")
    assert P.verify_request(KEY, {**fields, "v": "1", "sig": sig})
    assert not P.verify_request(KEY, {**fields, "v": "1", "sig": sig, "action": "pause.set"})
    assert not P.verify_request(KEY, {**fields, "v": "1", "sig": sig, "actor": "session-2"})
    assert not P.verify_request(b"\x01" * 32, {**fields, "v": "1", "sig": sig})
    assert not P.verify_request(KEY, {**fields, "v": "1"})


def test_reply_roundtrip():
    payload = {"data": {"b": 1, "a": [1, 2]}}
    sig = P.sign_reply(KEY, id="i1", status=200, ts=5, payload=payload)
    assert P.verify_reply(KEY, {"id": "i1", "status": 200, "ts": 5, "sig": sig, **payload})
    assert not P.verify_reply(KEY, {"id": "i1", "status": 500, "ts": 5, "sig": sig, **payload})
    assert not P.verify_reply(KEY, {"id": "i1", "status": 200, "ts": 5, "sig": sig, "data": {}, "error": {}})


def test_freshness():
    P.check_freshness(1_000_000, 1_030_000, 60)
    with pytest.raises(P.ProtocolError) as exc:
        P.check_freshness(1_000_000, 1_061_000, 60)
    assert exc.value.code == "stale"


def test_shared_vectors_match():
    vec = json.loads((pathlib.Path(__file__).parent / "fixtures" / "control_vectors.json").read_text(encoding="utf-8"))
    key = bytes.fromhex(vec["key_hex"])
    for item in vec["requests"]:
        assert P.sign_request(key, **item["fields"]) == item["sig"]
    for item in vec["replies"]:
        assert P.sign_reply(key, **item["fields"]) == item["sig"]
