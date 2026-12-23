import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import fakeredis
import pytest
from pydantic import BaseModel, Field

from tlmc.config import ControlCfg
from tlmc.control import protocol as P
from tlmc.control.client import ControlCallError, ControlClient
from tlmc.control.registry import Action, ControlError
from tlmc.control.server import GROUP_NAME, REPLY_PREFIX, STREAM_KEY, ControlServer
from tlmc.redis_state import RedisState

KEY = bytes.fromhex("22" * 32)


class _EchoBody(BaseModel):
    msg: str = ""
    sleep_s: float = 0.0
    size: int = 0


class _IncBody(BaseModel):
    n: int = Field(1, ge=1)


def _setup(max_reply_bytes: int = 1048576, clock_fn=time.time):
    r = fakeredis.FakeRedis()
    rs = RedisState(r)
    state = {"count": 0, "threads": []}

    def echo_handler(_ctx, body: _EchoBody, actor: str) -> dict:
        state["threads"].append(("read", threading.current_thread().name))
        if body.sleep_s:
            time.sleep(body.sleep_s)
        if body.size:
            return {"blob": "x" * body.size}
        return {"echo": body.msg, "actor": actor}

    def inc_handler(_ctx, body: _IncBody, actor: str) -> dict:
        state["threads"].append(("write", threading.current_thread().name))
        state["count"] += body.n
        return {"count": state["count"]}

    def err_handler(_ctx, _body: _EchoBody, _actor: str) -> dict:
        raise ControlError(409, "illegal_state", "cannot do that")

    def crash_handler(_ctx, _body: _EchoBody, _actor: str) -> dict:
        raise RuntimeError("top_secret_db_password")

    actions = {
        "echo": Action("echo", "read", _EchoBody, echo_handler),
        "inc": Action("inc", "write", _IncBody, inc_handler),
        "err": Action("err", "write", _EchoBody, err_handler),
        "crash": Action("crash", "read", _EchoBody, crash_handler),
    }
    ctx = SimpleNamespace(redis_state=rs, settings=SimpleNamespace(control=ControlCfg(max_reply_bytes=max_reply_bytes)))
    server = ControlServer(ctx, KEY, actions=actions, clock=clock_fn, consumer="c1")
    client = ControlClient(r, KEY, clock=clock_fn)
    return r, server, client, state


def _run_bg(server: ControlServer, stop: threading.Event) -> threading.Thread:
    t = threading.Thread(target=server.run, args=(stop,), daemon=True)
    t.start()
    time.sleep(0.05)
    return t


def test_happy_path_and_reply_ttl():
    r, server, client, state = _setup()
    stop = threading.Event()
    t = _run_bg(server, stop)
    try:
        out = client.call("echo", {"msg": "hi"}, actor="session-1", timeout_s=2)
        assert out == {"echo": "hi", "actor": "session-1"}
        out2 = client.call("inc", {"n": 3}, actor="session-1", timeout_s=2)
        assert out2 == {"count": 3} and state["count"] == 3
    finally:
        stop.set()
        t.join(timeout=3)


def test_bad_signature_and_tamper():
    r, server, _client, _ = _setup()
    wrong_client = ControlClient(r, bytes.fromhex("33" * 32))
    stop = threading.Event()
    t = _run_bg(server, stop)
    try:
        # Server signs reply with KEY while wrong_client verifies with 33*32 -> bad_reply_signature
        with pytest.raises(ControlCallError) as exc:
            wrong_client.call("echo", {"msg": "x"}, actor="s", timeout_s=2)
        assert exc.value.status == 502 and exc.value.code == "bad_reply_signature"

        # Tampered request with valid key checks server's 401 response directly
        sig = P.sign_request(KEY, id="t1", action="echo", ts=int(time.time() * 1000), nonce="n1", actor="s", body="{}")
        r.xadd(
            STREAM_KEY,
            {"v": "1", "id": "t1", "action": "inc", "ts": str(int(time.time() * 1000)), "nonce": "n1", "actor": "s", "body": "{}", "sig": sig},
        )
        raw = r.blpop(REPLY_PREFIX + "t1", timeout=2)
        assert raw is not None and b"bad_signature" in raw[1]
    finally:
        stop.set()
        t.join(timeout=3)


