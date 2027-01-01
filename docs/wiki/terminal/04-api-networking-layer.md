---
title: "API & Networking Layer"
outline: deep
---

# API & Networking Layer

<details>
<summary>Relevant Source Files</summary>

- [`src/tlmc_terminal/api/client.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/api/client.py)
- [`src/tlmc_terminal/api/discovery.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/api/discovery.py)
- [`src/tlmc_terminal/api/tls.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/api/tls.py)

</details>

The API & Networking Layer serves as the communication backbone for the TLMC Terminal client, facilitating secure and robust interaction with the TLMC AutoSolver backend. It handles server discovery, protocol negotiation (HTTP/HTTPS), TLS certificate management, and authenticated request routing across dozens of specialized endpoints.

This layer is designed to ensure 100% functional parity with the web-based dashboard while providing terminal-specific optimizations such as native OS credential storage and responsive telemetry polling.

Sources: [README.md:1-19](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L19), [src/tlmc_terminal/types.py:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/types.py#L1-L10)

## Server Discovery and Connection Logic

The networking layer implements a smart discovery mechanism that allows users to provide minimal input (e.g., a bare IP or domain) which the client then resolves into a functional API base URL.

### Discovery Workflow
When a server address is provided, the system probes for availability and security configurations. It specifically checks for unauthenticated `/healthz` endpoints to verify the backend status before any sensitive credentials are transmitted.

```mermaid
graph TD
    Input["User Input: IP/Domain/URL"] --> Parse{Parse Input}
    Parse --> Scheme{"Scheme Provided?"}
    Scheme -- No --> Probe["Probe HTTPS:443 then HTTP:80"]
    Scheme -- Yes --> Direct[Use Explicit URL]
    Probe --> Health["GET /healthz"]
    Direct --> Health
    Health -- Success --> VerifyTLS{Verify TLS}
    Health -- Failure --> Error[Return Unreachable]
    VerifyTLS -- Untrusted --> TOFU[TOFU Fingerprint Pinning]
    VerifyTLS -- Trusted --> Ready[API Client Ready]
    TOFU -- Accept --> Ready
```
Sources: [README.md:10-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L10-L15), [src/tlmc_terminal/api/discovery.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/api/discovery.py)

## Security and TLS Management

The client employs a Trust-On-First-Use (TOFU) model for HTTPS connections, particularly useful for self-signed certificates or bare-IP HTTPS servers common in private deployments.

### TLS Verification Modes
The system supports three distinct TLS modes to balance security and flexibility:
1.  **Strict**: Standard CA-based verification.
2.  **Custom CA**: Uses a user-provided PEM CA bundle.
3.  **Pinned SHA-256**: Pins the certificate fingerprint to detect Man-in-the-Middle (MITM) attacks if the certificate changes unexpectedly.

| Mode | Description | Configuration |
| :--- | :--- | :--- |
| `strict` | Default system CA verification | Standard |
| `custom_ca` | User-defined certificate authority | `--ca-bundle` |
| `pinned_sha256` | SHA-256 fingerprint pinning | Automatic after TOFU |

Sources: [src/tlmc_terminal/types.py:11](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/types.py#L11), [src/tlmc_terminal/api/tls.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/api/tls.py), [README.md:33-38](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L33-L38)

## Authentication and Credential Storage

The networking layer integrates with native OS credential managers to securely store access keys and session tokens, preventing plaintext secrets from being written to disk.

### Keyring Backends
- **macOS**: Keychain (`keyring.backends.macOS.Keyring`)
- **Windows**: Credential Manager (`keyring.backends.Windows.WinVaultKeyring`)
- **Linux**: GNOME Keyring / SecretService, with a fallback to ephemeral in-memory storage for headless SSH sessions.

Sources: [README.md:16-22](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L16-L22)

## API Communication and Data Contracts

The client interacts with 79 distinct HTTP endpoints (70 `/api/v1/*` facade routes, including `GET /api/v1/stats`, plus 9 auth, audit-log, PDF streaming, and `/healthz` routes).

### Request Flow
The `TlmcApiClient` handles the lifecycle of an HTTP request, including Bearer token injection, single-flight automatic session renewal on initial `401 Unauthorized` responses (when an access key is stored in the OS Keyring or `TLMC_ACCESS_KEY`), and structured `ApiError` handling for states like rate limiting (`429`).

```mermaid
sequenceDiagram
    participant UI as UI Component
    participant Client as TlmcApiClient
    participant OS as OS Vault
    participant Srv as Backend Server

    UI->>+Client: request_json(method, path, data)
    Client->>+OS: Retrieve Session Token / Access Key
    OS-->>Client: Credentials
    deactivate Client
    Client->>+Srv: HTTP Request + Bearer Token
    alt Success (200 OK)
        Srv-->>Client: JSON Response
        Client-->>UI: Parsed Data
    else Unauthorized (401)
        Srv-->>Client: 401 Error
        Client->>Srv: Single-Flight POST /api/auth/login (if Access Key stored)
        Srv-->>Client: Fresh Session Token & Retry Once
    else Rate Limited (429)
        Srv-->>Client: 429 Error
        Client-->>UI: Raise ApiError (Retry After)
    end
```
Sources: [src/tlmc_terminal/api/client.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/api/client.py), [src/tlmc_terminal/types.py:44-59](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/types.py#L44-L59)

### Core API Categories
The networking layer supports a wide array of functional areas:

- **Auth & Audit**: Session management, health checks, and audit logs.
- **Problem & Task Management**: CRUD operations for mathematical problems and solver tasks.
- **AI & Routing**: Configuration for model providers (OpenAI, Anthropic, Gemini), pricing, and account quotas.
- **GitHub Integration**: Management of Personal Access Tokens (PAT) and repository syncing.

Sources: [README.md:23-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L23-L30), [src/tlmc_terminal/types.py:60-80](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/types.py#L60-L80)

## Summary

The API & Networking Layer provides a secure, high-performance bridge between the terminal interface and the solver backend. By combining smart discovery, native credential security, and strict data typing, it ensures that the TUI remains a reliable and professional tool for managing complex mathematical solver pipelines.

---

## Related Chapters

- [Security & Credential Storage](./05-security-credentials.md)
