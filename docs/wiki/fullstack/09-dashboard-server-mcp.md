---
title: "Dashboard Server & MCP Integration"
outline: deep
---

# Dashboard Server & MCP Integration

<details>
<summary>Relevant Source Files</summary>

- [`dashboard-server/dashboard/mcp/tools.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py)
- [`dashboard-server/dashboard/facade.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/facade.py)

</details>

The Dashboard Server serves as the Django-based control plane for the TLMC AutoSolver project. It provides a centralized interface for monitoring and managing the autonomous Lean 4 proving pipeline. A core feature of this server is its integration with the Model Context Protocol (MCP), which exposes the solver's internal state and control actions to external AI clients like Claude Code, Cursor, and Antigravity.

This integration allows for a "headless" yet fully interactive management experience, where AI agents can query problem statuses, inspect Lean proofs, and trigger administrative actions (like reworks or credential updates) through a standardized JSON-RPC 2.0 interface.

## Architecture & Data Flow

The Dashboard Server operates as an intermediary between the user (or AI client) and the core solver engine. It does not write directly to the primary PostgreSQL database for most operations; instead, it communicates with the `tlmc run control` process via a signed Redis Streams RPC channel.

### System Topology

The following diagram illustrates the vertical flow from external clients through the Dashboard Server to the core solver components.

```mermaid
graph TD
    Client["External AI Client / Browser"]
    
    subgraph DashboardServer [Dashboard Server]
        MCP["MCP Server /mcp"]
        API["REST API /api/v1"]
        Facade[Facade Layer]
    end
    
    subgraph Core [TLMC Core]
        Control[tlmc run control]
        Redis[(Redis Streams)]
        DB[(PostgreSQL)]
    end

    Client -. "JSON-RPC 2.0" .-> MCP
    Client -. "HTTP REST" .-> API
    MCP -. "Internal Call" .-> Facade
    API -. "Internal Call" .-> Facade
    Facade -. "Signed RPC (HMAC-SHA256)" .-> Redis
    Redis -. "Process Action" .-> Control
    Control -. "DB Read/Write" .-> DB
```
Sources: [dashboard-server/README.md:77-81](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L77-L81), [README.md:1-16](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L1-L16)

### Communication Security
All requests to the control channel are signed using `TLMC_CONTROL_HMAC_KEY`. This ensures that even if the Redis instance is compromised, an attacker cannot inject unauthorized commands into the solver without the shared secret. Furthermore, sensitive fields such as `api_key` or `token` are automatically redacted before being recorded in the `AuditLog`.

Sources: [dashboard-server/README.md:81-90](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L81-L90), [dashboard-server/dashboard/mcp/tools.py:1-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1-L25)

## Model Context Protocol (MCP) Implementation

The Dashboard Server embeds a zero-dependency, stateless Streamable HTTP MCP server. This implementation is designed to be compatible with multi-worker environments (like Uvicorn with `DJANGO_WORKERS > 1`) and standard reverse proxies like Apache.

### MCP Authentication
Unlike `/api/*` routes (which accept **Session tokens only** via `TokenAuthMiddleware`, except `POST /api/auth/login`), `/mcp` supports **Dual Bearer Authentication** via `Authorization: Bearer <secret>`:

| Auth Method | Description | Audit Identifier |
| :--- | :--- | :--- |
| **Session Token** | A 30-day sliding opaque session token issued by `POST /api/auth/login` (shared with `/api/*`). | `mcp:session-<id>` |
| **Access Key** | The raw operator Access Key verified against `access_key_hash` (scrypt) in Dashboard `SK/sk.json` or `DASHBOARD_ACCESS_KEY_HASH` (rate-limited + 5-min SHA-256 digest cache). | `mcp:access-key` |

Sources: [dashboard-server/README.md:103](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L103), [dashboard-server/dashboard/mcp/auth.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/auth.py)

### MCP Tools (77 Total)
The server exposes **77** flat tools (**37 read-only + 40 write**): 71 AutoSolver Control RPC tools (covering all **70** `/api/v1/*` facade routes plus `artifacts_read_pdf`) and 6 Dashboard-local tools (`dashboard_healthz`, `audit_logs_list`, `auth_me`, `auth_sessions_list`, `auth_session_revoke`, `auth_sessions_revoke_others`).

