from __future__ import annotations

import http.server
import ipaddress
import json
import os
import shutil
import socketserver
import ssl
import subprocess
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from tlmc.config import load_settings, repo_root
from tlmc.isolation import (
    LocalFilterProxy,
    NetworkBlocklist,
    available_fs_sandbox,
    build_isolation_spec,
    isolated_execution,
)
from tlmc.triage import prepare_workspace


def test_isolation_config_independent_toggles(tmp_path: Path):
    data = json.loads((repo_root() / "config.example.json").read_text(encoding="utf-8"))
    data["fork_repo"] = "alice/The-Last-Math-Competition"
    data["isolation"] = {
        "enabled": True,
        "triage": False,
        "resolve": True,
        "filesystem": True,
        "network": False,
        "block_configured_repos": True,
        "blocked_urls": ["github.com/custom/BlockedRepo", "evil.example.com"],
        "extra_blocked_paths": [str(tmp_path / "extra")],
    }
    p = tmp_path / "config.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    s = load_settings(p)

    assert s.isolation.stage_active("triage") is False
    assert s.isolation.stage_active("prover") is True
    assert s.isolation.stage_active("reviewer") is True
    assert s.isolation.filesystem_active("prover") is True
    assert s.isolation.network_active("prover") is False

    assert build_isolation_spec(s, "triage") is None
    prover_spec = build_isolation_spec(s, "prover")
    assert prover_spec is not None
    assert prover_spec.filesystem is True
    assert prover_spec.network is False
    assert prover_spec.blocked_urls == ()
    assert (tmp_path / "extra").resolve() in prover_spec.blocked_paths

    # Enable network and check effective_blocked_urls merges configured repos + custom entries
    data["isolation"]["network"] = True
    p.write_text(json.dumps(data), encoding="utf-8")
    s2 = load_settings(p)
    urls = s2.effective_blocked_urls()
    assert "github.com/custom/BlockedRepo" in urls
    assert "evil.example.com" in urls
    assert "github.com/RSI-Labs/The-Last-Math-Competition" in urls
    assert "github.com/alice/The-Last-Math-Competition" in urls

    # Disable block_configured_repos
    data["isolation"]["block_configured_repos"] = False
    p.write_text(json.dumps(data), encoding="utf-8")
    s3 = load_settings(p)
    assert "github.com/RSI-Labs/The-Last-Math-Competition" not in s3.effective_blocked_urls()


def test_network_blocklist_matching_and_evasion_resistance():
    bl = NetworkBlocklist(
        [
            "github.com/RSI-Labs/The-Last-Math-Competition",
            "github.com/HongLouWang/The-Last-Math-Competition-AutoResolver",
            "secret-mirror.example.org",
        ]
    )

    # Exact, .git, raw, codeload, api, case, URL-encoded, traversal, query search
    assert bl.is_url_blocked("github.com", "https://github.com/RSI-Labs/The-Last-Math-Competition")
    assert bl.is_url_blocked("github.com", "/rsi-labs/the-last-math-competition.git/info/refs?service=git-upload-pack")
    assert bl.is_url_blocked("github.com", "/RSI-Labs/foo/../The-Last-Math-Competition/tree/main")
    assert bl.is_url_blocked("github.com", "/RSI-Labs/%54he-Last-Math-Competition/pulls")
    assert bl.is_url_blocked("raw.githubusercontent.com", "/RSI-Labs/The-Last-Math-Competition/main/README.md")
    assert bl.is_url_blocked("codeload.github.com", "/HongLouWang/The-Last-Math-Competition-AutoResolver/zip/main")
    assert bl.is_url_blocked("api.github.com", "/repos/RSI-Labs/The-Last-Math-Competition/pulls")
    assert bl.is_url_blocked("github.com", "/search?q=RSI-Labs%2FThe-Last-Math-Competition&type=repositories")
    assert bl.is_host_blocked("sub.secret-mirror.example.org")
    assert bl.is_url_blocked("sub.secret-mirror.example.org", "/anything")

    # Non-blocked paths on GitHub and unrelated hosts remain allowed
    assert not bl.is_url_blocked("github.com", "https://github.com/leanprover-community/mathlib4")
    assert not bl.is_url_blocked("api.github.com", "/repos/leanprover-community/mathlib4")
    assert not bl.is_host_blocked("api.z.ai")
    assert not bl.is_url_blocked("api.z.ai", "/v1/chat/completions")

    # CLI argument checks (e.g. gh -R, git clone, curl --url=...)
    assert bl.is_cli_arg_blocked("RSI-Labs/The-Last-Math-Competition")
    assert bl.is_cli_arg_blocked("git@github.com:HongLouWang/The-Last-Math-Competition-AutoResolver.git")
    assert not bl.is_cli_arg_blocked("leanprover-community/mathlib4")


