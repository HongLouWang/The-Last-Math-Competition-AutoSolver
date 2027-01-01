---
title: "Security & Access Control"
outline: deep
---

# Security & Access Control

<details>
<summary>Relevant Source Files</summary>

- [`src/auth/AuthGate.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/auth/AuthGate.tsx)
- [`src/auth/token.ts`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/auth/token.ts)
- [`index.html`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/index.html)

</details>

The TLMC AutoSolver Dashboard implements a multi-layered security architecture designed to protect the automated solver's operations and sensitive credentials. This system encompasses initial access gating, session management via opaque tokens, and a specialized "Protected Configuration" layer for high-risk system parameters.

The security model ensures that while the frontend provides a rich interface for monitoring and control, critical actions—such as modifying network isolation or upstream repository settings—require explicit intent, auditing, and secondary confirmation.

## Access Key Gate & Authentication

On the first visit to the dashboard, the frontend blocks all views behind an access-key unlock screen. This "Auth Gate" serves as the primary entry point for the application.

### Authentication Flow
The authentication process relies on a simple but effective token-based mechanism:
1.  **Login:** Users submit an access key via `POST /api/auth/login`.
2.  **Session Storage:** Upon success, an opaque session token is returned and stored in the browser's `localStorage` under the key `tlmc.session`.
3.  **Authorization Header:** Every subsequent request to the API (`/api/v1/*`) includes this token in the `Authorization: Bearer <token>` header.

Sources: [README.md:55-58](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L55-L58), [README.zh-CN.md:52-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L52-L55)

### Authentication Sequence Diagram

```mermaid
sequenceDiagram
    participant U as User
    participant F as Frontend (AuthGate)
    participant B as Backend API

    U->>+F: Enter Access Key
    F->>+B: POST /api/auth/login
    B-->>F: 200 OK (Opaque Token)
    deactivate F
    F->>F: Store token in localStorage (tlmc.session)
    F->>+B: GET /api/v1/status (with Bearer Token)
    B-->>F: 200 OK (Data)
    F->>U: Display Dashboard
```
Sources: [README.md:55-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L55-L60), [README.zh-CN.md:52-57](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L52-L57)

## Protected Configuration System

The application distinguishes between standard "Editable" settings and "Protected" security configurations. Protected settings cover high-risk parameters such as sandbox isolation, repository paths, and external URL blocks.

### The Unlock & Audit Workflow
Modifying protected fields requires a specific state transition in the UI:
1.  **Unlock:** The user must click "Edit Protected..." to enable input fields.
2.  **Modification:** The user changes sensitive values (e.g., toggling `isolation.enabled`).
3.  **Audit Trail:** The user must provide a "Reason for protected change" and check a confirmation box.
4.  **Submission:** The frontend sends a `PUT` request containing the `patch`, the `confirm` boolean, and the `reason` string.

Sources: [src/features/config/ConfigFullCoverage.test.tsx:179-193](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/config/ConfigFullCoverage.test.tsx#L179-L193), [src/features/config/ConfigAndRework.test.tsx:142-160](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/config/ConfigAndRework.test.tsx#L142-L160)

### Protected Configuration Schema
The system uses prefix-based rules to determine which configuration paths are protected.

| Configuration Category | Example Paths | Security Impact |
| :--- | :--- | :--- |
| **Isolation** | `isolation.*` | Controls filesystem and network sandboxing (`blocked_urls`, `extra_blocked_paths`) for agents. |
| **Upstream Repository** | `upstream_repo` | Defines the upstream competition repository synced into `var/mirror/` (fork PATs live in `#/github`). |
| **Lean Toolchain & Build** | `lean.*` | Controls Mathlib template path and `lake build` timeouts/concurrency. |
| **Account Cooldowns & Control** | `accounts.refresh_*`, `accounts.rate_limit_*`, `control.*` | Governs background token refresh windows, rate-limit backoff timers, and Redis RPC parameters. |

Sources: [src/features/config/ConfigFullCoverage.test.tsx:99-101](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/config/ConfigFullCoverage.test.tsx#L99-L101), [src/types.ts:285-289](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/types.ts#L285-L289)

## Network & Sandbox Isolation

Security is enforced at the execution level through "Isolation" settings. These parameters define the boundaries within which the AI agents operate.

### Isolation Parameters
The dashboard allows administrators to configure strict boundaries:
*   **Filesystem Isolation:** Restricts agent access to specific local directories.
*   **Network Isolation:** Blocks or allows specific external network requests.
*   **Blocked URLs:** A list of specific domains or paths (e.g., `github.com/example/mirror`) that agents are forbidden from accessing.
*   **Extra Blocked Paths:** Additional filesystem paths to be redacted or hidden from the agent environment.

Sources: [src/i18n/messages/en.ts:499-506](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L499-L506), [src/features/config/ConfigFullCoverage.test.tsx:182-185](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/config/ConfigFullCoverage.test.tsx#L182-L185)

### Isolation Logic Flow

```mermaid
graph TD
    A[Agent Task Start] --> B{"Isolation Enabled?"}
    B -- Yes --> C[Apply Filesystem Sandbox]
    C --> D[Apply Network Blocklist]
    D --> E[Apply Blocked URLs]
    E --> F[Execute Agent Code]
    B -- No --> F
    F --> G[Monitor for Violations]
```
Sources: [src/i18n/messages/en.ts:499-506](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L499-L506), [src/features/config/ConfigAndRework.test.tsx:144-147](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/config/ConfigAndRework.test.tsx#L144-L147)

## GitHub Credential Management

The `GitHub` view (`#/github`) manages a dedicated pool of Personal Access Tokens (PATs). These are handled with specific security constraints:
*   **Capability Scoping:** Tokens are explicitly flagged for `sync` (pulling upstream changes) or `submit` (opening PRs).
*   **Rate Limit Tracking:** The system monitors GitHub API usage per PAT to prevent exhaustion and account flagging.
*   **Token Masking:** In the UI, existing tokens are masked, and the field is left blank unless a change is intended.

Sources: [README.md:74-75](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L74-L75), [src/i18n/messages/zh.ts:922-935](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L922-L935)

## Configuration Audit Logging

Every change to the system configuration, whether protected or editable, is recorded in a revision history. This provides an audit trail for multi-user environments.

### Revision Data Structure
| Field | Type | Description |
| :--- | :--- | :--- |
| `id` | `number` | Unique revision identifier. |
| `ts` | `string` | ISO timestamp of the change. |
| `actor` | `string` | The session ID or user identifier who performed the change. |
| `diff` | `Record` | A map of keys to `[oldValue, newValue]` tuples. |

Sources: [src/types.ts:291-296](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/types.ts#L291-L296), [src/features/config/ConfigAndRework.test.tsx:45-48](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/config/ConfigAndRework.test.tsx#L45-L48)

## Summary of Security States
The dashboard uses visual indicators to communicate the current security posture to the operator.

*   **Dry Run Mode:** When `dry_run` is enabled, upstream PR creation is simulated, preventing accidental public submissions.
*   **Emergency Stop:** The `pause` setting can be set to `stop` to immediately halt all scheduling and worker operations.
*   **Health Status:** Real-time monitoring of the Control Channel, PostgreSQL, and Redis connectivity.

Sources: [src/i18n/messages/en.ts:79-110](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L79-L110), [src/i18n/messages/zh.ts:435-440](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L435-L440)
