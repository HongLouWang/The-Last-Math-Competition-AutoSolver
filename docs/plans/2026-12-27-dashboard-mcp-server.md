# Dashboard Streamable HTTP MCP Server Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Embed a zero-dependency, stateless Streamable HTTP Model Context Protocol (MCP) server at `/mcp` (and `/mcp/`) inside `The-Last-Math-Competition-AutoSolver-Dashboard-Server` with dual-mode Bearer authentication (`Session` token + rate-limited/digest-cached `Access Key`), all 76 1:1 flat MCP tools (36 read + 40 write), read-only `tlmc://*` MCP resources, and secret-redacted SQLite `AuditLog` tracking.

**Architecture:** `dashboard/mcp/` implements JSON-RPC 2.0 Streamable HTTP framing directly on Django's HTTP stack so multi-worker Uvicorn (`DJANGO_WORKERS=2+`) and Apache `mod_proxy_http` require neither sticky sessions nor long-lived SSE streams. Every solver read/write delegates to `dashboard/facade.py`'s shared `ControlClient` over HMAC-SHA256 signed Redis Streams (`tlmc:ctl:*`), while Dashboard-local tools reuse existing SQLite `Session`, `LoginAttempt`, `AuditLog`, and `/healthz` probes.

**Tech Stack:** Python 3.12 standard library, Django >= 5.2, Redis-py, Django `TestCase` (`unittest.mock`). Zero new third-party dependencies.

**Spec:** `docs/design/2026-12-27-dashboard-mcp-server-design.md` (Chinese mirror: `docs/design/2026-12-27-dashboard-mcp-server-design.zh-CN.md`)

## Global Constraints

- **Zero solver HTTP ports & zero direct PostgreSQL writes:** Every solver operation executes through `get_control_client()` over signed Redis Streams (`tlmc:ctl:req` / `tlmc:ctl:rep:*`).
- **Zero new Python runtime dependencies:** `The-Last-Math-Competition-AutoSolver-Dashboard-Server/requirements.txt` must remain untouched.
- **Zero database schema migrations:** Reuse existing `Session`, `LoginAttempt`, and `AuditLog` (`method="MCP"` fits `CharField(max_length=8)`; `path="/mcp/<tool_name>"` fits `CharField(max_length=200)`).
- **Zero plaintext secret leakage:** Never store plaintext `Access Key` in the in-memory verification cache (key by `(token_digest(raw_secret), stored_hash)` only). Always redact `_REDACTED_BODY_KEYS` (`api_key`, `zai_api_key`, `coding_plan_key`, `monitor_api_key`, `oauth_token`, `token`, `text`, `code`, `password`, `secret`, case-insensitive) before persisting `AuditLog.detail`.
- **Tool naming & schema strictness:** All 76 tool names must match `^[a-z0-9_]{1,64}$` (`.` replaced by `_`), set `additionalProperties: false`, reject boolean values passed to integer/number fields, and preserve explicit `0.0` float rates distinct from `None`.
- **Repository language convention:** All code, docstrings, comments, tests, commit messages, and primary `.md` docs must be in English; Simplified Chinese mirrors (`*.zh-CN.md`) are updated alongside English docs.

## File Structure

```text
The-Last-Math-Competition-AutoSolver-Dashboard-Server/
  dashboard/
    facade.py                        # Modify: expose public sanitize_audit_payload, build_audit_detail, PdfAssemblyError, assemble_task_pdf_bytes
    urls.py                          # Modify: wire path("mcp", ...) and path("mcp/", ...)
    mcp/
      __init__.py                    # Create: package marker exporting mcp_endpoint
      auth.py                        # Create: McpAuthContext, McpAuthError, authenticate_mcp_request, 5-min SHA-256 digest cache + LoginAttempt rate limit
      schemas.py                     # Create: JSON Schema builders + strict zero-dependency validate_arguments (InvalidParamsError)
      tools.py                       # Create: 76 1:1 flat McpToolSpec definitions, annotations, local handlers, PDF assembly, AuditLog writer, call_tool
      resources.py                   # Create: tlmc://* static resources, URI templates, and read_resource_payload
      views.py                       # Create: stateless Streamable HTTP JSON-RPC 2.0 view (POST 200/202, GET/DELETE 405, >1MiB 413)
    tests/
      test_mcp_auth.py               # Create: dual-mode auth, sliding session TTL, scrypt digest cache & invalidation, brute-force 429
      test_mcp_tools.py              # Create: 76-tool catalog audit, strict schema validation, RPC forwarding, secret redaction, PDF & local session/audit tools
      test_mcp_resources.py          # Create: resources/list, resources/templates/list, resources/read (JSON, text artifact, PDF blob, invalid URI)
      test_mcp_transport.py          # Create: HTTP/JSON-RPC end-to-end framing, initialize version negotiation, notifications 202, batching, error codes
  README.md                          # Modify: document /mcp endpoint, dual Bearer auth, and client config snippet
  README.zh-CN.md                    # Modify: Chinese mirror of /mcp documentation

The-Last-Math-Competition-AutoSolver/
  docs/
    design/
      2026-12-27-dashboard-mcp-server-design.md        # Modify (in Task 5): mark Status as Implemented
      2026-12-27-dashboard-mcp-server-design.zh-CN.md  # Modify (in Task 5): mark Status as Implemented
      README.md                                        # Modify (in Task 5): mark Status as Implemented
      README.zh-CN.md                                  # Modify (in Task 5): mark Status as Implemented
    operations.md                    # Modify: add Dashboard Streamable HTTP MCP (/mcp) operations section
    operations.zh-CN.md              # Modify: Chinese mirror
  AGENTS.md                          # Modify: note /mcp Streamable HTTP endpoint on Dashboard-Server
  AGENTS.zh-CN.md                    # Modify: Chinese mirror
  README.md                          # Modify: highlight built-in Streamable HTTP MCP server capability
  README.zh-CN.md                    # Modify: Chinese mirror
```

---

### Task 1: Shared Facade Helpers & Dual-Mode MCP Authentication

**Files:**
- Modify: `The-Last-Math-Competition-AutoSolver-Dashboard-Server/dashboard/facade.py`
- Create: `The-Last-Math-Competition-AutoSolver-Dashboard-Server/dashboard/mcp/__init__.py`
- Create: `The-Last-Math-Competition-AutoSolver-Dashboard-Server/dashboard/mcp/auth.py`
- Test: `The-Last-Math-Competition-AutoSolver-Dashboard-Server/dashboard/tests/test_mcp_auth.py`

**Interfaces:**
- Consumes: `dashboard.auth.token_digest`, `dashboard.auth.verify_key`, `dashboard.views_auth.client_ip`, `dashboard.views_auth.MAX_FAILURES_PER_MINUTE`, `dashboard.models.{AuditLog, LoginAttempt, Session}`, `dashboard.control_client.{ControlCallError, ControlClient}`
- Produces:
  - `dashboard.facade.sanitize_audit_payload(obj: Any) -> Any`
  - `dashboard.facade.build_audit_detail(action: str, body: dict[str, Any], *, auth_mode: str | None = None) -> dict[str, Any]`
  - `dashboard.facade.PdfAssemblyError(status: int, code: str, detail: str)`
  - `dashboard.facade.assemble_task_pdf_bytes(client: ControlClient, *, task_id: str, source: str, actor: str) -> bytes`
  - `dashboard.mcp.auth.McpAuthContext(mode: Literal["session", "access_key"], session: Session | None, actor: str, ip: str)`
  - `dashboard.mcp.auth.McpAuthError(status: int, code: str, detail: str, *, headers: dict[str, str] | None = None)`
  - `dashboard.mcp.auth.clear_verified_key_cache() -> None`
  - `dashboard.mcp.auth.authenticate_mcp_request(request: HttpRequest) -> McpAuthContext`

- [ ] **Step 1: Write the failing tests for shared facade helpers and dual-mode MCP authentication**

Create `The-Last-Math-Competition-AutoSolver-Dashboard-Server/dashboard/tests/test_mcp_auth.py`:

```python
"""Tests for dual-mode MCP Bearer authentication, scrypt digest caching, and shared facade helpers."""

from __future__ import annotations

import base64
from datetime import timedelta
from unittest.mock import patch

from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone

from dashboard.auth import hash_key, new_token, token_digest
from dashboard.facade import PdfAssemblyError, assemble_task_pdf_bytes, build_audit_detail
from dashboard.mcp.auth import (
    McpAuthError,
    authenticate_mcp_request,
    clear_verified_key_cache,
)
from dashboard.models import AuditLog, LoginAttempt, Session

RAW_ACCESS_KEY = "mcp-operator-master-access-key"
ACCESS_KEY_HASH = hash_key(RAW_ACCESS_KEY)
ALT_ACCESS_KEY = "rotated-operator-access-key"
ALT_ACCESS_KEY_HASH = hash_key(ALT_ACCESS_KEY)


class _FakePdfClient:
    def __init__(self, chunks: list[dict]):
        self.chunks = list(chunks)
        self.calls: list[tuple[str, dict, str]] = []

    def call(self, action: str, body: dict | None = None, *, actor: str, timeout_s: float = 10.0):
        self.calls.append((action, dict(body or {}), actor))
        return self.chunks.pop(0)


@override_settings(ACCESS_KEY_HASH=ACCESS_KEY_HASH)
class McpAuthAndFacadeHelperTests(TestCase):
    def setUp(self) -> None:
        clear_verified_key_cache()
        self.rf = RequestFactory()

    def tearDown(self) -> None:
        clear_verified_key_cache()

    def _req(self, token: str | None = None, *, ip: str = "10.10.0.5"):
        headers = {}
        if token is not None:
            headers["HTTP_AUTHORIZATION"] = f"Bearer {token}"
        return self.rf.post("/mcp", data=b"{}", content_type="application/json", REMOTE_ADDR=ip, **headers)

    def test_missing_or_non_bearer_header_raises_401(self) -> None:
        with self.assertRaises(McpAuthError) as ctx:
            authenticate_mcp_request(self._req(None))
        self.assertEqual(ctx.exception.status, 401)

        raw_req = self.rf.post("/mcp", HTTP_AUTHORIZATION="Basic abcdef")
        with self.assertRaises(McpAuthError) as ctx2:
            authenticate_mcp_request(raw_req)
        self.assertEqual(ctx2.exception.status, 401)

    def test_session_token_authenticates_and_slides_ttl_after_one_hour(self) -> None:
        tok = new_token()
        now = timezone.now()
        old_exp = now + timedelta(days=5)
        sess = Session.objects.create(
            token_digest=token_digest(tok),
            last_seen_at=now - timedelta(hours=2),
            expires_at=old_exp,
            ip="10.10.0.1",
        )

        auth = authenticate_mcp_request(self._req(tok))
        self.assertEqual(auth.mode, "session")
        self.assertEqual(auth.session, sess)
        self.assertEqual(auth.actor, f"mcp:session-{sess.pk}")

        sess.refresh_from_db()
        self.assertGreater(sess.expires_at, old_exp)

        sess.revoked = True
        sess.save(update_fields=["revoked"])
        with self.assertRaises(McpAuthError) as revoked_exc:
            authenticate_mcp_request(self._req(tok))
        self.assertEqual(revoked_exc.exception.status, 401)

    def test_access_key_authenticates_uses_digest_cache_and_invalidates_on_rotation(self) -> None:
        with patch("dashboard.mcp.auth.verify_key", wraps=__import__("dashboard.auth", fromlist=["verify_key"]).verify_key) as spy:
            auth1 = authenticate_mcp_request(self._req(RAW_ACCESS_KEY))
            auth2 = authenticate_mcp_request(self._req(RAW_ACCESS_KEY))
            self.assertEqual(spy.call_count, 1)

        self.assertEqual(auth1.mode, "access_key")
        self.assertIsNone(auth1.session)
        self.assertEqual(auth1.actor, "mcp:access-key")
        self.assertEqual(auth2.actor, "mcp:access-key")

        with override_settings(ACCESS_KEY_HASH=ALT_ACCESS_KEY_HASH):
            with self.assertRaises(McpAuthError) as old_exc:
                authenticate_mcp_request(self._req(RAW_ACCESS_KEY))
            self.assertEqual(old_exc.exception.status, 401)

            rotated_auth = authenticate_mcp_request(self._req(ALT_ACCESS_KEY))
            self.assertEqual(rotated_auth.mode, "access_key")

    def test_access_key_brute_force_rate_limit_and_audit_log(self) -> None:
        for _ in range(5):
            with self.assertRaises(McpAuthError) as bad:
                authenticate_mcp_request(self._req("wrong-secret-key", ip="10.20.0.9"))
            self.assertEqual(bad.exception.status, 401)

        self.assertEqual(LoginAttempt.objects.filter(ip="10.20.0.9", ok=False).count(), 5)
        self.assertEqual(AuditLog.objects.filter(method="MCP", status=401).count(), 5)

        with self.assertRaises(McpAuthError) as limited:
            authenticate_mcp_request(self._req(RAW_ACCESS_KEY, ip="10.20.0.9"))
        self.assertEqual(limited.exception.status, 429)
        self.assertEqual(limited.exception.headers.get("Retry-After"), "60")

    def test_shared_audit_detail_and_pdf_assembly_helpers(self) -> None:
        detail = build_audit_detail(
            "accounts.create",
            {"name": "acc1", "api_key": "sk-live-secret", "nested": {"token": "ghp_secret"}},
            auth_mode="access_key",
        )
        self.assertEqual(detail["body"]["api_key"], "[REDACTED]")
        self.assertEqual(detail["body"]["nested"]["token"], "[REDACTED]")
        self.assertEqual(detail["auth"], "access_key")

        c1 = base64.b64encode(b"%PDF-1.5\nhello ").decode("ascii")
        c2 = base64.b64encode(b"world\n%%EOF").decode("ascii")
        client = _FakePdfClient(
            [
                {"b64": c1, "eof": False, "next_offset": 15},
                {"b64": c2, "eof": True, "next_offset": 26},
            ]
        )
        pdf_bytes = assemble_task_pdf_bytes(client, task_id="00000000-0000-0000-0000-000000000001", source="workspace", actor="mcp:access-key")
        self.assertEqual(pdf_bytes, b"%PDF-1.5\nhello world\n%%EOF")

        bad_client = _FakePdfClient([{"b64": "!!!not-base64!!!", "eof": True}])
        with self.assertRaises(PdfAssemblyError) as pdf_err:
            assemble_task_pdf_bytes(bad_client, task_id="00000000-0000-0000-0000-000000000001", source="workspace", actor="mcp:access-key")
        self.assertEqual(pdf_err.exception.status, 502)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd The-Last-Math-Competition-AutoSolver-Dashboard-Server && .venv/bin/python manage.py test dashboard.tests.test_mcp_auth -v 2`
Expected: FAIL with `ImportError: cannot import name 'PdfAssemblyError' from 'dashboard.facade'` (and missing `dashboard.mcp.auth`).

- [ ] **Step 3: Refactor shared helpers in `dashboard/facade.py` and create `dashboard/mcp/auth.py`**

Modify `The-Last-Math-Competition-AutoSolver-Dashboard-Server/dashboard/facade.py` around lines 211–394 so sanitization, audit-detail building, and chunked PDF assembly are public, reusable helpers called by both REST and MCP:

