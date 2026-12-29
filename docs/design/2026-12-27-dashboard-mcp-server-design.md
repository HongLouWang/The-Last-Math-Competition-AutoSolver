# TLMC AutoSolver — Dashboard Streamable HTTP MCP Server Design Spec

[中文版](./2026-12-27-dashboard-mcp-server-design.zh-CN.md)

- **Date:** 2026-12-27
- **Status:** Implemented (Current)
- **Builds On:**
  - `docs/design/2026-12-23-dashboard-control-and-pr-rework-design.md`
  - `docs/design/2026-12-25-dashboard-v2-fullstack-completion-design.md`
  - `docs/design/2026-12-26-unified-ai-routing-and-account-design.md`
- **Scope:**
  1. `The-Last-Math-Competition-AutoSolver-Dashboard-Server` (`dashboard/mcp/` stateless Streamable HTTP MCP endpoint at `/mcp` and `/mcp/`, dual-mode Bearer authentication, 76 1:1 flat MCP tools, read-only MCP resources, secret-redacted audit logging, unit test suite, and operator documentation)
  2. `The-Last-Math-Competition-AutoSolver` (canonical design specs and operations documentation)

---

## 1. Purpose & Design Goals

External AI coding and operational clients (such as Antigravity, Claude Code, Claude Desktop, and Cursor) benefit from direct, structured Model Context Protocol (MCP) access to monitor `tlmc`, inspect Lean 4 / LaTeX proof artifacts and agent execution traces, govern the 4-layer AI routing and credential pools, orchestrate tasks, and approve manual PR submissions.

### 1.1 Goals

1. **Zero-Install Remote Streamable HTTP Endpoint (`/mcp`):** Embed a standards-compliant MCP Streamable HTTP server directly inside `Dashboard-Server` so remote MCP clients connect with only a URL and `Authorization: Bearer <secret>` header, requiring zero local wrapper installation and zero new firewall ports.
2. **Multi-Worker & Reverse-Proxy Safe Stateless Transport:** Operate cleanly under `Uvicorn` multi-worker deployments (`DJANGO_WORKERS=2+`) behind Apache `mod_proxy_http` without sticky sessions, cross-worker `Mcp-Session-Id` state drift, or buffered long-lived SSE disconnects.
3. **Zero-Migration Dual Bearer Authentication:** Reuse existing credentials without adding new database tables or UI token screens—accepting **both** existing 30-day sliding `Session` tokens (`mcp:session-<id>`) and the static `Access Key` (`mcp:access-key`, protected by `LoginAttempt` brute-force rate limiting and a short-lived in-memory digest verification cache).
4. **100% Functional Parity via 1:1 Flat Tools (76 Tools):** Expose every business capability of `Dashboard-Server` (all 70 AutoSolver Control RPC actions, including assembled PDF reading, plus 6 Dashboard-local health, audit, and session-governance actions) as flat, single-purpose MCP tools with strict JSON Schemas and standard MCP `annotations`.
5. **End-to-End Secret Redaction & Audit Parity:** Allow credential onboarding/rotation (`api_key`, `coding_plan_key`, `monitor_api_key`, `oauth_token`, GitHub PAT `token`) over MCP while enforcing recursive secret redaction in `AuditLog` (`method="MCP"`, `path="/mcp/<tool_name>"`) and never echoing stored plaintext secrets.

### 1.2 Non-Goals & Preserved Safety Invariants

- **No solver HTTP port or direct PostgreSQL mutation:** `AutoSolver` continues to expose zero HTTP listeners. Every solver read and write from MCP traverses the HMAC-SHA256 signed Redis Streams control channel (`tlmc:ctl:req` / `tlmc:ctl:rep:*`).
- **No in-sandbox solver MCP access:** This MCP server is strictly an external **Operator Control & Observability** plane. Isolated prover/reviewer/triage sandboxes (`isolation.py`) never receive Dashboard credentials and continue to block configured project/dashboard endpoints.
- **No new third-party Python runtime dependencies:** Implemented purely with Python 3.12 standard library modules and Django's existing HTTP/ORM stack (`requirements.txt` remains unchanged).
- **Protected configuration guard preserved:** `config_patch` enforces the existing `confirm: true` and non-empty `reason` requirement for protected keys (`isolation.*`, `upstream_repo`, `lean.*`, `accounts.refresh_*`, `accounts.rate_limit_*`, `control.*`).

---

## 2. System Architecture & Request Flow

