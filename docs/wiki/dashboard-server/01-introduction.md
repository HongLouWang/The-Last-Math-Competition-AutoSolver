---
title: "Introduction to TLMC Dashboard"
outline: deep
---

# Introduction to TLMC Dashboard

<details>
<summary>Relevant Source Files</summary>

- [`README.md`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md)
- [`dashboard/views.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/views.py)

</details>

The TLMC AutoSolver Dashboard Server is a Django-based ASGI service designed to provide a monitoring and operational interface for the [TLMC AutoSolver](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver) pipeline. It serves as a centralized hub for tracking competition conjectures, task lifecycles, and system health without requiring direct write access to the primary PostgreSQL database or exposing the internal solver HTTP ports.

The dashboard operates as a stateless backend that communicates with the core solver via a signed Redis RPC control channel. It exposes functionality through a standard web interface, a RESTful API (`/api/v1/*`), and a built-in Model Context Protocol (MCP) server for integration with AI clients like Claude Code or Cursor.

Sources: [README.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L1-L15), [dashboard/views.py:7-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/views.py#L7-L15)

## System Architecture

The dashboard architecture is designed for security and scalability, utilizing a "facade" pattern where all significant actions are offloaded to the solver via Redis.

### Component Overview

```mermaid
graph TD
    User(["Web Browser / AI Client"])
    Dashboard["Dashboard Server<br/>Django ASGI"]
    Redis[("Redis Streams<br/>Control Channel")]
    Postgres[("PostgreSQL<br/>Read-Only")]
    Solver["TLMC AutoSolver<br/>Run Control"]

    User -- HTTP/JSON-RPC --> Dashboard
    Dashboard -- Signed RPC --> Redis
    Dashboard -- Probe --> Postgres
    Redis -- Process --> Solver
    Solver -- Update --> Postgres
```

The Dashboard Server acts as a gateway. It performs read-only probes against PostgreSQL for health monitoring but relies on Redis Streams (`tlmc:ctl:*`) to execute commands. This ensures that the dashboard remains decoupled from the heavy processing logic of the AutoSolver.

Sources: [README.md:77-83](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L77-L83), [dashboard/facade.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/facade.py), [compose.yaml:1-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/compose.yaml#L1-L25)

### Backend Connectivity
The system monitors two primary backend dependencies:
1.  **PostgreSQL:** Used for read-only status checks and data retrieval for specific resources.
2.  **Redis:** Essential for the control channel and real-time status updates.

Sources: [dashboard/views.py:18-28](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/views.py#L18-L28), [dashboard/backends.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/backends.py)

## Core Features and Interfaces

### Web Dashboard
The landing page provides a high-level overview of service health and connectivity. It displays the status of the Django ASGI service, PostgreSQL connectivity, and Redis availability using a color-coded badge system.

Sources: [dashboard/templates/dashboard/index.html:100-130](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/templates/dashboard/index.html#L100-L130), [dashboard/views.py:48-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/views.py#L48-L50)

### API and Facade Layer
The dashboard exposes 70 facade routes under `/api/v1/*`. These routes are mapped through an allow-list in `dashboard/facade.py` to signed Redis RPC actions.

| Category | Description |
| :--- | :--- |
| **Status & Stats** | Global pipeline status, problem/task counts, and active worker monitoring. |
| **Problem Management** | Triage scores, history, and statement details for conjectures. |
| **Task Lifecycle** | Tracking rounds, deterministic checks, and PR status. |
| **Infrastructure** | Managed inference quotas, spend pools, and system daemon health. |
| **Audit Logging** | Recording of all write actions with automatic secret redaction. |

Sources: [README.md:95-103](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L95-L103), [dashboard/facade.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/facade.py), [dashboard/mcp/tools.py:300-326](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L300-L326)

## Model Context Protocol (MCP) Server

The dashboard embeds a stateless Streamable HTTP MCP server at `/mcp/`. This allows external AI tools to operate the `tlmc` pipeline directly using JSON-RPC 2.0.

### MCP Sequence Flow

```mermaid
sequenceDiagram
    participant C as AI Client (Cursor/Claude)
    participant D as Dashboard MCP
    participant R as Redis (Control)
    participant S as AutoSolver

    autonumber
    C->>+D: POST /mcp (Tool Call: problems_list)
    Note over D: Validate Bearer Token
    D->>+R: XADD tlmc:ctl:req (Signed Request)
    R->>+S: Process Request
    S-->>R: LPUSH tlmc:ctl:rep:{id}
    deactivate R
    R-->>D: BLPOP tlmc:ctl:rep:{id}
    deactivate D
    D-->>C: 200 OK (JSON Result)
```

Sources: [README.md:85-95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L85-L95), [dashboard/mcp/tools.py:1-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1-L40)

### Tools and Resources
The MCP implementation provides a flat catalog of 77 tools (37 read, 40 write) and several URI-based resources.

*   **Tools:** Includes `problems_list`, `artifacts_read_pdf`, and `audit_logs_list`.
*   **Resources:** Accessible via `tlmc://` schemes, such as `tlmc://status`, `tlmc://config`, and `tlmc://tasks/{id}`.

Sources: [dashboard/mcp/tools.py:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1-L20), [dashboard/mcp/resources.py:15-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/resources.py#L15-L45)

## Security and Configuration

### Secret Management (`SK/sk.json`)
All sensitive configuration is stored in `SK/sk.json` or provided via environment variables. The dashboard requires a `control_hmac_key` to sign requests sent to Redis, ensuring only authorized dashboard instances can command the solver.

Sources: [config/settings.py:15-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/config/settings.py#L15-L40), [README.md:20-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L20-L40)

### Authentication
The dashboard supports dual-mode authentication:
1.  **Session Tokens:** 30-day sliding tokens obtained via login.
2.  **Access Keys:** Static keys used primarily for MCP client configuration.

Sources: [README.md:88-92](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L88-L92), [dashboard/mcp/auth.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/auth.py)

## Deployment

The service is designed to run in a containerized environment, typically behind an Apache reverse proxy.

```yaml
# Example Service Definition
services:
  dashboard:
    image: tlmc-dashboard-server:local
    environment:
      DJANGO_PORT: "8011"
      DJANGO_WORKERS: "2"
      DJANGO_SK_FILE: /run/secrets/sk.json
    volumes:
      - ./SK/sk.json:/run/secrets/sk.json:ro
```

Sources: [compose.yaml:1-35](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/compose.yaml#L1-L35), [deploy/docker/compose.host.yaml:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/deploy/docker/compose.host.yaml#L1-L20)

## Summary
The TLMC Dashboard Server provides a secure, stateless interface for managing the AutoSolver pipeline. By leveraging a facade pattern with Redis-based RPC and implementing the Model Context Protocol, it enables both human operators and AI agents to monitor and control complex mathematical competition solving tasks with high auditability and minimal infrastructure overhead.

---

## Related Chapters

- [Backend System Design](./03-backend-design.md)
