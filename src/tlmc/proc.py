"""Subprocess execution with process-group timeout and cooperative cancel."""

from __future__ import annotations

import os
import signal
import subprocess
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from tlmc.db.session import utcnow

MAX_CAPTURE = 10 * 1024 * 1024


@dataclass
class CmdResult:
    args: list[str]
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool
    interrupted: bool
    started_at: datetime
    ended_at: datetime


def _reset_sigint() -> None:
    signal.signal(signal.SIGINT, signal.SIG_DFL)


def _signal_group(proc: subprocess.Popen, sig: int) -> None:
    try:
        os.killpg(proc.pid, sig)
    except ProcessLookupError:
        pass


def _stop(proc: subprocess.Popen, first: int, grace: float) -> None:
    _signal_group(proc, first)
    try:
        proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        _signal_group(proc, signal.SIGKILL)
        proc.wait()


def _read(f) -> str:
    f.flush()
    f.seek(0)
    return f.read(MAX_CAPTURE).decode("utf-8", errors="replace")


def run_cmd(
    args: list[str],
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout_s: float | None = None,
    cancel: threading.Event | None = None,
    stdout_path: Path | None = None,
    stderr_path: Path | None = None,
    input_text: str | None = None,
) -> CmdResult:
    started = utcnow()
    out_f = open(stdout_path, "w+b") if stdout_path else tempfile.TemporaryFile()
    err_f = open(stderr_path, "w+b") if stderr_path else tempfile.TemporaryFile()
    timed_out = interrupted = False
    try:
        proc = subprocess.Popen(
            args, cwd=cwd, env=env, stdout=out_f, stderr=err_f,
            stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
            start_new_session=True,
            preexec_fn=_reset_sigint,  # a parent started with nohup/& ignores SIGINT, which children inherit
        )
        if input_text is not None:
            proc.stdin.write(input_text.encode())
            proc.stdin.close()
        deadline = None if timeout_s is None else started.timestamp() + timeout_s
        while True:
            try:
                proc.wait(timeout=0.2)
                break
            except subprocess.TimeoutExpired:
                pass
            if cancel is not None and cancel.is_set():
                interrupted = True
                _stop(proc, signal.SIGINT, grace=30)
                break
            if deadline is not None and utcnow().timestamp() >= deadline:
                timed_out = True
                _stop(proc, signal.SIGTERM, grace=10)
                break
        return CmdResult(list(args), proc.returncode, _read(out_f), _read(err_f),
                         timed_out, interrupted, started, utcnow())
    finally:
        out_f.close()
        err_f.close()


Runner = Callable[..., CmdResult]