```mermaid
sequenceDiagram
    participant Client as External MCP Client
    participant Apache as Apache Reverse Proxy (:8080 / HTTPS)
    participant MCP as Dashboard-Server /mcp (Uvicorn Worker)
    participant SQLite as Dashboard SQLite (Session / LoginAttempt / AuditLog)
    participant Redis as Signed Redis Streams (tlmc:ctl:*)
    participant Control as AutoSolver (tlmc run control)

    Client->>Apache: POST /mcp (Authorization: Bearer <token_or_key>)
    Apache->>MCP: Forward JSON-RPC 2.0 request
    MCP->>SQLite: Authenticate Session token OR rate-limited Access Key
    alt Invalid or missing credential
        MCP-->>Client: HTTP 401 Unauthorized (or 429 Retry-After: 60)
    else Authenticated (mcp:session-<id> or mcp:access-key)
        alt Protocol / discovery (initialize, ping, tools/list, resources/list)
            MCP-->>Client: HTTP 200 application/json (JSON-RPC result)
        else tools/call or resources/read
            MCP->>Redis: Signed RPC via ControlClient (or local SQLite query)
            Redis->>Control: Validate HMAC + timestamp + nonce & execute Action
            Control-->>Redis: Signed reply (200 data or domain error)
            Redis-->>MCP: Verified payload
            opt Write tool (40 write tools)
                MCP->>SQLite: Insert AuditLog(method="MCP", path="/mcp/<tool>", redacted detail)
            end
            MCP-->>Client: HTTP 200 application/json (MCP tool result / isError)
        end
    end
```

### 2.1 Code Layout in `Dashboard-Server`

| File | Responsibility |
|---|---|
| `dashboard/mcp/__init__.py` | Package marker and public `mcp_endpoint` export. |
| `dashboard/mcp/auth.py` | Dual-mode Bearer authenticator (`McpAuthContext`), IP brute-force check via `LoginAttempt`, and 5-minute process-local SHA-256 verification cache for `Access Key`. |
| `dashboard/mcp/schemas.py` | Reusable JSON Schema builders and strict input validation helpers (type checking, enum/range bounds, unknown-property rejection matching `_StrictBody`). |
| `dashboard/mcp/tools.py` | Registry of all 76 flat `McpToolSpec` definitions (name, description, `inputSchema`, `annotations`, `kind`, and execution handler) reusing `dashboard/facade.py` control/PDF/sanitization helpers. |
| `dashboard/mcp/resources.py` | Static MCP `resources/list`, `resources/templates/list`, and `resources/read` handlers for `tlmc://*` URIs. |
| `dashboard/mcp/views.py` | Stateless Streamable HTTP Django view handling `POST /mcp` (and `/mcp/`), batch/notification JSON-RPC 2.0 framing, and `405` on `GET`/`DELETE`. |
| `dashboard/urls.py` | Registers `path("mcp", ...)` and `path("mcp/", ...)`. |
| `dashboard/facade.py` | Exposes shared `get_control_client()`, `assemble_task_pdf_bytes()`, `sanitize_audit_payload()`, and `build_audit_detail()` helpers so REST and MCP share one source of truth. |
| `dashboard/tests/test_mcp.py` | Comprehensive unit tests covering transport, auth, rate limiting, all 76 tool schemas/dispatches, redaction, PDF blob resources, and error codes. |

---

## 3. Stateless Streamable HTTP Protocol Specification

### 3.1 HTTP Method & Header Rules

- **Routes:** Both `/mcp` and `/mcp/` route directly to `mcp_endpoint` (`@csrf_exempt`) so trailing-slash differences in client configuration never trigger a `301` redirect that drops `POST` bodies.
- **`POST /mcp`:**
  - Enforces `MAX_BODY_BYTES = 1024 * 1024` (1 MiB); bodies exceeding 1 MiB return HTTP `413` JSON `{"error": "payload_too_large", "detail": "body exceeds 1 MiB"}`.
  - Requires `Authorization: Bearer <secret>` before parsing or executing any JSON-RPC method (including `initialize`). Missing/invalid credentials return HTTP `401` JSON `{"error": "unauthorized"}`.
  - Accepts either a single JSON-RPC 2.0 object or a non-empty JSON-RPC 2.0 batch array:
    - If the payload consists solely of JSON-RPC notifications (objects without `"id"`, such as `notifications/initialized` or `notifications/cancelled`), returns **HTTP `202 Accepted`** with an empty body per the MCP Streamable HTTP specification.
    - If the payload contains one or more requests (objects with `"id"`), returns **HTTP `200 OK`** with `Content-Type: application/json` and `Cache-Control: no-store` containing a single JSON-RPC response object (for single request input) or a response array (for batch array input).
