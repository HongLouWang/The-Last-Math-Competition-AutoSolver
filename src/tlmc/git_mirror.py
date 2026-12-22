"""Dedicated clone of upstream (remote `upstream`) and the fork (remote `origin`).

The GitHub token is never written to disk: pushes pass it as a one-shot HTTP header.
"""

from __future__ import annotations

import base64
import fcntl
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from tlmc.proc import Runner, run_cmd


class GitError(Exception):
    pass


def github_url(repo: str) -> str:
    return f"https://github.com/{repo}.git"


@contextmanager
def mirror_lock(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(str(path) + ".lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


class GitMirror:
    def __init__(
        self,
        path: Path,
        fork_repo: str,
        upstream_repo: str,
        token: str | None,
        runner: Runner = run_cmd,
        url_for: Callable[[str], str] = github_url,
    ):
        self.path = path
        self.fork_repo = fork_repo
        self.upstream_repo = upstream_repo
        self._token = token
        self._run = runner
        self._url_for = url_for

    def _git(self, *args: str, auth: bool = False, timeout: float = 900) -> str:
        pre: list[str] = []
        if auth and self._token and self._url_for is github_url:
            basic = base64.b64encode(f"x-access-token:{self._token}".encode()).decode()
            pre = ["-c", "credential.helper=", "-c", f"http.https://github.com/.extraheader=AUTHORIZATION: basic {basic}"]
        r = self._run(["git", *pre, *args], cwd=self.path, timeout_s=timeout)
        if r.returncode != 0:
            raise GitError(f"git {args[0]} failed: {r.stderr.strip()[:500]}")
        return r.stdout

    def ensure(self) -> None:
        if not (self.path / ".git").exists():
            self.path.mkdir(parents=True, exist_ok=True)
            self._git("init", "-b", "main")
            self._git("remote", "add", "upstream", self._url_for(self.upstream_repo))
            self._git("remote", "add", "origin", self._url_for(self.fork_repo))
            self._git("config", "user.name", "tlmc-autoresolver")
            self._git("config", "user.email", "tlmc-autoresolver@users.noreply.github.com")

    def fetch_upstream(self) -> str:
        self._git("fetch", "--prune", "upstream", "main", auth=True)
        return self._git("rev-parse", "upstream/main").strip()

    def checkout_upstream(self) -> None:
        self._git("checkout", "--force", "-B", "tlmc-sync", "upstream/main")
        self._git("clean", "-fd")

    def start_branch(self, branch: str) -> None:
        self._git("checkout", "--force", "-B", branch, "upstream/main")
        self._git("clean", "-fd")

    def commit_all(self, message: str, author: str) -> str:
        self._git("add", "-A")
        self._git("commit", "-m", message, f"--author={author}")
        return self._git("rev-parse", "HEAD").strip()

    def push(self, branch: str, fork_repo: str | None = None) -> None:
        target = self._url_for(fork_repo) if (fork_repo and fork_repo != self.fork_repo) else "origin"
        self._git("push", "--force", target, f"{branch}:{branch}", auth=True)
