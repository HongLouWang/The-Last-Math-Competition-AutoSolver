---
title: "Backend System Design"
outline: deep
---

# Backend System Design

<details>
<summary>Relevant Source Files</summary>

- [`config/settings.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/config/settings.py)
- [`config/asgi.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/config/asgi.py)
- [`dashboard/backends.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/backends.py)

</details>

The TLMC AutoSolver Dashboard Server is a Django-based ASGI application designed to provide a monitoring and control interface for the TLMC AutoSolver pipeline. It acts as a stateless facade that bridges external clients (web browsers and AI agents) to the core solver logic via a signed Redis RPC control channel.

The backend is architected to be lightweight and read-mostly regarding its own local state (stored in SQLite), while performing complex orchestration and status retrieval from external PostgreSQL and Redis backends. It integrates a specialized Model Context Protocol (MCP) server to allow AI-native tools to interact directly with the competition pipeline.

Sources: [README.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L1-L15), [config/settings.py:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/config/settings.py#L1-L20)

## System Architecture

The system follows a hub-and-spoke architecture where the Dashboard Server serves as the central API gateway. It does not execute math solving logic directly but communicates with "control" workers via Redis Streams.

### Component Overview

```mermaid
graph TD
    Client["External Client<br/>Browser/MCP"]
    Server["Dashboard Server<br/>Django ASGI"]
    Redis[("Redis<br/>Control Channel")]
    PG[("PostgreSQL<br/>TLMC Schema")]
    SQLite[("Local SQLite<br/>Audit/Sessions")]
    Worker["AutoSolver<br/>Control Worker"]

    Client -- "HTTP / JSON-RPC" --> Server
    Server -- RPC/HMAC --> Redis
    Redis -- Listen/Process --> Worker
    Server -- Read-Only Probes --> PG
    Server -- Read/Write --> SQLite
```

Sources: [README.md:77-103](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L77-L103), [config/settings.py:90-105](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/config/settings.py#L90-L105)

### Request Flow and Security
All incoming requests to `/api/v1/*` and `/mcp` undergo strict Bearer authentication:

1.  **Authentication:** `/api/*` is guarded by `TokenAuthMiddleware` via SHA-256 `Session.token_digest` lookup (after `POST /api/auth/login` exchanges the static access key against `ACCESS_KEY_HASH`), while `/mcp` uses `authenticate_mcp_request` to accept either a 30-day sliding Session token or the static Access Key directly.
2.  **Facade Mapping:** Requests are validated against an allow-list in `dashboard/facade.py`.
3.  **RPC Signing:** Commands are signed using `CONTROL_HMAC_KEY` before being pushed to Redis.
4.  **Audit Logging:** Write operations are recorded in the local SQLite database with sensitive fields (like API keys) redacted.

Sources: [README.md:46-83](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L46-L83), [config/settings.py:120-127](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/config/settings.py#L120-L127), [dashboard/mcp/tools.py:1-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1-L40)

## Data Connectivity and Probing

The backend maintains connectivity to two primary external data sources. These are monitored via a health check system that provides both a human-readable dashboard and a JSON endpoint.

### Backend Services

| Service | Purpose | Configuration Key |
| :--- | :--- | :--- |
| **PostgreSQL** | Read-only monitoring of the `tlmc` schema (problems, tasks). | `pg_url` |
| **Redis** | Backing for the control channel and health watermarks. | `redis_url` |
| **SQLite** | Local storage for audit logs, sessions, and login attempts. | `DJANGO_DB_PATH` |

Sources: [config/settings.py:90-105](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/config/settings.py#L90-L105), [dashboard/views.py:15-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/views.py#L15-L30), [dashboard/templates/dashboard/index.html:117-153](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/templates/dashboard/index.html#L117-L153)

### Health Monitoring Logic
The `_collect_status` function aggregates probe results from external backends to determine the system's operational state.

```mermaid
sequenceDiagram
    participant V as dashboard/views.py
    participant B as dashboard/backends.py
    participant P as PostgreSQL
    participant R as Redis

    V->>+B: probe_postgres(url)
    B->>+P: Connection & Schema Check
    P-->>B: Result
    deactivate B
    B-->>V: pg_status

    V->>+B: probe_redis(url)
    B->>+R: PING
    R-->>B: PONG
    deactivate B
    B-->>V: redis_status

    Note over V: Aggregate into payload
```

Sources: [dashboard/views.py:15-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/views.py#L15-L30), [dashboard/templates/dashboard/index.html:142-173](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/templates/dashboard/index.html#L142-L173)

## Model Context Protocol (MCP) Integration

The server implements a stateless Streamable HTTP MCP server at `/mcp`. This allows AI clients to discover and execute tools that map 1:1 to the pipeline's control actions.

### Tool Catalog
The system exposes 77 flat MCP tools categorized by their impact.

*   **Read Tools (37):** Used for listing problems, tasks, and retrieving status.
*   **Write Tools (40):** Used for destructive or state-changing actions like re-triggering tasks or updating configurations.

Sources: [dashboard/mcp/tools.py:300-326](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L300-L326), [README.md:77-103](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L77-L103)

### Resource Templates
Resources are exposed via URI templates, allowing clients to "read" specific entities as if they were files.

| URI Template | Description |
| :--- | :--- |
| `tlmc://status` | Global pipeline overview and active worker counts. |
| `tlmc://problems/{id}` | Details for a specific competition conjecture. |
| `tlmc://tasks/{id}` | Full lifecycle and round data for a task. |
| `tlmc://system/health` | Liveness of the 7 system daemons. |

Sources: [dashboard/mcp/resources.py:1-53](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/resources.py#L1-L53)

## Security and Secret Management

The backend utilizes a strict secret management policy centered around `SK/sk.json`.

### Configuration Resolution
Secrets are resolved through a hierarchy of `SK/sk.json` values and environment variable overrides.

```python
# Example from config/settings.py
SECRET_KEY = resolve_secret_key(SK, DEBUG)
ALLOWED_HOSTS = resolve_allowed_hosts(SK)
CSRF_TRUSTED_ORIGINS = resolve_csrf_trusted_origins(SK)
ACCESS_KEY_HASH = resolve_access_key_hash(SK)
CONTROL_HMAC_KEY = resolve_control_key(SK)
```
Sources: [config/settings.py:1-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/config/settings.py#L1-L50), [config/settings.py:120-127](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/config/settings.py#L120-L127)

### Redaction and Auditing
To prevent credential leakage, the system performs recursive secret redaction before saving any data to the `AuditLog`. Fields such as `api_key`, `token`, and `oauth_token` are automatically stripped from the request bodies in both the standard API and MCP tool handlers.

Sources: [README.md:77-103](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L77-L103), [dashboard/mcp/tools.py:117-151](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L117-L151)

## Summary

The Backend System Design of the TLMC AutoSolver Dashboard Server emphasizes a secure, stateless gateway approach. By offloading heavy lifting to Redis-based control workers and maintaining read-only relationships with the primary competition database, the server ensures high availability and security. The inclusion of a native MCP server further extends the system's utility into AI-driven operational workflows.

Sources: [README.md:1-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L1-L60), [dashboard/views.py:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/views.py#L1-L15)

---

## Related Chapters

- [Redis Control Channel & Streams](./08-redis-control-channel.md)
