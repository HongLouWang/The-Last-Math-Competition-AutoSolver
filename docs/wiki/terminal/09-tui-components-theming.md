---
title: "TUI Components & Theming"
outline: deep
---

# TUI Components & Theming

<details>
<summary>Relevant Source Files</summary>

- [`src/tlmc_terminal/ui/theme.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/theme.py)
- [`src/tlmc_terminal/ui/widgets/pager.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/widgets/pager.py)
- [`src/tlmc_terminal/ui/widgets/code_viewer.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/widgets/code_viewer.py)

</details>

The TLMC Terminal utilizes the **Textual** framework to provide a cross-platform Terminal User Interface (TUI) with 100% functional parity to the web dashboard. The architecture is built around a central `TlmcTerminalApp` that manages global state, themes, and internationalization, while the `AppShellScreen` orchestrates navigation between various specialized views and drawers.

The system employs a responsive 3-tier layout and a custom CSS-like styling system (TCSS) to ensure a consistent visual experience across different terminal environments.

Sources: [src/tlmc_terminal/ui/app.py:1-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/app.py#L1-L55), [README.md:1-19](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L19)

## Core Application Architecture

The TUI is structured as a single-page application within the terminal. The `TlmcTerminalApp` serves as the root, handling the lifecycle of the API client, credential storage, and theme application.

### Component Hierarchy

The UI is divided into several functional layers:
*   **App Shell:** The primary container providing the sidebar, header, and workspace area.
*   **Views:** Full-screen components (e.g., `OverviewView`, `TaskDetailView`) that occupy the main workspace.
*   **Drawers:** Right-docked modal screens (e.g., `PrDetailDrawer`) used for inspecting details without losing context.
*   **Modals:** Centered overlays for user input or confirmations (e.g., `ConfirmModal`, `PinTaskModal`).

```mermaid
graph TD
    App[TlmcTerminalApp] --> Shell[AppShellScreen]
    Shell --> Sidebar[Primary Sidebar]
    Shell --> Workspace[Workspace Host]
    Workspace --> Views[Active View]
    Views --> TaskDetail[TaskDetailView]
    Views --> Overview[OverviewView]
    Views --> ProblemDetail[ProblemDetailView]
    Shell --> Drawers["PrDetailDrawer / AccountDetailDrawer"]
    Shell --> Modals["ConfirmModal / PinTaskModal"]
```

Sources: [src/tlmc_terminal/ui/app.py:15-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/app.py#L15-L55), [src/tlmc_terminal/ui/shell.py:114-151](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/shell.py#L114-L151), [src/tlmc_terminal/ui/theme.py:256-372](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/theme.py#L256-L372)

## Theming System

The application supports three theme modes: `Dark`, `Light`, and `System`. These are implemented using Textual's `Theme` class and a comprehensive TCSS (Terminal Cascading Style Sheets) definition.

### Theme Definitions

The project defines two primary color palettes: `tlmc-dark` (Dark Carbon) and `tlmc-light` (Academic Paper).

| Attribute | Dark Theme (`tlmc-dark`) | Light Theme (`tlmc-light`) |
| :--- | :--- | :--- |
| **Primary** | `#0ea5e9` | `#0284c7` |
| **Accent** | `#10b981` | `#059669` |
| **Background** | `#09090b` | `#fafafa` |
| **Surface** | `#121215` | `#ffffff` |
| **Success** | `#34d399` | `#065f46` |
| **Error** | `#f87171` | `#991b1b` |

Sources: [src/tlmc_terminal/ui/theme.py:7-42](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/theme.py#L7-L42)

### CSS Classes and Layouts

The UI uses standardized CSS classes to maintain layout consistency:
*   `.card`: Standard container with surface background and border.
*   `.kpi-grid`: A grid layout for displaying key performance indicators.
*   `.pill-btn`: Small, rounded buttons used for tab-like navigation within views.
*   `.split-65-35`: A horizontal layout splitting the screen into 65% and 35% sections, used in `ProblemDetailView`.

Sources: [src/tlmc_terminal/ui/theme.py:44-121](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/theme.py#L44-L121), [src/tlmc_terminal/ui/theme.py:330-372](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/theme.py#L330-L372)

## Navigation and View Management

Navigation is managed via the `AppShellScreen`, which maintains a history of `NavEntry` objects. Users can navigate across all 12 primary views using hotkeys (`1–9`, `0`, `s`, `g`) or the Command Palette (`Ctrl+P`).

### Sequence of View Switching

When a user triggers a navigation action, the shell updates the workspace host and manages the lifecycle of the view components.

```mermaid
sequenceDiagram
    participant U as User
    participant S as AppShellScreen
    participant W as WorkspaceHost
    participant V as NewView

    autonumber
    U->>S: Press Hotkey (e.g., '3' for Tasks)
    S->>S: push_view("tasks")
    S->>W: remove_children()
    S->>+V: __init__(data)
    S->>W: mount(V)
    V-->>W: compose()
    Note over S,V: View is now active in Workspace
```

Sources: [src/tlmc_terminal/ui/shell.py:114-151](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/shell.py#L114-L151), [src/tlmc_terminal/ui/views/task_detail.py:38-84](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/task_detail.py#L38-L84)

## Specialized UI Components

The application includes several custom widgets designed for technical data visualization and interaction.

### Data Presentation Components
*   **DataTablePager:** Provides pagination controls for large datasets in `DataTable` widgets.
*   **MarkdownMathView:** Renders Markdown content with support for LaTeX math transcription.
*   **CodeViewer:** A specialized widget for viewing source code (e.g., Lean 4) with syntax highlighting and "sorry/admit" detection.
*   **StatusBadge:** A color-coded indicator for task or PR states (e.g., `SUCCESS`, `FAILED`, `RUNNING`).

Sources: [src/tlmc_terminal/ui/views/system.py:1-54](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/system.py#L1-L54), [src/tlmc_terminal/ui/views/problem_detail.py:1-57](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/problem_detail.py#L1-L57), [src/tlmc_terminal/ui/views/task_detail.py:1-58](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/task_detail.py#L1-L58)

### Information Density and Formatting
The TUI uses Unicode characters to create visual elements like progress bars and charts:
*   **Funnel Segments:** Unicode blocks (`█`, `░`) used in `OverviewView` to show lifecycle stages.
*   **Braille Charts:** Used in `AccountDetailDrawer` for quota history.
*   **Redis Watermarks:** Visual bars in `SystemView` showing memory/usage levels.

Sources: [src/tlmc_terminal/ui/views/system.py:18-22](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/system.py#L18-L22), [src/tlmc_terminal/ui/views/overview.py:1-62](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/overview.py#L1-L62), [tests/test_i18n_and_utils.py:44-94](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/tests/test_i18n_and_utils.py#L44-L94)

## Layout Responsiveness

The TUI implements a 3-tier responsive layout based on terminal width:
1.  **Wide (>=120 cols):** Full sidebar and multi-column grids.
2.  **Medium (90–119 cols):** Collapsed sidebar and adjusted grid spacing.
3.  **Narrow (<90 cols):** Hidden sidebar and stacked vertical layouts.

Sources: [README.md:1-19](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L19), [src/tlmc_terminal/ui/theme.py:348-365](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/theme.py#L348-L365)

## Summary

The TUI Components and Theming system provides a robust framework for building a complex, data-heavy terminal interface. By combining Textual's reactive architecture with custom TCSS styling and specialized widgets like `MarkdownMathView` and `CodeViewer`, the project delivers a professional-grade interface that remains functional across diverse terminal environments and languages.

Sources: [src/tlmc_terminal/ui/app.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/app.py), [src/tlmc_terminal/ui/theme.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/theme.py)

---

## Related Chapters

- [I18n & Localization](./10-i18n-localization.md)
