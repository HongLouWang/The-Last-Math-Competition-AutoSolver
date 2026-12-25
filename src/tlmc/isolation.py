"""Runtime isolation for agent invocations: filesystem sandboxing, env sanitization, and network URL blocklist."""

from __future__ import annotations

import ipaddress
import logging
import os
import posixpath
import re
import selectors
import shlex
import shutil
import socket
import socketserver
import ssl
import subprocess
import sys
import tempfile
import threading
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote, urlsplit

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from tlmc.config import IsolationRole, Settings, repo_root
from tlmc.paths import lean_template_dir, var_dir

log = logging.getLogger(__name__)

_SCP_LIKE_RE = re.compile(r"^(?:[^@/\s]+@)?([A-Za-z0-9.-]+):([^\s/].*)$")
_HOST_CLEAN_RE = re.compile(r"^[A-Za-z0-9.-]+$")
_SENSITIVE_EXACT_ENV = frozenset({"GH_TOKEN", "GITHUB_TOKEN", "ZAI_API_KEY"})
_MAX_HEADER_BYTES = 65536
_TUNNEL_BUF = 65536


@dataclass(frozen=True)
class IsolationSpec:
    filesystem: bool
    network: bool
    blocked_urls: tuple[str, ...]
    blocked_paths: tuple[Path, ...]
    allowed_ro_paths: tuple[Path, ...]
    allowed_rw_paths: tuple[Path, ...] = ()
    accounts_base: Path | None = None


def _resolve_path(p: Path) -> Path:
    try:
        return p.expanduser().resolve()
    except OSError:
        return p.expanduser()


def _is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def _dedup_paths(paths: Iterable[Path]) -> tuple[Path, ...]:
    out: list[Path] = []
    seen: set[Path] = set()
    for p in paths:
        rp = _resolve_path(p)
        if rp not in seen:
            seen.add(rp)
            out.append(rp)
    return tuple(out)


def build_isolation_spec(
    settings: Settings,
    role: IsolationRole,
    *,
    repo_path: Path | None = None,
    var_path: Path | None = None,
    lean_tpl: Path | None = None,
) -> IsolationSpec | None:
    """Build an ``IsolationSpec`` for ``role`` from ``settings``, or ``None`` if disabled."""
    fs_on = settings.isolation.filesystem_active(role)
    net_on = settings.isolation.network_active(role)
    if not fs_on and not net_on:
        return None

    r_root = _resolve_path(repo_path or repo_root())
    v_root = _resolve_path(var_path or var_dir())
    blocked: list[Path] = [r_root, v_root]

    sibling_tlmc = r_root.parent / "The-Last-Math-Competition"
    if sibling_tlmc.exists() or sibling_tlmc.is_symlink():
        blocked.append(_resolve_path(sibling_tlmc))

    for raw_extra in settings.isolation.extra_blocked_paths:
        if raw_extra.strip():
            blocked.append(_resolve_path(Path(raw_extra.strip())))

    ro_paths: list[Path] = []
    tpl_root = _resolve_path(lean_tpl or lean_template_dir())
    if tpl_root.exists():
        ro_paths.append(tpl_root)

    blocked_urls = tuple(settings.effective_blocked_urls()) if net_on else ()
    return IsolationSpec(
        filesystem=fs_on,
        network=net_on,
        blocked_urls=blocked_urls,
        blocked_paths=_dedup_paths(blocked),
        allowed_ro_paths=_dedup_paths(ro_paths),
        accounts_base=v_root / "accounts",
    )


def _multi_unquote(text: str, rounds: int = 2) -> str:
    cur = text
    for _ in range(rounds):
        nxt = unquote(cur)
        if nxt == cur:
            break
        cur = nxt
    return cur


def _normalize_path(raw_path: str, *, strip_git: bool = True) -> str:
    decoded = _multi_unquote(raw_path or "/").replace("\\", "/")
    norm = posixpath.normpath(decoded)
    if norm in ("", "."):
        norm = "/"
    if not norm.startswith("/"):
        norm = "/" + norm
    parts = [p.lower() for p in norm.split("/") if p and p != "."]
    if strip_git:
        parts = [p[:-4] if (p.endswith(".git") and len(p) > 4) else p for p in parts]
    return "/" + "/".join(parts)


