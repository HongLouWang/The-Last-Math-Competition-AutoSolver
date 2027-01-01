---
title: "Streamable HTTP MCP Server"
outline: deep
---

# Streamable HTTP MCP Server

<details>
<summary>Relevant Source Files</summary>

- [`dashboard/mcp/views.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/views.py)
- [`dashboard/mcp/auth.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/auth.py)
- [`dashboard/mcp/schemas.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/schemas.py)

</details>

The `tlmc-dashboard-server` embeds a zero-dependency, stateless **Streamable HTTP Model Context Protocol (MCP)** server. This module allows external AI clients—such as Claude Code, Cursor, or Antigravity—to monitor and operate the `tlmc` AutoSolver pipeline directly over JSON-RPC 2.0. By utilizing a stateless HTTP transport, the server avoids the complexity of long-lived SSE (Server-Sent Events) or sticky sessions, making it highly compatible with multi-worker Uvicorn deployments behind reverse proxies like Apache.

Sources: [README.md:81-85](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L81-L85), [dashboard/mcp/views.py:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/views.py#L1-L20)

## Architecture and Transport

The MCP implementation is designed to be "Streamable HTTP," meaning every request is self-contained. The server listens at the `/mcp` and `/mcp/` endpoints and strictly supports `POST` for JSON-RPC 2.0 interactions and `OPTIONS` for CORS preflight.

### Request Flow

The following diagram illustrates the lifecycle of an MCP request from an external client through the Dashboard Server to the underlying Redis control channel.

```mermaid
graph TD
    Client[AI Client]
    Endpoint["POST /mcp"]
    Auth[Auth Middleware]
    Dispatcher[RPC Dispatcher]
    Local[Local Handlers]
    Redis[Redis RPC Channel]
    Audit[Audit Logger]

    Client -- "JSON-RPC 2.0" --> Endpoint
    Endpoint --> Auth
    Auth -- "Valid Token" --> Dispatcher
    Dispatcher -- "Local Tool" --> Local
    Dispatcher -- "Facade Tool" --> Redis
    Local -- "Write Action" --> Audit
    Redis -- "Write Action" --> Audit
    Audit -- "Redacted" --> Response[JSON Response]
```
Sources: [dashboard/mcp/views.py:145-175](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/views.py#L145-L175), [dashboard/mcp/tools.py:1290-1305](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1290-L1305), [README.md:86-90](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L86-L90)

### Protocol Negotiation
During the `initialize` phase, the server negotiates the protocol version with the client. It supports versions `2025-06-18`, `2025-03-26`, and `2024-11-05`, defaulting to the latest.

Sources: [dashboard/mcp/views.py:20-23](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/views.py#L20-L23), [dashboard/mcp/views.py:47-57](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/views.py#L47-L57)

## Authentication and Security

The server employs a **Dual Bearer Authentication** strategy. Requests must include an `Authorization: Bearer <secret>` header.

| Auth Mode | Description | Audit Label |
| :--- | :--- | :--- |
| **Session Token** | A 30-day sliding token obtained via browser login. | `mcp:session-<id>` |
| **Access Key** | A static shared secret configured in `SK/sk.json`. | `mcp:access-key` |

### Security Features
- **Rate Limiting:** Static Access Key attempts are subject to a 5-failures/minute/IP limit.
- **Verification Cache:** A 5-minute process-local SHA-256 cache reduces hashing overhead for the Access Key.
- **Secret Redaction:** Sensitive fields like `api_key`, `oauth_token`, and `token` are automatically redacted before being written to the `AuditLog`.

Sources: [dashboard/mcp/auth.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/auth.py), [README.md:91-95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L91-L95), [README.md:101-103](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L101-L103)

## Tools and Resources

The server exposes a flat catalog of **77 MCP tools** and several read-only URI resources.

### Tool Categories
Tools are divided into read-only queries and state-changing write actions. Write actions are recorded in the system `AuditLog` with the method set to `MCP`.

| Category | Count | Examples |
| :--- | :--- | :--- |
| **Read Tools** | 37 | `problems_list`, `artifacts_read_text`, `audit_logs_list` |
| **Write Tools** | 40 | `submissions_approve`, `routing_import`, `github_update` |

Sources: [dashboard/mcp/tools.py:1-80](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1-L80), [dashboard/mcp/tools.py:1213-1242](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1213-L1242), [README.md:101-103](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L101-L103)

### URI Resources (`tlmc://*`)
Resources provide a way for AI clients to fetch structured data using standard URIs.

```mermaid
graph TD
    Resource[MCP Resource]
    Static[Static Resources]
    Templates[URI Templates]

    Resource --> Static
    Resource --> Templates

    Static --> S1["tlmc://status"]
    Static --> S2["tlmc://system/health"]
    
    Templates --> T1["tlmc://problems/{id}"]
    Templates --> T2["tlmc://tasks/{id}"]
    Templates --> T3["tlmc://tasks/{task_id}/report.pdf"]
```
Sources: [dashboard/mcp/resources.py:15-53](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/resources.py#L15-L53)

## Data Validation and Schemas

All tool inputs are strictly validated using JSON Schema. The `dashboard.mcp.schemas` module provides helper functions to define these schemas, ensuring that the AI client provides the correct data types and constraints before any logic is executed.

### Example: `problems_list` Schema
```json
{
  "type": "object",
  "properties": {
    "q": { "type": "string", "description": "Substring query" },
    "limit": { "type": "integer", "minimum": 1, "maximum": 200 },
    "offset": { "type": "integer", "minimum": 0 }
  }
}
```
Sources: [dashboard/mcp/tools.py:307-326](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L307-L326), [dashboard/mcp/schemas.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/schemas.py)

## Implementation Details

### Dispatching Logic
The `mcp_endpoint` view handles the raw HTTP request, while `_dispatch_method` routes the JSON-RPC call to the appropriate handler.

```mermaid
sequenceDiagram
    participant C as Client
    participant V as Views.py
    participant T as Tools.py
    participant F as Facade.py
    participant R as Redis

    C->>+V: POST /mcp (call_tool)
    V->>+T: call_tool(name, args)
    alt is local_handler
        T->>T: Execute local logic
    else is rpc_action
        T->>+F: get_control_client()
        F->>+R: Redis XADD (RPC Request)
        R-->>F: Redis BLPOP (RPC Response)
        deactivate F
        F-->>T: Result Data
        deactivate T
    end
    T-->>V: MCP Result
    deactivate V
    V-->>C: 200 OK (JSON-RPC Response)
```
Sources: [dashboard/mcp/views.py:60-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/views.py#L60-L100), [dashboard/mcp/tools.py:1290-1315](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1290-L1315)

### Error Handling
The server maps protocol and domain errors to JSON-RPC 2.0 responses:
- `-32700`: Parse error (malformed JSON body).
- `-32600`: Invalid Request (non-2.0 JSON-RPC envelope or batch violation).
- `-32601`: Method not found.
- `-32602`: Invalid params (input JSON Schema validation failure).
- `-32000`: Domain/backend error during `resources/read` (`McpDomainError` with `data: {status, code}`); for `tools/call`, downstream RPC errors return a standard JSON-RPC result carrying `"isError": true`.

Sources: [dashboard/mcp/views.py:32-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/views.py#L32-L40), [dashboard/mcp/schemas.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/schemas.py)

## Summary
The Streamable HTTP MCP Server provides a robust, secure, and stateless interface for AI-driven orchestration of the TLMC pipeline. By bridging standard MCP tools and resources with the project's Redis-based control architecture, it enables seamless integration with modern AI development tools while maintaining strict auditability and security.

---

## Related Chapters

- [MCP Tools & Resources](./06-mcp-tools-resources.md)