- **`GET /mcp` and `DELETE /mcp`:**
  - Authenticate Bearer credentials first (`401` if unauthenticated), then return **HTTP `405 Method Not Allowed`** (`Allow: POST, OPTIONS`), signaling a stateless Streamable HTTP server with no server-initiated SSE stream or server-side session teardown.
- **`OPTIONS /mcp`:** Handled by `django-cors-headers` (`CorsMiddleware`) honoring `CORS_ALLOWED_ORIGINS` (never `*`).

### 3.2 Supported JSON-RPC 2.0 Methods

| Method | Behavior |
|---|---|
| `initialize` | Negotiates protocol version: echoes client `params.protocolVersion` if in `{"2025-06-18", "2025-03-26", "2024-11-05"}`, otherwise returns `"2025-06-18"`. Declares `capabilities: {"tools": {"listChanged": false}, "resources": {"subscribe": false, "listChanged": false}}` and `serverInfo: {"name": "tlmc-dashboard-mcp", "version": "1.0.0"}`. |
| `notifications/initialized` | No-op notification (`202 Accepted`). |
| `notifications/cancelled` | No-op notification (`202 Accepted`). |
| `ping` | Returns empty result `{}`. |
| `tools/list` | Returns `{"tools": [...]}` with all 76 `McpToolSpec` definitions (`name`, `description`, `inputSchema`, `annotations`). Ignores optional `cursor` or returns single-page complete list (no `nextCursor`). |
| `tools/call` | Validates `params.name` and `params.arguments` (defaults to `{}`), executes the tool, records `AuditLog` if `kind == "write"`, and returns `{"content": [...], "structuredContent": ..., "isError": false}` on success or `{"content": [{"type": "text", "text": ...}], "isError": true}` on domain failure. |
| `resources/list` | Returns static root resources (`tlmc://status`, `tlmc://quota`, `tlmc://system/health`, `tlmc://config`). |
| `resources/templates/list` | Returns URI templates (`tlmc://problems/{id}`, `tlmc://tasks/{id}`, `tlmc://tasks/{task_id}/artifacts/{path}`, `tlmc://tasks/{task_id}/report.pdf`, `tlmc://prs/{id}`). |
| `resources/read` | Parses `params.uri`, executes the corresponding read handler, and returns `{"contents": [{"uri": ..., "mimeType": ..., "text": ...}]}` (or `"blob": "<base64>"` for `report.pdf`). |

---

## 4. Dual-Mode Bearer Authentication & Brute-Force Protection

`authenticate_mcp_request(request)` extracts `Authorization: Bearer <raw_secret>` and returns an `McpAuthContext`:

```python
@dataclass(frozen=True)
class McpAuthContext:
    mode: Literal["session", "access_key"]
    session: Session | None
    actor: str          # "mcp:session-<pk>" or "mcp:access-key"
    ip: str
```

### 4.1 Resolution Order

1. **Session Token Lookup (Fast SHA-256 Index):**
   - Computes `digest = token_digest(raw_secret)` and queries `Session.objects.filter(token_digest=digest, revoked=False, expires_at__gt=now).first()`.
   - If found: refreshes `last_seen_at` and sliding `expires_at` (`+SESSION_TTL_DAYS`) when `now - last_seen_at >= 1 hour` (identical to `TokenAuthMiddleware`), and returns `McpAuthContext(mode="session", session=sess, actor=f"mcp:session-{sess.pk}", ip=ip)`.
2. **Static Access Key Fallback (Rate-Limited + Digest-Cached):**
   - If `settings.ACCESS_KEY_HASH` is empty, returns `401 Unauthorized`.
   - Checks `LoginAttempt.objects.filter(ip=ip, ok=False, ts__gte=now - 60s).count()`: if `>= 5` (`MAX_FAILURES_PER_MINUTE`), returns **HTTP `429 Too Many Requests`** with `Retry-After: 60`.
   - Checks process-local `_VERIFIED_KEY_CACHE: dict[tuple[str, str], float]` keyed by `(token_digest(raw_secret), stored_hash)` against `time.monotonic()`:
     - On cache hit (unexpired, TTL `300s`, max 64 entries): skips `scrypt` recomputation and returns `McpAuthContext(mode="access_key", session=None, actor="mcp:access-key", ip=ip)`.
     - On cache miss: runs constant-time `verify_key(raw_secret, stored_hash)`.
       - If valid: stores `(token_digest(raw_secret), stored_hash) -> monotonic() + 300.0` (never storing plaintext `raw_secret`) and returns `McpAuthContext(mode="access_key", ...)`.
       - If invalid: inserts `LoginAttempt(ip=ip, ok=False)` and `AuditLog(session=None, method="MCP", path=request.path, status=401, detail={"ip": ip, "auth": "invalid_bearer"})`, returning `401 Unauthorized`.
   - Because the cache key binds `stored_hash`, rotating `ACCESS_KEY_HASH` via `manage.py set_access_key` or test overrides invalidates cached entries immediately.

