---
title: "Facade RPC System"
outline: deep
---

# Facade RPC System

<details>
<summary>Relevant Source Files</summary>

- [`dashboard/facade.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/facade.py)
- [`dashboard/control_client.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/control_client.py)

</details>

The Facade RPC System is a centralized architectural layer in the TLMC Dashboard Server that translates incoming HTTP API requests and Model Context Protocol (MCP) tool calls into signed, secure Remote Procedure Calls (RPC) over Redis. This system acts as a stateless gateway, ensuring that the dashboard does not require direct write access to the primary PostgreSQL database or a direct HTTP connection to the AutoSolver's internal components.

By mapping allow-listed routes to specific RPC actions, the system provides a unified interface for monitoring and operating the `tlmc` pipeline. It handles critical cross-cutting concerns including authentication, request validation, automatic secret redaction, and comprehensive audit logging.

## System Architecture

The architecture follows a "Gateway" pattern where the Dashboard Server serves as the frontend for the AutoSolver's control plane. Requests are received via standard REST endpoints or the MCP server, validated against a schema, and then dispatched as signed messages to Redis Streams.

```mermaid
graph TD
    A[Client Request] --> B{Entry Point}
    B -->|REST API| C[facade.py]
    B -->|MCP Tool| D["mcp/tools.py"]
    C --> E[Control Client]
    D --> E
    E --> F[HMAC Signing]
    F --> G[Redis Streams]
    G --> H[AutoSolver Control]
    H -. "LPUSH tlmc:ctl:rep:{id}" .-> G
    G -. "BLPOP Result" .-> E
    E -. "Formatted Response" .-> B
```

Sources: [dashboard/facade.py:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/facade.py#L1-L20), [dashboard/control_client.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/control_client.py), [README.md:77-85](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L77-L85)

## Core Components

### 1. Facade Router (`facade.py`)
The router defines an allow-list of `_Route` objects. Each route maps an HTTP method and a URL regex pattern to a specific RPC action. It also handles the extraction of parameters from URL path groups into the RPC request body.

| Component | Description |
| :--- | :--- |
| `_Route` | A dataclass storing method, pattern, action name, kind (read/write), and parameter mappings. |
| `ROUTES` | A tuple containing 70+ allow-listed routes covering status, config, problems, and tasks. |
| `MAX_BODY_BYTES` | Limits incoming request bodies to 1MB to prevent DoS. |

Sources: [dashboard/facade.py:28-66](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/facade.py#L28-L66), [dashboard/facade.py:18](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/facade.py#L18)

### 2. Control Client (`control_client.py`)
The `ControlClient` is responsible for the low-level communication with Redis. It signs every request using a shared `control_hmac_key` to ensure authenticity and integrity.

```mermaid
sequenceDiagram
    participant D as Dashboard
    participant C as ControlClient
    participant R as Redis
    participant S as Solver

    D->>+C: call(action, body, actor)
    C->>C: Generate Request ID
    C->>C: Sign with HMAC-SHA256
    C->>+R: XADD tlmc:ctl:req
    R-->>C: OK
    deactivate C
    C->>+R: BLPOP tlmc:ctl:rep:{id}
    Note over R,S: Solver processes RPC
    S->>R: LPUSH tlmc:ctl:rep:{id}
    R-->>C: Response Data
    C-->>D: Decoded JSON Result
```

Sources: [dashboard/control_client.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/control_client.py), [dashboard/facade.py:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/facade.py#L1-L10), [README.md:95-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L95-L100)

## Request Lifecycle and Security

### Authentication and Actor Tracking
`/api/v1/*` endpoints require a valid Session Bearer token (`TokenAuthMiddleware`), whereas `/mcp` accepts either a Session token or the static Access Key (`authenticate_mcp_request`). The system identifies the `actor` (e.g., `dashboard:session-<id>`, `mcp:session-<id>`, or `mcp:access-key`) and forwards this identity through the signed RPC envelope for downstream auditing.

### Secret Redaction
To prevent sensitive information from leaking into logs, the system automatically redacts specific fields before recording an `AuditLog` entry. Redacted fields include:
- `api_key`
- `coding_plan_key`
- `monitor_api_key`
- `oauth_token`
- `token`

Sources: [dashboard/facade.py:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/facade.py#L1-L15), [README.md:77-83](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L77-L83), [dashboard/mcp/tools.py:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1-L20)

### Audit Logging
All "write" operations (POST, PUT, DELETE) are recorded in the `AuditLog` table. This includes the actor, the path accessed, the status code, and the request/response details (post-redaction).

Sources: [dashboard/facade.py:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/facade.py#L1-L10), [dashboard/tests/test_facade.py:60-70](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/tests/test_facade.py#L60-L70)

## MCP Integration

The Facade system is exposed to AI clients through a "Streamable HTTP MCP Server". This sub-system maps 77 flat MCP tools directly to the facade's RPC actions.

### Tool Mapping Categories
The MCP tools are categorized to mirror the facade's capabilities:

| Category | Read Tools | Write Tools | Description |
| :--- | :---: | :---: | :--- |
| Status, Health & Lifecycle | 7 | 1 | `status`, `stats`, `quota`, `system_health`, `sync_runs_list`, `events_list`, `dashboard_healthz`, `pause_set`. |
| Problems, Tasks, PRs & Rework | 8 | 7 | Conjectures, tasks (`pin`/`unpin`/`resume`), PR tracking, submission approval, and rework controls. |
| Artifacts & Context Search | 6 | 0 | Text/PDF proof artifacts (`artifacts_read_pdf`) and `tlmc ctx` full-text step search. |
| Providers, Accounts & Routing | 9 | 23 | 4-layer AI routing (`providers_*`, 6-rate models, `accounts_*` + OAuth, `profiles_*`, `roles_*`, topology I/O). |
| GitHub Pool, Config & Local Auth | 7 | 9 | `github_*` PAT pool (7), static `config_*` (4), and local `audit_logs_list` / `auth_*` session tools (5). |

Sources: [dashboard/mcp/tools.py:300-326](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L300-L326), [dashboard/mcp/tools.py:483-510](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L483-L510), [README.md:95-103](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L95-L103)

### Resource Templates
In addition to tools, the system exposes read-only resources via URI templates, allowing AI clients to "subscribe" to specific data entities.

```python
_RESOURCE_TEMPLATES = (
    {"uriTemplate": "tlmc://problems/{id}", "name": "Conjecture Details"},
    {"uriTemplate": "tlmc://tasks/{id}", "name": "Task State"},
    {"uriTemplate": "tlmc://tasks/{task_id}/report.pdf", "name": "Compiled PDF"},
)
```
Sources: [dashboard/mcp/resources.py:25-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/resources.py#L25-L50)

## Error Handling

The system maps internal RPC errors and Redis timeouts to standard HTTP status codes:
- **401 Unauthorized:** Missing or invalid Bearer token.
- **404 Not Found:** Route not in allow-list or entity missing in AutoSolver.
- **405 Method Not Allowed:** HTTP method mismatch for a defined path.
- **503 Service Unavailable:** Control client not configured or Redis connection failure.
- **504 Gateway Timeout:** RPC call exceeded `READ_TIMEOUT_S` (10s) or `WRITE_TIMEOUT_S` (30s).

Sources: [dashboard/facade.py:15-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/facade.py#L15-L25), [dashboard/tests/test_facade.py:45-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/tests/test_facade.py#L45-L55), [dashboard/control_client.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/control_client.py)

---

## Related Chapters

- [Redis Control Channel & Streams](./08-redis-control-channel.md)