```python
def sanitize_audit_payload(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            k: ("[REDACTED]" if isinstance(k, str) and k.lower() in _REDACTED_BODY_KEYS else sanitize_audit_payload(v))
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [sanitize_audit_payload(v) for v in obj]
    return obj


_sanitize_audit_payload = sanitize_audit_payload


def build_audit_detail(action: str, body: dict[str, Any], *, auth_mode: str | None = None) -> dict[str, Any]:
    if action == "config.patch":
        patch = body.get("patch") if isinstance(body.get("patch"), dict) else {}
        out: dict[str, Any] = {
            "action": action,
            "keys": sorted(patch.keys()),
            "confirm": bool(body.get("confirm", False)),
            "reason": str(body.get("reason", ""))[:300],
        }
    else:
        out = {"action": action, "body": sanitize_audit_payload(body)}
    if auth_mode is not None:
        out["auth"] = auth_mode
    return out


_audit_detail = build_audit_detail


class PdfAssemblyError(Exception):
    def __init__(self, status: int, code: str, detail: str):
        super().__init__(f"{status} {code}: {detail}")
        self.status = status
        self.code = code
        self.detail = detail


def assemble_task_pdf_bytes(
    client: ControlClient,
    *,
    task_id: str,
    source: str = "workspace",
    actor: str,
) -> bytes:
    """Fetch and validate chunked report.pdf bytes up to 20 MiB from AutoSolver."""
    buf = bytearray()
    offset = 0
    eof = False
    for _ in range(_PDF_MAX_CHUNKS):
        chunk = client.call(
            "artifacts.read_pdf_chunk",
            {
                "task_id": task_id,
                "source": source,
                "offset": offset,
                "chunk_bytes": _PDF_CHUNK_BYTES,
            },
            actor=actor,
            timeout_s=READ_TIMEOUT_S,
        )
        if not isinstance(chunk, dict) or "b64" not in chunk:
            raise PdfAssemblyError(502, "bad_reply", "malformed pdf chunk")

        try:
            raw = base64.b64decode(chunk["b64"], validate=True)
        except (ValueError, TypeError) as exc:
            raise PdfAssemblyError(502, "bad_reply", "invalid pdf chunk base64") from exc

        if len(buf) + len(raw) > _PDF_MAX_BYTES:
            raise PdfAssemblyError(502, "payload_too_large", "pdf exceeds 20 MiB limit")
        buf.extend(raw)

        if chunk.get("eof"):
            eof = True
            break

        if not raw:
            raise PdfAssemblyError(502, "bad_reply", "empty non-eof pdf chunk")

        next_offset = chunk.get("next_offset")
        if not isinstance(next_offset, int) or isinstance(next_offset, bool) or next_offset <= offset:
            raise PdfAssemblyError(502, "bad_reply", "invalid next_offset")
        offset = next_offset

    if not eof:
        raise PdfAssemblyError(502, "payload_too_large", "pdf exceeds max chunk limit")
    if not buf:
        raise PdfAssemblyError(502, "bad_reply", "empty pdf")
    return bytes(buf)
```

And update `handle_task_artifact_pdf` in `dashboard/facade.py` to delegate directly to `assemble_task_pdf_bytes`:

```python
@csrf_exempt
def handle_task_artifact_pdf(request: HttpRequest, task_id: Any) -> HttpResponse:
    """Assemble chunked report.pdf bytes from AutoSolver into an application/pdf response."""
    if request.method != "GET":
        return JsonResponse({"error": "method_not_allowed", "detail": "method not allowed"}, status=405)

    client = get_control_client()
    if client is None:
        return JsonResponse({"error": "control_not_configured", "detail": "control channel not configured"}, status=503)

    _, actor = _actor_for(request)
    source = request.GET.get("source") or "workspace"
    try:
        pdf_bytes = assemble_task_pdf_bytes(client, task_id=str(task_id), source=source, actor=actor)
    except (ControlCallError, PdfAssemblyError) as exc:
        return JsonResponse({"error": exc.code, "detail": exc.detail}, status=exc.status)

    resp = HttpResponse(pdf_bytes, content_type="application/pdf")
    resp["Cache-Control"] = "no-store"
    resp["Content-Disposition"] = 'inline; filename="report.pdf"'
    return resp
```

Create `The-Last-Math-Competition-AutoSolver-Dashboard-Server/dashboard/mcp/__init__.py`:

```python
"""Stateless Streamable HTTP MCP server embedded in TLMC AutoSolver Dashboard Server."""

from __future__ import annotations
```

Create `The-Last-Math-Competition-AutoSolver-Dashboard-Server/dashboard/mcp/auth.py`:

```python
"""Dual-mode Bearer authentication (Session token + digest-cached Access Key) for /mcp."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import timedelta
from typing import Literal

from django.conf import settings
from django.http import HttpRequest
from django.utils import timezone

from dashboard.auth import token_digest, verify_key
from dashboard.models import AuditLog, LoginAttempt, Session
from dashboard.views_auth import MAX_FAILURES_PER_MINUTE, client_ip

_CACHE_TTL_SECONDS = 300.0
_CACHE_MAX_ENTRIES = 64
_CACHE_LOCK = threading.Lock()
_VERIFIED_KEY_CACHE: dict[tuple[str, str], float] = {}


@dataclass(frozen=True)
class McpAuthContext:
    mode: Literal["session", "access_key"]
    session: Session | None
    actor: str
    ip: str


class McpAuthError(Exception):
    def __init__(
        self,
        status: int,
        code: str,
        detail: str,
        *,
        headers: dict[str, str] | None = None,
    ):
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail
        self.headers: dict[str, str] = dict(headers or {})


def clear_verified_key_cache() -> None:
    """Clear the process-local verified access-key digest cache."""
    with _CACHE_LOCK:
        _VERIFIED_KEY_CACHE.clear()


def _is_cached_access_key(key_sha256: str, stored_hash: str, now_mono: float) -> bool:
    cache_key = (key_sha256, stored_hash)
    with _CACHE_LOCK:
        exp = _VERIFIED_KEY_CACHE.get(cache_key)
        if exp is None:
            return False
        if exp <= now_mono:
            _VERIFIED_KEY_CACHE.pop(cache_key, None)
            return False
        return True


def _store_cached_access_key(key_sha256: str, stored_hash: str, now_mono: float) -> None:
    cache_key = (key_sha256, stored_hash)
    with _CACHE_LOCK:
        expired = [k for k, exp in _VERIFIED_KEY_CACHE.items() if exp <= now_mono]
        for k in expired:
            _VERIFIED_KEY_CACHE.pop(k, None)
        if len(_VERIFIED_KEY_CACHE) >= _CACHE_MAX_ENTRIES:
            oldest = min(_VERIFIED_KEY_CACHE, key=_VERIFIED_KEY_CACHE.__getitem__)
            _VERIFIED_KEY_CACHE.pop(oldest, None)
        _VERIFIED_KEY_CACHE[cache_key] = now_mono + _CACHE_TTL_SECONDS


def authenticate_mcp_request(request: HttpRequest) -> McpAuthContext:
    """Authenticate `Authorization: Bearer <secret>` via Session table or static Access Key."""
    ip = client_ip(request)
    header = request.META.get("HTTP_AUTHORIZATION", "")
    scheme, _, raw_token = header.partition(" ")
    secret = raw_token.strip()
    if scheme.lower() != "bearer" or not secret:
        raise McpAuthError(401, "unauthorized", "Bearer token is required")

    digest = token_digest(secret)
    now = timezone.now()

    # 1. Fast SHA-256 lookup in active Sessions
    sess = Session.objects.filter(token_digest=digest, revoked=False, expires_at__gt=now).first()
    if sess is not None:
        if now - sess.last_seen_at >= timedelta(hours=1):
            ttl_days = getattr(settings, "SESSION_TTL_DAYS", 30)
            sess.last_seen_at = now
            sess.expires_at = now + timedelta(days=ttl_days)
            sess.save(update_fields=["last_seen_at", "expires_at"])
        return McpAuthContext(mode="session", session=sess, actor=f"mcp:session-{sess.pk}", ip=ip)

    # 2. Fallback to static Access Key with brute-force rate limit & 5-min SHA-256 digest cache
    stored_hash = getattr(settings, "ACCESS_KEY_HASH", "")
    if not stored_hash:
        raise McpAuthError(401, "unauthorized", "invalid or expired token")

    window_start = now - timedelta(seconds=60)
    recent_failures = LoginAttempt.objects.filter(ip=ip, ok=False, ts__gte=window_start).count()
    if recent_failures >= MAX_FAILURES_PER_MINUTE:
        raise McpAuthError(
            429,
            "rate_limited",
            "too many failed attempts",
            headers={"Retry-After": "60"},
        )

    now_mono = time.monotonic()
    if _is_cached_access_key(digest, stored_hash, now_mono):
        return McpAuthContext(mode="access_key", session=None, actor="mcp:access-key", ip=ip)

    if verify_key(secret, stored_hash):
        _store_cached_access_key(digest, stored_hash, now_mono)
        return McpAuthContext(mode="access_key", session=None, actor="mcp:access-key", ip=ip)

    LoginAttempt.objects.create(ip=ip, ok=False)
    AuditLog.objects.create(
        session=None,
        method="MCP",
        path=request.path or "/mcp",
        status=401,
        detail={"ip": ip, "auth": "invalid_bearer"},
    )
    raise McpAuthError(401, "unauthorized", "invalid or expired token")
```

- [ ] **Step 4: Run test suite to verify new and existing tests pass**

Run: `cd The-Last-Math-Competition-AutoSolver-Dashboard-Server && .venv/bin/python manage.py test -v 2`
Expected: PASS (all existing facade/login/session tests + `McpAuthAndFacadeHelperTests`).

- [ ] **Step 5: Commit Task 1 in `Dashboard-Server`**

```bash
cd The-Last-Math-Competition-AutoSolver-Dashboard-Server
git add dashboard/facade.py dashboard/mcp/__init__.py dashboard/mcp/auth.py dashboard/tests/test_mcp_auth.py
git commit -m "feat(mcp): add shared facade helpers and dual-mode Bearer authentication"
```

---

### Task 2: Strict JSON Schema Validator & Complete 76-Tool 1:1 Catalog

**Files:**
- Create: `The-Last-Math-Competition-AutoSolver-Dashboard-Server/dashboard/mcp/schemas.py`
- Create: `The-Last-Math-Competition-AutoSolver-Dashboard-Server/dashboard/mcp/tools.py`
- Test: `The-Last-Math-Competition-AutoSolver-Dashboard-Server/dashboard/tests/test_mcp_tools.py`

**Interfaces:**
- Consumes: `dashboard.mcp.auth.McpAuthContext`, `dashboard.facade.{READ_TIMEOUT_S, WRITE_TIMEOUT_S, PdfAssemblyError, assemble_task_pdf_bytes, build_audit_detail, get_control_client}`, `dashboard.control_client.ControlCallError`, `dashboard.models.{AuditLog, Session}`, `dashboard.views._collect_status`
- Produces:
  - `dashboard.mcp.schemas.InvalidParamsError(detail: str)`
  - `dashboard.mcp.schemas.{obj_schema, str_prop, int_prop, num_prop, bool_prop, arr_prop, dict_prop, validate_arguments}`
  - `dashboard.mcp.tools.{McpToolSpec, TOOLS, TOOLS_BY_NAME, list_tools_payload, call_tool}`

- [ ] **Step 1: Write the failing tests for schema validation and the 76-tool catalog**

Create `The-Last-Math-Competition-AutoSolver-Dashboard-Server/dashboard/tests/test_mcp_tools.py`:

```python
"""Tests for the 76-tool 1:1 MCP catalog, strict JSON Schema validation, PDF reading, and AuditLog redaction."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from dashboard.auth import new_token, token_digest
from dashboard.control_client import ControlCallError
from dashboard.facade import ROUTES
from dashboard.mcp.auth import McpAuthContext
from dashboard.mcp.schemas import InvalidParamsError
from dashboard.mcp.tools import TOOLS, TOOLS_BY_NAME, call_tool, list_tools_payload
from dashboard.models import AuditLog, Session

_TOOL_NAME_RE = re.compile(r"^[a-z0-9_]{1,64}$")


class _RecordingClient:
    def __init__(self, reply=None, exc: Exception | None = None):
        self.calls: list[tuple[str, dict, str, float]] = []
        self.reply = reply if reply is not None else {"ok": True}
        self.exc = exc

    def call(self, action: str, body: dict | None = None, *, actor: str, timeout_s: float = 10.0):
        self.calls.append((action, dict(body or {}), actor, timeout_s))
        if self.exc is not None:
            raise self.exc
        if callable(self.reply):
            return self.reply(action, body or {})
        return self.reply


class McpToolsCatalogTests(TestCase):
    def setUp(self) -> None:
        now = timezone.now()
        self.tok1 = new_token()
        self.tok2 = new_token()
        self.s1 = Session.objects.create(
            token_digest=token_digest(self.tok1),
            last_seen_at=now,
            expires_at=now + timedelta(days=10),
            ip="10.0.0.1",
        )
        self.s2 = Session.objects.create(
            token_digest=token_digest(self.tok2),
            last_seen_at=now,
            expires_at=now + timedelta(days=10),
            ip="10.0.0.2",
        )
        self.session_auth = McpAuthContext(
            mode="session",
            session=self.s1,
            actor=f"mcp:session-{self.s1.pk}",
            ip="10.0.0.1",
        )
        self.key_auth = McpAuthContext(
            mode="access_key",
            session=None,
            actor="mcp:access-key",
            ip="10.0.0.9",
        )

    def test_catalog_count_naming_annotations_and_1_to_1_facade_coverage(self) -> None:
        payload = list_tools_payload()
        self.assertEqual(len(TOOLS), 76)
        self.assertEqual(len(payload), 76)

        reads = [t for t in TOOLS if t.kind == "read"]
        writes = [t for t in TOOLS if t.kind == "write"]
        self.assertEqual(len(reads), 36)
        self.assertEqual(len(writes), 40)

        for spec in TOOLS:
            self.assertRegex(spec.name, _TOOL_NAME_RE)
            self.assertTrue(spec.description)
            self.assertEqual(spec.input_schema.get("type"), "object")
            self.assertIs(spec.input_schema.get("additionalProperties"), False)
            self.assertEqual(spec.annotations["readOnlyHint"], spec.kind == "read")

        # Every single one of the 69 facade control actions must have an exact 1:1 MCP tool
        facade_actions = {r.action for r in ROUTES}
        self.assertEqual(len(facade_actions), 69)
        rpc_actions_in_mcp = {t.rpc_action for t in TOOLS if t.rpc_action is not None}
        self.assertEqual(facade_actions, rpc_actions_in_mcp)

    def test_strict_schema_validation_rejects_unknown_keys_bool_as_int_and_bounds(self) -> None:
        with self.assertRaises(InvalidParamsError):
            call_tool("nonexistent_tool", {}, auth=self.session_auth)

        with self.assertRaises(InvalidParamsError):
            call_tool("status", {"unexpected": 1}, auth=self.session_auth)

        # Boolean must NOT pass integer validation
        with self.assertRaises(InvalidParamsError):
            call_tool("events_list", {"limit": True}, auth=self.session_auth)

        # Out-of-range limit and enum check
        with self.assertRaises(InvalidParamsError):
            call_tool("events_list", {"limit": 999}, auth=self.session_auth)

        with self.assertRaises(InvalidParamsError):
            call_tool("pause_set", {"level": "freeze"}, auth=self.session_auth)

    def test_zero_pricing_preserved_and_rpc_arguments_forwarded(self) -> None:
        fake = _RecordingClient({"provider_id": "openrouter", "model_id": "deepseek/deepseek-r1"})
        with patch("dashboard.mcp.tools.get_control_client", return_value=fake):
            res = call_tool(
                "providers_upsert_model",
                {
                    "provider_id": "openrouter",
                    "model_id": "deepseek/deepseek-r1",
                    "input_per_1m_usd": 0.0,
                    "output_per_1m_usd": 2.19,
                    "cache_hit_per_1m_usd": 0.0,
                },
                auth=self.session_auth,
            )
        self.assertFalse(res["isError"])
        action, body, actor, timeout_s = fake.calls[0]
        self.assertEqual(action, "providers.upsert_model")
        self.assertEqual(body["input_per_1m_usd"], 0.0)
        self.assertEqual(body["cache_hit_per_1m_usd"], 0.0)
        self.assertEqual(body["output_per_1m_usd"], 2.19)
        self.assertEqual(actor, f"mcp:session-{self.s1.pk}")
        self.assertEqual(timeout_s, 30.0)

    def test_secret_fields_redacted_in_audit_logs_and_queryable_via_audit_logs_list(self) -> None:
        fake = _RecordingClient({"ok": True})
        with patch("dashboard.mcp.tools.get_control_client", return_value=fake):
            call_tool(
                "accounts_create",
                {
                    "name": "zai-main",
                    "provider_id": "zai_sub",
                    "auth_method": "coding_plan_key",
                    "coding_plan_key": "zai-super-secret-plan-key",
                    "monitor_api_key": "zai-monitor-secret",
                },
                auth=self.key_auth,
            )
            call_tool(
                "github_create",
                {
                    "name": "gh-bot",
                    "github_id": "bot-user",
                    "token": "ghp_very_secret_pat_value",
                },
                auth=self.key_auth,
            )
            call_tool(
                "accounts_login_input",
                {"session_id": "sess_12345678", "text": "oauth-code-secret-999"},
                auth=self.session_auth,
            )
            call_tool(
                "config_patch",
                {"patch": {"max_parallel": 8}, "confirm": False, "reason": "scale up"},
                auth=self.session_auth,
            )

        serialized_logs = json.dumps(list(AuditLog.objects.values("method", "path", "status", "detail")))
        self.assertNotIn("zai-super-secret-plan-key", serialized_logs)
        self.assertNotIn("zai-monitor-secret", serialized_logs)
        self.assertNotIn("ghp_very_secret_pat_value", serialized_logs)
        self.assertNotIn("oauth-code-secret-999", serialized_logs)

        queried = call_tool("audit_logs_list", {"method": "MCP", "limit": 10}, auth=self.key_auth)
        self.assertFalse(queried["isError"])
        self.assertEqual(queried["structuredContent"]["total"], 4)

    def test_domain_error_returns_is_error_true_and_still_audits_write(self) -> None:
        fake = _RecordingClient(exc=ControlCallError(409, "illegal_state", "task is running"))
        with patch("dashboard.mcp.tools.get_control_client", return_value=fake):
            res = call_tool(
                "tasks_pin",
                {"task_id": "00000000-0000-0000-0000-000000000001", "profile_name": "prover-main"},
                auth=self.session_auth,
            )
        self.assertTrue(res["isError"])
        err_obj = json.loads(res["content"][0]["text"])
        self.assertEqual(err_obj["status"], 409)
        self.assertEqual(err_obj["error"], "illegal_state")
        log = AuditLog.objects.get(path="/mcp/tasks_pin")
        self.assertEqual(log.status, 409)
        self.assertEqual(log.method, "MCP")

    def test_artifacts_read_pdf_metadata_and_base64_resource_modes(self) -> None:
        pdf_raw = b"%PDF-1.5\n1 0 obj\n<<>>\nendobj\n%%EOF"
        b64 = base64.b64encode(pdf_raw).decode("ascii")
        expected_sha = hashlib.sha256(pdf_raw).hexdigest()
        fake = _RecordingClient({"b64": b64, "eof": True, "next_offset": len(pdf_raw)})

        with patch("dashboard.mcp.tools.get_control_client", return_value=fake):
            meta_only = call_tool(
                "artifacts_read_pdf",
                {"task_id": "00000000-0000-0000-0000-000000000001"},
                auth=self.session_auth,
            )
            with_blob = call_tool(
                "artifacts_read_pdf",
                {"task_id": "00000000-0000-0000-0000-000000000001", "include_base64": True},
                auth=self.session_auth,
            )

        self.assertFalse(meta_only["isError"])
        self.assertEqual(len(meta_only["content"]), 1)
        self.assertEqual(meta_only["structuredContent"]["sha256"], expected_sha)
        self.assertEqual(meta_only["structuredContent"]["size_bytes"], len(pdf_raw))

        self.assertFalse(with_blob["isError"])
        self.assertEqual(len(with_blob["content"]), 2)
        self.assertEqual(with_blob["content"][1]["type"], "resource")
        self.assertEqual(with_blob["content"][1]["resource"]["mimeType"], "application/pdf")
        self.assertEqual(with_blob["content"][1]["resource"]["blob"], b64)

    def test_local_auth_session_tools_under_session_and_access_key_modes(self) -> None:
        me_sess = call_tool("auth_me", {}, auth=self.session_auth)
        self.assertEqual(me_sess["structuredContent"]["auth_mode"], "session")
        self.assertEqual(me_sess["structuredContent"]["session_id"], self.s1.pk)

        me_key = call_tool("auth_me", {}, auth=self.key_auth)
        self.assertEqual(me_key["structuredContent"]["auth_mode"], "access_key")
        self.assertIsNone(me_key["structuredContent"]["session_id"])

        listed = call_tool("auth_sessions_list", {}, auth=self.key_auth)
        self.assertTrue(all(not item["is_current"] for item in listed["structuredContent"]["items"]))

        # Session mode revoke_others preserves s1 and revokes s2
        rev_other = call_tool("auth_sessions_revoke_others", {}, auth=self.session_auth)
        self.assertEqual(rev_other["structuredContent"]["revoked_count"], 1)
        self.s1.refresh_from_db()
        self.s2.refresh_from_db()
        self.assertFalse(self.s1.revoked)
        self.assertTrue(self.s2.revoked)

        # Access-key mode revoke_others revokes remaining active browser sessions (s1)
        rev_all = call_tool("auth_sessions_revoke_others", {}, auth=self.key_auth)
        self.assertEqual(rev_all["structuredContent"]["revoked_count"], 1)
        self.s1.refresh_from_db()
        self.assertTrue(self.s1.revoked)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd The-Last-Math-Competition-AutoSolver-Dashboard-Server && .venv/bin/python manage.py test dashboard.tests.test_mcp_tools -v 2`