def _make_upstream_cert(tmp_dir: Path, cn: str) -> tuple[Path, Path]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.now(UTC)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(hours=1))
        .not_valid_after(now + timedelta(days=2))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(cn), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    cert_p = tmp_dir / f"{cn}.crt"
    key_p = tmp_dir / f"{cn}.key"
    cert_p.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_p.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    return cert_p, key_p


def test_local_filter_proxy_blocks_paths_and_tunnels_other_hosts(tmp_path: Path):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = f"ok:{self.path}".encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            return

    class ThreadedHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True

    cert_p, key_p = _make_upstream_cert(tmp_path, "localhost")
    upstream = ThreadedHTTPServer(("127.0.0.1", 0), Handler)
    up_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    up_ctx.load_cert_chain(certfile=str(cert_p), keyfile=str(key_p))
    upstream.socket = up_ctx.wrap_socket(upstream.socket, server_side=True)
    up_thread = threading.Thread(target=upstream.serve_forever, daemon=True)
    up_thread.start()

    # Plain HTTP server for testing direct HTTP proxy requests
    plain_up = ThreadedHTTPServer(("127.0.0.1", 0), Handler)
    plain_thread = threading.Thread(target=plain_up.serve_forever, daemon=True)
    plain_thread.start()

    try:
        bl = NetworkBlocklist(["127.0.0.1/RSI-Labs/The-Last-Math-Competition", "blocked-host.local"])
        with LocalFilterProxy(bl) as proxy:
            # Make proxy's upstream SSL context trust our synthetic upstream cert
            proxy._server.upstream_ssl_ctx.load_verify_locations(cafile=str(cert_p))
            _, bundle = proxy.ca.write_ca_bundles(tmp_path)

            client_ctx = ssl.create_default_context(cafile=str(bundle))
            with httpx.Client(proxy=proxy.url, verify=client_ctx, trust_env=False) as client:
                # 1. Blocked HTTPS path on inspected host -> 403
                r1 = client.get(f"https://127.0.0.1:{upstream.server_address[1]}/RSI-Labs/The-Last-Math-Competition/pulls")
                assert r1.status_code == 403

                # 2. Allowed HTTPS path on same inspected host -> 200
                r2 = client.get(f"https://127.0.0.1:{upstream.server_address[1]}/leanprover-community/mathlib4")
                assert r2.status_code == 200
                assert r2.text == "ok:/leanprover-community/mathlib4"

                # 3. Follow-up request on same client for blocked path must still be blocked (Connection: close)
                r3 = client.get(f"https://127.0.0.1:{upstream.server_address[1]}/RSI-Labs/The-Last-Math-Competition.git/info/refs")
                assert r3.status_code == 403

                # 4. Blocked plain HTTP URL -> 403; allowed plain HTTP URL -> 200
                r4 = client.get(f"http://127.0.0.1:{plain_up.server_address[1]}/RSI-Labs/The-Last-Math-Competition")
                assert r4.status_code == 403
                r5 = client.get(f"http://127.0.0.1:{plain_up.server_address[1]}/allowed/path")
                assert r5.status_code == 200
                assert r5.text == "ok:/allowed/path"

            # 5. Uninspected host ('localhost') tunnels transparently without MITM cert (uses upstream cert directly)
            tunnel_ctx = ssl.create_default_context(cafile=str(cert_p))
            with httpx.Client(proxy=proxy.url, verify=tunnel_ctx, trust_env=False) as tunnel_client:
                r6 = tunnel_client.get(f"https://localhost:{upstream.server_address[1]}/v1/models")
                assert r6.status_code == 200
                assert r6.text == "ok:/v1/models"
    finally:
        upstream.shutdown()
        upstream.server_close()
        plain_up.shutdown()
        plain_up.server_close()