```mermaid
sequenceDiagram
    participant C as AI Client
    participant M as MCP Server (/mcp)
    participant F as ControlClient / Facade
    participant R as Redis (tlmc:ctl:*)
    
    C->>+M: tools/call (e.g., submissions_approve)
    M->>M: Validate strict JSON Schema
    M->>+F: Execute action (submissions.approve)
    F->>R: XADD tlmc:ctl:req (HMAC-SHA256 signed)
    F->>+R: BLPOP tlmc:ctl:rep:<req_id>
    R-->>-F: Signed reply JSON (pushed via RPUSH by tlmc run control)
    F-->>-M: Verified payload
    M->>M: Write secret-redacted AuditLog (write tools)
    M-->>-C: JSON-RPC 2.0 Response
```
Sources: [dashboard-server/dashboard/mcp/tools.py:1-80](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1-L80), [dashboard-server/README.md:103](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L103)

### MCP Resources (`tlmc://*`)
In addition to tools, the server provides read-only resources via URI templates. These allow AI clients to "read" the state of the system as if it were a filesystem.

| URI Template | Description |
| :--- | :--- |
| `tlmc://status` | Global pipeline status and worker counts. |
| `tlmc://problems/{id}` | Conjecture statement, triage score, and history. |
| `tlmc://tasks/{id}` | Full task lifecycle, rounds, and deterministic checks. |
| `tlmc://tasks/{task_id}/report.pdf` | Base64 `application/pdf` blob of the compiled `report.pdf` (plus `tlmc://tasks/{task_id}/artifacts/{path}`, `tlmc://prs/{id}`, `tlmc://quota`, and `tlmc://system/health`). |
| `tlmc://config` | Current static configuration parameters. |

Sources: [dashboard-server/dashboard/mcp/resources.py:1-53](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/resources.py#L1-L53)

## Facade Layer & RPC Mapping

The `facade.py` module acts as the central dispatch for both the REST API and the MCP server. It abstracts the complexity of the Redis-based RPC mechanism.

### Key Facade Capabilities
1.  **Timeout Management:** Uses `READ_TIMEOUT_S` (typically shorter) and `WRITE_TIMEOUT_S` (longer for state-changing operations) to manage synchronous waits for the solver's response.
2.  **Secret Redaction:** Recursively scrubs sensitive request fields (`api_key`, `coding_plan_key`, `monitor_api_key`, `oauth_token`, `token`, `password`, `secret`, etc.) via `sanitize_audit_payload()` before persisting write actions to `AuditLog` (read RPCs never return plaintext secrets).
3.  **PDF Assembly:** Handles the logic for `assemble_task_pdf_bytes`, which reconstructs PDF artifacts from the solver's workspace for display in the dashboard.

Sources: [dashboard-server/dashboard/facade.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/facade.py), [dashboard-server/dashboard/mcp/tools.py:15-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L15-L25)

## Configuration & Deployment

The Dashboard Server is configured primarily via `SK/sk.json` or environment variables.

| Variable | Description |
| :--- | :--- |
| `TLMC_REDIS_URL` | Connection string for the RPC control channel. |
| `TLMC_CONTROL_HMAC_KEY` | 64-hex key for signing RPC messages. |
| `DASHBOARD_ACCESS_KEY_HASH` | Scrypt hash of the MCP/Dashboard access key. |
| `DJANGO_CORS_ALLOWED_ORIGINS` | Explicit list of allowed frontend origins. |

Sources: [dashboard-server/README.md:60-75](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L60-L75), [dashboard-server/README.md:85-95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L85-L95)

## Summary
The Dashboard Server and its MCP integration provide a robust, secure, and extensible management layer for the TLMC AutoSolver. By leveraging a signed Redis Streams channel and a stateless MCP implementation, the system achieves high availability and security while enabling advanced AI-driven orchestration of the Lean 4 proving pipeline.

---

## Related Chapters

- [Full-Stack Topology & Data Flow](./03-full-stack-topology.md)
- [Web Frontend: React & Vite](./10-web-frontend-architecture.md)