Expected: FAIL with `ModuleNotFoundError: No module named 'dashboard.mcp.schemas'`.

- [ ] **Step 3: Implement `dashboard/mcp/schemas.py` and `dashboard/mcp/tools.py`**

Create `The-Last-Math-Competition-AutoSolver-Dashboard-Server/dashboard/mcp/schemas.py`:

```python
"""Zero-dependency JSON Schema builders and strict argument validator for MCP tools."""

from __future__ import annotations

from typing import Any


class InvalidParamsError(Exception):
    """Raised when tool name, resource URI, or tool arguments violate schema constraints."""

    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


def _with_nullable(schema: dict[str, Any], nullable: bool) -> dict[str, Any]:
    if not nullable:
        return schema
    out = dict(schema)
    base_type = out.get("type")
    if isinstance(base_type, str):
        out["type"] = [base_type, "null"]
    if "enum" in out and None not in out["enum"]:
        out["enum"] = [*out["enum"], None]
    return out


def str_prop(
    *,
    description: str = "",
    min_length: int | None = None,
    max_length: int | None = None,
    enum: tuple[str, ...] | None = None,
    nullable: bool = False,
) -> dict[str, Any]:
    s: dict[str, Any] = {"type": "string"}
    if description:
        s["description"] = description
    if min_length is not None:
        s["minLength"] = min_length
    if max_length is not None:
        s["maxLength"] = max_length
    if enum is not None:
        s["enum"] = list(enum)
    return _with_nullable(s, nullable)


def int_prop(
    *,
    description: str = "",
    minimum: int | None = None,
    maximum: int | None = None,
    nullable: bool = False,
) -> dict[str, Any]:
    s: dict[str, Any] = {"type": "integer"}
    if description:
        s["description"] = description
    if minimum is not None:
        s["minimum"] = minimum
    if maximum is not None:
        s["maximum"] = maximum
    return _with_nullable(s, nullable)


def num_prop(
    *,
    description: str = "",
    minimum: float | None = None,
    maximum: float | None = None,
    nullable: bool = False,
) -> dict[str, Any]:
    s: dict[str, Any] = {"type": "number"}
    if description:
        s["description"] = description
    if minimum is not None:
        s["minimum"] = minimum
    if maximum is not None:
        s["maximum"] = maximum
    return _with_nullable(s, nullable)


def bool_prop(*, description: str = "", nullable: bool = False) -> dict[str, Any]:
    s: dict[str, Any] = {"type": "boolean"}
    if description:
        s["description"] = description
    return _with_nullable(s, nullable)


def arr_prop(
    items: dict[str, Any],
    *,
    description: str = "",
    nullable: bool = False,
) -> dict[str, Any]:
    s: dict[str, Any] = {"type": "array", "items": items}
    if description:
        s["description"] = description
    return _with_nullable(s, nullable)


def dict_prop(
    *,
    description: str = "",
    value_schema: dict[str, Any] | None = None,
    nullable: bool = False,
) -> dict[str, Any]:
    s: dict[str, Any] = {"type": "object"}
    if description:
        s["description"] = description
    if value_schema is not None:
        s["additionalProperties"] = value_schema
    return _with_nullable(s, nullable)


def obj_schema(
    properties: dict[str, dict[str, Any]] | None = None,
    *,
    required: tuple[str, ...] = (),
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "type": "object",
        "properties": dict(properties or {}),
        "additionalProperties": False,
    }
    if required:
        out["required"] = list(required)
    return out


def _validate_value(schema: dict[str, Any], val: Any, path: str) -> None:
    expected_type = schema.get("type")
    allowed_types = expected_type if isinstance(expected_type, list) else [expected_type]

    if val is None:
        if "null" in allowed_types:
            return
        raise InvalidParamsError(f"{path}: null is not allowed")

    if "enum" in schema and val not in schema["enum"]:
        raise InvalidParamsError(f"{path}: must be one of {schema['enum']!r}")

    non_null_types = [t for t in allowed_types if t != "null"]
    primary = non_null_types[0] if non_null_types else None

    if primary == "string":
        if not isinstance(val, str):
            raise InvalidParamsError(f"{path}: expected string")
        min_len = schema.get("minLength")
        max_len = schema.get("maxLength")
        if min_len is not None and len(val) < min_len:
            raise InvalidParamsError(f"{path}: length must be >= {min_len}")
        if max_len is not None and len(val) > max_len:
            raise InvalidParamsError(f"{path}: length must be <= {max_len}")
    elif primary == "integer":
        if isinstance(val, bool) or not isinstance(val, int):
            raise InvalidParamsError(f"{path}: expected integer")
        minimum = schema.get("minimum")
        maximum = schema.get("maximum")
        if minimum is not None and val < minimum:
            raise InvalidParamsError(f"{path}: must be >= {minimum}")
        if maximum is not None and val > maximum:
            raise InvalidParamsError(f"{path}: must be <= {maximum}")
    elif primary == "number":
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            raise InvalidParamsError(f"{path}: expected number")
        minimum = schema.get("minimum")
        maximum = schema.get("maximum")
        if minimum is not None and val < minimum:
            raise InvalidParamsError(f"{path}: must be >= {minimum}")
        if maximum is not None and val > maximum:
            raise InvalidParamsError(f"{path}: must be <= {maximum}")
    elif primary == "boolean":
        if not isinstance(val, bool):
            raise InvalidParamsError(f"{path}: expected boolean")
    elif primary == "array":
        if not isinstance(val, list):
            raise InvalidParamsError(f"{path}: expected array")
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for idx, item in enumerate(val):
                _validate_value(item_schema, item, f"{path}[{idx}]")
    elif primary == "object":
        if not isinstance(val, dict):
            raise InvalidParamsError(f"{path}: expected object")
        props = schema.get("properties")
        req = schema.get("required") or []
        addl = schema.get("additionalProperties", True)
        if isinstance(props, dict):
            for r_key in req:
                if r_key not in val:
                    raise InvalidParamsError(f"{path}.{r_key}: field is required")
            for k, v in val.items():
                if not isinstance(k, str):
                    raise InvalidParamsError(f"{path}: object keys must be strings")
                if k in props:
                    _validate_value(props[k], v, f"{path}.{k}")
                elif addl is False:
                    raise InvalidParamsError(f"{path}.{k}: unknown field")
                elif isinstance(addl, dict):
                    _validate_value(addl, v, f"{path}.{k}")
        elif isinstance(addl, dict):
            for k, v in val.items():
                if not isinstance(k, str):
                    raise InvalidParamsError(f"{path}: object keys must be strings")
                _validate_value(addl, v, f"{path}.{k}")


def validate_arguments(schema: dict[str, Any], arguments: Any) -> dict[str, Any]:
    """Validate MCP tool `arguments` against `schema` and return a shallow copy."""
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise InvalidParamsError("arguments must be a JSON object")
    _validate_value(schema, arguments, "arguments")
    return dict(arguments)
```

Create `The-Last-Math-Competition-AutoSolver-Dashboard-Server/dashboard/mcp/tools.py`:

```python
"""Complete 76-tool 1:1 flat MCP catalog for TLMC AutoSolver Dashboard Server."""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from django.db.models import Q, TextField
from django.db.models.functions import Cast

from dashboard.control_client import ControlCallError
from dashboard.facade import (
    READ_TIMEOUT_S,
    WRITE_TIMEOUT_S,
    PdfAssemblyError,
    assemble_task_pdf_bytes,
    build_audit_detail,
    get_control_client,
)
from dashboard.mcp.auth import McpAuthContext
from dashboard.mcp.schemas import (
    InvalidParamsError,
    arr_prop,
    bool_prop,
    dict_prop,
    int_prop,
    num_prop,
    obj_schema,
    str_prop,
    validate_arguments,
)
from dashboard.models import AuditLog, Session
from dashboard.views import _collect_status

_CODING_AGENTS = ("zcode", "opencode", "mcode", "agy", "claudecode", "codex")
_STEP_KINDS = ("thinking", "text", "tool_call", "tool_result")
_REGIONS = ("cn", "global")
_AUTH_METHODS = ("cli_oauth", "coding_plan_key", "api_key")
_ROLES = ("triage", "prover", "reviewer", "rework")


class McpDomainError(Exception):
    def __init__(self, status: int, code: str, detail: str):
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class McpToolSpec:
    name: str
    description: str
    kind: Literal["read", "write"]
    input_schema: dict[str, Any]
    annotations: dict[str, bool]
    rpc_action: str | None = None
    audit_action: str | None = None
    local_handler: Callable[[dict[str, Any], McpAuthContext], dict[str, Any]] | None = None


def _ann_read() -> dict[str, bool]:
    return {
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    }


def _ann_write(*, destructive: bool = False, idempotent: bool = False, open_world: bool = False) -> dict[str, bool]:
    return {
        "readOnlyHint": False,
        "destructiveHint": destructive,
        "idempotentHint": idempotent,
        "openWorldHint": open_world,
    }


_MODEL_INPUT_SCHEMA = obj_schema(
    {
        "model_id": str_prop(description="Model identifier", min_length=1, max_length=256),
        "display_name": str_prop(description="Optional display label", max_length=256, nullable=True),
        "input_per_1m_usd": num_prop(description="USD per 1M input tokens (0 = free, null = fallback)", minimum=0.0, nullable=True),
        "output_per_1m_usd": num_prop(description="USD per 1M output tokens", minimum=0.0, nullable=True),
        "cache_hit_per_1m_usd": num_prop(description="USD per 1M cache-hit tokens", minimum=0.0, nullable=True),
        "cache_miss_per_1m_usd": num_prop(description="USD per 1M cache-miss tokens", minimum=0.0, nullable=True),
        "cache_write_30m_per_1m_usd": num_prop(description="USD per 1M 30m cache-write tokens", minimum=0.0, nullable=True),
        "cache_write_12h_per_1m_usd": num_prop(description="USD per 1M 12h cache-write tokens", minimum=0.0, nullable=True),
        "source": str_prop(description="Catalog entry origin (default 'manual')", max_length=32),
    },
    required=("model_id",),
)


# --- Dashboard-local handlers ---


def _handle_dashboard_healthz(_args: dict[str, Any], _auth: McpAuthContext) -> dict[str, Any]:
    return _collect_status()


def _handle_artifacts_read_pdf(args: dict[str, Any], auth: McpAuthContext) -> dict[str, Any]:
    client = get_control_client()
    if client is None:
        raise McpDomainError(503, "control_not_configured", "control channel not configured")
    task_id = str(args["task_id"])
    source = str(args.get("source") or "workspace")
    include_b64 = bool(args.get("include_base64", False))
    try:
        pdf_bytes = assemble_task_pdf_bytes(client, task_id=task_id, source=source, actor=auth.actor)
    except (ControlCallError, PdfAssemblyError) as exc:
        raise McpDomainError(exc.status, exc.code, exc.detail) from exc

    meta: dict[str, Any] = {
        "task_id": task_id,
        "source": source,
        "size_bytes": len(pdf_bytes),
        "sha256": hashlib.sha256(pdf_bytes).hexdigest(),
    }
    if include_b64:
        meta["_pdf_b64"] = base64.b64encode(pdf_bytes).decode("ascii")
    return meta


def _handle_audit_logs_list(args: dict[str, Any], _auth: McpAuthContext) -> dict[str, Any]:
    limit = int(args.get("limit", 50))
    offset = int(args.get("offset", 0))
    qs = AuditLog.objects.order_by("-ts", "-id")

    method = str(args.get("method") or "").strip()
    if method:
        qs = qs.filter(method=method.upper())
    if args.get("status") is not None:
        qs = qs.filter(status=int(args["status"]))
    if args.get("session_id") is not None:
        qs = qs.filter(session_id=int(args["session_id"]))
    q = str(args.get("q") or "").strip()
    if q:
        qs = qs.annotate(detail_text=Cast("detail", output_field=TextField())).filter(
            Q(path__icontains=q) | Q(detail_text__icontains=q)
        )

    total = qs.count()
    rows = list(qs[offset : offset + limit])
    items = [
        {
            "id": row.pk,
            "ts": row.ts.isoformat(),
            "session_id": row.session_id,
            "method": row.method,
            "path": row.path,
            "status": row.status,
            "detail": row.detail,
        }
        for row in rows
    ]
    return {"items": items, "total": total, "limit": limit, "offset": offset}


def _handle_auth_me(_args: dict[str, Any], auth: McpAuthContext) -> dict[str, Any]:
    return {
        "ok": True,
        "auth_mode": auth.mode,
        "actor": auth.actor,
        "session_id": auth.session.pk if auth.session is not None else None,
        "expires_at": auth.session.expires_at.isoformat() if auth.session is not None else None,
    }


def _handle_auth_sessions_list(_args: dict[str, Any], auth: McpAuthContext) -> dict[str, Any]:
    cur_pk = auth.session.pk if auth.session is not None else None
    rows = Session.objects.order_by("-created_at", "-id")
    items = [
        {
            "id": row.pk,
            "created_at": row.created_at.isoformat(),
            "last_seen_at": row.last_seen_at.isoformat(),
            "expires_at": row.expires_at.isoformat(),
            "ip": row.ip,
            "revoked": row.revoked,
            "is_current": (cur_pk is not None and row.pk == cur_pk),
        }
        for row in rows
    ]
    return {"items": items}


def _handle_auth_session_revoke(args: dict[str, Any], _auth: McpAuthContext) -> dict[str, Any]:
    session_id = int(args["session_id"])
    target = Session.objects.filter(pk=session_id).first()
    if target is None:
        raise McpDomainError(404, "not_found", "session not found")
    if not target.revoked:
        target.revoked = True
        target.save(update_fields=["revoked"])
    return {"id": target.pk, "revoked": True}


def _handle_auth_sessions_revoke_others(_args: dict[str, Any], auth: McpAuthContext) -> dict[str, Any]:
    qs = Session.objects.filter(revoked=False)
    if auth.session is not None:
        qs = qs.exclude(pk=auth.session.pk)
    revoked_count = qs.update(revoked=True)
    return {"revoked_count": revoked_count}


# --- Complete 76-Tool 1:1 Registry ---


TOOLS: tuple[McpToolSpec, ...] = (
    # 5.1 Global Status, System Health & Lifecycle (7: 6 Read, 1 Write)
    McpToolSpec(
        name="status",
        description="Get global AutoSolver pipeline status, pause levels, problem/task counts, and running workers.",
        kind="read",
        rpc_action="status",
        input_schema=obj_schema(),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="quota",
        description="Get managed inference account quota snapshots, active leases, and USD budget usage.",
        kind="read",
        rpc_action="quota",
        input_schema=obj_schema(),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="system_health",
        description="Get liveness status for all 7 AutoSolver daemons and Redis coordination watermarks.",
        kind="read",
        rpc_action="system.health",
        input_schema=obj_schema(),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="sync_runs_list",
        description="List upstream repository synchronization runs with pagination.",
        kind="read",
        rpc_action="sync_runs.list",
        input_schema=obj_schema(
            {
                "limit": int_prop(description="Page size (1..200, default 50)", minimum=1, maximum=200),
                "offset": int_prop(description="Row offset (>=0, default 0)", minimum=0),
            }
        ),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="events_list",
        description="List recent pipeline events from PostgreSQL after a cursor ID.",
        kind="read",
        rpc_action="events.list",
        input_schema=obj_schema(
            {
                "after_id": int_prop(description="Return events with id > after_id (>=0)", minimum=0),
                "limit": int_prop(description="Max events (1..200, default 100)", minimum=1, maximum=200),
            }
        ),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="dashboard_healthz",
        description="Probe Dashboard Server liveness plus PostgreSQL tlmc schema and Redis connectivity.",
        kind="read",
        local_handler=_handle_dashboard_healthz,
        input_schema=obj_schema(),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="pause_set",
        description="Set the Redis pipeline pause level ('none', 'drain', or 'stop').",
        kind="write",
        rpc_action="pause.set",
        input_schema=obj_schema(
            {"level": str_prop(description="Pause level", enum=("none", "drain", "stop"))},
            required=("level",),
        ),
        annotations=_ann_write(destructive=False, idempotent=True),
    ),
    # 5.2 Problems, Tasks, Pull Requests & Rework (15: 8 Read, 7 Write)
    McpToolSpec(
        name="problems_list",
        description="List competition conjectures with status, triage score, and keyword filtering.",
        kind="read",
        rpc_action="problems.list",
        input_schema=obj_schema(
            {
                "local_status": str_prop(description="Filter by local_status", nullable=True),
                "upstream_status": str_prop(description="Filter by upstream_status", nullable=True),
                "triaged": bool_prop(description="Filter by whether problem is triaged", nullable=True),
                "min_triage": num_prop(description="Minimum triage score (0..1)", minimum=0.0, maximum=1.0, nullable=True),
                "max_triage": num_prop(description="Maximum triage score (0..1)", minimum=0.0, maximum=1.0, nullable=True),
                "q": str_prop(description="Substring query on problem ID or statement", nullable=True),
                "limit": int_prop(description="Page size (1..200, default 50)", minimum=1, maximum=200),
                "offset": int_prop(description="Row offset (>=0, default 0)", minimum=0),
            }
        ),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="problems_get",
        description="Get full details, statement, tasks, and rework state for a conjecture ID.",
        kind="read",
        rpc_action="problems.get",
        input_schema=obj_schema(
            {"id": str_prop(description="11-digit conjecture ID", min_length=1, max_length=11)},
            required=("id",),
        ),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="problems_unprovable_report",
        description="Read the UNPROVABLE.md report for a conjecture marked unprovable.",
        kind="read",
        rpc_action="problems.unprovable_report",
        input_schema=obj_schema(
            {"id": str_prop(description="11-digit conjecture ID", min_length=1, max_length=11)},
            required=("id",),
        ),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="problems_reset",
        description="Reset a non-running problem back to open so it can be scheduled again.",
        kind="write",
        rpc_action="problems.reset",
        input_schema=obj_schema(
            {"id": str_prop(description="11-digit conjecture ID", min_length=1, max_length=11)},
            required=("id",),
        ),
        annotations=_ann_write(destructive=True, idempotent=False),
    ),
    McpToolSpec(
        name="tasks_list",
        description="List solver tasks filtered by task state or problem_id.",
        kind="read",
        rpc_action="tasks.list",
        input_schema=obj_schema(
            {
                "state": str_prop(description="Task state filter", nullable=True),
                "problem_id": str_prop(description="Conjecture ID filter", nullable=True),
                "limit": int_prop(description="Page size (1..200, default 50)", minimum=1, maximum=200),
                "offset": int_prop(description="Row offset (>=0, default 0)", minimum=0),
            }
        ),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="tasks_get",
        description="Get full task state, affinity/pin bindings, rounds, checks, reviews, and submission.",
        kind="read",
        rpc_action="tasks.get",
        input_schema=obj_schema(
            {"id": str_prop(description="Task UUID", min_length=1, max_length=64)},
            required=("id",),
        ),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="tasks_resume",
        description="Immediately spawn or resume a paused/crashed task worker.",
        kind="write",
        rpc_action="tasks.resume",
        input_schema=obj_schema(
            {"task_id": str_prop(description="Task UUID", min_length=1, max_length=64)},
            required=("task_id",),
        ),
        annotations=_ann_write(destructive=False, idempotent=False),
    ),
    McpToolSpec(
        name="tasks_pin",
        description="Pin a non-running task to a specific prover AgentProfile (and optional account) for debugging.",
        kind="write",
        rpc_action="tasks.pin",
        input_schema=obj_schema(
            {
                "task_id": str_prop(description="Task UUID", min_length=1, max_length=64),
                "profile_name": str_prop(description="Target AgentProfile name", min_length=1, max_length=64),
                "account_name": str_prop(description="Optional Account name", min_length=1, max_length=64, nullable=True),
            },
            required=("task_id", "profile_name"),
        ),
        annotations=_ann_write(destructive=False, idempotent=True),
    ),
    McpToolSpec(
        name="tasks_unpin",
        description="Clear debug profile/account pin on a non-running task to restore live RoleRoute resolution.",
        kind="write",
        rpc_action="tasks.unpin",
        input_schema=obj_schema(
            {"task_id": str_prop(description="Task UUID", min_length=1, max_length=64)},
            required=("task_id",),
        ),
        annotations=_ann_write(destructive=False, idempotent=True),
    ),
    McpToolSpec(
        name="prs_list",
        description="List submitted upstream pull requests and rejection statuses.",
        kind="read",
        rpc_action="prs.list",
        input_schema=obj_schema(
            {
                "state": str_prop(description="PR state filter (open/merged/closed)", nullable=True),
                "problem_id": str_prop(description="Conjecture ID filter", nullable=True),
                "has_rejection": bool_prop(description="Filter by whether PR has rejection records", nullable=True),
                "limit": int_prop(description="Page size (1..200, default 50)", minimum=1, maximum=200),
                "offset": int_prop(description="Row offset (>=0, default 0)", minimum=0),
            }
        ),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="prs_get",
        description="Get pull request details and rejection feedback summaries by PR number.",
        kind="read",
        rpc_action="prs.get",
        input_schema=obj_schema(
            {"id": int_prop(description="GitHub Pull Request number (>=1)", minimum=1)},
            required=("id",),
        ),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="rework_settings",
        description="Get global PR rework settings and per-problem rework attempt counters/locks.",
        kind="read",
        rpc_action="rework.settings",
        input_schema=obj_schema(),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="rework_unlock",
        description="Unlock a rework-exhausted or locked problem (optionally updating its rework limit).",
        kind="write",
        rpc_action="rework.unlock",
        input_schema=obj_schema(
            {
                "problem_id": str_prop(description="11-digit conjecture ID", min_length=1, max_length=11),
                "limit": int_prop(description="Optional new rework attempt cap (>=1)", minimum=1, nullable=True),
            },
            required=("problem_id",),
        ),
        annotations=_ann_write(destructive=False, idempotent=True),
    ),
    McpToolSpec(
        name="rework_set_limit",
        description="Set or clear the per-problem PR rework attempt limit.",
        kind="write",
        rpc_action="rework.set_limit",
        input_schema=obj_schema(
            {
                "problem_id": str_prop(description="11-digit conjecture ID", min_length=1, max_length=11),
                "limit": int_prop(description="Rework cap (>=1) or null to inherit global default", minimum=1, nullable=True),
            },
            required=("problem_id",),
        ),
        annotations=_ann_write(destructive=False, idempotent=True),
    ),
    McpToolSpec(
        name="submissions_approve",
        description="Approve a task awaiting manual PR submission (`submit.mode = 'manual'`).",
        kind="write",
        rpc_action="submissions.approve",
        input_schema=obj_schema(
            {"task_id": str_prop(description="Task UUID", min_length=1, max_length=64)},
            required=("task_id",),
        ),
        annotations=_ann_write(destructive=False, idempotent=False, open_world=True),
    ),
    # 5.3 Proof Artifacts & Agent Context Search (6: 6 Read, 0 Write)
    McpToolSpec(
        name="artifacts_list",
        description="List allow-listed proof, LaTeX, and review files in a task workspace or archived round.",
        kind="read",
        rpc_action="artifacts.list",
        input_schema=obj_schema(
            {
                "task_id": str_prop(description="Task UUID", min_length=1, max_length=64),
                "source": str_prop(description="'workspace' (default) or 'round-<n>'", max_length=32),
            },
            required=("task_id",),
        ),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="artifacts_read_text",
        description="Read a text artifact (such as submission/Main.lean or submission/report.tex) for a task.",
        kind="read",
        rpc_action="artifacts.read_text",
        input_schema=obj_schema(
            {
                "task_id": str_prop(description="Task UUID", min_length=1, max_length=64),
                "path": str_prop(description="Allow-listed relative path", min_length=1, max_length=1024),
                "source": str_prop(description="'workspace' (default) or 'round-<n>'", max_length=32),
            },
            required=("task_id", "path"),
        ),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="artifacts_read_pdf",
        description="Inspect size/SHA-256 of compiled submission/report.pdf, optionally returning base64 PDF resource.",
        kind="read",
        local_handler=_handle_artifacts_read_pdf,
        input_schema=obj_schema(
            {
                "task_id": str_prop(description="Task UUID", min_length=1, max_length=64),
                "source": str_prop(description="'workspace' (default) or 'round-<n>'", max_length=32),
                "include_base64": bool_prop(description="Attach embedded application/pdf base64 blob (default false)"),
            },
            required=("task_id",),
        ),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="ctx_runs",
        description="List archived and live AgentRun records with 6-bucket token counts and USD cost.",
        kind="read",
        rpc_action="ctx.runs",
        input_schema=obj_schema(
            {
                "task_id": str_prop(description="Filter by Task UUID", nullable=True),
                "problem_id": str_prop(description="Filter by Conjecture ID", nullable=True),
                "role": str_prop(description="Filter by role (triage/prover/reviewer/rework)", nullable=True),
                "agent": str_prop(description="Filter by coding agent", nullable=True),
                "limit": int_prop(description="Page size (1..200, default 50)", minimum=1, maximum=200),
                "offset": int_prop(description="Row offset (>=0, default 0)", minimum=0),
            }
        ),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="ctx_steps",
        description="Read chronological thinking, text, tool_call, and tool_result steps for an AgentRun.",
        kind="read",
        rpc_action="ctx.steps",
        input_schema=obj_schema(
            {
                "run_id": int_prop(description="AgentRun integer ID (>=1)", minimum=1),
                "kind": str_prop(description="Optional step kind filter", enum=_STEP_KINDS, nullable=True),
                "limit": int_prop(description="Page size (1..200, default 100)", minimum=1, maximum=200),
                "offset": int_prop(description="Step offset (>=0, default 0)", minimum=0),
            },
            required=("run_id",),
        ),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="ctx_search",
        description="Full-text search across archived agent execution traces (`tlmc.agent_steps`).",
        kind="read",
        rpc_action="ctx.search",
        input_schema=obj_schema(
            {
                "q": str_prop(description="Search keywords", min_length=1, max_length=500),
                "problem_id": str_prop(description="Optional Conjecture ID filter", nullable=True),
                "task_id": str_prop(description="Optional Task UUID filter", nullable=True),
                "agent": str_prop(description="Optional coding agent filter", enum=_CODING_AGENTS, nullable=True),
                "kind": str_prop(description="Optional step kind filter", enum=_STEP_KINDS, nullable=True),
                "limit": int_prop(description="Max hits (1..100, default 30)", minimum=1, maximum=100),
            },
            required=("q",),
        ),
        annotations=_ann_read(),
    ),
    # 5.4 Providers & 6-Rate Model Catalog (8: 2 Read, 6 Write)
    McpToolSpec(
        name="routing_capabilities",
        description="Get supported coding agents, provider protocols, presets, and thinking effort levels.",
        kind="read",
        rpc_action="routing.capabilities",
        input_schema=obj_schema(),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="providers_list",
        description="List built-in subscription and custom metered API providers with their model catalogs.",
        kind="read",
        rpc_action="providers.list",
        input_schema=obj_schema(
            {
                "kind": str_prop(description="Optional kind filter", enum=("subscription", "metered_api"), nullable=True),
                "enabled_only": bool_prop(description="Return only enabled providers (default false)"),
            }
        ),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="providers_create",
        description="Create a custom or preset metered API provider with optional initial models and 6-rate pricing.",
        kind="write",
        rpc_action="providers.create",
        input_schema=obj_schema(
            {
                "id": str_prop(description="Provider slug ID", min_length=1, max_length=64),
                "display_name": str_prop(description="Human-readable name", min_length=1, max_length=128),
                "protocol": str_prop(description="Wire protocol (openai_chat/openai_responses/anthropic_messages/gemini)", min_length=1, max_length=32),
                "base_url": str_prop(description="API base URL", min_length=1, max_length=512),
                "custom_headers": dict_prop(description="Non-secret custom HTTP headers", value_schema=str_prop()),
                "enabled": bool_prop(description="Whether provider is enabled (default true)"),
                "models": arr_prop(_MODEL_INPUT_SCHEMA, description="Initial model catalog entries"),
            },
            required=("id", "display_name", "protocol", "base_url"),
        ),
        annotations=_ann_write(destructive=False, idempotent=False),
    ),
    McpToolSpec(
        name="providers_update",
        description="Update display_name, protocol, base_url, custom_headers, or enabled flag on a provider.",
        kind="write",
        rpc_action="providers.update",
        input_schema=obj_schema(
            {
                "id": str_prop(description="Provider slug ID", min_length=1, max_length=64),
                "display_name": str_prop(description="Display name", max_length=128, nullable=True),
                "protocol": str_prop(description="Wire protocol", max_length=32, nullable=True),
                "base_url": str_prop(description="API base URL", max_length=512, nullable=True),
                "custom_headers": dict_prop(description="Non-secret custom HTTP headers", value_schema=str_prop(), nullable=True),
                "enabled": bool_prop(description="Enabled state", nullable=True),
            },
            required=("id",),
        ),
        annotations=_ann_write(destructive=False, idempotent=True),
    ),
    McpToolSpec(
        name="providers_delete",
        description="Delete a custom metered API provider (fails if referenced by accounts or profiles).",
        kind="write",
        rpc_action="providers.delete",
        input_schema=obj_schema(
            {"id": str_prop(description="Provider slug ID", min_length=1, max_length=64)},
            required=("id",),
        ),
        annotations=_ann_write(destructive=True, idempotent=False),
    ),
    McpToolSpec(
        name="providers_discover_models",
        description="Query a provider's remote /models endpoint using an account or API key and optionally save models.",
        kind="write",
        rpc_action="providers.discover_models",
        input_schema=obj_schema(
            {
                "provider_id": str_prop(description="Provider slug ID", min_length=1, max_length=64),
                "account_name": str_prop(description="Existing account to authenticate discovery", max_length=64, nullable=True),
                "api_key": str_prop(description="Ephemeral API key (redacted in audit log)", max_length=4096, nullable=True),
                "save": bool_prop(description="Persist discovered models into catalog (default true)"),
            },
            required=("provider_id",),
        ),
        annotations=_ann_write(destructive=False, idempotent=True, open_world=True),
    ),
    McpToolSpec(
        name="providers_upsert_model",
        description="Register or update a model and its 6 USD per-1M token rates in a provider's catalog.",
        kind="write",
        rpc_action="providers.upsert_model",
        input_schema=obj_schema(
            {
                "provider_id": str_prop(description="Provider slug ID", min_length=1, max_length=64),
                "model_id": str_prop(description="Model identifier", min_length=1, max_length=256),
                "display_name": str_prop(description="Optional display name", max_length=256, nullable=True),
                "input_per_1m_usd": num_prop(description="USD per 1M input tokens (0 = free, null = fallback)", minimum=0.0, nullable=True),
                "output_per_1m_usd": num_prop(description="USD per 1M output tokens", minimum=0.0, nullable=True),
                "cache_hit_per_1m_usd": num_prop(description="USD per 1M cache-hit tokens", minimum=0.0, nullable=True),
                "cache_miss_per_1m_usd": num_prop(description="USD per 1M cache-miss tokens", minimum=0.0, nullable=True),
                "cache_write_30m_per_1m_usd": num_prop(description="USD per 1M 30m cache-write tokens", minimum=0.0, nullable=True),
                "cache_write_12h_per_1m_usd": num_prop(description="USD per 1M 12h cache-write tokens", minimum=0.0, nullable=True),
                "source": str_prop(description="Catalog source label", max_length=32),
            },
            required=("provider_id", "model_id"),
        ),
        annotations=_ann_write(destructive=False, idempotent=True),
    ),
    McpToolSpec(
        name="providers_delete_model",
        description="Remove a model from a provider's catalog (fails if referenced by any AgentProfile).",
        kind="write",
        rpc_action="providers.delete_model",
        input_schema=obj_schema(
            {
                "provider_id": str_prop(description="Provider slug ID", min_length=1, max_length=64),
                "model_id": str_prop(description="Model identifier", min_length=1, max_length=256),
            },
            required=("provider_id", "model_id"),
        ),
        annotations=_ann_write(destructive=True, idempotent=False),
    ),
    # 5.5 Inference Account Pool & OAuth Onboarding (15: 3 Read, 12 Write)
    McpToolSpec(
        name="accounts_list",
        description="List managed inference accounts with health, cooldowns, quota snapshots, and USD spend.",
        kind="read",
        rpc_action="accounts.list",
        input_schema=obj_schema(
            {
                "provider_id": str_prop(description="Optional provider slug filter", nullable=True),
                "status": str_prop(description="Optional account status filter", nullable=True),
            }
        ),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="accounts_get",
        description="Get non-secret account details, quota snapshot history, and recent runs by account name.",
        kind="read",
        rpc_action="accounts.get",
        input_schema=obj_schema(
            {
                "name": str_prop(description="Account name", min_length=1, max_length=64),
                "snapshots_limit": int_prop(description="Max quota snapshots (1..200, default 48)", minimum=1, maximum=200),
            },
            required=("name",),
        ),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="accounts_create",
        description="Create or overwrite an encrypted inference account (API key, Coding Plan key, or OAuth token).",
        kind="write",
        rpc_action="accounts.create",
        input_schema=obj_schema(
            {
                "name": str_prop(description="Account name", min_length=1, max_length=64),
                "provider_id": str_prop(description="Provider slug ID", min_length=1, max_length=64),
                "auth_method": str_prop(description="Authentication method", enum=_AUTH_METHODS, nullable=True),
                "api_key": str_prop(description="Metered API key (encrypted at rest, redacted in audit)", max_length=4096, nullable=True),
                "coding_plan_key": str_prop(description="Subscription Coding Plan API key (redacted in audit)", max_length=4096, nullable=True),
                "monitor_api_key": str_prop(description="Optional quota monitor API key (redacted in audit)", max_length=4096, nullable=True),
                "oauth_token": str_prop(description="OAuth token payload (redacted in audit)", max_length=4096, nullable=True),
                "region": str_prop(description="Endpoint region ('cn' or 'global')", enum=_REGIONS, nullable=True),
                "priority": int_prop(description="Selection priority (>=0, default 100)", minimum=0),
                "max_concurrent": int_prop(description="Max concurrent leases (>=1, default 2)", minimum=1),
                "weekly_min": num_prop(description="Subscription weekly remaining floor (0..1)", minimum=0.0, maximum=1.0, nullable=True),
                "five_hour_min": num_prop(description="Subscription 5h remaining floor (0..1)", minimum=0.0, maximum=1.0, nullable=True),
                "daily_token_limit": int_prop(description="Daily token cap (>=0)", minimum=0, nullable=True),
                "weekly_token_limit": int_prop(description="Weekly token cap (>=0)", minimum=0, nullable=True),
                "daily_budget_usd": num_prop(description="Daily metered USD spend cap (>=0)", minimum=0.0, nullable=True),
                "weekly_budget_usd": num_prop(description="Weekly metered USD spend cap (>=0)", minimum=0.0, nullable=True),
                "daily_request_limit": int_prop(description="Daily request cap (>=0)", minimum=0, nullable=True),
                "overwrite": bool_prop(description="Overwrite existing account with same name (default false)"),
            },
            required=("name", "provider_id"),
        ),
        annotations=_ann_write(destructive=False, idempotent=False),
    ),
    McpToolSpec(
        name="accounts_update",
        description="Update concurrency, quota floors, USD budgets, region, or rotate API keys on an account.",
        kind="write",
        rpc_action="accounts.update",
        input_schema=obj_schema(
            {
                "name": str_prop(description="Account name", min_length=1, max_length=64),
                "priority": int_prop(description="Selection priority (>=0)", minimum=0, nullable=True),
                "max_concurrent": int_prop(description="Max concurrent leases (>=1)", minimum=1, nullable=True),
                "weekly_min": num_prop(description="Weekly quota floor (0..1)", minimum=0.0, maximum=1.0, nullable=True),
                "five_hour_min": num_prop(description="5h quota floor (0..1)", minimum=0.0, maximum=1.0, nullable=True),
                "daily_token_limit": int_prop(description="Daily token cap (>=0)", minimum=0, nullable=True),
                "weekly_token_limit": int_prop(description="Weekly token cap (>=0)", minimum=0, nullable=True),
                "daily_budget_usd": num_prop(description="Daily USD cap (>=0)", minimum=0.0, nullable=True),
                "weekly_budget_usd": num_prop(description="Weekly USD cap (>=0)", minimum=0.0, nullable=True),
                "daily_request_limit": int_prop(description="Daily request cap (>=0)", minimum=0, nullable=True),
                "region": str_prop(description="Region ('cn' or 'global')", enum=_REGIONS, nullable=True),
                "api_key": str_prop(description="Rotated API key (redacted in audit)", max_length=4096, nullable=True),
                "coding_plan_key": str_prop(description="Rotated Coding Plan key (redacted in audit)", max_length=4096, nullable=True),
                "monitor_api_key": str_prop(description="Rotated monitor key (redacted in audit)", max_length=4096, nullable=True),
            },
            required=("name",),
        ),
        annotations=_ann_write(destructive=False, idempotent=True),
    ),
    McpToolSpec(
        name="accounts_enable",
        description="Enable a disabled or cooldown inference account.",
        kind="write",
        rpc_action="accounts.enable",
        input_schema=obj_schema(
            {"name": str_prop(description="Account name", min_length=1, max_length=64)},
            required=("name",),
        ),
        annotations=_ann_write(destructive=False, idempotent=True),
    ),
    McpToolSpec(
        name="accounts_disable",
        description="Disable an inference account with an audit reason.",
        kind="write",
        rpc_action="accounts.disable",
        input_schema=obj_schema(
            {
                "name": str_prop(description="Account name", min_length=1, max_length=64),
                "reason": str_prop(description="Disable reason", max_length=500),
            },
            required=("name",),
        ),
        annotations=_ann_write(destructive=False, idempotent=True),
    ),
    McpToolSpec(
        name="accounts_refresh",
        description="Refresh OAuth credentials and quota snapshot for a single inference account.",
        kind="write",
        rpc_action="accounts.refresh",
        input_schema=obj_schema(
            {"name": str_prop(description="Account name", min_length=1, max_length=64)},
            required=("name",),
        ),
        annotations=_ann_write(destructive=False, idempotent=True, open_world=True),
    ),
    McpToolSpec(
        name="accounts_refresh_all",
        description="Refresh credentials and quota snapshots across all enabled inference accounts.",
        kind="write",
        rpc_action="accounts.refresh_all",
        input_schema=obj_schema(),
        annotations=_ann_write(destructive=False, idempotent=True, open_world=True),
    ),
    McpToolSpec(
        name="accounts_import_ambient",
        description="Import ambient local CLI logins on the solver host into the managed AccountPool.",
        kind="write",
        rpc_action="accounts.import_ambient",
        input_schema=obj_schema(
            {
                "prefix": str_prop(description="Account name prefix (default 'ambient')", min_length=1, max_length=32),
                "overwrite": bool_prop(description="Overwrite existing imported accounts (default true)"),
            }
        ),
        annotations=_ann_write(destructive=False, idempotent=True),
    ),
    McpToolSpec(
        name="accounts_test_connection",
        description="Test connectivity and authentication for a stored account or ad-hoc API/Coding Plan key.",
        kind="write",
        rpc_action="accounts.test_connection",
        input_schema=obj_schema(
            {
                "name": str_prop(description="Stored account name", min_length=1, max_length=64, nullable=True),
                "provider_id": str_prop(description="Provider slug for ad-hoc test", min_length=1, max_length=64, nullable=True),
                "api_key": str_prop(description="Ad-hoc API key (redacted in audit)", min_length=1, max_length=4096, nullable=True),
                "coding_plan_key": str_prop(description="Ad-hoc Coding Plan key (redacted in audit)", min_length=1, max_length=4096, nullable=True),
                "region": str_prop(description="Endpoint region", enum=_REGIONS, nullable=True),
            }
        ),
        annotations=_ann_write(destructive=False, idempotent=True, open_world=True),
    ),
    McpToolSpec(
        name="accounts_remove",
        description="Remove an inference account from the pool (optionally forcing lease release and sandbox purge).",
        kind="write",
        rpc_action="accounts.remove",
        input_schema=obj_schema(
            {
                "name": str_prop(description="Account name", min_length=1, max_length=64),
                "force": bool_prop(description="Force removal even if referenced/leased (default false)"),
                "purge_sandbox": bool_prop(description="Delete sandbox home directory (default false)"),
            },
            required=("name",),
        ),
        annotations=_ann_write(destructive=True, idempotent=False),
    ),
    McpToolSpec(
        name="accounts_login_start",
        description="Start an interactive sandboxed CLI OAuth login session for a subscription provider.",
        kind="write",
        rpc_action="accounts.login.start",
        input_schema=obj_schema(
            {
                "name": str_prop(description="Target account name", min_length=1, max_length=64),
                "provider_id": str_prop(description="Subscription provider ID", min_length=1, max_length=64),
                "priority": int_prop(description="Selection priority (>=0, default 100)", minimum=0),
                "max_concurrent": int_prop(description="Max concurrent runs (>=1, default 2)", minimum=1),
                "weekly_min": num_prop(description="Weekly quota floor (0..1)", minimum=0.0, maximum=1.0, nullable=True),
                "five_hour_min": num_prop(description="5h quota floor (0..1)", minimum=0.0, maximum=1.0, nullable=True),
                "daily_token_limit": int_prop(description="Daily token cap (>=0)", minimum=0, nullable=True),
                "weekly_token_limit": int_prop(description="Weekly token cap (>=0)", minimum=0, nullable=True),
                "daily_request_limit": int_prop(description="Daily request cap (>=0)", minimum=0, nullable=True),
                "overwrite": bool_prop(description="Overwrite existing account (default true)"),
                "monitor_api_key": str_prop(description="Optional monitor API key (redacted)", max_length=4096, nullable=True),
                "region": str_prop(description="Region ('cn' or 'global')", enum=_REGIONS, nullable=True),
                "target": str_prop(description="Optional CLI login target", max_length=64, nullable=True),
            },
            required=("name", "provider_id"),
        ),
        annotations=_ann_write(destructive=False, idempotent=False, open_world=True),
    ),
    McpToolSpec(
        name="accounts_login_status",
        description="Poll output, authorization URL, and completion state of an active CLI OAuth login session.",
        kind="read",
        rpc_action="accounts.login.status",
        input_schema=obj_schema(
            {"session_id": str_prop(description="Login session ID", min_length=8, max_length=64)},
            required=("session_id",),
        ),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="accounts_login_input",
        description="Submit an OAuth authorization code or callback URL to an active CLI login session.",
        kind="write",
        rpc_action="accounts.login.input",
        input_schema=obj_schema(
            {
                "session_id": str_prop(description="Login session ID", min_length=8, max_length=64),
                "text": str_prop(description="Authorization code/callback input (redacted in audit)", min_length=1, max_length=4096),
            },
            required=("session_id", "text"),
        ),
        annotations=_ann_write(destructive=False, idempotent=False, open_world=True),
    ),
    McpToolSpec(
        name="accounts_login_cancel",
        description="Cancel and clean up an in-progress CLI OAuth login session.",
        kind="write",
        rpc_action="accounts.login.cancel",
        input_schema=obj_schema(
            {"session_id": str_prop(description="Login session ID", min_length=8, max_length=64)},
            required=("session_id",),
        ),
        annotations=_ann_write(destructive=True, idempotent=True),
    ),
    # 5.6 Agent Profiles, Role Routing & Topology Bundles (9: 4 Read, 5 Write)
    McpToolSpec(
        name="profiles_list",
        description="List all AgentProfiles (`coding_agent`, `provider_id`, `model_id`, `thinking_effort`, account pins).",
        kind="read",
        rpc_action="profiles.list",
        input_schema=obj_schema(),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="profiles_create",
        description="Create a reusable AgentProfile binding a coding agent CLI to a provider, model, and effort.",
        kind="write",
        rpc_action="profiles.create",
        input_schema=obj_schema(
            {
                "name": str_prop(description="Profile name", min_length=1, max_length=64),
                "coding_agent": str_prop(description="Coding agent CLI", enum=_CODING_AGENTS),
                "provider_id": str_prop(description="Provider slug ID", min_length=1, max_length=64),
                "model_id": str_prop(description="Registered catalog model_id", min_length=1, max_length=256),
                "thinking_effort": str_prop(description="Optional native thinking effort", max_length=32, nullable=True),
                "description": str_prop(description="Optional notes", max_length=512, nullable=True),
                "allowed_accounts": arr_prop(str_prop(min_length=1, max_length=64), description="Optional subset of allowed account names"),
            },
            required=("name", "coding_agent", "provider_id", "model_id"),
        ),
        annotations=_ann_write(destructive=False, idempotent=False),
    ),
    McpToolSpec(
        name="profiles_update",
        description="Update or rename an existing AgentProfile.",
        kind="write",
        rpc_action="profiles.update",
        input_schema=obj_schema(
            {
                "name": str_prop(description="Current profile name", min_length=1, max_length=64),
                "new_name": str_prop(description="Optional new profile name", min_length=1, max_length=64, nullable=True),
                "coding_agent": str_prop(description="Coding agent CLI", enum=_CODING_AGENTS, nullable=True),
                "provider_id": str_prop(description="Provider slug ID", min_length=1, max_length=64, nullable=True),
                "model_id": str_prop(description="Model identifier", min_length=1, max_length=256, nullable=True),
                "thinking_effort": str_prop(description="Thinking effort (null clears)", max_length=32, nullable=True),
                "description": str_prop(description="Profile description", max_length=512, nullable=True),
                "allowed_accounts": arr_prop(str_prop(min_length=1, max_length=64), description="Replacement account subset", nullable=True),
            },
            required=("name",),
        ),
        annotations=_ann_write(destructive=False, idempotent=True),
    ),
    McpToolSpec(
        name="profiles_delete",
        description="Delete an AgentProfile (fails if referenced by any RoleRoute step).",
        kind="write",
        rpc_action="profiles.delete",
        input_schema=obj_schema(
            {"name": str_prop(description="Profile name", min_length=1, max_length=64)},
            required=("name",),
        ),
        annotations=_ann_write(destructive=True, idempotent=False),
    ),
    McpToolSpec(
        name="roles_list",
        description="List RoleRoute chains, quota floors, timeouts, and available slots for triage/prover/reviewer/rework.",
        kind="read",
        rpc_action="roles.list",
        input_schema=obj_schema(),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="roles_update",
        description="Update primary/fallback profile steps, follow_role, quota floors, or timeout for a pipeline role.",
        kind="write",
        rpc_action="roles.update",
        input_schema=obj_schema(
            {
                "role": str_prop(description="Pipeline role", enum=_ROLES),
                "enabled": bool_prop(description="Whether role is enabled", nullable=True),
                "follow_role": str_prop(description="Optional role to inherit chain from", max_length=32, nullable=True),
                "steps": arr_prop(str_prop(min_length=1, max_length=64), description="Ordered primary + fallback profile names", nullable=True),
                "selection_policy": str_prop(description="Account selection policy", max_length=32, nullable=True),
                "weekly_min": num_prop(description="Subscription weekly floor (0..1)", minimum=0.0, maximum=1.0, nullable=True),
                "five_hour_min": num_prop(description="Subscription 5h floor (0..1)", minimum=0.0, maximum=1.0, nullable=True),
                "timeout_hours": num_prop(description="Per-run timeout in hours (>0)", minimum=0.001, nullable=True),
                "extra_options": dict_prop(description="Role-specific extra options", nullable=True),
            },
            required=("role",),
        ),
        annotations=_ann_write(destructive=False, idempotent=True),
    ),
    McpToolSpec(
        name="routing_revisions",
        description="List historical routing topology revision snapshots and actors.",
        kind="read",
        rpc_action="routing.revisions",
        input_schema=obj_schema(
            {
                "limit": int_prop(description="Page size (1..200, default 50)", minimum=1, maximum=200),
                "offset": int_prop(description="Row offset (>=0, default 0)", minimum=0),
            }
        ),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="routing_export",
        description="Export the active 4-layer AI routing topology as a secret-redacted JSON bundle.",
        kind="read",
        rpc_action="routing.export",
        input_schema=obj_schema(),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="routing_import",
        description="Import a routing topology bundle into PostgreSQL and hot-reload daemons.",
        kind="write",
        rpc_action="routing.import",
        input_schema=obj_schema(
            {
                "bundle": dict_prop(description="Routing bundle JSON object"),
                "overwrite": bool_prop(description="Overwrite existing providers/profiles/routes (default false)"),
            },
            required=("bundle",),
        ),
        annotations=_ann_write(destructive=True, idempotent=True),
    ),
    # 5.7 Dedicated GitHub Credential Pool (7: 1 Read, 6 Write)
    McpToolSpec(
        name="github_list",
        description="List dedicated GitHub PAT accounts (`tlmc.github_accounts`), sync/submit capabilities, and rate limits.",
        kind="read",
        rpc_action="github.list",
        input_schema=obj_schema(),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="github_create",
        description="Add a GitHub account and encrypted PAT for upstream sync and/or fork PR submission.",
        kind="write",
        rpc_action="github.create",
        input_schema=obj_schema(
            {
                "name": str_prop(description="GitHub pool entry name", min_length=1, max_length=64),
                "github_id": str_prop(description="GitHub username/login", min_length=1, max_length=128),
                "token": str_prop(description="GitHub Personal Access Token (encrypted at rest, redacted in audit)", min_length=1, max_length=4096),
                "fork_repo": str_prop(description="Fork repository 'owner/repo' (required when can_submit=true)", max_length=200, nullable=True),
                "can_sync": bool_prop(description="Allow upstream mirror/PR polling (default true)"),
                "can_submit": bool_prop(description="Allow fork push & PR submission (default false)"),
                "priority": int_prop(description="Selection priority (>=0, default 100)", minimum=0),
                "max_concurrent": int_prop(description="Max concurrent leases (>=1, default 8)", minimum=1),
                "min_remaining_ratio": num_prop(description="Rate-limit reserve floor (0..1, default 0.05)", minimum=0.0, maximum=1.0),
                "overwrite": bool_prop(description="Overwrite existing entry (default false)"),
            },
            required=("name", "github_id", "token"),
        ),
        annotations=_ann_write(destructive=False, idempotent=False),
    ),
    McpToolSpec(
        name="github_update",
        description="Update capabilities, fork_repo, rate-limit floor, or rotate PAT on a GitHub account.",
        kind="write",
        rpc_action="github.update",
        input_schema=obj_schema(
            {
                "name": str_prop(description="GitHub pool entry name", min_length=1, max_length=64),
                "github_id": str_prop(description="GitHub username/login", min_length=1, max_length=128, nullable=True),
                "fork_repo": str_prop(description="Fork repository 'owner/repo'", max_length=200, nullable=True),
                "token": str_prop(description="Rotated GitHub PAT (redacted in audit)", min_length=1, max_length=4096, nullable=True),
                "can_sync": bool_prop(description="Allow sync", nullable=True),
                "can_submit": bool_prop(description="Allow PR submission", nullable=True),
                "priority": int_prop(description="Selection priority (>=0)", minimum=0, nullable=True),
                "max_concurrent": int_prop(description="Max concurrent leases (>=1)", minimum=1, nullable=True),
                "min_remaining_ratio": num_prop(description="Rate-limit floor (0..1)", minimum=0.0, maximum=1.0, nullable=True),
            },
            required=("name",),
        ),
        annotations=_ann_write(destructive=False, idempotent=True),
    ),
    McpToolSpec(
        name="github_enable",
        description="Enable a disabled GitHub account.",
        kind="write",
        rpc_action="github.enable",
        input_schema=obj_schema(
            {"name": str_prop(description="GitHub pool entry name", min_length=1, max_length=64)},
            required=("name",),
        ),
        annotations=_ann_write(destructive=False, idempotent=True),
    ),
    McpToolSpec(
        name="github_disable",
        description="Disable a GitHub account with an optional reason.",
        kind="write",
        rpc_action="github.disable",
        input_schema=obj_schema(
            {
                "name": str_prop(description="GitHub pool entry name", min_length=1, max_length=64),
                "reason": str_prop(description="Disable reason", max_length=500),
            },
            required=("name",),
        ),
        annotations=_ann_write(destructive=False, idempotent=True),
    ),
    McpToolSpec(
        name="github_test",
        description="Probe GitHub API authentication, rate-limit quota, and fork permissions for a stored or ad-hoc PAT.",
        kind="write",
        rpc_action="github.test",
        input_schema=obj_schema(
            {
                "name": str_prop(description="Stored GitHub account name", min_length=1, max_length=64, nullable=True),
                "token": str_prop(description="Ad-hoc PAT to test (redacted in audit)", min_length=1, max_length=4096, nullable=True),
                "github_id": str_prop(description="Expected GitHub login", max_length=128, nullable=True),
                "fork_repo": str_prop(description="Optional fork 'owner/repo' to verify push permission", max_length=200, nullable=True),
            }
        ),
        annotations=_ann_write(destructive=False, idempotent=True, open_world=True),
    ),
    McpToolSpec(
        name="github_remove",
        description="Remove a GitHub account from the pool.",
        kind="write",
        rpc_action="github.remove",
        input_schema=obj_schema(
            {
                "name": str_prop(description="GitHub pool entry name", min_length=1, max_length=64),
                "force": bool_prop(description="Force removal even if active leases exist (default false)"),
            },
            required=("name",),
        ),
        annotations=_ann_write(destructive=True, idempotent=False),
    ),
    # 5.8 Static System Configuration (4: 3 Read, 1 Write)
    McpToolSpec(
        name="config_get",
        description="Get active static system configuration (`config.json`).",
        kind="read",
        rpc_action="config.get",
        input_schema=obj_schema(),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="config_schema",
        description="Get editable and protected static configuration schema metadata.",
        kind="read",
        rpc_action="config.schema",
        input_schema=obj_schema(),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="config_revisions",
        description="List static configuration change revisions.",
        kind="read",
        rpc_action="config.revisions",
        input_schema=obj_schema(
            {"limit": int_prop(description="Max revisions (1..200, default 50)", minimum=1, maximum=200)}
        ),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="config_patch",
        description="Patch static system configuration (protected keys require confirm=true and non-empty reason).",
        kind="write",
        rpc_action="config.patch",
        input_schema=obj_schema(
            {
                "patch": dict_prop(description="Key-value configuration patch object"),
                "confirm": bool_prop(description="Explicit confirmation required for protected keys"),
                "reason": str_prop(description="Audit reason (required for protected keys)", max_length=500),
            },
            required=("patch",),
        ),
        annotations=_ann_write(destructive=False, idempotent=True),
    ),
    # 5.9 Local Audit Logs & Session Governance (5: 3 Read, 2 Write)
    McpToolSpec(
        name="audit_logs_list",
        description="Query Dashboard Server local SQLite AuditLog entries (filterable by method='MCP', status, session_id, q).",
        kind="read",
        local_handler=_handle_audit_logs_list,
        input_schema=obj_schema(
            {
                "limit": int_prop(description="Page size (1..200, default 50)", minimum=1, maximum=200),
                "offset": int_prop(description="Row offset (>=0, default 0)", minimum=0),
                "method": str_prop(description="HTTP/MCP method filter (e.g. 'MCP', 'POST', 'PUT')", max_length=8, nullable=True),
                "status": int_prop(description="Status code filter (e.g. 200, 401, 409)", nullable=True),
                "session_id": int_prop(description="Dashboard Session ID filter", minimum=1, nullable=True),
                "q": str_prop(description="Substring filter over path and JSON detail", max_length=200, nullable=True),
            }
        ),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="auth_me",
        description="Inspect current MCP authentication mode ('session' or 'access_key'), actor label, and session expiry.",
        kind="read",
        local_handler=_handle_auth_me,
        input_schema=obj_schema(),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="auth_sessions_list",
        description="List Dashboard browser/TUI sessions without exposing token digests.",
        kind="read",
        local_handler=_handle_auth_sessions_list,
        input_schema=obj_schema(),
        annotations=_ann_read(),
    ),
    McpToolSpec(
        name="auth_session_revoke",
        description="Revoke a specific Dashboard Session by integer ID.",
        kind="write",
        audit_action="session.revoke",
        local_handler=_handle_auth_session_revoke,
        input_schema=obj_schema(
            {"session_id": int_prop(description="Target Session primary key (>=1)", minimum=1)},
            required=("session_id",),
        ),
        annotations=_ann_write(destructive=True, idempotent=True),
    ),
    McpToolSpec(
        name="auth_sessions_revoke_others",
        description="Revoke all active Dashboard sessions except the current session (or all sessions when using Access Key).",
        kind="write",
        audit_action="sessions.revoke_others",
        local_handler=_handle_auth_sessions_revoke_others,
        input_schema=obj_schema(),
        annotations=_ann_write(destructive=True, idempotent=True),
    ),
)

TOOLS_BY_NAME: dict[str, McpToolSpec] = {spec.name: spec for spec in TOOLS}


def list_tools_payload() -> list[dict[str, Any]]:
    """Serialize all 76 MCP tools for `tools/list`."""
    return [
        {
            "name": spec.name,
            "description": spec.description,
            "inputSchema": spec.input_schema,
            "annotations": spec.annotations,
        }
        for spec in TOOLS
    ]


def call_tool(name: str, arguments: Any, *, auth: McpAuthContext) -> dict[str, Any]:
    """Validate arguments, invoke RPC or local handler, record redacted AuditLog for writes, and wrap MCP result."""
    spec = TOOLS_BY_NAME.get(name)
    if spec is None:
        raise InvalidParamsError(f"unknown tool: {name!r}")

    clean_args = validate_arguments(spec.input_schema, arguments)
    audit_action_name = spec.audit_action or spec.rpc_action or spec.name

    try:
        if spec.local_handler is not None:
            data = spec.local_handler(clean_args, auth)
        else:
            assert spec.rpc_action is not None
            client = get_control_client()
            if client is None:
                raise McpDomainError(503, "control_not_configured", "control channel not configured")
            timeout_s = READ_TIMEOUT_S if spec.kind == "read" else WRITE_TIMEOUT_S
            try:
                data = client.call(spec.rpc_action, clean_args, actor=auth.actor, timeout_s=timeout_s)
            except ControlCallError as exc:
                raise McpDomainError(exc.status, exc.code, exc.detail) from exc
        status = 200
        is_error = False
    except McpDomainError as exc:
        status = exc.status
        is_error = True
        err_payload = {"error": exc.code, "status": exc.status, "detail": exc.detail}
        data = err_payload

    if spec.kind == "write":
        detail = build_audit_detail(audit_action_name, clean_args, auth_mode=auth.mode)
        if spec.name == "auth_sessions_revoke_others" and not is_error and isinstance(data, dict):
            detail["revoked_count"] = data.get("revoked_count", 0)
        AuditLog.objects.create(
            session=auth.session,
            method="MCP",
            path=f"/mcp/{spec.name}",
            status=status,
            detail=detail,
        )

    if is_error:
        return {
            "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
            "isError": True,
        }

    # Extract optional embedded PDF blob attached by artifacts_read_pdf(include_base64=True)
    pdf_b64: str | None = None
    if isinstance(data, dict) and "_pdf_b64" in data:
        data = dict(data)
        pdf_b64 = data.pop("_pdf_b64")

    content: list[dict[str, Any]] = [
        {"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=2)}
    ]
    if pdf_b64 is not None:
        tid = data.get("task_id", "")
        content.append(
            {
                "type": "resource",
                "resource": {
                    "uri": f"tlmc://tasks/{tid}/report.pdf",
                    "mimeType": "application/pdf",
                    "blob": pdf_b64,
                },
            }
        )

    structured = data if isinstance(data, dict) else {"result": data}
    return {
        "content": content,
        "structuredContent": structured,
        "isError": False,
    }
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd The-Last-Math-Competition-AutoSolver-Dashboard-Server && .venv/bin/python manage.py test dashboard.tests.test_mcp_tools -v 2`
Expected: PASS.

