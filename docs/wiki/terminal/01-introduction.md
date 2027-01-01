---
title: "Introduction"
outline: deep
---

# Introduction

<details>
<summary>Relevant Source Files</summary>

- [`README.md`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md)
- [`src/tlmc_terminal/__init__.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/__init__.py)

</details>

The TLMC AutoSolver Terminal (`tlmc-terminal`) is a cross-platform Python TUI (Text User Interface) client built using the **Rich** and **Textual** libraries. It serves as a functional counterpart to the web-based dashboard for the TLMC AutoSolver pipeline, which is an unofficial automation suite for "The Last Math Competition". The terminal application provides comprehensive monitoring and control capabilities for math problem-solving tasks, AI agent traces, and GitHub pull request workflows.

Sources: [README.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L10), [src/tlmc_terminal/ui/theme.py:1-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/theme.py#L1-L40)

## Core Architecture and Features

The application is structured as a multi-view terminal interface with a focus on ergonomics, security, and bilingual support. It utilizes native OS credential storage (macOS Keychain, Windows Credential Manager, and GNOME Keyring) to securely manage access tokens without writing plaintext secrets to disk.

### System Components Overview

The system is divided into several functional areas accessible via hotkeys or the command palette:

| Feature Area | Description |
| :--- | :--- |
| **Monitoring** | Overview KPIs, problem status, task lifecycles, and managed inference quotas. |
| **Problem Solving** | Detailed views for math problems with LaTeX/Markdown rendering and "UNPROVABLE" reports. |
| **Task Management** | 4-tab task details including pipeline status, artifacts, agent traces, and event logs. |
| **GitHub Integration** | Management of PRs, automated proof links, and PAT (Personal Access Token) pools. |
| **System Diagnostics** | Redis watermarks, daemon health, and session management. |

Sources: [README.md:12-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L12-L25), [src/tlmc_terminal/i18n/en.py:462-484](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L462-L484)

### Navigation Flow

The application uses a centralized shell that manages transitions between different views. Users navigate primarily through numeric hotkeys (1-0) and specialized keys like `g` for GitHub settings.

```mermaid
graph TD
    A[App Startup] --> B{Auth Check}
    B -- No Token --> C["Login/Discovery"]
    B -- Valid Token --> D[App Shell]
    D --> E["1: Overview"]
    D --> F["2: Problems"]
    D --> G["3: Tasks"]
    D --> H["4: Pull Requests"]
    D --> I["7: AI & Routing"]
    D --> J["0: Configuration"]
    D --> K["g: GitHub Pool"]
```

Sources: [README.md:15-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L15-L25), [src/tlmc_terminal/i18n/en.py:470-480](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L470-L480)

## Technical Implementation Details

### UI Rendering and Themes
The interface utilizes a custom theme engine with "Dark Carbon" and "Light Academic Paper" modes. It handles responsive layouts across three width tiers (>=120, 90–119, and <90 columns) to ensure readability on various terminal sizes.

Sources: [src/tlmc_terminal/ui/theme.py:1-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/theme.py#L1-L50), [README.md:25-27](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L25-L27)

### Math and Markdown Support
A specialized `MarkdownMathView` is used to render mathematical conjectures. It supports two modes:
1.  **Rendered**: Uses Unicode math transcription for a readable terminal experience.
2.  **Raw**: Displays the underlying Markdown/LaTeX source.

Sources: [src/tlmc_terminal/ui/widgets/markdown_math.py:1-44](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/widgets/markdown_math.py#L1-L44), [src/tlmc_terminal/ui/views/problem_detail.py:169-185](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/problem_detail.py#L169-L185)

### GitHub Proof Link Generation
The system automatically constructs links to GitHub artifacts (Lean source code, LaTeX reports, and PDFs) based on the repository structure and submission metadata.

```python
def build_github_proof_links(
    *,
    fork_repo: str | None,
    upstream_repo: str | None,
    pr_url: str | None,
    branch: str | None,
    commit_sha: str | None,
    submission_dir: str | None,
    problem_id: str | None,
) -> GithubProofLinks | None:
    # Normalizes repo and submission directory to build canonical URLs
    # for Main.lean, report.tex, and report.pdf
```

Sources: [src/tlmc_terminal/utils/github_links.py:43-90](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/utils/github_links.py#L43-L90), [src/tlmc_terminal/ui/views/task_detail.py:230-254](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/task_detail.py#L230-L254)

## Data Flow: Task Detail Interaction

The `TaskDetailView` demonstrates the complex data flow within the application, managing background polling every 15 seconds while preserving user state (selected rounds or tabs).

```mermaid
sequenceDiagram
    autonumber
    participant U as User
    participant V as TaskDetailView
    participant A as API Client
    participant S as Server

    U->>V: Select Task
    V->>+A: GET /api/v1/tasks/:id
    A->>+S: Request Task Data
    S-->>A: JSON Response
    deactivate A
    A-->>V: Task Data Object
    V->>V: Update UI (Pipeline, Meta, Links)
    Note over V: Background Poll (15s)
    V->>+A: Refresh Data
    A-->>V: Updated State
    V->>V: Re-render without losing focus
```

Sources: [src/tlmc_terminal/ui/views/task_detail.py:1-58](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/task_detail.py#L1-L58), [src/tlmc_terminal/ui/views/task_detail.py:230-254](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/task_detail.py#L230-L254)

## System Administration

The `SystemView` provides low-level insights into the backend's health, focusing on Redis performance and background daemon status.

*   **Daemons**: Monitors background worker health.
*   **Redis Watermarks**: Visualizes memory usage and queue depths using Braille/Unicode bar charts.
*   **Sync Runs**: Tracks upstream synchronization attempts with the main competition repository.

Sources: [src/tlmc_terminal/ui/views/system.py:1-54](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/system.py#L1-L54), [src/tlmc_terminal/i18n/en.py:185-195](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L185-L195)

---

## Related Chapters

- [Getting Started & CLI Usage](./02-getting-started.md)
