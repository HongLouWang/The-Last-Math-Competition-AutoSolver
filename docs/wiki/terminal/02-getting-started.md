---
title: "Getting Started & CLI Usage"
outline: deep
---

# Getting Started & CLI Usage

<details>
<summary>Relevant Source Files</summary>

- [`src/tlmc_terminal/cli.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/cli.py)
- [`requirements.txt`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/requirements.txt)

</details>

The `tlmc-terminal` is a cross-platform Python-based Terminal User Interface (TUI) client built using the **Rich** and **Textual** libraries. It serves as a functional counterpart to the web-based dashboard for the **TLMC AutoSolver** pipeline, providing comprehensive monitoring and control capabilities for mathematical competition solvers directly from the terminal.

The application is designed for high portability, packaged as standalone single-file executables for macOS, Windows, and Ubuntu. It features native credential storage integration, smart server discovery, and a responsive layout that adapts to various terminal widths.

Sources: [README.md:1-19](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L19), [src/tlmc_terminal/ui/app.py:27-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/app.py#L27-L30)

## CLI Commands and Options

The `tlmc-terminal` entry point supports several command-line arguments to control connection behavior, localization, and session management.

### Connection and Profile Management
The client can connect to a server using a direct IP/domain or by referencing a saved profile. It automatically probes for HTTPS (port 443) or HTTP (port 80) if no protocol is specified.

| Command | Description |
| :--- | :--- |
| `tlmc-terminal` | Launch TUI and auto-reconnect to the last active server. |
| `--server <ADDR>` | Connect to a specific IP or domain (e.g., `10.0.0.8:8080`). |
| `--profile <ID>` | Activate a saved server profile by ID or label. |
| `--ca-bundle <PATH>` | Use a custom PEM CA bundle for TLS verification. |
| `--logout` | Purge stored token/key for the active server. |
| `--logout --all` | Purge stored credentials for all saved profiles. |

Sources: [README.md:36-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L36-L45), [README.zh-CN.md:36-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L36-L45)

### System Information and UI Overrides
Users can force specific UI settings or query the local environment state.

| Command | Description |
| :--- | :--- |
| `--lang <code>` | Override UI language (e.g., `en`, `zh`). |
| `--theme <mode>` | Override color theme (`dark`, `light`, `system`). |
| `--version` | Print the current application version. |
| `--info` | Print OS, Python version, and active keyring backend. |

Sources: [README.md:46-51](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L46-L51), [src/tlmc_terminal/ui/app.py:38-48](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/app.py#L38-L48)

## Environment Variables

The application respects several environment variables which can be used to pre-configure the client without interactive prompts or CLI flags.

- `TLMC_SERVER`: Default server address.
- `TLMC_CA_BUNDLE`: Path to a custom CA certificate bundle.
- `TLMC_ACCESS_KEY`: Access key for authentication.
- `TLMC_TOKEN`: Session token for authentication.
- `TLMC_LANG`: Default UI locale override (`en` or `zh`), checked before `LC_ALL` / `LC_MESSAGES` / `LANG`.

Sources: [README.md:53-54](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L53-L54), [src/tlmc_terminal/ui/app.py:49-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/app.py#L49-L55)

## Application Architecture and Startup

The application lifecycle begins with the `TlmcTerminalApp` class, which orchestrates the configuration loading, credential retrieval, and UI initialization.

### Initialization Flow
The following diagram illustrates the startup sequence and how overrides interact with stored settings.

```mermaid
graph TD
    START[Start App] --> LOAD_CFG[Load LocalConfigStore]
    LOAD_CFG --> LOAD_CRED[Initialize CredentialStore]
    LOAD_CRED --> CHK_OVERRIDE{"CLI Overrides?"}
    
    CHK_OVERRIDE -- Yes --> APPLY_CLI["Apply CLI/Env Params"]
    CHK_OVERRIDE -- No --> APPLY_STORED[Apply UserSettings]
    
    APPLY_CLI --> INIT_I18N[Initialize Translator]
    APPLY_STORED --> INIT_I18N
    
    INIT_I18N --> DISCOVERY["Server Discovery & Healthz"]
    DISCOVERY --> AUTH_GATE{"Authenticated?"}
    
    AUTH_GATE -- No --> SCREEN_AUTH[AuthGateScreen]
    AUTH_GATE -- Yes --> SCREEN_SHELL[AppShellScreen]
    
    SCREEN_AUTH --> SCREEN_SHELL
```

Sources: [src/tlmc_terminal/ui/app.py:32-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/app.py#L32-L55), [README.md:21-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L21-L25)

## Navigation and Keyboard Shortcuts

The TUI is optimized for keyboard-driven navigation using a sidebar and global hotkeys.

### View Navigation
The interface is divided into several primary views, accessible via numeric keys:

| Key | View Name | Description |
| :--- | :--- | :--- |
| `1` | **Overview** | KPIs, lifecycle funnel, and active tasks. |
| `2` | **Problems** | Problem list and LaTeX math transcription. |
| `3` | **Tasks** | Pipeline details, artifacts, and agent traces. |
| `4` | **Pull Requests** | GitHub PR status and rework diagnosis. |
| `5` | **Context** | Full-text search across agent steps. |
| `6` | **Activity** | Live events and audit logs. |
| `s` | **Statistics** | Problem outcomes, review pass rates, token usage, and USD cost breakdowns. |
| `7` | **AI & Routing** | Model pricing, accounts, and routing topology. |
| `8` | **PR Rework** | Policy center for failed PRs. |
| `9` | **System** | Daemons, Redis watermarks, and sessions. |
| `0` | **Config** | System knobs and safety settings. |
| `g` | **GitHub** | GitHub PAT pool management. |

Sources: [src/tlmc_terminal/ui/shell.py:114-124](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/shell.py#L114-L124), [src/tlmc_terminal/i18n/en.py:469-476](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L469-L476)

### Global Controls

| Shortcut | Action |
| :--- | :--- |
| `Ctrl+P` | Open Command Palette (Theme, Language, Logout). |
| `[` / `Ctrl+B` | Toggle collapsible sidebar. |
| `r` / `F5` | Refresh global telemetry and active view. |
| `/` | Focus search or filter bar. |
| `y` | Copy selected ID or snippet to clipboard (native + OSC 52). |
| `o` | Open external URL or downloaded PDF in system viewer. |
| `?` | Toggle keyboard shortcut help sheet. |
| `Esc` | Close drawer/modal or go back. |

Sources: [src/tlmc_terminal/ui/shell.py:125-136](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/shell.py#L125-L136), [src/tlmc_terminal/i18n/en.py:478-484](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L478-L484)

## Visual Themes

The application includes two built-in themes defined in the `tlmc_terminal.ui.theme` module. These themes ensure high readability in different terminal environments.

- **tlmc-dark**: A "Dark Carbon" theme with a `#09090b` background and `#0ea5e9` primary accents.
- **tlmc-light**: An "Academic Paper" theme with a `#fafafa` background and `#0284c7` primary accents.

Sources: [src/tlmc_terminal/ui/theme.py:7-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/theme.py#L7-L40)

## Local Development

For developers looking to run the project from source, the following setup is required:

```bash
# Environment Setup
python3.12 -m venv .venv
source .venv/bin/activate

# Installation
pip install -e '.[dev]'

# Testing
pytest -v
```

Sources: [README.md:54](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L54)

---

## Related Chapters

- [Introduction](./01-introduction.md)