- [ ] **Step 5: Commit Task 2 in `Dashboard-Server`**

```bash
cd The-Last-Math-Competition-AutoSolver-Dashboard-Server
git add dashboard/mcp/schemas.py dashboard/mcp/tools.py dashboard/tests/test_mcp_tools.py
git commit -m "feat(mcp): add strict JSON schema validator and 76-tool 1:1 catalog"
```

---

### Task 3: Read-Only MCP Resources & URI Templates

**Files:**
- Create: `The-Last-Math-Competition-AutoSolver-Dashboard-Server/dashboard/mcp/resources.py`
- Test: `The-Last-Math-Competition-AutoSolver-Dashboard-Server/dashboard/tests/test_mcp_resources.py`

**Interfaces:**
- Consumes: `dashboard.mcp.auth.McpAuthContext`, `dashboard.mcp.schemas.InvalidParamsError`, `dashboard.mcp.tools.McpDomainError`, `dashboard.facade.{READ_TIMEOUT_S, PdfAssemblyError, assemble_task_pdf_bytes, get_control_client}`, `dashboard.control_client.ControlCallError`
- Produces:
  - `dashboard.mcp.resources.list_resources_payload() -> list[dict[str, Any]]`
  - `dashboard.mcp.resources.list_resource_templates_payload() -> list[dict[str, Any]]`
  - `dashboard.mcp.resources.read_resource_payload(uri: str, *, auth: McpAuthContext) -> dict[str, Any]`

