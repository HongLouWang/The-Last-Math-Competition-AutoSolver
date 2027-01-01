---
title: "Application Lifecycle & State"
outline: deep
---

# Application Lifecycle & State

<details>
<summary>Relevant Source Files</summary>

- [`src/tlmc_terminal/ui/app.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/app.py)
- [`src/tlmc_terminal/ui/shell.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/shell.py)
- [`src/tlmc_terminal/state/telemetry.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/state/telemetry.py)

</details>

The `tlmc-terminal` application is a TUI client built using the Textual framework, designed to interface with the TLMC AutoSolver backend. Its lifecycle is managed through a centralized `TlmcTerminalApp` class that orchestrates authentication, configuration loading, and view management. The application state is divided between local configuration, secure credentials, and real-time telemetry data synchronized from the server.

The system utilizes a reactive state model where UI components subscribe to a `TelemetryStore` to receive updates, ensuring that views like `OverviewView` and [Problem & Task Management](./06-problem-task-management.md) remain synchronized with the backend's status.

## Application Architecture & Startup

The application startup involves initializing core services including the `CredentialStore` for secure token management, `LocalConfigStore` for user settings, and the `Translator` for bilingual support. The `TlmcTerminalApp` acts as the root controller, managing the transition between the authentication gate and the main application shell.

### Initialization Flow

The following diagram illustrates the startup sequence and service orchestration:

```mermaid
graph TD
    Start([App Launch]) --> InitStores["Init Config & Credential Stores"]
    InitStores --> LoadSettings[Load UserSettings]
    LoadSettings --> DetectLocale["Detect Locale & Init Translator"]
    DetectLocale --> AuthCheck{Check Credentials}
    AuthCheck -- No Credentials --> AuthGate[Show AuthGateScreen]
    AuthCheck -- Valid Token --> MainShell[Mount AppShellScreen]
    AuthGate --> MainShell
    MainShell --> TelemetryStart[Start Telemetry Subscription]
```
Sources: [src/tlmc_terminal/ui/app.py:1-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/app.py#L1-L55), [src/tlmc_terminal/ui/shell.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/shell.py)

## State Management Components

The application state is categorized into three primary layers:

1.  **Persistent Local State:** Managed by `LocalConfigStore`, containing theme preferences, language settings, and server profiles.
2.  **Secure State:** Managed by `CredentialStore`, utilizing OS-native keyrings (Keychain, Windows Credential Manager, or SecretService) to store access keys and session tokens.
3.  **Ephemeral Runtime State:** Managed by `TelemetryStore`, which handles live data updates from the backend.

### Telemetry and Real-time Updates

The `TelemetryStore` implements a subscription pattern. Views register callbacks to receive updates whenever the global application status or quota information changes.

```mermaid
sequenceDiagram
    participant V as UI View
    participant T as TelemetryStore
    participant C as TlmcApiClient
    
    V->>+T: subscribe(callback)
    loop Every 10s (/api/v1/status) & 30s (/healthz)
        T->>+C: GET /api/v1/status & GET /healthz
        C-->>T: Status & Health Snapshots
        deactivate T
        T->>V: callback()
    end
    V->>T: unsubscribe()
```
Sources: [src/tlmc_terminal/state/telemetry.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/state/telemetry.py), [src/tlmc_terminal/ui/views/overview.py:96-105](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/overview.py#L96-L105)

## View Lifecycle and State Persistence

Views in `tlmc-terminal` (derived from `Vertical` or `Static`) manage their own internal state, such as active tabs, filter offsets, and selected identifiers. Many views implement `export_state()` to allow the `AppShellScreen` to preserve UI context during navigation or refreshes.

### Key View State Structures

| View Class | Primary State Elements | Persistence Mechanism |
| :--- | :--- | :--- |
| `TaskDetailView` | `task_id`, `active_tab`, `selected_round_n` | `export_state()` dict |
| `StatsView` | `_range`, `_since`, `_until` | `export_state()` dict |
| `ProblemDetailView` | `problem_id`, `_initial_tab` | `export_state()` dict |
| `SystemView` | `_sync_offset`, `_sync_limit` | Internal instance variables |

Sources: [src/tlmc_terminal/ui/views/task_detail.py:59-84](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/task_detail.py#L59-L84), [src/tlmc_terminal/ui/views/stats.py:96-111](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/stats.py#L96-L111), [src/tlmc_terminal/ui/views/problem_detail.py:41-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/problem_detail.py#L41-L50)

## Navigation and Command Handling

The `AppShellScreen` manages the active view stack. It uses a `push_view` mechanism that handles the instantiation of view classes and the restoration of their previous states.

### Command Palette Integration

The `TlmcCommandProvider` allows users to trigger state changes globally, such as switching themes, changing languages, or logging out. These actions often involve updating the `UserSettings` and persisting them via the `LocalConfigStore`.

```python
# Example of state export in StatsView
def export_state(self) -> dict[str, Any]:
    return {"range": self._range, "since": self._since, "until": self._until}
```
Sources: [src/tlmc_terminal/ui/app.py:25-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/app.py#L25-L45), [src/tlmc_terminal/ui/views/stats.py:113-114](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/stats.py#L113-L114)

## Summary

The `tlmc-terminal` application maintains a robust lifecycle by decoupling UI components from data fetching logic through the `TelemetryStore`. By leveraging OS-native credential storage and a structured view state export system, it ensures that user sessions are secure and that the interface remains responsive and context-aware across navigation events. This architecture supports the application's goal of providing 100% functional parity with the web-based dashboard while maintaining terminal ergonomics.

Sources: [README.md:1-19](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L19), [src/tlmc_terminal/ui/app.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/app.py)

---

## Related Chapters

- [API & Networking Layer](./04-api-networking-layer.md)
