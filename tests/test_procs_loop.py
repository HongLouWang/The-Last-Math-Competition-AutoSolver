import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from tlmc.services.loop import run_loop
from tlmc.services.procs import Spawner, pid_alive


def test_pid_alive_self_and_dead():
    assert pid_alive(os.getpid())
    assert not pid_alive(None)
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    assert not pid_alive(p.pid)


@pytest.mark.skipif(not Path("/proc").exists(), reason="needs /proc (Linux container)")
def test_pid_alive_detects_zombie_and_marker():
    z = subprocess.Popen([sys.executable, "-c", "pass"])
    time.sleep(0.5)  # exited but not reaped -> zombie
    assert not pid_alive(z.pid)
    z.wait()
    q = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)", "marker-123"])
    try:
        assert pid_alive(q.pid, "marker-123") and not pid_alive(q.pid, "other-task")
    finally:
        q.kill()
        q.wait()


def test_spawner_runs_cli_detached(tmp_path: Path):
    sp = Spawner(logs_dir=tmp_path)
    sp._spawn(["--help"], "help")
    for _ in range(100):
        sp.reap()
        if not sp._children:
            break
        time.sleep(0.1)
    assert "TLMC AutoResolver" in (tmp_path / "help.log").read_text()


def test_run_loop_backs_off_and_stops():
    stop = threading.Event()
    calls = []

    def tick():
        calls.append(time.monotonic())
        if len(calls) == 1:
            raise RuntimeError("boom")
        stop.set()

    run_loop("t", tick, lambda: 0, stop, backoff_base=0.01)
    assert len(calls) == 2
