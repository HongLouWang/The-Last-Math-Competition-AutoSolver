---
title: "Security & Credential Storage"
outline: deep
---

# Security & Credential Storage

<details>
<summary>Relevant Source Files</summary>

- [`src/tlmc_terminal/auth/keyring_store.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/auth/keyring_store.py)

</details>

The `tlmc-terminal` client implements a multi-layered security architecture designed to protect sensitive credentials, ensure secure communication with the TLMC AutoSolver backend, and provide administrative controls for session management. The system prioritizes native OS integration for secret storage and employs a Trust-On-First-Use (TOFU) model for TLS verification.

## Architecture Overview

The security system is divided into three primary domains: Native Credential Management, Secure Transport (TLS), and Session/Access Control.

```mermaid
graph TD
    A[User Input] --> B{Auth Logic}
    B --> C[Native Keyring]
    B --> D[TLS Verification]
    B --> E[Session Management]
    C --> F[macOS Keychain]
    C --> G[Windows Vault]
    C --> H[Linux SecretService]
    D --> I[SHA-256 Pinning]
    D --> J[Custom CA Bundle]
    E --> K[Session Revocation]
    E --> L[Audit Logging]
```

Sources: [README.md:1-19](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L19), [src/tlmc_terminal/i18n/en.py:49-93](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L49-L93)

## Native Credential Storage

The application avoids storing plaintext secrets on disk by utilizing native OS credential managers via the `keyring` library. This ensures that Access Keys and Tokens are encrypted at rest using the operating system's built-in security facilities.

### Supported Backends
The system automatically detects and utilizes the appropriate backend based on the host environment:

| Platform | Backend Implementation | Behavior on Headless/SSH |
| :--- | :--- | :--- |
| **macOS** | `keyring.backends.macOS.Keyring` | Native Keychain access |
| **Windows** | `keyring.backends.Windows.WinVaultKeyring` | Windows Credential Manager |
| **Linux** | `keyring.backends.SecretService.Keyring` | GNOME Keyring / SecretService |
| **Headless** | In-memory session | Ephemeral storage (no disk write) |

Sources: [README.md:10-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L10-L15), [src/tlmc_terminal/i18n/en.py:68](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L68)

### Credential Lifecycle
Users can manage stored credentials through the TUI or CLI flags. The `--logout` command allows for targeted or global purging of stored secrets.

```mermaid
sequenceDiagram
    participant U as User
    participant C as CLI/TUI
    participant K as OS Keyring
    U->>C: --logout --all
    C->>+K: Request purge
    K-->>C: Credentials deleted
    C->>U: Confirmation message
```

Sources: [README.md:29-54](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L29-L54), [src/tlmc_terminal/i18n/en.py:70](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L70)

## Transport Security (TLS)

To support self-signed certificates and bare-IP HTTPS servers common in private deployments, the client implements a robust TLS verification pipeline.

### TOFU and Fingerprint Pinning
The client uses a Trust-On-First-Use (TOFU) mechanism. When an untrusted or self-signed certificate is encountered, the user is prompted to verify and "pin" the SHA-256 fingerprint.

*   **Initial Probe:** The client performs an unauthenticated `GET /healthz` check before sending credentials.
*   **Fingerprint Mismatch:** If a previously pinned fingerprint changes, a high-severity warning is issued to prevent Man-in-the-Middle (MITM) attacks.

Sources: [README.md:6-9](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L6-L9), [src/tlmc_terminal/i18n/en.py:75-82](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L75-L82)

### Custom CA Support
For enterprise environments, the client supports custom Certificate Authority (CA) bundles via the `--ca-bundle` flag or the `TLMC_CA_BUNDLE` environment variable.

Sources: [README.md:35](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L35), [src/tlmc_terminal/i18n/zh.py:27-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L27-L55)

## Access Control and Session Management

The `System & Sessions` view provides real-time monitoring and control over active authentication sessions.

### Session Revocation
Administrators can view active sessions and perform revocations to secure the environment:
*   **Individual Revocation:** Terminate a specific session.
*   **Global Revocation:** "Revoke All Others" to clear all sessions except the current one.

Sources: [src/tlmc_terminal/ui/views/system.py:1-54](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/system.py#L1-L54), [src/tlmc_terminal/i18n/en.py:188-192](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L188-L192)

### Protected Configuration
Certain "Protected Safety Settings" within the configuration module require an explicit audit reason before changes can be committed. This provides a secondary layer of defense against accidental or unauthorized modification of critical system knobs.

Sources: [src/tlmc_terminal/ui/views/config.py:102-135](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/config.py#L102-L135), [src/tlmc_terminal/i18n/en.py:195-199](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L195-L199)

## Summary
The security architecture of `tlmc-terminal` centers on the principle of least exposure. By leveraging native OS vaults for storage, implementing strict TLS fingerprint pinning, and providing granular session revocation tools, the system ensures that math competition data and AI provider credentials remain secure across macOS, Windows, and Linux environments.

---

## Related Chapters

- [Application Lifecycle & State](./03-application-lifecycle.md)
