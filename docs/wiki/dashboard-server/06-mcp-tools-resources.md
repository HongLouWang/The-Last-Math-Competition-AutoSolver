---
title: "MCP Tools & Resources"
outline: deep
---

# MCP Tools & Resources

<details>
<summary>Relevant Source Files</summary>

- [`dashboard/mcp/tools.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py)
- [`dashboard/mcp/resources.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/resources.py)

</details>

The Model Context Protocol (MCP) implementation in the `tlmc-dashboard-server` provides a stateless, Streamable HTTP interface that allows external AI clients (such as Claude Code, Cursor, or Antigravity) to monitor and operate the AutoSolver pipeline. It exposes a comprehensive catalog of 77 flat tools and various read-only resources via JSON-RPC 2.0, enabling deep integration without requiring local wrappers or additional open ports.

Sources: [README.md:80-85](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L80-L85), [dashboard/mcp/views.py:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/views.py#L1-L10)

## Architecture and Data Flow

The MCP server is embedded within the Django application and operates at the `/mcp` endpoint. It is designed to be multi-worker compatible and stateless, making it suitable for deployment behind reverse proxies like Apache.

### Request Lifecycle

When a client sends a `POST` request to the MCP endpoint, the server authenticates the request using either a session token or a static access key. The request is then dispatched to the appropriate handler based on the JSON-RPC method (e.g., `tools/call`, `resources/read`).

```mermaid
graph TD
    A[AI Client] -- POST /mcp --> B[MCP View]
    B -- Authenticate --> C{Auth Context}
    C -- Valid --> D[Method Dispatcher]
    C -- Invalid --> E[401 Unauthorized]
    D -- tools/call --> F[Tool Handler]
    D -- resources/read --> G[Resource Handler]
    F -- RPC --> H[Redis Control Channel]
    G -- RPC --> H
    H -- Result --> B
    B -- JSON-RPC Response --> A
```

Sources: [dashboard/mcp/views.py:40-70](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/views.py#L40-L70), [README.md:87-95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L87-L95)

### Authentication Modes

The system supports "Dual Bearer Authentication":
1.  **Session Token:** A 30-day sliding token obtained via browser login.
2.  **Access Key:** A static secret key protected by rate limiting and a process-local SHA-256 cache.

Sources: [README.md:92-96](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L92-L96), [dashboard/mcp/auth.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/auth.py)

## MCP Tools

The server exposes **77 flat tools**, categorized into 37 read-only and 40 write operations. These tools provide 1:1 coverage of the 70 facade RPC actions defined in the system, plus additional dashboard-local utilities.

### Tool Categories

| Category | Count | Description |
| :--- | :--- | :--- |
| **Read Tools** | 37 | Querying status, problems, tasks, artifacts, and audit logs. |
| **Write Tools** | 40 | Modifying configuration, managing GitHub accounts, and controlling the pipeline. |
| **Local Tools** | 7 | Dashboard-local handlers (`dashboard_healthz`, `artifacts_read_pdf`, `audit_logs_list`, `auth_me`, `auth_sessions_list`, `auth_session_revoke`, `auth_sessions_revoke_others`), complementing the 70 1:1 RPC tools. |

Sources: [dashboard/mcp/tools.py:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1-L10), [dashboard/tests/test_mcp_tools.py:72-85](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/tests/test_mcp_tools.py#L72-L85)

### Tool Execution Flow

Sequence diagram illustrating a tool call that interacts with the Redis control channel:

```mermaid
sequenceDiagram
    participant C as AI Client
    participant V as MCP View
    participant T as Tool Registry
    participant R as Redis Control

    autonumber
    C->>+V: POST /mcp (tools/call)
    V->>V: Authenticate Request
    V->>+T: call_tool(name, args)
    T->>T: Validate JSON Schema
    alt Local Handler
        T->>T: Execute _handle_*
    else RPC Action
        T->>+R: client.call(rpc_action, args)
        R-->>T: RPC Result
        deactivate T
    end
    T->>T: Audit Log (if write)
    T-->>V: Result Data
    deactivate V
    V-->>C: 200 OK (JSON-RPC Result)
```

Sources: [dashboard/mcp/tools.py:1292-1324](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1292-L1324), [dashboard/mcp/views.py:40-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/views.py#L40-L60)

### Key Tool Definitions

Tools are defined using `McpToolSpec`, which includes strict JSON Schema validation for inputs and annotations for client hints (e.g., `readOnlyHint`, `destructiveHint`).

```python
McpToolSpec(
    name="problems_list",
    description="List competition conjectures with status, triage score, and keyword filtering.",
    kind="read",
    rpc_action="problems.list",
    input_schema=obj_schema(
        {
            "local_status": str_prop(description="Filter by local_status", nullable=True),
            "q": str_prop(description="Substring query on problem ID or statement", nullable=True),
            "limit": int_prop(description="Page size (1..200, default 50)", minimum=1, maximum=200),
        }
    ),
    annotations=_ann_read(),
)
```
Sources: [dashboard/mcp/tools.py:300-326](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L300-L326), [dashboard/mcp/schemas.py:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/schemas.py#L1-L20)

## MCP Resources

Resources provide a way to expose data via URI templates (`tlmc://*`). Unlike tools, resources are primarily read-only and represent specific entities or system states.

### Static Resources and Templates

The server provides several static URIs and dynamic templates for accessing system data.

| URI / Template | Description | MIME Type |
| :--- | :--- | :--- |
| `tlmc://status` | Pipeline Status Overview | `application/json` |
| `tlmc://config` | Active Static Configuration | `application/json` |
| `tlmc://problems/{id}` | Conjecture Details & History | `application/json` |
| `tlmc://tasks/{id}` | Task State & Rounds | `application/json` |
| `tlmc://tasks/{task_id}/report.pdf` | Compiled Task LaTeX Report | `application/pdf` |

Sources: [dashboard/mcp/resources.py:18-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/resources.py#L18-L50), [dashboard/tests/test_mcp_resources.py:45-65](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/tests/test_mcp_resources.py#L45-L65)

### Resource Resolution Logic

Resources are resolved by matching the requested URI against a set of regular expressions. If a match is found, the server either executes a specific RPC action or performs a local assembly (such as PDF generation).

Sources: [dashboard/mcp/resources.py:55-80](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/resources.py#L55-L80)

## Audit Logging and Security

Every write operation performed via MCP is recorded in the `AuditLog`. The system automatically redacts sensitive fields such as `api_key`, `token`, and `oauth_token` before saving the log entry.

- **Method:** Logged as `MCP`.
- **Path:** Logged as `/mcp/<tool_name>`.
- **Redaction:** Recursive secret stripping is applied to the request body.

Sources: [README.md:100-103](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L100-L103), [dashboard/mcp/tools.py:1318-1324](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1318-L1324)

## Summary

The MCP implementation serves as a bridge between the `tlmc` backend and modern AI development tools. By leveraging a stateless HTTP design and strict schema validation, it provides a secure and robust interface for both monitoring (via Resources) and active management (via Tools) of the AutoSolver pipeline. All operations are fully audited and integrated into the existing Redis-based control architecture.

---

## Related Chapters

- [Streamable HTTP MCP Server](./04-mcp-server-architecture.md)