def _split_host_port(netloc: str) -> tuple[str, int | None]:
    raw = netloc.strip()
    if "@" in raw:
        raw = raw.rsplit("@", 1)[1]
    if raw.startswith("["):
        end = raw.find("]")
        if end != -1:
            host = raw[1:end]
            rest = raw[end + 1 :]
            port = int(rest[1:]) if rest.startswith(":") and rest[1:].isdigit() else None
            return host.lower().rstrip("."), port
    if ":" in raw and raw.count(":") == 1:
        host, port_s = raw.split(":", 1)
        if port_s.isdigit():
            return host.lower().rstrip("."), int(port_s)
    return raw.lower().rstrip("."), None


class NetworkBlocklist:
    """Path-aware URL, host, and GitHub repository blocklist."""

    def __init__(self, entries: Iterable[str]):
        self.raw_entries: tuple[str, ...] = tuple(e.strip() for e in entries if e and e.strip())
        self.blocked_hosts: set[str] = set()
        self.path_rules: dict[str, set[str]] = {}
        self.repo_slugs: set[str] = set()
        for entry in self.raw_entries:
            self._add_entry(entry)

    def _add_entry(self, entry: str) -> None:
        m = _SCP_LIKE_RE.match(entry)
        if m and "://" not in entry:
            host, raw_path = m.group(1).lower().rstrip("."), "/" + m.group(2)
        else:
            candidate = entry if "://" in entry else f"http://{entry}"
            sp = urlsplit(candidate)
            host, _ = _split_host_port(sp.netloc)
            raw_path = sp.path
        if not host:
            return
        if not raw_path or raw_path == "/":
            self.blocked_hosts.add(host)
            return
        norm = _normalize_path(raw_path, strip_git=True)
        if norm == "/":
            self.blocked_hosts.add(host)
            return
        self.path_rules.setdefault(host, set()).add(norm)
        if host in ("github.com", "www.github.com"):
            segs = [s for s in norm.split("/") if s]
            if len(segs) >= 2:
                slug = f"{segs[0]}/{segs[1]}"
                self.repo_slugs.add(slug)
                self.path_rules.setdefault("github.com", set()).add(f"/{slug}")
                self.path_rules.setdefault("www.github.com", set()).add(f"/{slug}")
                self.path_rules.setdefault("raw.githubusercontent.com", set()).add(f"/{slug}")
                self.path_rules.setdefault("codeload.github.com", set()).add(f"/{slug}")
                self.path_rules.setdefault("api.github.com", set()).add(f"/repos/{slug}")

    @property
    def inspected_hosts(self) -> frozenset[str]:
        hosts = set(self.path_rules.keys())
        if self.repo_slugs:
            hosts.update({"github.com", "www.github.com", "api.github.com"})
        return frozenset(hosts)

    def is_host_blocked(self, host: str) -> bool:
        h, _ = _split_host_port(host)
        if not h:
            return False
        return any(h == bh or h.endswith("." + bh) for bh in self.blocked_hosts)

    def is_url_blocked(self, host: str | None, target: str) -> bool:
        eff_host = ""
        raw_path = target or "/"
        raw_query = ""

        m = _SCP_LIKE_RE.match(target.strip()) if target else None
        if m and "://" not in target:
            eff_host = m.group(1).lower().rstrip(".")
            raw_path = "/" + m.group(2)
        else:
            if "://" in target:
                sp = urlsplit(target)
                eff_host, _ = _split_host_port(sp.netloc)
                raw_path = sp.path or "/"
                raw_query = sp.query
            elif target.startswith("/"):
                sp = urlsplit(target)
                raw_path = sp.path or "/"
                raw_query = sp.query
            else:
                sp = urlsplit(f"http://{target}")
                cand_host, _ = _split_host_port(sp.netloc)
                if "." in cand_host and _HOST_CLEAN_RE.match(cand_host):
                    eff_host = cand_host
                    raw_path = sp.path or "/"
                    raw_query = sp.query
                else:
                    raw_path = target
        if not eff_host and host:
            eff_host, _ = _split_host_port(host)
        if not eff_host:
            return False
        if self.is_host_blocked(eff_host):
            return True

        norm_path = _normalize_path(raw_path, strip_git=True)
        for prefix in self.path_rules.get(eff_host, ()):
            if norm_path == prefix or norm_path.startswith(prefix + "/"):
                return True

        if self.repo_slugs and eff_host in ("github.com", "www.github.com", "api.github.com"):
            decoded_q = _multi_unquote(raw_query).lower().replace(".git", "")
            for slug in self.repo_slugs:
                if slug in norm_path or slug in decoded_q:
                    return True
        return False

    def is_cli_arg_blocked(self, arg: str) -> bool:
        s = (arg or "").strip()
        if not s:
            return False
        if "://" in s or _SCP_LIKE_RE.match(s):
            if self.is_url_blocked(None, s):
                return True
        decoded = _multi_unquote(s).replace("\\", "/").lower()
        stripped = re.sub(r"\.git(?=$|[/?#])", "", decoded)
        for slug in self.repo_slugs:
            if slug in stripped:
                return True
        for host, prefixes in self.path_rules.items():
            for prefix in prefixes:
                if f"{host}{prefix}" in stripped:
                    return True
        for bh in self.blocked_hosts:
            if re.search(rf"(?:^|[@/.]){re.escape(bh)}(?:$|[:/])", stripped):
                return True
        return False

    def git_instead_of_prefixes(self) -> list[str]:
        prefixes: list[str] = []
        seen: set[str] = set()

        def _add(p: str) -> None:
            if p not in seen:
                seen.add(p)
                prefixes.append(p)

        for bh in sorted(self.blocked_hosts):
            _add(f"https://{bh}/")
            _add(f"http://{bh}/")
            _add(f"ssh://git@{bh}/")
            _add(f"git://{bh}/")
            _add(f"git@{bh}:")

        for host, paths in sorted(self.path_rules.items()):
            for prefix in sorted(paths):
                rel = prefix.lstrip("/")
                for variant in (rel, f"{rel}.git"):
                    _add(f"https://{host}/{variant}")
                    _add(f"http://{host}/{variant}")
                    _add(f"ssh://git@{host}/{variant}")
                    _add(f"git://{host}/{variant}")
                    _add(f"git@{host}:{variant}")
        return prefixes