---

## 5. Complete 1:1 Tool Catalog (76 Tools: 36 Read + 40 Write)

All tool names match `^[a-z0-9_]{1,64}$` by replacing `.` in Control RPC action names with `_`. Every tool uses `additionalProperties: false` in its JSON Schema (`inputSchema`) and carries explicit MCP `annotations`:
- Read tools: `{"readOnlyHint": true, "destructiveHint": false, "idempotentHint": true, "openWorldHint": false}`
- Write tools: `{"readOnlyHint": false, "destructiveHint": <true for delete/remove/reset/revoke/overwrite-capable>, "idempotentHint": <bool>, "openWorldHint": <true for external network probes>}`

### 5.1 Global Status, System Health & Lifecycle (7 Tools: 6 Read, 1 Write)

| Tool Name | Kind | Backing Target | Parameters (`*` = required) |
|---|---|---|---|
| `status` | Read | RPC `status` | *(none)* |
| `quota` | Read | RPC `quota` | *(none)* |
| `system_health` | Read | RPC `system.health` | *(none)* |
| `sync_runs_list` | Read | RPC `sync_runs.list` | `limit` (int, 1..200, default 50), `offset` (int, >=0, default 0) |
| `events_list` | Read | RPC `events.list` | `after_id` (int, >=0, default 0), `limit` (int, 1..200, default 100) |
| `dashboard_healthz` | Read | Local `/healthz` probe | *(none)* — probes PostgreSQL & Redis backends via `dashboard.backends` |
| `pause_set` | Write | RPC `pause.set` | `level*` (`"none"` \| `"drain"` \| `"stop"`) |

### 5.2 Problems, Tasks, Pull Requests & Rework (15 Tools: 8 Read, 7 Write)

| Tool Name | Kind | Backing Target | Parameters (`*` = required) |
|---|---|---|---|
| `problems_list` | Read | RPC `problems.list` | `local_status`, `upstream_status`, `triaged` (bool), `min_triage` (0..1), `max_triage` (0..1), `q`, `limit` (1..200, default 50), `offset` (>=0, default 0) |
| `problems_get` | Read | RPC `problems.get` | `id*` (string, 1..11 chars, e.g. `"20260300001"`) |
| `problems_unprovable_report` | Read | RPC `problems.unprovable_report` | `id*` (string, 1..11 chars) |
| `problems_reset` | Write | RPC `problems.reset` | `id*` (string, 1..11 chars) |
| `tasks_list` | Read | RPC `tasks.list` | `state`, `problem_id`, `limit` (1..200, default 50), `offset` (>=0, default 0) |
| `tasks_get` | Read | RPC `tasks.get` | `id*` (task UUID string) |
| `tasks_resume` | Write | RPC `tasks.resume` | `task_id*` (UUID string) |
| `tasks_pin` | Write | RPC `tasks.pin` | `task_id*` (UUID string), `profile_name*` (1..64), `account_name` (1..64, optional) |
| `tasks_unpin` | Write | RPC `tasks.unpin` | `task_id*` (UUID string) |
| `prs_list` | Read | RPC `prs.list` | `state`, `problem_id`, `has_rejection` (bool), `limit` (1..200, default 50), `offset` (>=0, default 0) |
| `prs_get` | Read | RPC `prs.get` | `id*` (int, >=1, PR number) |
| `rework_settings` | Read | RPC `rework.settings` | *(none)* |
| `rework_unlock` | Write | RPC `rework.unlock` | `problem_id*` (1..11), `limit` (int, >=1, optional) |
| `rework_set_limit` | Write | RPC `rework.set_limit` | `problem_id*` (1..11), `limit` (int \| null, >=1, optional) |
| `submissions_approve` | Write | RPC `submissions.approve` | `task_id*` (UUID string) |

### 5.3 Proof Artifacts & Agent Context Search (6 Tools: 6 Read, 0 Write)

