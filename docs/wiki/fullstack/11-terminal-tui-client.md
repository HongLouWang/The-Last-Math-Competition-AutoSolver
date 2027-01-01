---
title: "Terminal TUI: Rich & Textual"
outline: deep
---

# Terminal TUI: Rich & Textual

<details>
<summary>Relevant Source Files</summary>

- [`terminal/src/tlmc_terminal/ui/app.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/app.py)
- [`terminal/src/tlmc_terminal/auth/keyring_store.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/auth/keyring_store.py)

</details>

The Terminal TUI is a cross-platform terminal client built using the **Rich** and **Textual** libraries. It serves as a high-performance, keyboard-centric interface for the TLMC AutoSolver, providing 100% functional parity with the web-based Dashboard. It is designed to run as a standalone executable on macOS, Windows, and Linux, leveraging native OS credential stores for secure session management.

The client orchestrates complex workflows including real-time telemetry monitoring, problem triage, task management, and AI routing configuration. It features a responsive layout that adapts to various terminal widths and supports full internationalization (i18n) and theme customization.

Sources: [terminal/README.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L10), [terminal/src/tlmc_terminal/ui/app.py:1-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/app.py#L1-L40)

## Architecture & Core Components

The TUI is structured around a central `TlmcTerminalApp` class which manages the application lifecycle, including authentication gates, telemetry polling, and view switching.

### Application Lifecycle

The application initializes by loading local settings and checking for existing credentials in the OS keyring. If no valid session is found, it presents an `AuthGateScreen`. Once authenticated, it transitions to the `AppShellScreen`, which acts as the primary layout container.

```mermaid
graph TD
    Start[Start App] --> Init["Load Config & Keyring"]
    Init --> AuthCheck{"Valid Session?"}
    AuthCheck -- No --> AuthGate[AuthGateScreen]
    AuthCheck -- Yes --> Shell[AppShellScreen]
    AuthGate --> Login[API Login]
    Login --> Shell
    Shell --> Telemetry[Start Telemetry Poll]
    Shell --> View[Render Active View]
```

Sources: [terminal/src/tlmc_terminal/ui/app.py:35-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/app.py#L35-L60), [terminal/src/tlmc_terminal/ui/shell.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/shell.py)

### Component Hierarchy

| Component | Description |
| :--- | :--- |
| `TlmcTerminalApp` | Root application class handling CSS, commands, and global state. |
| `AppShellScreen` | The main UI shell containing the sidebar, header, and content area. |
| `AuthGateScreen` | Handles server discovery, TLS policy, and login credentials. |
| `TlmcCommandProvider` | Implements the `Ctrl+P` Command Palette for rapid navigation. |
| `CredentialStore` | Interfaces with system keyrings (Keychain, Credential Manager, SecretService). |

Sources: [terminal/src/tlmc_terminal/ui/app.py:25-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/app.py#L25-L45), [terminal/README.md:15-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L15-L25)

## Key Views and Functionality

The TUI organizes functionality into specialized views, accessible via hotkeys or the command palette.

### Overview & Monitoring
The `OverviewView` provides a four-tier command center. It displays Key Performance Indicators (KPIs), a Unicode-based problem lifecycle funnel, active tasks, and the managed AI account quota pool.

Sources: [terminal/src/tlmc_terminal/ui/views/overview.py:1-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/overview.py#L1-L40)

### Task & Problem Management
Detailed views allow for deep inspection of solver progress:
*   **ProblemDetailView:** Features a 65%/35% split layout. The left pane renders conjectures using Markdown and KaTeX, while the right pane provides triage notes and relational tabs for tasks and rejections.
*   **TaskDetailView:** A 4-tab workspace (Pipeline, Artifacts, Trace, Events). It includes a specialized `AgentTracePane` for inspecting AI reasoning steps and token costs.

Sources: [terminal/src/tlmc_terminal/ui/views/problem_detail.py:1-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/problem_detail.py#L1-L30), [terminal/src/tlmc_terminal/ui/views/task_detail.py:1-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/task_detail.py#L1-L50)

### System & Operations
The `SystemView` monitors the health of the underlying infrastructure, including:
*   **Daemons:** Grid showing the status of background workers.
*   **Redis:** Real-time watermarks for control channels.
*   **Sync Runs:** Paginated history of upstream synchronization.
*   **Sessions:** Management and revocation of active authentication sessions.

Sources: [terminal/src/tlmc_terminal/ui/views/system.py:1-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/system.py#L1-L45)

## Navigation & Interaction

The TUI is optimized for keyboard ergonomics, utilizing a combination of direct hotkeys and a command palette.

```mermaid
sequenceDiagram
    participant U as User
    participant S as AppShell
    participant C as CommandPalette
    participant V as ViewManager

    U->>S: Press Ctrl+P
    S->>+C: Open Palette
    U->>C: Type "Tasks"
    C->>V: Switch to TaskView
    V-->>S: Update Content Area
    S-->>U: Render Task List
    U->>S: Press '3' (Hotkey)
    S->>V: Direct Switch to TaskView
```

Sources: [terminal/src/tlmc_terminal/i18n/en.py:462-480](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L462-L480), [terminal/src/tlmc_terminal/ui/app.py:28](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/app.py#L28)

### Keyboard Shortcuts

| Key | Action |
| :--- | :--- |
| `1` - `0` | Switch between primary views (Overview, Problems, Tasks, etc.) |
| `Ctrl+P` | Open Command Palette |
| `r` / `F5` | Refresh global telemetry and active view |
| `/` | Focus search or filter bar |
| `[` / `Ctrl+B`| Toggle sidebar visibility |
| `Esc` | Close modal/drawer or go back |

Sources: [terminal/src/tlmc_terminal/i18n/en.py:468-484](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L468-L484)

## Security and Connectivity

The TUI implements several layers of security for remote server communication:
1.  **Server Discovery:** Probes `GET /healthz` before transmitting credentials.
2.  **TLS Pinning:** Supports TOFU (Trust On First Use) SHA-256 certificate fingerprint pinning for self-signed certificates.
3.  **Credential Storage:** Secrets are never written to disk in plaintext. They are stored in native OS keyrings or kept in an ephemeral in-memory session for headless environments.

Sources: [terminal/README.md:12-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L12-L25), [terminal/src/tlmc_terminal/ui/app.py:45-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/app.py#L45-L55)

## Summary

The Terminal TUI provides a robust, secure, and efficient interface for managing the TLMC AutoSolver. By combining the visual capabilities of Rich/Textual with native OS integrations and a comprehensive command system, it ensures that operators have full control over the solver pipeline directly from their terminal environment.

Sources: [terminal/README.md](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md), [terminal/src/tlmc_terminal/ui/app.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/app.py)

---

## Related Chapters

- [Dashboard Server & MCP Integration](./09-dashboard-server-mcp.md)