- [ ] **Step 1: Write the failing tests for MCP resources and URI templates**

Create `The-Last-Math-Competition-AutoSolver-Dashboard-Server/dashboard/tests/test_mcp_resources.py`:

```python
"""Tests for read-only tlmc://* MCP resources and URI templates."""

from __future__ import annotations

import base64
import json
from unittest.mock import patch

from django.test import TestCase

from dashboard.mcp.auth import McpAuthContext
from dashboard.mcp.resources import (
    list_resource_templates_payload,
    list_resources_payload,
    read_resource_payload,
)
from dashboard.mcp.schemas import InvalidParamsError


class _FakeResourceClient:
    def __init__(self):
        self.calls: list[tuple[str, dict, str]] = []

    def call(self, action: str, body: dict | None = None, *, actor: str, timeout_s: float = 10.0):
        b = dict(body or {})
        self.calls.append((action, b, actor))
        if action == "artifacts.read_text":
            return {"path": b["path"], "content": "theorem main : True := trivial\n"}
        if action == "artifacts.read_pdf_chunk":
            return {"b64": base64.b64encode(b"%PDF-1.5\n%%EOF").decode("ascii"), "eof": True}
        return {"action": action, "body": b}


class McpResourcesTests(TestCase):
    def setUp(self) -> None:
        self.auth = McpAuthContext(mode="access_key", session=None, actor="mcp:access-key", ip="127.0.0.1")

    def test_list_static_resources_and_templates(self) -> None:
        resources = list_resources_payload()
        templates = list_resource_templates_payload()
        self.assertEqual(
            [r["uri"] for r in resources],
            ["tlmc://status", "tlmc://quota", "tlmc://system/health", "tlmc://config"],
        )
        self.assertEqual(
            [t["uriTemplate"] for t in templates],
            [
                "tlmc://problems/{id}",
                "tlmc://tasks/{id}",
                "tlmc://prs/{id}",
                "tlmc://tasks/{task_id}/artifacts/{path}",
                "tlmc://tasks/{task_id}/report.pdf",
            ],
        )

    def test_read_static_and_templated_resources(self) -> None:
        fake = _FakeResourceClient()
        tid = "00000000-0000-0000-0000-000000000042"
        with patch("dashboard.mcp.resources.get_control_client", return_value=fake):
            st = read_resource_payload("tlmc://status", auth=self.auth)
            prob = read_resource_payload("tlmc://problems/20260300001", auth=self.auth)
            pr = read_resource_payload("tlmc://prs/18", auth=self.auth)
            lean = read_resource_payload(f"tlmc://tasks/{tid}/artifacts/submission/Main.lean", auth=self.auth)
            pdf = read_resource_payload(f"tlmc://tasks/{tid}/report.pdf", auth=self.auth)

        self.assertEqual(json.loads(st["contents"][0]["text"])["action"], "status")
        self.assertEqual(json.loads(prob["contents"][0]["text"])["body"], {"id": "20260300001"})
        self.assertEqual(json.loads(pr["contents"][0]["text"])["body"], {"id": 18})
        self.assertEqual(lean["contents"][0]["mimeType"], "text/plain")
        self.assertIn("theorem main", lean["contents"][0]["text"])
        self.assertEqual(pdf["contents"][0]["mimeType"], "application/pdf")
        self.assertEqual(base64.b64decode(pdf["contents"][0]["blob"]), b"%PDF-1.5\n%%EOF")

    def test_invalid_resource_uri_raises_invalid_params(self) -> None:
        fake = _FakeResourceClient()
        with patch("dashboard.mcp.resources.get_control_client", return_value=fake):
            for bad_uri in ("http://example.com", "tlmc://unknown", "tlmc://prs/not-an-int"):
                with self.assertRaises(InvalidParamsError):
                    read_resource_payload(bad_uri, auth=self.auth)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd The-Last-Math-Competition-AutoSolver-Dashboard-Server && .venv/bin/python manage.py test dashboard.tests.test_mcp_resources -v 2`