| Tool Name | Kind | Backing Target | Parameters (`*` = required) |
|---|---|---|---|
| `artifacts_list` | Read | RPC `artifacts.list` | `task_id*` (UUID), `source` (string, default `"workspace"`, or `"round-<n>"`) |
| `artifacts_read_text` | Read | RPC `artifacts.read_text` | `task_id*` (UUID), `path*` (relative path, e.g. `"submission/Main.lean"`), `source` (default `"workspace"`) |
| `artifacts_read_pdf` | Read | RPC `artifacts.read_pdf_chunk` (assembled) | `task_id*` (UUID), `source` (default `"workspace"`), `include_base64` (bool, default `false`). Always returns `{"task_id", "source", "size_bytes", "sha256"}`; when `include_base64=true`, also appends an MCP `resource` content block (`mimeType: "application/pdf"`, `blob: "<base64>"`, capped at 20 MiB). |
| `ctx_runs` | Read | RPC `ctx.runs` | `task_id`, `problem_id`, `role`, `agent`, `limit` (1..200, default 50), `offset` (>=0, default 0) |
| `ctx_steps` | Read | RPC `ctx.steps` | `run_id*` (int, >=1), `kind` (`"thinking"` \| `"text"` \| `"tool_call"` \| `"tool_result"`), `limit` (1..200, default 100), `offset` (>=0, default 0) |
| `ctx_search` | Read | RPC `ctx.search` | `q*` (non-empty query), `problem_id`, `task_id`, `agent`, `kind`, `limit` (1..100, default 30) |

### 5.4 Providers & 6-Rate Model Catalog (8 Tools: 2 Read, 6 Write)

| Tool Name | Kind | Backing Target | Parameters (`*` = required) |
|---|---|---|---|
| `routing_capabilities` | Read | RPC `routing.capabilities` | *(none)* |
| `providers_list` | Read | RPC `providers.list` | `kind` (`"subscription"` \| `"metered_api"`), `enabled_only` (bool, default `false`) |
| `providers_create` | Write | RPC `providers.create` | `id*`, `display_name*`, `protocol*`, `base_url*`, `custom_headers` (object), `enabled` (bool, default `true`), `models` (array of 6-rate model specs) |
| `providers_update` | Write | RPC `providers.update` | `id*`, `display_name`, `protocol`, `base_url`, `custom_headers`, `enabled` |
| `providers_delete` | Write | RPC `providers.delete` | `id*` |
| `providers_discover_models` | Write | RPC `providers.discover_models` | `provider_id*`, `account_name`, `api_key` *(redacted in audit)*, `save` (bool, default `true`) |
| `providers_upsert_model` | Write | RPC `providers.upsert_model` | `provider_id*`, `model_id*`, `display_name`, `input_per_1m_usd`, `output_per_1m_usd`, `cache_hit_per_1m_usd`, `cache_miss_per_1m_usd`, `cache_write_30m_per_1m_usd`, `cache_write_12h_per_1m_usd`, `source` (default `"manual"`) |
| `providers_delete_model` | Write | RPC `providers.delete_model` | `provider_id*`, `model_id*` |

### 5.5 Inference Account Pool & OAuth Onboarding (15 Tools: 3 Read, 12 Write)

