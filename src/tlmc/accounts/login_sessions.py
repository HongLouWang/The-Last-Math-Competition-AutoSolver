"""Interactive headless CLI login session manager for the web control plane."""

from __future__ import annotations

import errno
import os
import pty
import re
import shutil
import signal
import subprocess
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from tlmc.accounts.models import ProviderId

SESSION_TTL_S = 600
MAX_ACTIVE_SESSIONS = 3
MAX_OUTPUT_CHARS = 16_384

_ANSI_CSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_ANSI_OSC_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_ANSI_SINGLE_RE = re.compile(r"\x1b[@-_]")
_URL_RE = re.compile(r"https://[^\s\"'<>]+")
_DEVICE_CODE_RE = re.compile(r"\b[A-Z0-9]{4,6}-[A-Z0-9]{4,6}\b")

SessionState = Literal["running", "succeeded", "failed", "cancelled", "timed_out"]


def strip_ansi(text: str) -> str:
    cleaned = _ANSI_OSC_RE.sub("", text)
    cleaned = _ANSI_CSI_RE.sub("", cleaned)
    cleaned = _ANSI_SINGLE_RE.sub("", cleaned)
    return cleaned.replace("\r\n", "\n").replace("\r", "\n")


def _extract_auth_url(text: str) -> str | None:
    m = _URL_RE.search(text)
    if not m:
        return None
    return m.group(0).rstrip(".,;)")


def _extract_user_code(text: str, auth_url: str | None) -> str | None:
    # Strip URLs before scanning so path/query tokens are not misclassified as user codes.
    scrubbed = _URL_RE.sub(" ", text)
    if auth_url:
        scrubbed = scrubbed.replace(auth_url, " ")
    for match in _DEVICE_CODE_RE.finditer(scrubbed):
        candidate = match.group(0)
        if any(ch.isdigit() for ch in candidate) or any(ch.isalpha() for ch in candidate):
            return candidate
    return None


def _looks_awaiting_input(provider: ProviderId, text: str) -> bool:
    if provider in ("agy", "claudecode", "opencode"):
        return True
    tail = "\n".join(text.splitlines()[-6:]).lower()
    return any(tok in tail for tok in ("code:", "paste", "authorization code", "press enter"))


def build_headless_login_command(
    provider: ProviderId,
    staging_home: Path,
    *,
    region: str | None = None,
    target: str | None = None,
    check_binary: bool = True,
) -> tuple[list[str], dict[str, str]]:
    """Prepare isolated 0700 home and return ``(argv, env)`` for a headless login."""
    staging_home.mkdir(parents=True, exist_ok=True)
    os.chmod(staging_home, 0o700)

    env = os.environ.copy()
    env["BROWSER"] = "true"
    env["NO_COLOR"] = "1"
    env["TERM"] = "dumb"

    if provider == "zcode":
        env["ZCODE_DATA_BASE_DIR"] = str(staging_home)
        env["ZCODE_HOME"] = str(staging_home / ".zcode")
        cmd = ["zcode", "login", "zai", "--no-browser", "--no-color"]
    elif provider == "agy":
        env["HOME"] = str(staging_home)
        cmd = ["agy", "login", "--no-browser"]
    elif provider == "codex":
        env["CODEX_HOME"] = str(staging_home / ".codex")
        cmd = ["codex", "login", "--device-auth"]
    elif provider == "mcode":
        env["HOME"] = str(staging_home)
        env["MINIMAX_DATA_DIR"] = str(staging_home / ".minimax")
        cmd = ["mcode", "login", "--no-browser"]
        if region in ("cn", "global"):
            cmd.extend(["--region", region])
    elif provider == "claudecode":
        from tlmc.agents.claudecode import resolve_claude_binary

        env["HOME"] = str(staging_home)
        env["CLAUDE_CONFIG_DIR"] = str(staging_home / ".claude")
        cmd = [resolve_claude_binary(), "auth", "login"]
    elif provider == "opencode":
        env["HOME"] = str(staging_home)
        env["XDG_DATA_HOME"] = str(staging_home / ".local" / "share")
        env["XDG_CONFIG_HOME"] = str(staging_home / ".config")
        env["OPENCODE_DATA_DIR"] = str(staging_home / ".local" / "share" / "opencode")
        cmd = ["opencode", "auth", "login"]
        if target and target.strip():
            cmd.append(target.strip())
    else:
        raise ValueError(f"headless login is not supported for provider {provider}")

    if check_binary and shutil.which(cmd[0]) is None:
        raise FileNotFoundError(f"CLI binary {cmd[0]!r} is not installed")
    return cmd, env


