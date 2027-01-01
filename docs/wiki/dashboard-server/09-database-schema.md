---
title: "Local Database & State"
outline: deep
---

# Local Database & State

<details>
<summary>Relevant Source Files</summary>

- [`dashboard/models.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/models.py)
- [`dashboard/migrations/0001_initial.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/migrations/0001_initial.py)

</details>

The TLMC AutoSolver Dashboard Server utilizes a local state management architecture designed for high availability and low-latency monitoring. While the primary AutoSolver pipeline relies on a remote PostgreSQL database and Redis Streams for orchestration, the Dashboard Server maintains its own local SQLite database for session management and audit logging. This separation ensures that the dashboard remains functional for monitoring and administrative tasks even if the primary solver components are under heavy load or undergoing maintenance.

The local state is primarily used to track user sessions, rate-limit login attempts, and record a detailed audit trail of all administrative actions performed via the web interface or the Model Context Protocol (MCP) server.

## Architecture Overview

The Dashboard Server is a stateless Django application that interfaces with three distinct data layers:
1.  **Local SQLite:** Stores persistent dashboard-specific state (sessions, audit logs).
2.  **Remote PostgreSQL:** Accessed in a read-only capacity to provide status probes and event monitoring for the `tlmc` schema.
3.  **Remote Redis:** Used for health checks and as a signed control channel (RPC) to send commands to the solver pipeline.

### Data Flow Diagram

The following diagram illustrates how the Dashboard Server interacts with its local and remote state providers.

```mermaid
graph TD
    User["User / MCP Client"]
    Dash[Dashboard Server]
    subgraph LocalState [Local State]
        SQLite[(SQLite DB)]
    end
    subgraph RemoteState [Remote State]
        PG[(PostgreSQL tlmc)]
        Redis[(Redis Streams)]
    end

    User -- "Auth / Actions" --> Dash
    Dash -- "Sessions / Audit" --> SQLite
    Dash -- "Read-only Probes" --> PG
    Dash -- "RPC Commands" --> Redis
```
Sources: [README.md:77-103](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L77-L103), [config/settings.py:88-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/config/settings.py#L88-L100)

## Local SQLite Schema

The local database is managed by Django and defaults to a file located at `var/db.sqlite3`. It contains models essential for the dashboard's operation and security.

### Core Models

| Model | Description | Key Fields |
| :--- | :--- | :--- |
| `Session` | Tracks active 30-day sliding browser/API sessions (never stores plaintext tokens). | `token_digest` (SHA-256), `created_at`, `last_seen_at`, `expires_at`, `ip`, `revoked` |
| `AuditLog` | Records all write operations, auth actions, and write MCP tool calls. | `ts`, `session` (nullable FK), `method`, `path`, `status`, `detail` (redacted JSON) |
| `LoginAttempt` | Records per-attempt outcomes for 5-failures/min/IP rate limiting. | `ip`, `ts`, `ok` |

The `AuditLog` is particularly critical as it records every "write" tool call from the MCP server, including the method, path, and a redacted version of the request details to ensure secrets like API keys are never stored in plain text.

Sources: [dashboard/models.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/models.py), [dashboard/mcp/tools.py:1213-1242](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1213-L1242), [README.md:95-103](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L95-L103)

### Audit Logging Sequence

When an MCP tool is invoked, the system follows this sequence to ensure the state is updated and the action is logged.

```mermaid
sequenceDiagram
    participant C as MCP Client
    participant M as MCP Server
    participant F as Facade / RPC
    participant DB as SQLite (AuditLog)

    C->>+M: Call Tool (e.g., pause_set)
    M->>+F: Execute RPC Action
    F-->>M: Result / Success
    deactivate M
    M->>M: Redact Secrets (api_key, etc.)
    M->>+DB: Create AuditLog Entry
    DB-->>M: Saved
    M-->>C: Tool Result
```
Sources: [dashboard/mcp/tools.py:1213-1242](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1213-L1242), [README.md:95-103](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L95-L103)

## External State Integration

The Dashboard Server acts as a gateway to the broader TLMC ecosystem. It does not write directly to the primary PostgreSQL database; instead, it uses Redis as a message bus to trigger actions in the solver.

### Connectivity Configuration

The connection strings for external state providers are resolved from the `SK/sk.json` file or environment variables.

| Variable | Source | Purpose |
| :--- | :--- | :--- |
| `TLMC_PG_URL` | `pg_url` | Optional read-only connectivity & `tlmc` schema probe for `/`, `/healthz`, and `dashboard_healthz` (event listing uses Redis RPC). |
| `TLMC_REDIS_URL` | `redis_url` | Connectivity check and RPC control channel (`tlmc:ctl:*`). |
| `CONTROL_HMAC_KEY` | `control_hmac_key` | 64-hex key used to sign Redis RPC messages. |

Sources: [config/settings.py:98-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/config/settings.py#L98-L100), [config/settings.py:123-125](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/config/settings.py#L123-L125), [README.md:15-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L15-L30)

### Health Monitoring

The dashboard provides a visual status of these connections on the index page and via the `/healthz` endpoint.

```mermaid
graph TD
    Health[Health Check]
    PG_Check{"PG Configured?"}
    Redis_Check{"Redis Configured?"}
    
    Health --> PG_Check
    PG_Check -- Yes --> PG_Conn["Attempt PING / Schema Check"]
    PG_Check -- No --> PG_Warn["Status: NOT CONFIGURED"]
    
    Health --> Redis_Check
    Redis_Check -- Yes --> Redis_Conn[Attempt PING]
    Redis_Check -- No --> Redis_Warn["Status: NOT CONFIGURED"]

    PG_Conn --> PG_Res[Update UI Badge]
    Redis_Conn --> Redis_Res[Update UI Badge]
```
Sources: [dashboard/templates/dashboard/index.html:117-173](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/templates/dashboard/index.html#L117-L173), [dashboard/mcp/tools.py:289-298](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L289-L298)

## State Persistence in Docker

In containerized deployments, the local state is persisted using Docker volumes to ensure that audit logs and sessions survive container restarts.

```yaml
services:
  dashboard:
    environment:
      DJANGO_DB_PATH: /app/var/db.sqlite3
    volumes:
      - dashboard_var:/app/var
volumes:
  dashboard_var:
```
Sources: [compose.yaml:1-41](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/compose.yaml#L1-L41), [deploy/docker/compose.host.yaml:1-33](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/deploy/docker/compose.host.yaml#L1-L33)

## Summary

The local database and state management in the TLMC Dashboard Server are designed for administrative integrity and observability. By using a local SQLite database for metadata (sessions and audits) and a signed Redis channel for operational commands, the system maintains a clean separation between the monitoring dashboard and the high-performance math-solving pipeline. This architecture ensures that all administrative actions are traceable via the `AuditLog` while keeping the dashboard itself lightweight and stateless regarding the core competition data.

---

## Related Chapters

- [Audit Logging & Redaction](./07-audit-logging.md)