class EphemeralCA:
    """In-memory ephemeral CA for selective HTTPS path inspection."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        now = datetime.now(UTC)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "TLMC Local Isolation CA")])
        self._cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(self._key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(hours=1))
            .not_valid_after(now + timedelta(days=30))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(
                x509.KeyUsage(
                    digital_signature=True,
                    content_commitment=False,
                    key_encipherment=False,
                    data_encipherment=False,
                    key_agreement=False,
                    key_cert_sign=True,
                    crl_sign=True,
                    encipher_only=False,
                    decipher_only=False,
                ),
                critical=True,
            )
            .sign(self._key, hashes.SHA256())
        )
        self.ca_pem: bytes = self._cert.public_bytes(serialization.Encoding.PEM)
        self._ctx_cache: dict[str, ssl.SSLContext] = {}

    def write_ca_bundles(self, directory: Path) -> tuple[Path, Path]:
        ca_only = directory / "tlmc-proxy-ca.pem"
        ca_only.write_bytes(self.ca_pem)
        bundle = directory / "tlmc-ca-bundle.pem"
        chunks: list[bytes] = []
        try:
            import certifi

            c_path = Path(certifi.where())
            if c_path.is_file():
                chunks.append(c_path.read_bytes())
        except Exception:
            pass
        if not chunks:
            for sys_ca in (
                Path("/etc/ssl/certs/ca-certificates.crt"),
                Path("/etc/ssl/cert.pem"),
                Path("/etc/pki/tls/certs/ca-bundle.crt"),
            ):
                if sys_ca.is_file():
                    chunks.append(sys_ca.read_bytes())
                    break
        chunks.append(b"\n" + self.ca_pem)
        bundle.write_bytes(b"".join(chunks))
        return ca_only, bundle

    def ssl_context_for(self, host: str) -> ssl.SSLContext:
        clean = _split_host_port(host)[0]
        with self._lock:
            cached = self._ctx_cache.get(clean)
            if cached is not None:
                return cached
            leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            now = datetime.now(UTC)
            subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, clean[:64])])
            try:
                san_entry: x509.GeneralName = x509.IPAddress(ipaddress.ip_address(clean))
            except ValueError:
                san_entry = x509.DNSName(clean)
            leaf_cert = (
                x509.CertificateBuilder()
                .subject_name(subject)
                .issuer_name(self._cert.subject)
                .public_key(leaf_key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(hours=1))
                .not_valid_after(now + timedelta(days=7))
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(x509.SubjectAlternativeName([san_entry]), critical=False)
                .sign(self._key, hashes.SHA256())
            )
            cert_pem = leaf_cert.public_bytes(serialization.Encoding.PEM)
            key_pem = leaf_key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            with tempfile.NamedTemporaryFile("wb", suffix=".pem", delete=True) as fh:
                fh.write(cert_pem + key_pem)
                fh.flush()
                ctx.load_cert_chain(certfile=fh.name)
            self._ctx_cache[clean] = ctx
            return ctx


@lru_cache(maxsize=1)
def _shared_ca() -> EphemeralCA:
    return EphemeralCA()


def _read_http_head(sock: socket.socket) -> tuple[bytes, bytes] | None:
    buf = bytearray()
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            return None
        buf.extend(chunk)
        if len(buf) > _MAX_HEADER_BYTES:
            raise ValueError("HTTP header exceeded limit")
    idx = buf.index(b"\r\n\r\n") + 4
    return bytes(buf[:idx]), bytes(buf[idx:])


def _parse_headers(head_bytes: bytes) -> tuple[str, list[tuple[str, str]]]:
    text = head_bytes.decode("latin-1")
    lines = text.split("\r\n")
    req_line = lines[0]
    headers: list[tuple[str, str]] = []
    for ln in lines[1:]:
        if not ln:
            break
        if ":" in ln:
            k, v = ln.split(":", 1)
            headers.append((k.strip(), v.strip()))
    return req_line, headers


def _rewrite_headers_close(req_line: str, headers: list[tuple[str, str]]) -> bytes:
    filtered = [
        f"{k}: {v}"
        for k, v in headers
        if k.lower() not in ("connection", "proxy-connection")
    ]
    filtered.append("Connection: close")
    return (req_line + "\r\n" + "\r\n".join(filtered) + "\r\n\r\n").encode("latin-1")


def _pump_bidirectional(a: socket.socket, b: socket.socket, timeout_s: float = 300.0) -> None:
    sel = selectors.DefaultSelector()
    sel.register(a, selectors.EVENT_READ, data=b)
    sel.register(b, selectors.EVENT_READ, data=a)
    try:
        while sel.get_map():
            events = sel.select(timeout=timeout_s)
            if not events:
                break
            for key, _ in events:
                src: socket.socket = key.fileobj  # type: ignore[assignment]
                dst: socket.socket = key.data
                try:
                    data = src.recv(_TUNNEL_BUF)
                except (OSError, ssl.SSLError):
                    data = b""
                if not data:
                    sel.unregister(src)
                    try:
                        dst.shutdown(socket.SHUT_WR)
                    except OSError:
                        pass
                    continue
                try:
                    dst.sendall(data)
                except (OSError, ssl.SSLError):
                    return
    finally:
        sel.close()


class _FilterProxyServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, blocklist: NetworkBlocklist, ca: EphemeralCA):
        self.blocklist = blocklist
        self.ca = ca
        self.upstream_ssl_ctx = ssl.create_default_context()
        super().__init__(("127.0.0.1", 0), _FilterProxyHandler)


class _FilterProxyHandler(socketserver.BaseRequestHandler):
    server: _FilterProxyServer  # type: ignore[assignment]

    def _send_forbidden(self, sock: socket.socket, detail: str = "Blocked by TLMC isolation") -> None:
        body = detail.encode("utf-8")
        resp = (
            f"HTTP/1.1 403 Forbidden\r\nContent-Type: text/plain; charset=utf-8\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n"
        ).encode("latin-1") + body
        try:
            sock.sendall(resp)
        except OSError:
            pass

    def handle(self) -> None:
        client: socket.socket = self.request
        client.settimeout(60)
        try:
            parsed = _read_http_head(client)
            if parsed is None:
                return
            head_bytes, remainder = parsed
            req_line, headers = _parse_headers(head_bytes)
            parts = req_line.split(" ", 2)
            if len(parts) < 3:
                return
            method, target, version = parts
            if method.upper() == "CONNECT":
                self._handle_connect(client, target)
            else:
                self._handle_plain_http(client, method, target, version, headers, remainder)
        except (OSError, ValueError, ssl.SSLError):
            pass

    def _handle_connect(self, client: socket.socket, target: str) -> None:
        host, port = _split_host_port(target)
        port = port or 443
        if not host or self.server.blocklist.is_host_blocked(host):
            self._send_forbidden(client, f"Blocked host: {host}")
            return

        if host not in self.server.blocklist.inspected_hosts:
            try:
                upstream = socket.create_connection((host, port), timeout=30)
            except OSError:
                return
            try:
                client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                _pump_bidirectional(client, upstream)
            finally:
                upstream.close()
            return

        client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        tls_ctx = self.server.ca.ssl_context_for(host)
        with tls_ctx.wrap_socket(client, server_side=True) as tls_client:
            tls_client.settimeout(60)
            inner = _read_http_head(tls_client)
            if inner is None:
                return
            inner_head, inner_rem = inner
            req_line, headers = _parse_headers(inner_head)
            parts = req_line.split(" ", 2)
            if len(parts) < 2:
                return
            req_target = parts[1]
            host_hdr = next((v for k, v in headers if k.lower() == "host"), host)
            if self.server.blocklist.is_url_blocked(host, req_target) or self.server.blocklist.is_url_blocked(
                host_hdr, req_target
            ):
                self._send_forbidden(tls_client, f"Blocked URL on {host}: {req_target}")
                return

            raw_up = socket.create_connection((host, port), timeout=30)
            try:
                with self.server.upstream_ssl_ctx.wrap_socket(raw_up, server_hostname=host) as tls_up:
                    tls_up.sendall(_rewrite_headers_close(req_line, headers))
                    if inner_rem:
                        tls_up.sendall(inner_rem)
                    _pump_bidirectional(tls_client, tls_up)
            finally:
                raw_up.close()

    def _handle_plain_http(
        self,
        client: socket.socket,
        method: str,
        target: str,
        version: str,
        headers: list[tuple[str, str]],
        remainder: bytes,
    ) -> None:
        host_hdr = next((v for k, v in headers if k.lower() == "host"), "")
        if self.server.blocklist.is_url_blocked(host_hdr, target):
            self._send_forbidden(client, f"Blocked URL: {target}")
            return
        sp = urlsplit(target)
        host, port = _split_host_port(sp.netloc or host_hdr)
        port = port or 80
        if not host:
            return
        origin_target = sp.path or "/"
        if sp.query:
            origin_target += f"?{sp.query}"
        req_line = f"{method} {origin_target} {version}"
        upstream = socket.create_connection((host, port), timeout=30)
        try:
            upstream.sendall(_rewrite_headers_close(req_line, headers))
            if remainder:
                upstream.sendall(remainder)
            _pump_bidirectional(client, upstream)
        finally:
            upstream.close()


class LocalFilterProxy:
    """Context-managed local HTTP/HTTPS selective filtering proxy."""

    def __init__(self, blocklist: NetworkBlocklist, ca: EphemeralCA | None = None):
        self.blocklist = blocklist
        self.ca = ca or _shared_ca()
        self._server: _FilterProxyServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        assert self._server is not None
        host, port = self._server.server_address
        return f"http://{host}:{port}"

    def __enter__(self) -> LocalFilterProxy:
        self._server = _FilterProxyServer(self.blocklist, self.ca)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *args) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None


def sanitize_env(
    base_env: dict[str, str],
    env_overrides: dict[str, str] | None,
    *,
    cwd: Path,
    repo_path: Path | None = None,
    var_path: Path | None = None,
    strip_repo_paths: bool = True,
) -> dict[str, str]:
    """Strip host TLMC secrets and repo paths before applying explicit per-lease overrides."""
    r_root = _resolve_path(repo_path or repo_root())
    v_root = _resolve_path(var_path or var_dir())
    env: dict[str, str] = {}
    for k, v in base_env.items():
        if strip_repo_paths and (k.startswith("TLMC_") or k in _SENSITIVE_EXACT_ENV):
            continue
        env[k] = v

    if strip_repo_paths:
        raw_path = env.get("PATH", "")
        kept_path = [
            entry
            for entry in raw_path.split(os.pathsep)
            if entry and not _is_relative_to(_resolve_path(Path(entry)), r_root)
        ]
        env["PATH"] = os.pathsep.join(kept_path)
        venv = env.get("VIRTUAL_ENV")
        if venv and _is_relative_to(_resolve_path(Path(venv)), r_root):
            env.pop("VIRTUAL_ENV", None)
        ceilings = _dedup_paths((cwd.parent, v_root, r_root))
        env["GIT_CEILING_DIRECTORIES"] = os.pathsep.join(str(p) for p in ceilings)

    if env_overrides:
        env.update(env_overrides)
    return env


def _choose_shim_python(clean_path: str) -> str | None:
    exe = _resolve_path(Path(sys.executable))
    if not _is_relative_to(exe, _resolve_path(repo_root())):
        return str(exe)
    found = shutil.which("python3", path=clean_path)
    if found:
        return found
    for fallback in ("/usr/bin/python3", "/usr/local/bin/python3"):
        if Path(fallback).is_file():
            return fallback
    return None


def _write_cli_shims(bin_dir: Path, clean_path: str, blocklist: NetworkBlocklist) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    py_bin = _choose_shim_python(clean_path)
    rules_payload = repr(list(blocklist.raw_entries))
    for tool in ("git", "gh", "curl", "wget"):
        real_bin = shutil.which(tool, path=clean_path)
        if not real_bin:
            continue
        shim = bin_dir / tool
        if py_bin:
            shim.write_text(
                f"#!{py_bin}\n"
                "import os, posixpath, re, sys\n"
                "from urllib.parse import unquote, urlsplit\n"
                f"ENTRIES = {rules_payload}\n"
                f"REAL_BIN = {real_bin!r}\n"
                "SCP_RE = re.compile(r'^(?:[^@/\\s]+@)?([A-Za-z0-9.-]+):([^\\s/].*)$')\n"
                "HOST_CLEAN_RE = re.compile(r'^[A-Za-z0-9.-]+$')\n"
                "def multi_unquote(t):\n"
                "    for _ in range(2):\n"
                "        n = unquote(t)\n"
                "        if n == t: break\n"
                "        t = n\n"
                "    return t\n"
                "def norm_path(p):\n"
                "    d = multi_unquote(p or '/').replace('\\\\', '/')\n"
                "    n = posixpath.normpath(d)\n"
                "    if n in ('', '.'): n = '/'\n"
                "    if not n.startswith('/'): n = '/' + n\n"
                "    parts = [x.lower() for x in n.split('/') if x and x != '.']\n"
                "    parts = [x[:-4] if (x.endswith('.git') and len(x) > 4) else x for x in parts]\n"
                "    return '/' + '/'.join(parts)\n"
                "def split_hp(netloc):\n"
                "    r = netloc.strip().rsplit('@', 1)[-1]\n"
                "    if ':' in r and r.count(':') == 1 and r.split(':', 1)[1].isdigit():\n"
                "        return r.split(':', 1)[0].lower().rstrip('.')\n"
                "    return r.lower().rstrip('.')\n"
                "blocked_hosts, path_rules, slugs = set(), {}, set()\n"
                "for e in ENTRIES:\n"
                "    m = SCP_RE.match(e)\n"
                "    if m and '://' not in e: h, rp = m.group(1).lower().rstrip('.'), '/' + m.group(2)\n"
                "    else:\n"
                "        sp = urlsplit(e if '://' in e else 'http://' + e)\n"
                "        h, rp = split_hp(sp.netloc), sp.path\n"
                "    if not h: continue\n"
                "    np = norm_path(rp) if rp and rp != '/' else '/'\n"
                "    if np == '/': blocked_hosts.add(h); continue\n"
                "    path_rules.setdefault(h, set()).add(np)\n"
                "    if h in ('github.com', 'www.github.com'):\n"
                "        segs = [s for s in np.split('/') if s]\n"
                "        if len(segs) >= 2:\n"
                "            sl = segs[0] + '/' + segs[1]; slugs.add(sl)\n"
                "            for gh in ('github.com', 'www.github.com', 'raw.githubusercontent.com', 'codeload.github.com'):\n"
                "                path_rules.setdefault(gh, set()).add('/' + sl)\n"
                "            path_rules.setdefault('api.github.com', set()).add('/repos/' + sl)\n"
                "def blocked_arg(a):\n"
                "    s = (a or '').strip()\n"
                "    if not s: return False\n"
                "    dec = multi_unquote(s).replace('\\\\', '/').lower()\n"
                "    st = re.sub(r'\\.git(?=$|[/?#])', '', dec)\n"
                "    if any(sl in st for sl in slugs): return True\n"
                "    for h, ps in path_rules.items():\n"
                "        if any((h + p) in st for p in ps): return True\n"
                "    for bh in blocked_hosts:\n"
                "        if re.search(r'(?:^|[@/.])' + re.escape(bh) + r'(?:$|[:/])', st): return True\n"
                "    return False\n"
                "for arg in sys.argv[1:]:\n"
                "    for part in (arg, arg.split('=', 1)[1] if '=' in arg else ''):\n"
                "        if part and blocked_arg(part):\n"
                "            sys.stderr.write(f'Blocked by TLMC network isolation: {part}\\n')\n"
                "            sys.exit(1)\n"
                "os.execv(REAL_BIN, [REAL_BIN, *sys.argv[1:]])\n",
                encoding="utf-8",
            )
        else:
            patterns = " ".join(shlex.quote(p) for p in (*blocklist.repo_slugs, *blocklist.blocked_hosts))
            shim.write_text(
                "#!/bin/sh\n"
                "for a in \"$@\"; do\n"
                "  low=$(printf '%s' \"$a\" | tr '[:upper:]' '[:lower:]')\n"
                f"  for p in {patterns}; do\n"
                "    case \"$low\" in *\"$p\"*) echo \"Blocked by TLMC network isolation: $a\" >&2; exit 1 ;; esac\n"
                "  done\n"
                "done\n"
                f"exec {shlex.quote(real_bin)} \"$@\"\n",
                encoding="utf-8",
            )
        os.chmod(shim, 0o755)


def _sbpl_quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _collect_ancestors(paths: Iterable[Path]) -> list[Path]:
    ancestors: list[Path] = []
    seen: set[Path] = set()
    for p in paths:
        cur = _resolve_path(p).parent
        while True:
            if cur not in seen:
                seen.add(cur)
                ancestors.append(cur)
            if cur == cur.parent:
                break
            cur = cur.parent
    return ancestors


def _render_sbpl(
    *,
    filesystem: bool,
    network: bool,
    blocked_paths: tuple[Path, ...],
    ro_paths: tuple[Path, ...],
    rw_paths: tuple[Path, ...],
) -> str:
    lines = ["(version 1)", "(allow default)"]
    if filesystem:
        for p in blocked_paths:
            lines.append(f"(deny file-read* file-write* (subpath {_sbpl_quote(str(p))}))")
        for anc in _collect_ancestors((*ro_paths, *rw_paths)):
            lines.append(f"(allow file-read-metadata (literal {_sbpl_quote(str(anc))}))")
        for p in ro_paths:
            lines.append(f"(allow file-read* (subpath {_sbpl_quote(str(p))}))")
        for p in rw_paths:
            lines.append(f"(allow file-read* file-write* (subpath {_sbpl_quote(str(p))}))")
    if network:
        lines.append('(deny network-outbound (remote tcp "*:22"))')
        lines.append('(deny network-outbound (remote tcp "*:9418"))')
    return "\n".join(lines) + "\n"


@lru_cache(maxsize=1)
def _sandbox_exec_usable() -> bool:
    if sys.platform != "darwin" or not shutil.which("sandbox-exec"):
        return False
    try:
        r = subprocess.run(
            ["sandbox-exec", "-p", "(version 1)(allow default)", "/usr/bin/true"],
            capture_output=True,
            timeout=5,
            check=False,
        )
        return r.returncode == 0
    except OSError:
        return False


@lru_cache(maxsize=1)
def _bwrap_usable() -> bool:
    if not sys.platform.startswith("linux") or not shutil.which("bwrap"):
        return False
    try:
        r = subprocess.run(
            ["bwrap", "--die-with-parent", "--dev-bind", "/", "/", "/bin/true"],
            capture_output=True,
            timeout=5,
            check=False,
        )
        return r.returncode == 0
    except OSError:
        return False


def available_fs_sandbox() -> str | None:
    """Return the active OS filesystem sandbox backend name on this host, if usable."""
    if _bwrap_usable():
        return "bwrap"
    if _sandbox_exec_usable():
        return "sandbox-exec"
    return None


def _account_sandbox_rw_paths(env_overrides: dict[str, str] | None, accounts_base: Path | None) -> list[Path]:
    if not env_overrides or accounts_base is None:
        return []
    acc_root = _resolve_path(accounts_base)
    out: list[Path] = []
    for key in (
        "HOME",
        "ZCODE_DATA_BASE_DIR",
        "ZCODE_HOME",
        "CODEX_HOME",
        "TLMC_AGY_HOME",
        "XDG_DATA_HOME",
        "XDG_CONFIG_HOME",
        "XDG_STATE_HOME",
        "OPENCODE_DATA_DIR",
        "MINIMAX_DATA_DIR",
        "CLAUDE_CONFIG_DIR",
    ):
        val = env_overrides.get(key)
        if not val:
            continue
        p = _resolve_path(Path(val))
        if _is_relative_to(p, acc_root):
            # Allow the specific account's sandbox root (<accounts>/<provider>/<uuid>)
            rel = p.relative_to(acc_root)
            if len(rel.parts) >= 2:
                out.append(acc_root / rel.parts[0] / rel.parts[1])
            else:
                out.append(p)
    return out


def _wrap_bwrap(
    args: list[str],
    cwd: Path,
    blocked_paths: tuple[Path, ...],
    ro_paths: tuple[Path, ...],
    rw_paths: tuple[Path, ...],
) -> list[str]:
    cmd = ["bwrap", "--die-with-parent", "--dev-bind", "/", "/", "--proc", "/proc", "--dev", "/dev"]
    for p in sorted(blocked_paths, key=lambda x: len(x.parts)):
        if p.is_dir():
            cmd += ["--tmpfs", str(p)]
        elif p.exists():
            cmd += ["--ro-bind", "/dev/null", str(p)]
    for p in ro_paths:
        if p.exists():
            cmd += ["--ro-bind", str(p), str(p)]
    for p in rw_paths:
        if p.exists():
            cmd += ["--bind", str(p), str(p)]
    cmd += ["--chdir", str(cwd), "--", *args]
    return cmd


@contextmanager
def isolated_execution(
    args: list[str],
    cwd: Path,
    base_env: dict[str, str],
    env_overrides: dict[str, str] | None,
    spec: IsolationSpec | None,
    *,
    log_dir: Path | None = None,
    schema_path: Path | None = None,
    repo_path: Path | None = None,
    var_path: Path | None = None,
) -> Iterator[tuple[list[str], dict[str, str], Path | None]]:
    """Prepare isolated command args, sanitized env, proxy, CLI shims, and staged schema."""
    resolved_cwd = _resolve_path(cwd)
    if spec is None:
        env = dict(base_env)
        if env_overrides:
            env.update(env_overrides)
        yield list(args), env, schema_path
        return

    env = sanitize_env(
        base_env,
        env_overrides,
        cwd=resolved_cwd,
        repo_path=repo_path,
        var_path=var_path,
        strip_repo_paths=spec.filesystem,
    )

    with tempfile.TemporaryDirectory(prefix="tlmc-iso-") as td:
        tmp_dir = _resolve_path(Path(td))
        staged_schema = schema_path
        if spec.filesystem and schema_path is not None and schema_path.is_file():
            staged_schema = tmp_dir / schema_path.name
            shutil.copy2(schema_path, staged_schema)

        proxy_ctx = None
        if spec.network:
            blocklist = NetworkBlocklist(spec.blocked_urls)
            proxy_ctx = LocalFilterProxy(blocklist)
            proxy_ctx.__enter__()
            proxy_url = proxy_ctx.url
            no_proxy = "127.0.0.1,localhost,::1"
            for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
                env[k] = proxy_url
            for k in ("NO_PROXY", "no_proxy"):
                env[k] = no_proxy
            env["NODE_USE_ENV_PROXY"] = "1"
            ca_only, ca_bundle = proxy_ctx.ca.write_ca_bundles(tmp_dir)
            env["NODE_EXTRA_CA_CERTS"] = str(ca_only)
            for k in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "GIT_SSL_CAINFO"):
                env[k] = str(ca_bundle)
            env["GIT_TERMINAL_PROMPT"] = "0"

            prefixes = blocklist.git_instead_of_prefixes()
            if prefixes:
                try:
                    base_count = int(env.get("GIT_CONFIG_COUNT", "0"))
                except ValueError:
                    base_count = 0
                for idx, pref in enumerate(prefixes):
                    n = base_count + idx
                    env[f"GIT_CONFIG_KEY_{n}"] = "url.https://blocked.invalid/.insteadOf"
                    env[f"GIT_CONFIG_VALUE_{n}"] = pref
                env["GIT_CONFIG_COUNT"] = str(base_count + len(prefixes))

            shim_dir = tmp_dir / "bin"
            _write_cli_shims(shim_dir, env.get("PATH", ""), blocklist)
            env["PATH"] = f"{shim_dir}{os.pathsep}{env.get('PATH', '')}"

        try:
            exec_args = list(args)
            if staged_schema != schema_path and schema_path is not None:
                old_s, new_s = str(schema_path), str(staged_schema)
                exec_args = [new_s if a == old_s else a for a in exec_args]

            rw_paths = _dedup_paths(
                [
                    resolved_cwd,
                    *(spec.allowed_rw_paths),
                    *([log_dir] if log_dir is not None else []),
                    tmp_dir,
                    *_account_sandbox_rw_paths(env_overrides, spec.accounts_base),
                ]
            )
            ro_paths = spec.allowed_ro_paths

            if spec.filesystem and _bwrap_usable():
                exec_args = _wrap_bwrap(exec_args, resolved_cwd, spec.blocked_paths, ro_paths, rw_paths)
            elif (spec.filesystem or spec.network) and _sandbox_exec_usable():
                sb_path = tmp_dir / "sandbox.sb"
                sb_path.write_text(
                    _render_sbpl(
                        filesystem=spec.filesystem,
                        network=spec.network,
                        blocked_paths=spec.blocked_paths,
                        ro_paths=ro_paths,
                        rw_paths=rw_paths,
                    ),
                    encoding="utf-8",
                )
                exec_args = ["sandbox-exec", "-f", str(sb_path), *exec_args]
            elif spec.filesystem:
                log.warning("OS filesystem sandbox unavailable (bwrap/sandbox-exec); relying on env & Git boundaries")

            yield exec_args, env, staged_schema
        finally:
            if proxy_ctx is not None:
                proxy_ctx.__exit__(None, None, None)
