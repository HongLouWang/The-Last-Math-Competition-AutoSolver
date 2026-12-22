"""Detached child processes (workers, triage) and liveness checks."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from tlmc.config import repo_root
from tlmc.paths import var_dir


def pid_alive(pid: int | None, marker: str | None = None) -> bool:
    """True if `pid` runs and is not a zombie; with /proc, also require `marker` in its command line."""
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    proc = Path(f"/proc/{pid}")
    if proc.exists():
        try:
            if (proc / "stat").read_text().rsplit(")", 1)[1].split()[0] == "Z":
                return False
            if marker and marker not in (proc / "cmdline").read_bytes().decode(errors="replace"):
                return False
        except OSError:
            return False
    return True


def child_env() -> dict[str, str]:
    """Environment for children: the venv's bin dir first so agents can run `tlmc ctx`."""
    env = os.environ.copy()
    env["PATH"] = f"{Path(sys.executable).parent}{os.pathsep}{env.get('PATH', '')}"
    return env


class Spawner:
    def __init__(self, logs_dir: Path | None = None):
        self.logs_dir = logs_dir or var_dir() / "logs"
        self._children: list[subprocess.Popen] = []

    def _spawn(self, args: list[str], log_name: str) -> int:
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        with open(self.logs_dir / f"{log_name}.log", "ab") as log_fh:
            p = subprocess.Popen([sys.executable, "-m", "tlmc.cli", *args], stdin=subprocess.DEVNULL,
                                 stdout=log_fh, stderr=subprocess.STDOUT, start_new_session=True,
                                 env=child_env(), cwd=repo_root())
        self._children.append(p)
        return p.pid

    def spawn_worker(self, task_id: str) -> int:
        return self._spawn(["worker", task_id], f"worker-{task_id}")

    def spawn_triage(self) -> int:
        return self._spawn(["triage-batch"], "triage")

    def reap(self) -> None:
        """Collect exited children so they do not linger as zombies."""
        self._children = [p for p in self._children if p.poll() is None]
