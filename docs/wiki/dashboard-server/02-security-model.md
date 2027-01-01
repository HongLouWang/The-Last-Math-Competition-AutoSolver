---
title: "Security & Authentication"
outline: deep
---

# Security & Authentication

<details>
<summary>Relevant Source Files</summary>

- [`config/secrets.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/config/secrets.py)
- [`dashboard/auth.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/auth.py)
- [`dashboard/middleware.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/middleware.py)
- [`dashboard/management/commands/set_access_key.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/management/commands/set_access_key.py)

</details>

The TLMC Dashboard Server implements a multi-layered security architecture designed to protect the AutoSolver control plane. It utilizes a zero-trust approach for sensitive operations, relying on signed Redis RPC actions rather than direct database writes. Authentication is handled through a dual-mode system supporting both sliding session tokens for browser-based access and static access keys for Model Context Protocol (MCP) clients.

All sensitive configurations, including cryptographic keys and service URLs, are externalized into a git-ignored `SK/sk.json` file or environment variables to prevent accidental exposure.

## Secret Management & Configuration

The system uses a centralized secret loading mechanism defined in `config/secrets.py`. This module ensures that critical security parameters are present before the Django application initializes.

### Key Security Parameters

| Parameter | Source (SK/sk.json) | Description |
| :--- | :--- | :--- |
| `SECRET_KEY` | `Django_Secret_Key` | Used for cryptographic signing in Django. |
| `CONTROL_HMAC_KEY` | `control_hmac_key` | 64-hex shared key for signing Redis RPC commands. |
| `ACCESS_KEY_HASH` | `access_key_hash` | Scrypt hash of the master access key. |
| `ALLOWED_HOSTS` | `allowed_hosts` | Validates the `Host` header of incoming requests. |
| `CSRF_TRUSTED_ORIGINS` | `csrf_trusted_origins` | Trusted origins for cross-site request forgery protection. |

Sources: [config/settings.py:1-88](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/config/settings.py#L1-L88), [config/secrets.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/config/secrets.py), [README.md:14-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L14-L30)

### Secret Loading Flow

The following diagram illustrates how the application resolves its security configuration during startup:

```mermaid
graph TD
    A[Start Application]
    A --> B{Check SK_FILE}
    B -- Exists --> C["Load JSON from SK/sk.json"]
    B -- Missing --> D[Use Empty Dict]
    C --> E[Resolve SECRET_KEY]
    D --> E
    E --> F{"Is DEBUG=1?"}
    F -- Yes --> G[Fallback to Dummy Key]
    F -- No --> H{"Key in SK or Env?"}
    H -- No --> I[Raise ImproperlyConfigured]
    H -- Yes --> J[Initialize Settings]
```

Sources: [config/settings.py:27-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/config/settings.py#L27-L45), [config/secrets.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/config/secrets.py)

## Authentication Mechanisms

The dashboard supports two primary authentication flows: Session-based (for the web UI) and Bearer-based (for API and MCP access).

### Scoped vs. Dual-Mode Bearer Authentication

`TokenAuthMiddleware` protects `/api/*` (excluding `/api/auth/login`) by validating **Session Tokens** exclusively against SHA-256 `token_digest` rows in the local `Session` table. In contrast, `authenticate_mcp_request` protects `/mcp` (and `/mcp/`) with dual-mode `Authorization: Bearer <token>` authentication:

1.  **Session Tokens (`/api/*` and `/mcp`):** 30-day sliding window tokens issued by `POST /api/auth/login` and verified via SHA-256 digest lookup against `Session`.
2.  **Static Access Key (`/mcp` direct Bearer & `/api/auth/login` exchange):** Verified against `ACCESS_KEY_HASH` (scrypt), accelerated on `/mcp` by a 5-minute process-local SHA-256 verification cache and guarded by a 5-failures/minute/IP rate limit.

Sources: [dashboard/middleware.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/middleware.py), [dashboard/mcp/auth.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/auth.py), [README.md:86-95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L86-L95)

### Authentication Sequence

```mermaid
sequenceDiagram
    participant C as Client
    participant M as MCP Auth (dashboard/mcp/auth.py)
    participant D as Database
    participant K as Key Cache

    C->>+M: Request + Bearer Token
    M->>M: Extract Token
    alt Is Session Token?
        M->>+D: Query Session Model
        D-->>M: Valid/Invalid
        deactivate M
    else Is Static Access Key?
        M->>+K: Check SHA-256 Cache
        K-->>M: Hit/Miss
        opt Cache Miss
            M->>M: Compute Scrypt Hash
            M->>K: Update Cache
        end
    end
    M-->>C: 200 OK / 401 Unauthorized
```

Sources: [dashboard/mcp/auth.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/auth.py), [dashboard/middleware.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/middleware.py)

## Request Auditing & Redaction

Security is enforced not only at the perimeter but also through rigorous auditing of all "write" operations.

### Audit Logging

Every MCP tool call and Facade RPC action that modifies state is recorded in the `AuditLog` model. This includes the actor (e.g., `mcp:access-key` or `session-<id>`), the path, and the request details.

### Recursive Secret Redaction

To prevent sensitive information from leaking into logs, the system performs recursive redaction on request bodies. Fields such as `api_key`, `token`, `oauth_token`, and `monitor_api_key` are automatically replaced with `[REDACTED]`.

Sources: [dashboard/facade.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/facade.py), [dashboard/models.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/models.py), [README.md:100-103](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L100-L103)

## Control Plane Security (Redis RPC)

The dashboard does not write directly to the primary PostgreSQL database. Instead, it acts as a gateway that sends signed commands to a Redis Streams control channel.

### Signed RPC Architecture

```mermaid
graph TD
    A["Dashboard API/MCP"]
    A --> B[Validate JSON Schema]
    B --> C[Build RPC Body]
    C --> D[Sign with CONTROL_HMAC_KEY]
    D --> E[XADD to Redis Stream]
    E --> F[TLMC Run Control Worker]
    F --> G[Verify Signature]
    G --> H[Execute Action]
```

Sources: [dashboard/facade.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/facade.py), [README.md:96-103](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L96-L103)

### RPC Constraints
- **Timeouts:** Read operations typically time out after 10 seconds, while write operations may have different constraints.
- **Actor Attribution:** Every RPC call includes an `actor` field derived from the authenticated session or access key.
- **Allow-listing:** Only actions explicitly defined in the `facade.py` mapping are permitted to be dispatched to the control channel.

Sources: [dashboard/facade.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/facade.py), [dashboard/mcp/tools.py:300-326](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L300-L326)

## Rate Limiting

To protect against brute-force attacks on the static access key, the system implements rate limiting via the `LoginAttempt` model.
- **Threshold:** 5 failed attempts per minute per IP address.
- **Scope:** Applies to both the `/api/auth/login` endpoint and MCP Bearer authentication.

Sources: [dashboard/mcp/auth.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/auth.py), [README.md:86-90](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L86-L90)

---

## Related Chapters

- [Audit Logging & Redaction](./07-audit-logging.md)
