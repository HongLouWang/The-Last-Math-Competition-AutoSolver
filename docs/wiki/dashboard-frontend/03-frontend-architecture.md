---
title: "Frontend Architecture"
outline: deep
---

# Frontend Architecture

<details>
<summary>Relevant Source Files</summary>

- [`src/main.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/main.tsx)
- [`src/App.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/App.tsx)
- [`src/app/AppShell.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/app/AppShell.tsx)
- [`src/app/router.ts`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/app/router.ts)

</details>

The TLMC AutoSolver Dashboard Frontend is a modern web application built using React 19, TypeScript, and Vite. It serves as the primary control and monitoring interface for the TLMC AutoSolver pipeline, providing real-time visibility into mathematical problem-solving tasks, AI agent traces, and system configurations. The architecture is designed for independent deployment via Docker while maintaining a seamless connection to a Django-based backend server.

Sources: [package.json:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/package.json#L1-L10), [README.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L1-L15)

## Core Technology Stack

The frontend utilizes a specialized stack to handle complex data visualization and mathematical rendering:

| Category | Technology | Purpose |
| :--- | :--- | :--- |
| **Framework** | React 19 | Component-based UI library |
| **Build Tool** | Vite 6 | Fast development server and bundling |
| **Styling** | Tailwind CSS 4 | Utility-first CSS framework with CSS variables |
| **Math Rendering** | KaTeX | High-performance LaTeX math typesetting |
| **Icons** | Lucide React | Consistent vector iconography |
| **State/Data** | Custom Hooks (`useResource`) | Resource-based data fetching and polling |

Sources: [package.json:25-56](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/package.json#L25-L56), [src/styles/tokens.css:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/styles/tokens.css#L1-L10)

## Application Entry and Routing

The application uses a hash-based routing system (`#/`) to manage navigation without requiring complex server-side redirection. The `DashboardRouter` component acts as the central switchboard, mapping URL paths to specific feature pages.

### Navigation Flow

The following diagram illustrates how the application resolves routes and wraps them in global providers:

```mermaid
graph TD
    A[index.html] --> B[App.tsx]
    B --> C{Global Providers}
    C --> D[ThemeProvider]
    C --> E[I18nProvider]
    C --> F[ToastProvider]
    F --> G[AuthGate]
    G --> H[TelemetryProvider]
    H --> I[DashboardRouter]
    I --> J{Path Match}
    J -->|/| K[OverviewPage]
    J -->|/problems| L[ProblemsPage]
    J -->|/tasks| M[TasksPage]
    J -->|/config| N[ConfigPage]
```

Sources: [src/App.tsx:24-56](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/App.tsx#L24-L56), [README.md:58-75](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L58-L75)

## Data Fetching and API Integration

The frontend communicates with the Django backend via a centralized API client. It uses a custom `useResource` hook for data synchronization, which supports automatic polling for real-time updates.

### API Configuration
- **Base URL**: Configurable via `VITE_API_BASE` at build time or `window.__TLMC_CONFIG__` at runtime.
- **Authentication**: Uses an opaque session token stored in `localStorage` (`tlmc.session`), sent via the `Authorization: Bearer <token>` header.
- **Polling**: Critical views like the Task Detail page use a 15-second polling interval to refresh status.

Sources: [src/api/client.ts](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/api/client.ts), [src/features/tasks/TaskDetailPage.tsx:44-46](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskDetailPage.tsx#L44-L46), [README.md:81-86](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L81-L86)

### Sequence: Authenticated Data Fetching

```mermaid
sequenceDiagram
    participant U as User
    participant G as AuthGate
    participant H as useResource Hook
    participant C as API Client
    participant B as Backend API

    U->>G: Access Page
    alt No Token
        G-->>U: Show Login Screen
    else Token Exists
        G->>H: Render Feature
        H->>+C: request(path)
        C->>C: Inject Bearer Token
        C->>+B: GET /api/v1/{path}
        B-->>C: JSON Response
        deactivate C
        C-->>H: Data Object
        H-->>U: Render UI
    end
```

Sources: [src/App.tsx:50-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/App.tsx#L50-L55), [README.md:81-84](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L81-L84), [src/api/client.ts](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/api/client.ts)

## State Management and Contexts

The architecture relies on several React Contexts to manage global concerns:

### 1. Telemetry Context
Monitors the health of the entire system, including PostgreSQL and Redis status. It provides a "Global Telemetry Bar" that shows if the AutoSolver is in `dry_run` mode or if the system is paused.
Sources: [src/app/TelemetryContext.tsx](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/app/TelemetryContext.tsx), [src/i18n/messages/en.ts:78-105](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L78-L105)

### 2. I18n Context
Handles bilingual support (English and Simplified Chinese). It persists the user's preference in `localStorage` under `tlmc.locale`.
Sources: [src/i18n/I18nContext.tsx](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/I18nContext.tsx), [README.md:88](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L88)

### 3. Theme Context
Manages a three-state theme system: **Dark Carbon** (default), **Light Academic Paper**, and **System**. Themes are implemented using CSS variables defined in `tokens.css`.
Sources: [src/styles/tokens.css:1-65](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/styles/tokens.css#L1-L65), [README.md:88](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L88)

## Design System and Styling

The project uses a strict design system based on CSS tokens. It prioritizes "Zero-CDN" self-hosting, bundling all fonts and assets locally to ensure functionality in isolated environments.

### Typography and Colors
- **Sans Font**: "Geist Variable"
- **Mono Font**: "JetBrains Mono Variable" (used for code and tabular numbers)
- **Status Colors**: Defined for `ok`, `info`, `ready`, `warn`, and `err` states, each with specific background and foreground variables.

Sources: [src/styles/tokens.css:1-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/styles/tokens.css#L1-L40), [README.md:88](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L88)

## Deployment Architecture

The frontend is designed to be containerized using Nginx. It can operate in two primary modes:

1.  **Standalone Docker**: Nginx serves static files and optionally proxies `/api` and `/healthz` to a backend upstream.
2.  **Host Docker + Apache**: Nginx binds to a local port (e.g., 8012), while a host-level Apache server handles SSL termination and routes traffic between the frontend container and the Django backend.

Sources: [README.md:21-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L21-L55)

### Container Request Flow

```mermaid
graph TD
    Client[Web Browser] --> Proxy{"Apache/Nginx"}
    Proxy -->|/| FE["Frontend Container:8012"]
    Proxy -->|/api/*| BE["Django Backend:8011"]
    Proxy -->|/static/*| BE
    FE -->|config.js| Client
    Client -->|REST API| BE
```

Sources: [README.md:51-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L51-L55), [README.zh-CN.md:43-47](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L43-L47)

---

## Related Chapters

- [State Management & Telemetry](./04-state-management-telemetry.md)