@dataclass
class _LoginSession:
    session_id: str
    provider: ProviderId
    account_name: str
    staging_home: Path
    proc: subprocess.Popen[bytes]
    master_fd: int | None
    on_complete: Callable[[Path], dict[str, Any]]
    created_at: float
    expires_at: float
    state: SessionState = "running"
    output: str = ""
    auth_url: str | None = None
    user_code: str | None = None
    awaiting_input: bool = False
    error: str | None = None
    account: dict[str, Any] | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)
    ready_event: threading.Event = field(default_factory=threading.Event)
    output_event: threading.Event = field(default_factory=threading.Event)
    done_event: threading.Event = field(default_factory=threading.Event)

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "session_id": self.session_id,
                "provider": self.provider,
                "account_name": self.account_name,
                "state": self.state,
                "auth_url": self.auth_url,
                "user_code": self.user_code,
                "awaiting_input": self.awaiting_input if self.state == "running" else False,
                "output": self.output,
                "error": self.error,
                "account": self.account,
            }


class TooManyLoginSessionsError(RuntimeError):
    """Raised when active headless login sessions exceed MAX_ACTIVE_SESSIONS."""


class LoginSessionNotFoundError(KeyError):
    """Raised when a login session ID does not exist or has expired."""


class LoginSessionStateError(RuntimeError):
    """Raised when attempting an operation invalid for the current session state."""