Expected: FAIL with `ModuleNotFoundError: No module named 'dashboard.mcp.resources'`.

- [ ] **Step 3: Implement `dashboard/mcp/resources.py`**

Create `The-Last-Math-Competition-AutoSolver-Dashboard-Server/dashboard/mcp/resources.py`:

```python
"""Read-only MCP resources and URI templates (`tlmc://*`) for Dashboard Server."""

from __future__ import annotations

import base64
import json
import re
from typing import Any
from urllib.parse import unquote

from dashboard.control_client import ControlCallError
from dashboard.facade import (
    READ_TIMEOUT_S,
    PdfAssemblyError,
    assemble_task_pdf_bytes,
    get_control_client,
)
from dashboard.mcp.auth import McpAuthContext
from dashboard.mcp.schemas import InvalidParamsError
from dashboard.mcp.tools import McpDomainError

_STATIC_RESOURCES: tuple[tuple[str, str, str, str], ...] = (
    ("tlmc://status", "Pipeline Status Overview", "Global pause levels, problem/task counts, and active workers.", "status"),
    ("tlmc://quota", "Managed Inference Quota & Spend Pool", "Account quota floors, active leases, and USD budgets.", "quota"),
    ("tlmc://system/health", "System Daemons & Redis Watermarks", "Liveness of all 7 daemons and Redis watermarks.", "system.health"),
    ("tlmc://config", "Active Static Configuration", "Current static config.json parameters.", "config.get"),
)

_STATIC_MAP: dict[str, str] = {uri: action for uri, _name, _desc, action in _STATIC_RESOURCES}

_RESOURCE_TEMPLATES: tuple[dict[str, str], ...] = (
    {
        "uriTemplate": "tlmc://problems/{id}",
        "name": "Conjecture Details & History",
        "description": "Statement, triage score, tasks, and rework state for an 11-digit conjecture ID.",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "tlmc://tasks/{id}",
        "name": "Task State, Rounds & Submissions",
        "description": "Full task lifecycle, rounds, deterministic checks, reviews, and PR status.",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "tlmc://prs/{id}",
        "name": "Pull Request & Rejection Feedback",
        "description": "Pull request details and rejection summaries by PR number.",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "tlmc://tasks/{task_id}/artifacts/{path}",
        "name": "Task Text Artifact",
        "description": "Text content of Main.lean, report.tex, result.json, or review JSON in task workspace.",
        "mimeType": "text/plain",
    },
    {
        "uriTemplate": "tlmc://tasks/{task_id}/report.pdf",
        "name": "Compiled Task LaTeX Report (report.pdf)",
        "description": "Binary application/pdf report assembled from the task workspace.",
        "mimeType": "application/pdf",
    },
)

_PROBLEM_RE = re.compile(r"^tlmc://problems/(?P<id>[A-Za-z0-9_-]{1,11})$")
_TASK_RE = re.compile(r"^tlmc://tasks/(?P<id>[0-9a-fA-F-]{36})$")
_PR_RE = re.compile(r"^tlmc://prs/(?P<id>\d+)$")
_TASK_PDF_RE = re.compile(r"^tlmc://tasks/(?P<task_id>[0-9a-fA-F-]{36})/report\.pdf$")
_TASK_ARTIFACT_RE = re.compile(r"^tlmc://tasks/(?P<task_id>[0-9a-fA-F-]{36})/artifacts/(?P<path>.+)$")


def list_resources_payload() -> list[dict[str, Any]]:
    return [
        {
            "uri": uri,
            "name": name,
            "description": desc,
            "mimeType": "application/json",
        }
        for uri, name, desc, _action in _STATIC_RESOURCES
    ]


def list_resource_templates_payload() -> list[dict[str, Any]]:
    return [dict(item) for item in _RESOURCE_TEMPLATES]


def _rpc_read(action: str, body: dict[str, Any], actor: str) -> Any:
    client = get_control_client()
    if client is None:
        raise McpDomainError(503, "control_not_configured", "control channel not configured")
    try:
        return client.call(action, body, actor=actor, timeout_s=READ_TIMEOUT_S)
    except ControlCallError as exc:
        raise McpDomainError(exc.status, exc.code, exc.detail) from exc


def read_resource_payload(uri: str, *, auth: McpAuthContext) -> dict[str, Any]:
    if not isinstance(uri, str) or not uri.startswith("tlmc://"):
        raise InvalidParamsError(f"unsupported resource URI: {uri!r}")

    if uri in _STATIC_MAP:
        data = _rpc_read(_STATIC_MAP[uri], {}, auth.actor)
        return {
            "contents": [
                {
                    "uri": uri,
                    "mimeType": "application/json",
                    "text": json.dumps(data, ensure_ascii=False, indent=2),
                }
            ]
        }

    if m := _PROBLEM_RE.match(uri):
        data = _rpc_read("problems.get", {"id": m.group("id")}, auth.actor)
        return {
            "contents": [
                {"uri": uri, "mimeType": "application/json", "text": json.dumps(data, ensure_ascii=False, indent=2)}
            ]
        }

    if m := _TASK_RE.match(uri):
        data = _rpc_read("tasks.get", {"id": m.group("id")}, auth.actor)
        return {
            "contents": [
                {"uri": uri, "mimeType": "application/json", "text": json.dumps(data, ensure_ascii=False, indent=2)}
            ]
        }

    if m := _PR_RE.match(uri):
        data = _rpc_read("prs.get", {"id": int(m.group("id"))}, auth.actor)
        return {
            "contents": [
                {"uri": uri, "mimeType": "application/json", "text": json.dumps(data, ensure_ascii=False, indent=2)}
            ]
        }

    if m := _TASK_PDF_RE.match(uri):
        client = get_control_client()
        if client is None:
            raise McpDomainError(503, "control_not_configured", "control channel not configured")
        try:
            pdf_bytes = assemble_task_pdf_bytes(
                client,
                task_id=m.group("task_id"),
                source="workspace",
                actor=auth.actor,
            )
        except (ControlCallError, PdfAssemblyError) as exc:
            raise McpDomainError(exc.status, exc.code, exc.detail) from exc
        return {
            "contents": [
                {
                    "uri": uri,
                    "mimeType": "application/pdf",
                    "blob": base64.b64encode(pdf_bytes).decode("ascii"),
                }
            ]
        }

    if m := _TASK_ARTIFACT_RE.match(uri):
        rel_path = unquote(m.group("path"))
        data = _rpc_read(
            "artifacts.read_text",
            {"task_id": m.group("task_id"), "path": rel_path, "source": "workspace"},
            auth.actor,
        )
        text = data.get("content", "") if isinstance(data, dict) else json.dumps(data, ensure_ascii=False)
        return {
            "contents": [
                {
                    "uri": uri,
                    "mimeType": "text/plain",
                    "text": text,
                }
            ]
        }

    raise InvalidParamsError(f"unknown resource URI: {uri!r}")
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd The-Last-Math-Competition-AutoSolver-Dashboard-Server && .venv/bin/python manage.py test dashboard.tests.test_mcp_resources -v 2`
Expected: PASS.

- [ ] **Step 5: Commit Task 3 in `Dashboard-Server`**

```bash
cd The-Last-Math-Competition-AutoSolver-Dashboard-Server
git add dashboard/mcp/resources.py dashboard/tests/test_mcp_resources.py
git commit -m "feat(mcp): add read-only tlmc://* resources and URI templates"
```

---

### Task 4: Stateless Streamable HTTP `/mcp` Endpoint & URL Wiring

**Files:**
- Create: `The-Last-Math-Competition-AutoSolver-Dashboard-Server/dashboard/mcp/views.py`
- Modify: `The-Last-Math-Competition-AutoSolver-Dashboard-Server/dashboard/mcp/__init__.py`
- Modify: `The-Last-Math-Competition-AutoSolver-Dashboard-Server/dashboard/urls.py`
- Test: `The-Last-Math-Competition-AutoSolver-Dashboard-Server/dashboard/tests/test_mcp_transport.py`

**Interfaces:**
- Consumes: `dashboard.mcp.auth.{McpAuthContext, McpAuthError, authenticate_mcp_request}`, `dashboard.mcp.schemas.InvalidParamsError`, `dashboard.mcp.tools.{McpDomainError, call_tool, list_tools_payload}`, `dashboard.mcp.resources.{list_resource_templates_payload, list_resources_payload, read_resource_payload}`, `dashboard.facade.MAX_BODY_BYTES`
- Produces:
  - `dashboard.mcp.views.mcp_endpoint(request: HttpRequest) -> HttpResponse`
  - URL routes `/mcp` (`name="mcp"`) and `/mcp/` (`name="mcp-slash"`)

- [ ] **Step 1: Write the failing end-to-end HTTP / JSON-RPC transport tests**

Create `The-Last-Math-Competition-AutoSolver-Dashboard-Server/dashboard/tests/test_mcp_transport.py`:

```python
"""End-to-end Streamable HTTP transport tests for /mcp and /mcp/."""

from __future__ import annotations

import json
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from dashboard.auth import hash_key, new_token, token_digest
from dashboard.mcp.auth import clear_verified_key_cache
from dashboard.models import Session

KEY = "streamable-http-mcp-key"
KEY_HASH = hash_key(KEY)


class _FakeTransportClient:
    def call(self, action: str, body: dict | None = None, *, actor: str, timeout_s: float = 10.0):
        return {"action": action, "body": dict(body or {}), "actor": actor}


