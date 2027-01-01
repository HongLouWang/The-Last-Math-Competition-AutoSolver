---
title: "Web Frontend: React & Vite"
outline: deep
---

# Web Frontend: React & Vite

<details>
<summary>Relevant Source Files</summary>

- [`dashboard-frontend/src/App.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/App.tsx)
- [`dashboard-frontend/src/features/overview/OverviewPage.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/overview/OverviewPage.tsx)

</details>

The TLMC AutoSolver Dashboard Frontend is a modern web application built using React 19, TypeScript, and Vite. It serves as the primary graphical interface for monitoring and controlling the TLMC AutoSolver pipeline, providing real-time insights into mathematical conjecture solving tasks, AI resource usage, and GitHub submission statuses.

The frontend is designed for high performance and portability, featuring a zero-external-CDN architecture where all assets (fonts, styles, and math rendering engines) are self-hosted. It communicates with a Django-based backend via a REST API and handles complex data visualization, including LaTeX mathematical formulas and detailed AI execution traces.

Sources: [dashboard-frontend/package.json:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/package.json#L1-L10), [dashboard-frontend/README.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L1-L15), [dashboard-frontend/README.zh-CN.md:10-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L10-L20)

## Core Technology Stack

The application leverages a modern frontend ecosystem to ensure type safety, responsive design, and efficient rendering of technical content.

| Category | Technology | Purpose |
| :--- | :--- | :--- |
| **Framework** | React 19 | Component-based UI library |
| **Build Tool** | Vite 6 | Fast development server and bundling |
| **Language** | TypeScript 5.7 | Static typing and code quality |
| **Styling** | Tailwind CSS 4 | Utility-first CSS framework |
| **Icons** | Lucide React | Consistent vector iconography |
| **Math** | KaTeX | High-performance LaTeX rendering |
| **State/Data** | Custom `useResource` | Hook-based API data fetching and polling |

Sources: [dashboard-frontend/package.json:25-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/package.json#L25-L55), [dashboard-frontend/README.zh-CN.md:70-79](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L70-L79)

## Architecture and Data Flow

The frontend operates as a Single Page Application (SPA) that interacts with the AutoSolver backend. It uses a hash-based routing system to manage navigation and state synchronization with the URL.

### System Topology

The following diagram illustrates how the frontend integrates into the broader AutoSolver ecosystem:

```mermaid
graph TD
    User([User Browser])
    
    subgraph FrontendContainer [Frontend: Nginx]
        StaticAssets["Static Assets: JS/CSS/Fonts"]
        ConfigJS["config.js: Runtime Env"]
    end
    
    subgraph BackendServices [Backend Services]
        DjangoSrv[Django Dashboard Server]
        Redis[(Redis Streams)]
        Postgres[(PostgreSQL)]
    end

    User -. "Load SPA" .-> StaticAssets
    User -. "API Requests /auth/login" .-> DjangoSrv
    DjangoSrv -. "Signed Control RPC (Reads & Writes)" .-> Redis
    Redis -. "tlmc:ctl:req / tlmc:ctl:rep:<id>" .-> AutoSolver["AutoSolver (tlmc run control)"]
    AutoSolver -. "SQL Queries & Mutations" .-> Postgres
    FrontendContainer -- Proxy /api --> DjangoSrv
```

Sources: [dashboard-frontend/README.md:25-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L25-L45), [dashboard-frontend/README.zh-CN.md:30-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L30-L50)

### Authentication and Session Management

Access is protected by an "Access Key Gate." Upon successful login, an opaque session token is stored in `localStorage` and included in subsequent API requests.

```mermaid
sequenceDiagram
    participant U as User
    participant F as Frontend
    participant B as Backend API
    
    U->>+F: Access Dashboard
    alt No Session Token
        F->>U: Show Unlock Screen
        U->>+F: Enter Access Key
        F->>+B: POST /api/auth/login
        B-->>F: 200 OK (Session Token)
        deactivate F
        F->>F: Save to localStorage (tlmc.session)
    end
    F->>+B: GET /api/v1/status (Auth: Bearer) & GET /healthz
    B-->>F: System Status & Data
    deactivate F
    F-->>U: Render Overview
```

Sources: [dashboard-frontend/README.md:50-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L50-L60), [dashboard-frontend/README.zh-CN.md:55-65](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L55-L65)

## Functional Modules

### 1. Monitoring & Overview
The `OverviewPage` provides a high-level KPI strip and an interactive lifecycle funnel. It tracks synced problems, active tasks, and items ready for approval. It also includes a `QuotaPanel` for monitoring AI spending and account health.

*   **KPIs:** Synced problems, active tasks, ready-to-approve count, and merged/submitted totals.
*   **Lifecycle Funnel:** Visualizes the progression of problems through the solver pipeline.
*   **Active Tasks:** A real-time table of currently running agent processes.

Sources: [dashboard-frontend/src/features/overview/OverviewPage.tsx:15-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/overview/OverviewPage.tsx#L15-L45), [dashboard-frontend/src/i18n/messages/en.ts:100-120](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L100-L120)

### 2. Task & Problem Detail
The `TaskDetailPage` and `PrDetailSheet` offer deep inspection of specific solver runs.
*   **Agent Trace:** Displays a 6-dimensional token usage breakdown and cost analysis.
*   **Artifact Explorer:** Allows browsing generated files like Lean proofs and `report.pdf`.
*   **Mathematical Rendering:** Uses `MarkdownMath` to render problem statements and proofs with KaTeX.

Sources: [dashboard-frontend/src/features/tasks/TaskDetailPage.tsx:40-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskDetailPage.tsx#L40-L55), [dashboard-frontend/src/components/domain/PrDetailSheet.tsx:45-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/components/domain/PrDetailSheet.tsx#L45-L60)

### 3. Context Search
The `ContextPage` implements a full-text search (FTS) interface for archived agent steps. It allows developers to query "thinking" logs, tool calls, and results across all historical tasks.

```mermaid
graph TD
    SearchInput["Search Query: q"]
    Filters["Filters: ProblemID, TaskID, Agent"]
    
    subgraph SearchLogic [Search Execution]
        APIReq["GET /api/v1/ctx/search"]
        Highlight["Highlight <<...>> markers"]
    end
    
    Results[Search Hits List]
    
    SearchInput --> APIReq
    Filters --> APIReq
    APIReq --> Highlight
    Highlight --> Results
```

Sources: [dashboard-frontend/src/features/context/ContextPage.tsx:40-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/context/ContextPage.tsx#L40-L55)

### 4. Statistics and Analytics
The `StatsPage` provides temporal analysis of the system's performance. It supports various time ranges (e.g., 24h, 7d, 30d) and custom date pickers, converting browser local time to UTC for API compatibility.

*   **Usage Tracking:** AI token consumption and USD costs.
*   **Success Rates:** Outcomes of solver attempts and review rounds.
*   **Trend Analysis:** Visualizes system activity over time.

Sources: [dashboard-frontend/src/features/stats/StatsPage.tsx:35-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/stats/StatsPage.tsx#L35-L55)

## Internationalization (i18n) and Theming

The frontend supports English (`en`) and Simplified Chinese (`zh`) through a custom `I18nProvider`. Localization keys cover everything from navigation to complex telemetry status banners.

Theming is handled via a "three-state" system:
1.  **Dark Carbon:** The default high-contrast dark mode.
2.  **Light Academic Paper:** A light mode designed for readability of mathematical proofs.
3.  **System:** Follows the OS `prefers-color-scheme` setting.

Sources: [dashboard-frontend/README.zh-CN.md:70-79](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L70-L79), [dashboard-frontend/src/i18n/messages/en.ts:70-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L70-L100)

## Deployment and Environment Configuration

The application is containerized using `nginx:1.27-alpine`. Configuration is injected at runtime via a `config.js` file, allowing the same build to be deployed across different environments.

| Variable | Description | Default |
| :--- | :--- | :--- |
| `FRONTEND_PORT` | The port Nginx listens on | `8012` |
| `FRONTEND_API_BASE_URL` | External API origin for cross-origin setups | `""` (Same-origin) |
| `FRONTEND_BACKEND_UPSTREAM` | Upstream URL for Nginx proxying to Django | N/A |

Sources: [dashboard-frontend/README.md:30-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L30-L45), [dashboard-frontend/README.zh-CN.md:35-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L35-L45)

## Summary

The TLMC AutoSolver Web Frontend is a specialized tool for managing AI-driven mathematical proving. By combining React's component model with robust TypeScript typing and high-performance rendering libraries like KaTeX, it provides a professional-grade interface for monitoring complex pipelines. Its architecture emphasizes self-hosting and security, ensuring that sensitive AI control channels remain protected while providing deep visibility into the solver's internal logic.

---

## Related Chapters

- [Dashboard Server & MCP Integration](./09-dashboard-server-mcp.md)