def test_stale_and_replay_protection():
    now = [1_700_000_000.0]
    r, server, _client, _ = _setup(clock_fn=lambda: now[0])
    stop = threading.Event()
    t = _run_bg(server, stop)
    try:
        stale_client = ControlClient(r, KEY, clock=lambda: now[0] - 120.0)
        with pytest.raises(ControlCallError) as exc:
            stale_client.call("echo", {}, actor="s", timeout_s=2)
        assert exc.value.status == 408 and exc.value.code == "stale"

        # Replay same nonce twice
        ts_ms = int(now[0] * 1000)
        for idx, rid in enumerate(("r1", "r2")):
            sig = P.sign_request(KEY, id=rid, action="echo", ts=ts_ms, nonce="same-nonce", actor="s", body="{}")
            r.xadd(STREAM_KEY, {"v": "1", "id": rid, "action": "echo", "ts": str(ts_ms), "nonce": "same-nonce", "actor": "s", "body": "{}", "sig": sig})
        rep1 = r.blpop(REPLY_PREFIX + "r1", timeout=2)
        rep2 = r.blpop(REPLY_PREFIX + "r2", timeout=2)
        assert rep1 is not None and b'"status":200' in rep1[1]
        assert rep2 is not None and b'"status":409' in rep2[1] and b"replay" in rep2[1]
    finally:
        stop.set()
        t.join(timeout=3)


def test_errors_validation_and_oversized_reply():
    r, server, client, _ = _setup(max_reply_bytes=4096)
    stop = threading.Event()
    t = _run_bg(server, stop)
    try:
        with pytest.raises(ControlCallError) as e1:
            client.call("no_such_action", {}, actor="s", timeout_s=2)
        assert e1.value.status == 404 and e1.value.code == "unknown_action"

        with pytest.raises(ControlCallError) as e2:
            client.call("inc", {"n": 0}, actor="s", timeout_s=2)
        assert e2.value.status == 422 and e2.value.code == "invalid_body"

        with pytest.raises(ControlCallError) as e3:
            client.call("err", {}, actor="s", timeout_s=2)
        assert e3.value.status == 409 and e3.value.code == "illegal_state"

        with pytest.raises(ControlCallError) as e4:
            client.call("crash", {}, actor="s", timeout_s=2)
        assert e4.value.status == 500 and "top_secret" not in e4.value.detail

        with pytest.raises(ControlCallError) as e5:
            client.call("echo", {"size": 6000}, actor="s", timeout_s=2)
        assert e5.value.status == 413 and e5.value.code == "too_large"
    finally:
        stop.set()
        t.join(timeout=3)


def test_crash_recovery_does_not_replay_writes():
    r, server, _client, state = _setup()
    server._ensure_group()
    ts_ms = int(time.time() * 1000)
    sig = P.sign_request(KEY, id="pend-1", action="inc", ts=ts_ms, nonce="n-pend", actor="s", body='{"n":5}')
    r.xadd(STREAM_KEY, {"v": "1", "id": "pend-1", "action": "inc", "ts": str(ts_ms), "nonce": "n-pend", "actor": "s", "body": '{"n":5}', "sig": sig})
    # Simulate a crashed consumer that read without acking
    r.xreadgroup(GROUP_NAME, "dead-consumer", {STREAM_KEY: ">"}, count=1)

    recovered = server.recover_pending()
    assert recovered == 1
    assert state["count"] == 0
    raw = r.blpop(REPLY_PREFIX + "pend-1", timeout=1)
    assert raw is not None and b"interrupted" in raw[1] and b"503" in raw[1]


def test_reads_run_concurrently_and_writes_on_main_thread():
    r, server, client, state = _setup()
    stop = threading.Event()
    t = _run_bg(server, stop)
    try:
        t0 = time.monotonic()
        with ThreadPoolExecutor(max_workers=2) as ex:
            f1 = ex.submit(client.call, "echo", {"msg": "1", "sleep_s": 0.25}, actor="s", timeout_s=3)
            f2 = ex.submit(client.call, "echo", {"msg": "2", "sleep_s": 0.25}, actor="s", timeout_s=3)
            assert f1.result()["echo"] == "1" and f2.result()["echo"] == "2"
        elapsed = time.monotonic() - t0
        assert elapsed < 0.48
        client.call("inc", {"n": 1}, actor="s", timeout_s=2)
        read_threads = [name for kind, name in state["threads"] if kind == "read"]
        write_threads = [name for kind, name in state["threads"] if kind == "write"]
        assert all(name.startswith("ctl-read") for name in read_threads)
        assert all(not name.startswith("ctl-read") for name in write_threads)
    finally:
        stop.set()
        t.join(timeout=3)


def test_client_timeout_when_no_server():
    r = fakeredis.FakeRedis()
    client = ControlClient(r, KEY)
    with pytest.raises(ControlCallError) as exc:
        client.call("echo", {}, actor="s", timeout_s=0.15)
    assert exc.value.status == 504 and exc.value.code == "timeout"