@override_settings(ACCESS_KEY_HASH=KEY_HASH)
class McpStreamableHttpTransportTests(TestCase):
    def setUp(self) -> None:
        clear_verified_key_cache()
        self.tok = new_token()
        now = timezone.now()
        self.sess = Session.objects.create(
            token_digest=token_digest(self.tok),
            last_seen_at=now,
            expires_at=now + timedelta(days=7),
        )
        self.auth_session = {"HTTP_AUTHORIZATION": f"Bearer {self.tok}"}
        self.auth_key = {"HTTP_AUTHORIZATION": f"Bearer {KEY}"}

    def tearDown(self) -> None:
        clear_verified_key_cache()

    def _post(self, payload, *, path: str = "/mcp", auth: dict | None = None):
        raw = payload if isinstance(payload, (bytes, str)) else json.dumps(payload)
        headers = self.auth_key if auth is None else auth
        return self.client.post(path, data=raw, content_type="application/json", **headers)

    def test_auth_required_and_stateless_405_on_get_and_delete(self) -> None:
        self.assertEqual(self.client.post("/mcp", data="{}", content_type="application/json").status_code, 401)
        self.assertEqual(self.client.get("/mcp").status_code, 401)

        get_resp = self.client.get("/mcp", **self.auth_key)
        self.assertEqual(get_resp.status_code, 405)
        self.assertIn("POST", get_resp["Allow"])

        del_resp = self.client.delete("/mcp/", **self.auth_session)
        self.assertEqual(del_resp.status_code, 405)

    def test_body_size_limit_413(self) -> None:
        big = "x" * (1024 * 1024 + 5)
        resp = self._post(big)
        self.assertEqual(resp.status_code, 413)

    def test_initialize_version_negotiation_and_trailing_slash_parity(self) -> None:
        r1 = self._post(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
            },
            path="/mcp",
        )
        self.assertEqual(r1.status_code, 200)
        body1 = r1.json()
        self.assertEqual(body1["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(body1["result"]["serverInfo"]["name"], "tlmc-dashboard-mcp")

        r2 = self._post(
            {
                "jsonrpc": "2.0",
                "id": "init-2",
                "method": "initialize",
                "params": {"protocolVersion": "2099-01-01"},
            },
            path="/mcp/",
        )
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.json()["result"]["protocolVersion"], "2025-06-18")

    def test_notifications_return_202_empty_body(self) -> None:
        resp = self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertEqual(resp.status_code, 202)
        self.assertEqual(resp.content, b"")

    def test_tools_list_tools_call_resources_and_batch_execution(self) -> None:
        fake = _FakeTransportClient()
        with patch("dashboard.mcp.tools.get_control_client", return_value=fake), patch(
            "dashboard.mcp.resources.get_control_client", return_value=fake
        ):
            batch = [
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 10, "method": "ping"},
                {"jsonrpc": "2.0", "id": 11, "method": "tools/list"},
                {
                    "jsonrpc": "2.0",
                    "id": 12,
                    "method": "tools/call",
                    "params": {"name": "problems_get", "arguments": {"id": "20260300001"}},
                },
                {
                    "jsonrpc": "2.0",
                    "id": 13,
                    "method": "resources/read",
                    "params": {"uri": "tlmc://status"},
                },
            ]
            resp = self._post(batch, auth=self.auth_session)

        self.assertEqual(resp.status_code, 200)
        items = resp.json()
        self.assertEqual(len(items), 4)  # notification produces no response entry
        self.assertEqual(items[0], {"jsonrpc": "2.0", "id": 10, "result": {}})
        self.assertEqual(len(items[1]["result"]["tools"]), 76)
        self.assertFalse(items[2]["result"]["isError"])
        self.assertEqual(items[2]["result"]["structuredContent"]["actor"], f"mcp:session-{self.sess.pk}")
        self.assertIn('"action": "status"', items[3]["result"]["contents"][0]["text"])

    def test_jsonrpc_error_codes_parse_invalid_method_and_params(self) -> None:
        parse_err = self._post("{broken-json")
        self.assertEqual(parse_err.status_code, 200)
        self.assertEqual(parse_err.json()["error"]["code"], -32700)

        empty_batch = self._post([])
        self.assertEqual(empty_batch.json()["error"]["code"], -32600)

        bad_ver = self._post({"jsonrpc": "1.0", "id": 1, "method": "ping"})
        self.assertEqual(bad_ver.json()["error"]["code"], -32600)

        no_method = self._post({"jsonrpc": "2.0", "id": 2, "method": "unknown/method"})
        self.assertEqual(no_method.json()["error"]["code"], -32601)

        bad_params = self._post(
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "pause_set", "arguments": {"level": "invalid"}}}
        )
        self.assertEqual(bad_params.json()["error"]["code"], -32602)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd The-Last-Math-Competition-AutoSolver-Dashboard-Server && .venv/bin/python manage.py test dashboard.tests.test_mcp_transport -v 2`
Expected: FAIL with `404` on `/mcp` (route and `dashboard.mcp.views` not yet created).

- [ ] **Step 3: Implement `dashboard/mcp/views.py`, export in `dashboard/mcp/__init__.py`, and wire `dashboard/urls.py`**

Create `The-Last-Math-Competition-AutoSolver-Dashboard-Server/dashboard/mcp/views.py`:

```python
"""Stateless Streamable HTTP JSON-RPC 2.0 endpoint (`/mcp` and `/mcp/`)."""

from __future__ import annotations

import json
from typing import Any

from django.http import HttpRequest, HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt

from dashboard.facade import MAX_BODY_BYTES
from dashboard.mcp.auth import McpAuthContext, McpAuthError, authenticate_mcp_request
from dashboard.mcp.resources import (
    list_resource_templates_payload,
    list_resources_payload,
    read_resource_payload,
)
from dashboard.mcp.schemas import InvalidParamsError
from dashboard.mcp.tools import McpDomainError, call_tool, list_tools_payload

SERVER_NAME = "tlmc-dashboard-mcp"
SERVER_VERSION = "1.0.0"
DEFAULT_PROTOCOL_VERSION = "2025-06-18"
SUPPORTED_PROTOCOL_VERSIONS = frozenset({"2025-06-18", "2025-03-26", "2024-11-05"})


def _rpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _rpc_error(req_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


def _valid_id(val: Any) -> bool:
    return val is None or (isinstance(val, (str, int)) and not isinstance(val, bool))


def _dispatch_method(method: str, params: dict[str, Any], auth: McpAuthContext) -> dict[str, Any]:
    if method == "initialize":
        requested = params.get("protocolVersion")
        negotiated = requested if isinstance(requested, str) and requested in SUPPORTED_PROTOCOL_VERSIONS else DEFAULT_PROTOCOL_VERSION
        return {
            "protocolVersion": negotiated,
            "capabilities": {
                "tools": {"listChanged": False},
                "resources": {"subscribe": False, "listChanged": False},
            },
            "serverInfo": {
                "name": SERVER_NAME,
                "version": SERVER_VERSION,
            },
            "instructions": (
                "TLMC AutoSolver Operator MCP Server. Provides 76 1:1 tools and tlmc://* resources "
                "for pipeline monitoring, proof artifact inspection, 4-layer AI routing, and task governance."
            ),
        }

    if method == "ping":
        return {}

    if method == "tools/list":
        return {"tools": list_tools_payload()}

    if method == "tools/call":
        tool_name = params.get("name")
        if not isinstance(tool_name, str) or not tool_name:
            raise InvalidParamsError("params.name must be a non-empty string")
        arguments = params.get("arguments", {})
        return call_tool(tool_name, arguments, auth=auth)

    if method == "resources/list":
        return {"resources": list_resources_payload()}

    if method == "resources/templates/list":
        return {"resourceTemplates": list_resource_templates_payload()}

    if method == "resources/read":
        uri = params.get("uri")
        if not isinstance(uri, str) or not uri:
            raise InvalidParamsError("params.uri must be a non-empty string")
        return read_resource_payload(uri, auth=auth)

    raise KeyError(method)


def _handle_single_message(msg: Any, auth: McpAuthContext) -> dict[str, Any] | None:
    if not isinstance(msg, dict):
        return _rpc_error(None, -32600, "Invalid Request: message must be a JSON object")

    is_notification = "id" not in msg
    req_id = msg.get("id")
    if not is_notification and not _valid_id(req_id):
        return _rpc_error(None, -32600, "Invalid Request: invalid id type")

    if msg.get("jsonrpc") != "2.0":
        return None if is_notification else _rpc_error(req_id, -32600, "Invalid Request: jsonrpc must be '2.0'")

    method = msg.get("method")
    if not isinstance(method, str) or not method:
        return None if is_notification else _rpc_error(req_id, -32600, "Invalid Request: method must be a string")

    raw_params = msg.get("params")
    if raw_params is None:
        params: dict[str, Any] = {}
    elif isinstance(raw_params, dict):
        params = raw_params
    else:
        return None if is_notification else _rpc_error(req_id, -32602, "Invalid params: params must be an object")

    if is_notification or method.startswith("notifications/"):
        return None

    try:
        result = _dispatch_method(method, params, auth)
        return _rpc_result(req_id, result)
    except KeyError:
        return _rpc_error(req_id, -32601, f"Method not found: {method}")
    except InvalidParamsError as exc:
        return _rpc_error(req_id, -32602, f"Invalid params: {exc.detail}")
    except McpDomainError as exc:
        return _rpc_error(
            req_id,
            -32000,
            exc.detail,
            data={"status": exc.status, "code": exc.code},
        )


def _json_response(payload: Any, *, status: int = 200, headers: dict[str, str] | None = None) -> JsonResponse:
    resp = JsonResponse(payload, status=status, safe=isinstance(payload, dict))
    resp["Cache-Control"] = "no-store"
    for k, v in (headers or {}).items():
        resp[k] = v
    return resp


@csrf_exempt
def mcp_endpoint(request: HttpRequest) -> HttpResponse:
    """Handle stateless MCP Streamable HTTP requests at `/mcp` and `/mcp/`."""
    if request.method == "OPTIONS":
        resp = HttpResponse(status=204)
        resp["Allow"] = "POST, OPTIONS"
        return resp

    try:
        auth = authenticate_mcp_request(request)
    except McpAuthError as exc:
        body: dict[str, Any] = {"error": exc.code}
        if exc.code != "unauthorized":
            body["detail"] = exc.detail
        return _json_response(body, status=exc.status, headers=exc.headers)

    if request.method != "POST":
        return _json_response(
            {"error": "method_not_allowed", "detail": "stateless MCP endpoint supports POST only"},
            status=405,
            headers={"Allow": "POST, OPTIONS"},
        )

    raw = request.body or b""
    if len(raw) > MAX_BODY_BYTES:
        return _json_response(
            {"error": "payload_too_large", "detail": "body exceeds 1 MiB"},
            status=413,
        )

    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return _json_response(_rpc_error(None, -32700, "Parse error: invalid JSON"))

    if isinstance(parsed, list):
        if not parsed:
            return _json_response(_rpc_error(None, -32600, "Invalid Request: empty batch"))
        replies = [rep for item in parsed if (rep := _handle_single_message(item, auth)) is not None]
        if not replies:
            empty = HttpResponse(status=202)
            empty["Cache-Control"] = "no-store"
            return empty
        return _json_response(replies)

    if isinstance(parsed, dict):
        reply = _handle_single_message(parsed, auth)
        if reply is None:
            empty = HttpResponse(status=202)
            empty["Cache-Control"] = "no-store"
            return empty
        return _json_response(reply)

    return _json_response(_rpc_error(None, -32600, "Invalid Request: payload must be an object or array"))
```

Update `The-Last-Math-Competition-AutoSolver-Dashboard-Server/dashboard/mcp/__init__.py`:

```python
"""Stateless Streamable HTTP MCP server embedded in TLMC AutoSolver Dashboard Server."""

from __future__ import annotations

from dashboard.mcp.views import mcp_endpoint

__all__ = ["mcp_endpoint"]
```

Update `The-Last-Math-Competition-AutoSolver-Dashboard-Server/dashboard/urls.py`:

```python
"""URL routing for the dashboard app."""

from __future__ import annotations

from django.urls import path

from dashboard import facade, mcp, views, views_audit, views_auth

app_name = "dashboard"

urlpatterns = [
    path("", views.index, name="index"),
    path("healthz", views.healthz, name="healthz"),
    path("mcp", mcp.mcp_endpoint, name="mcp"),
    path("mcp/", mcp.mcp_endpoint, name="mcp-slash"),
    path("api/auth/login", views_auth.login, name="auth-login"),
    path("api/auth/logout", views_auth.logout, name="auth-logout"),
    path("api/auth/me", views_auth.me, name="auth-me"),
    path("api/auth/sessions", views_auth.sessions_list, name="auth-sessions"),
    path("api/auth/sessions/<int:session_id>/revoke", views_auth.session_revoke, name="auth-session-revoke"),
    path("api/auth/sessions/revoke-others", views_auth.sessions_revoke_others, name="auth-sessions-revoke-others"),
    path("api/v1/audit-logs", views_audit.audit_logs_list, name="audit-logs"),
    path("api/v1/tasks/<uuid:task_id>/artifacts/pdf", facade.handle_task_artifact_pdf, name="api-v1-artifact-pdf"),
    path("api/v1/<path:path>", facade.handle, name="api-v1"),
]
```

- [ ] **Step 4: Run the full Dashboard-Server test suite**

Run: `cd The-Last-Math-Competition-AutoSolver-Dashboard-Server && .venv/bin/python manage.py test -v 2`
Expected: PASS across all existing and new MCP test suites.

- [ ] **Step 5: Commit Task 4 in `Dashboard-Server`**

```bash
cd The-Last-Math-Competition-AutoSolver-Dashboard-Server
git add dashboard/mcp/__init__.py dashboard/mcp/views.py dashboard/urls.py dashboard/tests/test_mcp_transport.py
git commit -m "feat(mcp): expose stateless Streamable HTTP /mcp endpoint"
```

---

### Task 5: Operator Documentation, Spec Finalization & Cross-Repo Verification

**Files:**
- Modify: `The-Last-Math-Competition-AutoSolver-Dashboard-Server/README.md`
- Modify: `The-Last-Math-Competition-AutoSolver-Dashboard-Server/README.zh-CN.md`
- Modify: `docs/design/2026-12-27-dashboard-mcp-server-design.md`
- Modify: `docs/design/2026-12-27-dashboard-mcp-server-design.zh-CN.md`
- Modify: `docs/design/README.md`
- Modify: `docs/design/README.zh-CN.md`
- Modify: `docs/operations.md`
- Modify: `docs/operations.zh-CN.md`
- Modify: `AGENTS.md`
- Modify: `AGENTS.zh-CN.md`
- Modify: `README.md`
- Modify: `README.zh-CN.md`

**Interfaces:**
- Consumes: Finalized `/mcp` endpoint, 76-tool catalog, `tlmc://*` resources, dual Bearer authentication contract
- Produces: Bilingual operator documentation, finalized design spec status (`Implemented`), and verified git submodule pointer

- [ ] **Step 1: Update `Dashboard-Server/README.md` and `README.zh-CN.md` with `/mcp` onboarding guide**

Add a `## Streamable HTTP MCP Server (/mcp)` section (and Chinese counterpart `## Streamable HTTP MCP 服务器（/mcp）` in `README.zh-CN.md`) documenting:
- Endpoint URL (`https://<YOUR_SERVER_HOST>/mcp` or `/mcp/`), stateless JSON-RPC 2.0 Streamable HTTP compatibility with multi-worker Uvicorn (`DJANGO_WORKERS=2`) and Apache `mod_proxy_http`;
- Dual Bearer authentication (`Authorization: Bearer <ACCESS_KEY_OR_SESSION_TOKEN>`, including the 5-minute SHA-256 digest cache and 5-failures/minute IP rate limiting);
- Ready-to-copy `mcpServers` JSON snippet for Antigravity, Claude Code, and Cursor:
  ```json
  {
    "mcpServers": {
      "tlmc": {
        "type": "http",
        "url": "https://<YOUR_SERVER_HOST>/mcp",
        "headers": {
          "Authorization": "Bearer <YOUR_ACCESS_KEY_OR_SESSION_TOKEN>"
        }
      }
    }
  }
  ```
- Summary of the 76 1:1 flat MCP tools (36 read + 40 write), `tlmc://*` read-only resources, secret redaction in `AuditLog` (`method="MCP"`, `path="/mcp/<tool_name>"`), and querying MCP actions via `GET /api/v1/audit-logs?method=MCP`.

- [ ] **Step 2: Run linter/compile check & tests in `Dashboard-Server` and commit documentation**

Run:
```bash
cd The-Last-Math-Competition-AutoSolver-Dashboard-Server
.venv/bin/python -m compileall -q config dashboard manage.py
.venv/bin/python manage.py test -v 2
git add README.md README.zh-CN.md
git commit -m "docs(mcp): document Streamable HTTP /mcp endpoint and client setup"
```
Expected: Exit code `0`, all tests PASS.

- [ ] **Step 3: Update main repository docs (`docs/operations*.md`, `README*.md`, `AGENTS*.md`) and mark design spec `Implemented`**

1. In `docs/design/2026-12-27-dashboard-mcp-server-design.md`, `docs/design/2026-12-27-dashboard-mcp-server-design.zh-CN.md`, `docs/design/README.md`, and `docs/design/README.zh-CN.md`, update status from `Draft` / `Approved (In Progress)` to `Implemented (Current)` / `已实现（现行规范）`.
2. In `docs/operations.md` and `docs/operations.zh-CN.md`, add a concise section covering connecting external MCP clients (`Antigravity` / `Claude Code` / `Cursor`) to `Dashboard-Server` `/mcp`, dual Session/AccessKey Bearer authentication, and filtering `method=MCP` in audit logs.
3. In `README.md`, `README.zh-CN.md`, `AGENTS.md`, and `AGENTS.zh-CN.md`, note that `Dashboard-Server` exposes a built-in stateless Streamable HTTP MCP server at `/mcp` with 76 1:1 tools and `tlmc://*` resources.

- [ ] **Step 4: Run main repository test suite and verify clean git status**

Run:
```bash
.venv/bin/pytest
```
Expected: All unit tests PASS.

- [ ] **Step 5: Stage submodule pointer and documentation updates in main repository and commit**

```bash
git add The-Last-Math-Competition-AutoSolver-Dashboard-Server \
  docs/design/2026-12-27-dashboard-mcp-server-design.md \
  docs/design/2026-12-27-dashboard-mcp-server-design.zh-CN.md \
  docs/design/README.md \
  docs/design/README.zh-CN.md \
  docs/operations.md \
  docs/operations.zh-CN.md \
  AGENTS.md \
  AGENTS.zh-CN.md \
  README.md \
  README.zh-CN.md
git commit -m "feat(mcp): integrate Dashboard Streamable HTTP MCP server and docs"
```
