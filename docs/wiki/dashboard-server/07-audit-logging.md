---
title: "Audit Logging & Redaction"
outline: deep
---

# Audit Logging & Redaction

<details>
<summary>Relevant Source Files</summary>

- [`dashboard/views_audit.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/views_audit.py)
- [`dashboard/models.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/models.py)

</details>

The Audit Logging & Redaction system in the TLMC AutoSolver Dashboard Server provides a comprehensive, secure trail of all administrative and operational actions. It captures both standard HTTP API requests and Model Context Protocol (MCP) tool executions, ensuring that sensitive credentials—such as API keys and tokens—are never stored in plain text within the logs.

This system is critical for maintaining security and accountability across the pipeline, allowing administrators to monitor system health, track configuration changes, and investigate session governance.

## Architecture and Data Flow

The audit system is integrated into the request-response lifecycle of the Dashboard Server. When a "write" action is performed via the API or an MCP tool, the system captures the context, parameters, and result status.

### Audit Log Data Model
The `AuditLog` model serves as the central repository for all logged events. It utilizes a Django model backed by a local SQLite database to store metadata about each action.

| Field | Type | Description |
| :--- | :--- | :--- |
| `id` | BigAutoField | Primary key for the log entry. |
| `ts` | DateTimeField | Timestamp of the event (auto-generated). |
| `session` | ForeignKey | Reference to the `Session` that performed the action. |
| `method` | CharField | The protocol or method used (e.g., "MCP", "POST", "PUT"). |
| `path` | CharField | The endpoint or tool name (e.g., `/mcp/config_patch`). |
| `status` | IntegerField | The resulting status code (e.g., 200, 401, 409). |
| `detail` | JSONField | Structured data containing parameters and results (redacted). |

Sources: [dashboard/models.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/models.py), [dashboard/mcp/tools.py:1325-1331](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1325-L1331)

### Execution Flow
The following diagram illustrates how a tool call is processed, audited, and redacted before being committed to the database.

```mermaid
graph TD
    A[Client Request] --> B{"Tool Kind?"}
    B -- "read" --> C[Execute Handler]
    B -- "write" --> D[Validate Arguments]
    D --> F[Execute Action]
    F --> G[Capture Status]
    G --> H["Build Audit Detail & Redact Secrets"]
    H --> I[Create AuditLog Entry]
    I --> J[Return Response]
    C --> J
```
Sources: [dashboard/mcp/tools.py:1314-1331](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1314-L1331), [README.md:77-83](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L77-L83)

## Secret Redaction Mechanism

To prevent the accidental exposure of sensitive information, the system employs a redaction layer. This layer identifies specific keys known to contain credentials and ensures their values are masked or removed before the `detail` JSON field is saved to the `AuditLog`.

### Redacted Fields
The system automatically redacts 10 case-insensitive secret keys (`_REDACTED_BODY_KEYS` in `dashboard/facade.py`) across all facade RPC actions and MCP tools:
*   `api_key` and `zai_api_key`
*   `coding_plan_key` and `monitor_api_key`
*   `oauth_token` and `token` (e.g., GitHub Personal Access Tokens)
*   `password`, `secret`, `text`, and `code` (interactive OAuth callback inputs)
*   Additionally, `config.patch` (`config_patch`) logs only the patched top-level key names (`keys`), `confirm`, and a 300-character truncated `reason`.

Sources: [README.md:77-83](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L77-L83), [dashboard/mcp/tools.py:790-793](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L790-L793)

### Redaction Implementation in MCP
In the MCP tool execution flow, arguments are cleaned using `build_audit_detail` before being logged. This ensures that even if a tool like `github_create` or `accounts_update` is called with a plain-text token, the log only contains a redacted placeholder.

```python
if spec.kind == "write":
    detail = build_audit_detail(audit_action_name, clean_args, auth_mode=auth.mode)
    AuditLog.objects.create(
        session=auth.session,
        method="MCP",
        path=f"/mcp/{spec.name}",
        status=status,
        detail=detail,
    )
```
Sources: [dashboard/mcp/tools.py:1321-1331](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1321-L1331), [dashboard/facade.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/facade.py)

## MCP Tool Auditing

The Dashboard Server exposes 77 MCP tools, of which 40 are "write" operations that trigger audit logging. The auditing logic is embedded within the `call_tool` function, ensuring consistent behavior across all tools.

### Sequence of an Audited MCP Call
The sequence below shows the interaction between the MCP handler and the AuditLog system.

```mermaid
sequenceDiagram
    participant Client
    participant MCP as MCP Server
    participant Facade as Facade/Handler
    participant DB as AuditLog DB

    autonumber
    Client->>+MCP: call_tool(name, args)
    MCP->>MCP: validate_arguments(args)
    MCP->>+Facade: execute(args)
    Facade-->>MCP: result (data/status)
    deactivate MCP
    opt if kind == "write"
        MCP->>MCP: build_audit_detail(args)
        Note right of MCP: Redacts api_key, token, etc.
        MCP->>DB: AuditLog.objects.create(...)
    end
    MCP-->>Client: JSON-RPC Response
```
Sources: [dashboard/mcp/tools.py:1314-1351](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1314-L1351), [dashboard/mcp/schemas.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/schemas.py)

## Querying Audit Logs

Audit logs can be queried through the Dashboard API or via the `audit_logs_list` MCP tool. This allows for real-time monitoring of administrative activity.

### `audit_logs_list` Parameters
The tool supports several filters to narrow down the audit trail:

| Parameter | Type | Description |
| :--- | :--- | :--- |
| `limit` | integer | Page size (1..200, default 50). |
| `offset` | integer | Row offset for pagination. |
| `method` | string | Filter by protocol (e.g., 'MCP', 'POST'). |
| `status` | integer | Filter by HTTP status code (e.g., 200, 409). |
| `session_id`| integer | Filter by a specific Dashboard Session ID. |
| `q` | string | Substring search over path and JSON detail. |

Sources: [dashboard/mcp/tools.py:1213-1235](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1213-L1235), [dashboard/mcp/tools.py:127-147](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L127-L147)

### Implementation Detail: JSON Search
The system uses Django's `Cast` function to perform substring searches within the `detail` JSON field, allowing users to find logs related to specific task IDs or configuration keys.

```python
if q:
    qs = qs.annotate(detail_text=Cast("detail", output_field=TextField())).filter(
        Q(path__icontains=q) | Q(detail_text__icontains=q)
    )
```
Sources: [dashboard/mcp/tools.py:143-147](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L143-L147)

## Summary

The Audit Logging & Redaction system provides a secure and transparent record of all state-changing operations within the TLMC Dashboard. By combining automated secret redaction with structured JSON logging and flexible querying capabilities, the system ensures that administrators can maintain the integrity of the AutoSolver pipeline without compromising sensitive credentials.

---

## Related Chapters

- [Security & Authentication](./02-security-model.md)