| Tool Name | Kind | Backing Target | Parameters (`*` = required) |
|---|---|---|---|
| `accounts_list` | Read | RPC `accounts.list` | `provider_id`, `status` |
| `accounts_get` | Read | RPC `accounts.get` | `name*` (1..64), `snapshots_limit` (int, 1..200, default 48) |
| `accounts_create` | Write | RPC `accounts.create` | `name*`, `provider_id*`, `auth_method` (`"cli_oauth"` \| `"coding_plan_key"` \| `"api_key"`), `api_key`, `coding_plan_key`, `monitor_api_key`, `oauth_token` *(credential fields optional per auth_method; all redacted in audit)*, `region` (`"cn"` \| `"global"`), `priority` (default 100), `max_concurrent` (default 2), `weekly_min`, `five_hour_min`, `daily_token_limit`, `weekly_token_limit`, `daily_budget_usd`, `weekly_budget_usd`, `daily_request_limit`, `overwrite` (default `false`) |
| `accounts_update` | Write | RPC `accounts.update` | `name*`, `priority`, `max_concurrent`, `weekly_min`, `five_hour_min`, `daily_token_limit`, `weekly_token_limit`, `daily_budget_usd`, `weekly_budget_usd`, `daily_request_limit`, `region`, `api_key`, `coding_plan_key`, `monitor_api_key` *(secrets redacted in audit)* |
| `accounts_enable` | Write | RPC `accounts.enable` | `name*` |
| `accounts_disable` | Write | RPC `accounts.disable` | `name*`, `reason` (default `"manual disable"`) |
| `accounts_refresh` | Write | RPC `accounts.refresh` | `name*` |
| `accounts_refresh_all` | Write | RPC `accounts.refresh_all` | *(none)* |
| `accounts_import_ambient` | Write | RPC `accounts.import_ambient` | `prefix` (default `"ambient"`), `overwrite` (default `true`) |
| `accounts_test_connection` | Write | RPC `accounts.test_connection` | `name`, `provider_id`, `api_key`, `coding_plan_key`, `region` *(secrets redacted in audit)* |
| `accounts_remove` | Write | RPC `accounts.remove` | `name*`, `force` (default `false`), `purge_sandbox` (default `false`) |
| `accounts_login_start` | Write | RPC `accounts.login.start` | `name*`, `provider_id*`, `priority` (default 100), `max_concurrent` (default 2), `weekly_min`, `five_hour_min`, `daily_token_limit`, `weekly_token_limit`, `daily_request_limit`, `overwrite` (default `true`), `monitor_api_key` *(redacted)*, `region`, `target` |
| `accounts_login_status` | Read | RPC `accounts.login.status` | `session_id*` (8..64 chars) |
| `accounts_login_input` | Write | RPC `accounts.login.input` | `session_id*` (8..64 chars), `text*` *(redacted in audit)* |
| `accounts_login_cancel` | Write | RPC `accounts.login.cancel` | `session_id*` (8..64 chars) |

### 5.6 Agent Profiles, Role Routing & Topology Bundles (9 Tools: 4 Read, 5 Write)

| Tool Name | Kind | Backing Target | Parameters (`*` = required) |
|---|---|---|---|
| `profiles_list` | Read | RPC `profiles.list` | *(none)* |
| `profiles_create` | Write | RPC `profiles.create` | `name*`, `coding_agent*`, `provider_id*`, `model_id*`, `thinking_effort`, `description`, `allowed_accounts` (string array) |
| `profiles_update` | Write | RPC `profiles.update` | `name*`, `new_name`, `coding_agent`, `provider_id`, `model_id`, `thinking_effort`, `description`, `allowed_accounts` |
| `profiles_delete` | Write | RPC `profiles.delete` | `name*` |
| `roles_list` | Read | RPC `roles.list` | *(none)* |
| `roles_update` | Write | RPC `roles.update` | `role*` (`"triage"` \| `"prover"` \| `"reviewer"` \| `"rework"`), `enabled`, `follow_role`, `steps` (profile name array), `selection_policy`, `weekly_min`, `five_hour_min`, `timeout_hours`, `extra_options` (object) |
| `routing_revisions` | Read | RPC `routing.revisions` | `limit` (1..200, default 50), `offset` (>=0, default 0) |
| `routing_export` | Read | RPC `routing.export` | *(none)* — aligns with `ControlServer` `kind="read"`; always returns secret-redacted topology JSON |
| `routing_import` | Write | RPC `routing.import` | `bundle*` (object), `overwrite` (bool, default `false`) |

### 5.7 Dedicated GitHub Credential Pool (7 Tools: 1 Read, 6 Write)

| Tool Name | Kind | Backing Target | Parameters (`*` = required) |
|---|---|---|---|
| `github_list` | Read | RPC `github.list` | *(none)* |
| `github_create` | Write | RPC `github.create` | `name*`, `github_id*`, `token*` *(PAT, redacted in audit)*, `fork_repo`, `can_sync` (default `true`), `can_submit` (default `false`), `priority` (default 100), `max_concurrent` (default 8), `min_remaining_ratio` (default `0.05`), `overwrite` (default `false`) |
| `github_update` | Write | RPC `github.update` | `name*`, `github_id`, `fork_repo`, `token` *(redacted in audit)*, `can_sync`, `can_submit`, `priority`, `max_concurrent`, `min_remaining_ratio` |
| `github_enable` | Write | RPC `github.enable` | `name*` |
| `github_disable` | Write | RPC `github.disable` | `name*`, `reason` (default `"manual disable"`) |
| `github_test` | Write | RPC `github.test` | `name`, `token` *(redacted in audit)*, `github_id`, `fork_repo` |
| `github_remove` | Write | RPC `github.remove` | `name*`, `force` (default `false`) |

### 5.8 Static System Configuration (4 Tools: 3 Read, 1 Write)

