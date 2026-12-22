import threading
import time
from pathlib import Path

from tlmc.proc import run_cmd


def test_success_captures_output():
    r = run_cmd(["sh", "-c", "echo out; echo err >&2"])
    assert (r.returncode, r.stdout.strip(), r.stderr.strip()) == (0, "out", "err")
    assert not r.timed_out and not r.interrupted


def test_timeout_kills_process_group():
    t0 = time.monotonic()
    r = run_cmd(["sh", "-c", "sleep 30 & sleep 30"], timeout_s=1)
    assert r.timed_out and time.monotonic() - t0 < 20


def test_cancel_sends_sigint():
    ev = threading.Event()
    threading.Timer(0.5, ev.set).start()
    r = run_cmd(["sh", "-c", "trap 'exit 130' INT; while true; do sleep 0.1; done"], cancel=ev)
    assert r.interrupted and r.returncode == 130


def test_stdout_to_file(tmp_path: Path):
    out = tmp_path / "o.log"
    r = run_cmd(["sh", "-c", "echo hello"], stdout_path=out)
    assert out.read_text().strip() == "hello" and r.stdout.strip() == "hello"