class LoginSessionManager:
    """Manages short-lived headless CLI login subprocesses for web onboarding."""

    def __init__(
        self,
        staging_root: Path,
        *,
        ttl_s: float = SESSION_TTL_S,
        max_active: int = MAX_ACTIVE_SESSIONS,
        cmd_builder: Callable[..., tuple[list[str], dict[str, str]]] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._staging_root = staging_root
        self._ttl_s = ttl_s
        self._max_active = max_active
        self._cmd_builder = cmd_builder or build_headless_login_command
        self._clock = clock
        self._lock = threading.Lock()
        self._sessions: dict[str, _LoginSession] = {}

    def _cleanup_staging(self, staging_home: Path) -> None:
        if staging_home.exists():
            shutil.rmtree(staging_home, ignore_errors=True)

    def _kill_proc(self, proc: subprocess.Popen[bytes]) -> None:
        if proc.poll() is not None:
            return
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except OSError:
            try:
                proc.terminate()
            except OSError:
                pass
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                try:
                    proc.kill()
                except OSError:
                    pass
            try:
                proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                pass

    def _reap_locked(self) -> None:
        now = self._clock()
        expired_ids = [
            sid
            for sid, sess in self._sessions.items()
            if (sess.state == "running" and now >= sess.expires_at)
            or (sess.state != "running" and now >= sess.expires_at + 120.0)
        ]
        for sid in expired_ids:
            sess = self._sessions.pop(sid, None)
            if sess is None:
                continue
            if sess.state == "running":
                with sess.lock:
                    sess.state = "timed_out"
                    sess.error = "login session timed out"
                self._kill_proc(sess.proc)
                sess.done_event.set()
            self._cleanup_staging(sess.staging_home)

    def start(
        self,
        *,
        provider: ProviderId,
        account_name: str,
        on_complete: Callable[[Path], dict[str, Any]],
        region: str | None = None,
        target: str | None = None,
        ready_wait_s: float = 1.5,
    ) -> dict[str, Any]:
        with self._lock:
            self._reap_locked()
            running = sum(1 for s in self._sessions.values() if s.state == "running")
            if running >= self._max_active:
                raise TooManyLoginSessionsError(
                    f"too many active login sessions ({running}/{self._max_active}); cancel or finish one first"
                )

        sid = uuid.uuid4().hex[:24]
        staging_home = self._staging_root / sid
        try:
            cmd, env = self._cmd_builder(
                provider,
                staging_home,
                region=region,
                target=target,
            )
        except BaseException:
            self._cleanup_staging(staging_home)
            raise

        master_fd: int | None = None
        slave_fd: int | None = None
        try:
            master_fd, slave_fd = pty.openpty()
            proc = subprocess.Popen(
                cmd,
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                env=env,
                start_new_session=True,
                close_fds=True,
            )
            os.close(slave_fd)
            slave_fd = None
        except OSError:
            if slave_fd is not None:
                os.close(slave_fd)
            if master_fd is not None:
                os.close(master_fd)
                master_fd = None
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    env=env,
                    start_new_session=True,
                    close_fds=True,
                )
            except BaseException:
                self._cleanup_staging(staging_home)
                raise

        now = self._clock()
        sess = _LoginSession(
            session_id=sid,
            provider=provider,
            account_name=account_name,
            staging_home=staging_home,
            proc=proc,
            master_fd=master_fd,
            on_complete=on_complete,
            created_at=now,
            expires_at=now + self._ttl_s,
            awaiting_input=(provider in ("agy", "claudecode", "opencode")),
        )
        with self._lock:
            self._sessions[sid] = sess

        threading.Thread(target=self._watch_session, args=(sess,), daemon=True, name=f"login-{sid[:8]}").start()
        sess.ready_event.wait(timeout=ready_wait_s)
        return sess.snapshot()

    def _append_chunk(self, sess: _LoginSession, raw_bytes: bytes) -> None:
        text = strip_ansi(raw_bytes.decode("utf-8", errors="replace"))
        if not text:
            return
        with sess.lock:
            combined = sess.output + text
            if len(combined) > MAX_OUTPUT_CHARS:
                combined = combined[-MAX_OUTPUT_CHARS:]
            sess.output = combined
            url = _extract_auth_url(combined)
            if url:
                sess.auth_url = url
            code = _extract_user_code(combined, sess.auth_url)
            if code:
                sess.user_code = code
            sess.awaiting_input = _looks_awaiting_input(sess.provider, combined)
            has_url = bool(sess.auth_url)
        sess.output_event.set()
        if has_url:
            sess.ready_event.set()

    def _watch_session(self, sess: _LoginSession) -> None:
        try:
            if sess.master_fd is not None:
                os.set_blocking(sess.master_fd, True)
                while True:
                    if self._clock() >= sess.expires_at:
                        with sess.lock:
                            if sess.state == "running":
                                sess.state = "timed_out"
                                sess.error = "login session timed out"
                        self._kill_proc(sess.proc)
                        break
                    try:
                        chunk = os.read(sess.master_fd, 4096)
                    except OSError as exc:
                        if exc.errno == errno.EIO:
                            break
                        if exc.errno in (errno.EAGAIN, errno.EINTR):
                            continue
                        break
                    if not chunk:
                        break
                    self._append_chunk(sess, chunk)
            elif sess.proc.stdout is not None:
                while True:
                    chunk = sess.proc.stdout.read(4096)
                    if not chunk:
                        break
                    self._append_chunk(sess, chunk)
            rc = sess.proc.wait()
            with sess.lock:
                cur_state = sess.state
            if cur_state == "running":
                if rc == 0:
                    try:
                        acct = sess.on_complete(sess.staging_home)
                        with sess.lock:
                            sess.account = acct
                            sess.state = "succeeded"
                            sess.awaiting_input = False
                    except Exception as exc:  # noqa: BLE001
                        with sess.lock:
                            sess.state = "failed"
                            sess.error = str(exc) or type(exc).__name__
                            sess.awaiting_input = False
                else:
                    with sess.lock:
                        sess.state = "failed"
                        sess.error = f"login command exited with status {rc}"
                        sess.awaiting_input = False
        finally:
            if sess.master_fd is not None:
                try:
                    os.close(sess.master_fd)
                except OSError:
                    pass
                sess.master_fd = None
            sess.ready_event.set()
            sess.output_event.set()
            sess.done_event.set()
            self._cleanup_staging(sess.staging_home)

    def get_status(self, session_id: str) -> dict[str, Any]:
        with self._lock:
            self._reap_locked()
            sess = self._sessions.get(session_id)
        if sess is None:
            raise LoginSessionNotFoundError(f"login session {session_id} not found")
        if sess.state == "running" and self._clock() >= sess.expires_at:
            self._kill_proc(sess.proc)
            with sess.lock:
                if sess.state == "running":
                    sess.state = "timed_out"
                    sess.error = "login session timed out"
            sess.done_event.set()
        return sess.snapshot()

    def send_input(self, session_id: str, text: str, wait_s: float = 1.5) -> dict[str, Any]:
        with self._lock:
            self._reap_locked()
            sess = self._sessions.get(session_id)
        if sess is None:
            raise LoginSessionNotFoundError(f"login session {session_id} not found")
        with sess.lock:
            if sess.state != "running":
                raise LoginSessionStateError(f"login session is {sess.state}")
            fd = sess.master_fd
            stdin_pipe = sess.proc.stdin
        payload = (text.strip() + "\n").encode("utf-8")
        sess.output_event.clear()
        try:
            if fd is not None:
                os.write(fd, payload)
            elif stdin_pipe is not None:
                stdin_pipe.write(payload)
                stdin_pipe.flush()
            else:
                raise LoginSessionStateError("login session has no writable input stream")
        except OSError as exc:
            raise LoginSessionStateError(f"failed to send input: {exc}") from exc

        if not sess.done_event.wait(timeout=wait_s):
            sess.output_event.wait(timeout=0.3)
        return sess.snapshot()

    def cancel(self, session_id: str) -> dict[str, Any]:
        with self._lock:
            sess = self._sessions.get(session_id)
        if sess is None:
            raise LoginSessionNotFoundError(f"login session {session_id} not found")
        with sess.lock:
            if sess.state == "running":
                sess.state = "cancelled"
                sess.error = "cancelled by operator"
                sess.awaiting_input = False
        self._kill_proc(sess.proc)
        sess.done_event.set()
        self._cleanup_staging(sess.staging_home)
        return sess.snapshot()

    def shutdown(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for sess in sessions:
            if sess.state == "running":
                with sess.lock:
                    sess.state = "cancelled"
            self._kill_proc(sess.proc)
            sess.done_event.set()
            self._cleanup_staging(sess.staging_home)