| Tool Name | Kind | Backing Target | Parameters (`*` = required) |
|---|---|---|---|
| `config_get` | Read | RPC `config.get` | *(none)* |
| `config_schema` | Read | RPC `config.schema` | *(none)* |
| `config_revisions` | Read | RPC `config.revisions` | `limit` (1..200, default 50) |
| `config_patch` | Write | RPC `config.patch` | `patch*` (object), `confirm` (bool, default `false`), `reason` (string, default `""`) |

### 5.9 Local Audit Logs & Session Governance (5 Tools: 3 Read, 2 Write)

| Tool Name | Kind | Backing Target | Parameters (`*` = required) |
|---|---|---|---|
| `audit_logs_list` | Read | Local `AuditLog` table | `limit` (1..200, default 50), `offset` (>=0, default 0), `method` (e.g. `"MCP"`, `"POST"`), `status` (int), `session_id` (int), `q` (search string) |
| `auth_me` | Read | Local `McpAuthContext` | *(none)* — returns `{"ok": true, "auth_mode": "session" \| "access_key", "actor": ..., "session_id": int \| null, "expires_at": iso \| null}` |
| `auth_sessions_list` | Read | Local `Session` table | *(none)* — lists sessions with `is_current` (`false` for all rows when authenticated via static `access_key`) |
| `auth_session_revoke` | Write | Local `Session` table | `session_id*` (int, >=1) — revokes target session (`404` if missing) |
| `auth_sessions_revoke_others` | Write | Local `Session` table | *(none)* — revokes all non-revoked sessions except `auth.session.pk` (or revokes **all** non-revoked browser/TUI sessions when called via static `access_key`) |

---

## 6. Read-Only MCP Resources & URI Templates

To support `@resource` context attachment in MCP clients, `/mcp` exposes:

### 6.1 Static Resources (`resources/list`)

| URI | Name | MIME Type | Backing Action |
|---|---|---|---|
| `tlmc://status` | Pipeline Status Overview | `application/json` | `status` |
| `tlmc://quota` | Managed Inference Quota & Spend Pool | `application/json` | `quota` |
| `tlmc://system/health` | System Daemons & Redis Watermarks | `application/json` | `system.health` |
| `tlmc://config` | Active Static Configuration | `application/json` | `config.get` |

### 6.2 URI Templates (`resources/templates/list`)

| URI Template | Name | MIME Type | Backing Action |
|---|---|---|---|
| `tlmc://problems/{id}` | Conjecture Details & History | `application/json` | `problems.get(id)` |
| `tlmc://tasks/{id}` | Task State, Rounds & Submissions | `application/json` | `tasks.get(id)` |
| `tlmc://prs/{id}` | Pull Request & Rejection Feedback | `application/json` | `prs.get(int(id))` |
| `tlmc://tasks/{task_id}/artifacts/{path}` | Task Text Artifact (`Main.lean`, `report.tex`, etc.) | `text/plain` | `artifacts.read_text(task_id, path)` |
| `tlmc://tasks/{task_id}/report.pdf` | Compiled Task LaTeX Report (`report.pdf`) | `application/pdf` | Assembled `artifacts.read_pdf_chunk` returned as base64 `blob` |

---

## 7. Audit Logging, Redaction & Error Mapping

### 7.1 Secret Redaction & `AuditLog` Schema Compatibility

Every invocation of any of the **40 Write Tools** writes a row to `dashboard.models.AuditLog` (requiring zero schema migrations: `method` is `CharField(max_length=8)`, `path` is `CharField(max_length=200)`):

- `session`: `auth.session` (or `None` when `auth.mode == "access_key"`)
- `method`: `"MCP"`
- `path`: `f"/mcp/{tool_name}"` (e.g., `"/mcp/accounts_create"`)
- `status`: `200` on success, or the mapped HTTP/domain status code (`400`, `404`, `409`, `422`, `503`, `504`) on error
- `detail`: generated via shared `build_audit_detail(action, arguments)` + `{"auth": auth.mode}`:
  - `config.patch` logs only `{"action": "config.patch", "keys": sorted(patch.keys()), "confirm": bool, "reason": reason[:300], "auth": auth.mode}`.
  - All other write actions recursively mask keys matching `_REDACTED_BODY_KEYS` (`api_key`, `zai_api_key`, `coding_plan_key`, `monitor_api_key`, `oauth_token`, `token`, `text`, `code`, `password`, `secret`, case-insensitively) to `"[REDACTED]"`.

### 7.2 Error Layering

