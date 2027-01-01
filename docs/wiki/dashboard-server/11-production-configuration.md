---
title: "Production Hardening"
outline: deep
---

# Production Hardening

<details>
<summary>Relevant Source Files</summary>

- [`config/settings.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/config/settings.py)
- [`README.md`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md)

</details>

Production hardening for the TLMC AutoSolver Dashboard Server focuses on securing the Django-based ASGI service, protecting sensitive credentials, and ensuring robust communication between the dashboard and the AutoSolver backend. The architecture is designed to be stateless and "facade-only," meaning the dashboard server does not have direct write access to the primary PostgreSQL database, instead delegating actions through a secured Redis control channel.

The hardening strategy encompasses secret management via `SK/sk.json`, strict JSON-RPC 2.0 validation for MCP tools, automated CI/CD security scanning, and network-level protections such as reverse proxying and CORS origin enforcement.

## Secret Management and Environment Security

The system utilizes a centralized secret configuration file, `SK/sk.json`, which is excluded from version control. This file stores critical cryptographic keys and connection strings required for production operations.

### Key Security Parameters

| Parameter | Source | Description |
| :--- | :--- | :--- |
| `Django_Secret_Key` | `SK/sk.json` | Cryptographic signing key for Django sessions and CSRF protection. |
| `access_key_hash` | `SK/sk.json` | Scrypt hash of the shared access key used for initial authentication. |
| `control_hmac_key` | `SK/sk.json` | 64-hex shared key used to sign Redis RPC actions sent to the AutoSolver. |
| `redis_url` | `SK/sk.json` | Connection string for the Redis control channel (recommended with ACLs). |

Sources: [README.md:15-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L15-L30), [config/settings.py:124-126](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/config/settings.py#L124-L126)

### Credential Redaction
To prevent accidental exposure of secrets in logs, the system implements automatic redaction for sensitive fields. Before any `AuditLog` entry is persisted, fields such as `api_key`, `token`, `oauth_token`, and `coding_plan_key` are recursively stripped from the request body.

Sources: [README.md:77-83](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L77-L83), [dashboard/mcp/tools.py:1088-1095](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1088-L1095)

## Network and Middleware Security

The dashboard server is hardened against common web vulnerabilities through Django middleware and specific deployment configurations.

### Security Headers and CORS
The production configuration enforces several security headers to mitigate cross-site scripting (XSS) and clickjacking:
*   **X-Frame-Options**: Set to `DENY` to prevent the dashboard from being embedded in frames.
*   **SECURE_CONTENT_TYPE_NOSNIFF**: Enabled to prevent browsers from MIME-sniffing responses.
*   **CORS_ALLOWED_ORIGINS**: A strict allow-list of frontend origins; the use of wildcards (`*`) is explicitly prohibited in production.

Sources: [config/settings.py:118-127](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/config/settings.py#L118-L127), [README.zh-CN.md:71-75](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L71-L75)

### Deployment Architecture
The recommended production deployment utilizes a multi-layered approach:

```mermaid
graph TD
    User(["External User/AI Client"])
    Proxy["Apache Reverse Proxy<br/>Port 8080"]
    Uvicorn["Uvicorn ASGI Workers<br/>127.0.0.1:8011"]
    Redis[(Redis Control Channel)]
    AutoSolver[TLMC AutoSolver Backend]

    User -- HTTPS --> Proxy
    Proxy -- HTTP --> Uvicorn
    Uvicorn -- Signed RPC --> Redis
    Redis -- Process --> AutoSolver
```

Sources: [README.md:46-65](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L46-L65), [README.zh-CN.md:80-85](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L80-L85)

## MCP Server Hardening

The Model Context Protocol (MCP) server embedded at `/mcp` provides a stateless interface for AI clients. It implements several hardening measures to ensure that administrative tools are not abused.

### Authentication and Rate Limiting
Access to the MCP server requires a Bearer token. The server supports two modes:
1.  **Session Tokens**: 30-day sliding tokens derived from a successful login.
2.  **Static Access Keys**: Protected by a `LoginAttempt` rate limit of 5 failed attempts per minute per IP.

Sources: [README.md:90-98](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L90-L98), [config/settings.py:127](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/config/settings.py#L127)

### Tool Annotations and Validation
Every MCP tool is defined with strict `annotations` that hint at its behavior (read-only, destructive, or idempotent). This allows clients to implement safety checks before execution.

```python
def _ann_write(*, destructive: bool = False, idempotent: bool = False, open_world: bool = False) -> dict[str, bool]:
    return {
        "readOnlyHint": False,
        "destructiveHint": destructive,
        "idempotentHint": idempotent,
        "openWorldHint": open_world,
    }
```
Sources: [dashboard/mcp/tools.py:77-85](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L77-L85), [dashboard/mcp/tools.py:300-305](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L300-L305)

### Schema Enforcement
All tool inputs are validated against JSON Schemas using strict types. For example, the `github_create` tool enforces minimum and maximum lengths for tokens and repository identifiers to prevent buffer-related issues or injection.

Sources: [dashboard/mcp/tools.py:1088-1110](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1088-L1110), [dashboard/mcp/tools.py:310-320](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L310-L320)

## Continuous Integration and Security Scanning

The project employs automated security checks within its CI/CD pipeline to identify vulnerabilities before code is merged.

### CI Workflow Components

| Job | Tool | Purpose |
| :--- | :--- | :--- |
| **Linting** | Ruff | Enforces code quality and identifies potential logic errors. |
| **Secret Scanning** | Gitleaks | Scans the repository for accidentally committed credentials or private keys. |
| **Testing** | Django Test Runner | Validates schema integrity and 1:1 coverage of facade RPC actions. |
| **Build Check** | Docker Buildx | Ensures the production container builds correctly with appropriate user permissions (UID 1000). |

Sources: [.github/workflows/ci.yml:1-58](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/.github/workflows/ci.yml#L1-L58), [dashboard/tests/test_mcp_tools.py:68-85](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/tests/test_mcp_tools.py#L68-L85)

### Sequence: Secure Tool Execution
The following diagram illustrates the security checks performed when an MCP tool is called:

```mermaid
sequenceDiagram
    participant C as AI Client
    participant M as MCP Middleware
    participant V as Schema Validator
    participant F as Facade
    participant A as Audit Logger

    C->>+M: POST /mcp (Tool Call + Bearer)
    M->>M: Verify Bearer Token
    alt Unauthorized
        M-->>C: 401 Unauthorized
    end
    M->>+V: Validate Input Schema
    alt Invalid Params
        V-->>M: InvalidParamsError
        deactivate M
        M-->>C: JSON-RPC Error
    end
    V->>+F: Map to RPC Action
    F->>+A: Log Request (Redacted)
    A-->>F: Log Persisted
    deactivate F
    F-->>M: RPC Result
    M-->>C: JSON-RPC Response
```

Sources: [dashboard/mcp/tools.py:1-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1-L40), [dashboard/tests/test_mcp_tools.py:87-105](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/tests/test_mcp_tools.py#L87-L105), [README.md:103](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L103)

## Summary
Production hardening in the TLMC Dashboard Server is achieved by maintaining a stateless architecture where the web tier is isolated from the core logic. By enforcing strict schema validation, automatic secret redaction, and multi-factor authentication (via session or access keys), the system ensures that the 77 available MCP tools can be safely used by external AI agents to monitor and manage the AutoSolver pipeline.

---

## Related Chapters

- [Docker & Compose Deployment](./10-docker-deployment.md)