def test_isolated_execution_sanitizes_env_blocks_cli_and_sandboxes_fs(tmp_path: Path):
    s = load_settings(repo_root() / "config.example.json")
    ws = tmp_path / "var" / "runs" / "00000000001" / "task-1"
    ws.mkdir(parents=True)
    (ws / "local.txt").write_text("allowed-content", encoding="utf-8")

    fake_mirror = tmp_path / "var" / "mirror"
    fake_mirror.mkdir(parents=True)
    (fake_mirror / "secret_mirror.txt").write_text("mirror-content", encoding="utf-8")

    schema = repo_root() / "templates" / "review.schema.json"
    spec = build_isolation_spec(s, "prover", repo_path=repo_root(), var_path=tmp_path / "var")
    assert spec is not None

    base_env = {
        **os.environ,
        "TLMC_PG_URL": "postgresql://secret",
        "TLMC_GITHUB_TOKEN": "ghp_host_secret",
        "GH_TOKEN": "gh_secret",
        "GITHUB_TOKEN": "github_secret",
        "ZAI_API_KEY": "zai_secret",
        "VIRTUAL_ENV": str(repo_root() / ".venv"),
    }
    overrides = {"TLMC_AGY_HOME": str(tmp_path / "acct" / ".gemini"), "TLMC_AGY_MANAGED": "1"}

    py_bin = shutil.which("python3")
    assert py_bin is not None

    probe_script = (
        "import os, json\n"
        "print(json.dumps({\n"
        "  'pg': os.environ.get('TLMC_PG_URL'),\n"
        "  'gh': os.environ.get('GH_TOKEN'),\n"
        "  'zai': os.environ.get('ZAI_API_KEY'),\n"
        "  'agy_home': os.environ.get('TLMC_AGY_HOME'),\n"
        "  'proxy': bool(os.environ.get('HTTPS_PROXY')),\n"
        "  'venv': os.environ.get('VIRTUAL_ENV'),\n"
        "  'cwd_read': open('local.txt').read(),\n"
        "}))\n"
    )
    with isolated_execution(
        [py_bin, "-c", probe_script],
        ws,
        base_env,
        overrides,
        spec,
        schema_path=schema,
        repo_path=repo_root(),
        var_path=tmp_path / "var",
    ) as (exec_args, exec_env, staged_schema):
        assert staged_schema is not None and staged_schema != schema and staged_schema.is_file()
        r = subprocess.run(exec_args, cwd=ws, env=exec_env, capture_output=True, text=True, check=False)
        assert r.returncode == 0, r.stderr
        info = json.loads(r.stdout)
        assert info["pg"] is None
        assert info["gh"] is None
        assert info["zai"] is None
        assert info["agy_home"] == str(tmp_path / "acct" / ".gemini")
        assert info["proxy"] is True
        assert info["venv"] is None
        assert info["cwd_read"] == "allowed-content"

        # CLI shim blocks blacklisted repo in git / curl without hitting network
        if shutil.which("git"):
            git_cmd = exec_args[:-3] + ["git", "ls-remote", "https://github.com/RSI-Labs/The-Last-Math-Competition.git"]
            rg = subprocess.run(git_cmd, cwd=ws, env=exec_env, capture_output=True, text=True, check=False)
            assert rg.returncode != 0
            assert "Blocked" in rg.stderr or "blocked.invalid" in rg.stderr

            # Git ceiling stops parent repo discovery
            rg_top = subprocess.run(
                exec_args[:-3] + ["git", "rev-parse", "--show-toplevel"],
                cwd=ws,
                env=exec_env,
                capture_output=True,
                text=True,
                check=False,
            )
            assert rg_top.returncode != 0

        if shutil.which("curl"):
            curl_cmd = exec_args[:-3] + [
                "curl",
                "-sS",
                "https://github.com/HongLouWang/The-Last-Math-Competition-AutoResolver",
            ]
            rc = subprocess.run(curl_cmd, cwd=ws, env=exec_env, capture_output=True, text=True, check=False)
            assert rc.returncode != 0
            assert "Blocked" in rc.stderr

        # OS sandbox blocks reading AutoResolver repo and var/mirror
        if available_fs_sandbox() is not None:
            for forbidden in (repo_root() / "AGENTS.md", fake_mirror / "secret_mirror.txt"):
                read_cmd = exec_args[:-3] + [py_bin, "-c", f"open({str(forbidden)!r}).read()"]
                rf = subprocess.run(read_cmd, cwd=ws, env=exec_env, capture_output=True, text=True, check=False)
                assert rf.returncode != 0, f"expected sandbox denial reading {forbidden}"


def test_triage_workspace_keeps_title_and_adds_isolation_section(tmp_path: Path):
    s = load_settings(repo_root() / "config.example.json")
    ws = prepare_workspace(tmp_path / "triage", {"00000000001": "# stmt"}, settings=s)
    text = (ws / "AGENTS.md").read_text(encoding="utf-8")
    assert "# Triage batch — The Last Math Competition" in text
    assert "## Isolation boundaries" in text

    no_iso = s.model_copy(update={"isolation": s.isolation.model_copy(update={"triage": False})})
    ws2 = prepare_workspace(tmp_path / "triage2", {"00000000001": "# stmt"}, settings=no_iso)
    text2 = (ws2 / "AGENTS.md").read_text(encoding="utf-8")
    assert "# Triage batch — The Last Math Competition" in text2
    assert "## Isolation boundaries" not in text2