| Layer | Failure Condition | Response Format |
|---|---|---|
| **HTTP Transport / Auth** | Missing/invalid Bearer token | HTTP `401` JSON `{"error": "unauthorized"}` |
| **HTTP Transport / Auth** | Brute-force limit (>=5 failed Access Key attempts / 60s / IP) | HTTP `429` JSON `{"error": "rate_limited", "detail": "too many failed attempts"}` + `Retry-After: 60` |
| **HTTP Transport** | `GET` or `DELETE` on `/mcp` | HTTP `405` JSON `{"error": "method_not_allowed", "detail": "stateless MCP endpoint supports POST only"}` |
| **HTTP Transport** | Body > 1 MiB | HTTP `413` JSON `{"error": "payload_too_large", "detail": "body exceeds 1 MiB"}` |
| **JSON-RPC Framing** | Malformed JSON | HTTP `200` JSON-RPC error `code: -32700` (`Parse error`) |
| **JSON-RPC Framing** | Missing `jsonrpc: "2.0"` / empty batch / non-object entry | HTTP `200` JSON-RPC error `code: -32600` (`Invalid Request`) |
| **JSON-RPC Dispatch** | Unknown JSON-RPC method | HTTP `200` JSON-RPC error `code: -32601` (`Method not found`) |
| **JSON-RPC Params** | Unknown tool name, invalid resource URI, or `inputSchema` validation error | HTTP `200` JSON-RPC error `code: -32602` (`Invalid params`) with field-level detail |
| **Tool Domain Execution** | `ControlCallError(status, code, detail)`, unconfigured Redis (`503`), or missing local `Session` (`404`) | HTTP `200` JSON-RPC result `{"isError": true, "content": [{"type": "text", "text": "{\"error\": \"<code>\", \"status\": <status>, \"detail\": \"<detail>\"}"}]}` so the LLM can inspect and self-correct |

---

## 8. Client Configuration & Testing Strategy

### 8.1 Client Connection Snippet (Antigravity / Claude Code / Cursor)

```json
{
  "mcpServers": {
    "tlmc": {
      "type": "http",
      "url": "https://<YOUR_DASHBOARD_HOST>/mcp",
      "headers": {
        "Authorization": "Bearer <YOUR_ACCESS_KEY_OR_SESSION_TOKEN>"
      }
    }
  }
}
```

### 8.2 Verification Matrix (`dashboard/tests/test_mcp.py`)

1. **Handshake & Stateless Framing:** `initialize` protocol version negotiation (`2025-06-18` / `2025-03-26` / fallback), `notifications/initialized` returning `202 Accepted`, `ping`, JSON-RPC batch requests, `/mcp` and `/mcp/` parity, `405` on `GET`/`DELETE`, `413` on >1 MiB body, and `-32700` / `-32600` / `-32601` / `-32602` errors.
2. **Dual-Mode Auth & Security:** Valid `Session` token (`actor="mcp:session-<id>"`, sliding TTL update), valid static `Access Key` (`actor="mcp:access-key"`, SHA-256 digest cache hit without re-running `scrypt`, instant cache invalidation when `ACCESS_KEY_HASH` changes), `401` on missing/revoked/expired tokens, and `429` after 5 failed Access Key attempts per minute.
3. **76-Tool Catalog & Schema Integrity:** Asserts exact count (76 tools: 36 read + 40 write), regex conformance (`^[a-z0-9_]{1,64}$`), valid JSON Schemas (`additionalProperties: false`), `annotations.readOnlyHint` consistency, strict rejection of unknown or out-of-range arguments (`-32602`), and faithful RPC action/argument forwarding across representative tools in every domain.
4. **Secret Redaction & Audit Trail:** Verifies that `accounts_create` (with `api_key` / `coding_plan_key` / `oauth_token`), `github_create` (with `token`), `accounts_login_input` (with `text`), and `config_patch` write `AuditLog(method="MCP", path="/mcp/<tool>")` with zero plaintext secret leakage, and can be queried via `audit_logs_list(method="MCP")`.
5. **Artifacts, PDF Assembly & Resources:** Tests `artifacts_read_pdf` in both metadata-only (`include_base64=false`) and embedded PDF blob (`include_base64=true`) modes, 20 MiB cap enforcement, `resources/list`, `resources/templates/list`, and `resources/read` across `tlmc://*` URIs.

> **Note (2026-12-29):** The catalog has since grown to 77 tools (37 read + 40 write) with the `stats` read tool; see [2026-12-29-statistics-page-design.md](./2026-12-29-statistics-page-design.md).
