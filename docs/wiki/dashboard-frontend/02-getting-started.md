---
title: "Getting Started"
outline: deep
---

# Getting Started

<details>
<summary>Relevant Source Files</summary>

- [`package.json`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/package.json)
- [`vite.config.ts`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/vite.config.ts)
- [`src/test/setup.ts`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/test/setup.ts)

</details>

The TLMC AutoSolver Dashboard Frontend is a React-based web application built with TypeScript and Vite. It serves as the management console for the [TLMC AutoSolver](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver) pipeline, providing a centralized interface for monitoring AI-driven math problem solving, managing GitHub integrations, and configuring routing for various AI models and providers.

The dashboard is designed to run as a standalone container or alongside a Django-based backend server. It features a robust access-control system, bilingual support (English and Simplified Chinese), and a zero-external-CDN architecture to ensure privacy and self-hosting compatibility.

Sources: [package.json:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/package.json#L1-L10), [README.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L1-L15), [README.zh-CN.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L1-L15)

## Environment Setup and Installation

The project requires Node.js version 22 or higher. It utilizes Vite as the build tool and Vitest for unit testing.

### Local Development
To set up the development environment, execute the following commands:

```bash
npm install
npm test
npm run dev
```

By default, the development server listens on `http://127.0.0.1:5173`. It is configured to proxy API requests (`/api`) and health checks (`/healthz`) to the backend server at `http://127.0.0.1:8011`.

Sources: [package.json:18-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/package.json#L18-L25), [README.md:17-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L17-L25)

### Docker Deployment
The frontend can be deployed independently using Docker. The image is based on `nginx:1.27-alpine` and runs under a non-privileged UID (1000).

| Variable | Description | Default |
| :--- | :--- | :--- |
| `FRONTEND_HOST` | Bind address inside the container | `127.0.0.1` |
| `FRONTEND_PORT` | Listening port | `8012` |
| `FRONTEND_API_BASE_URL` | External API origin | `""` (same-origin) |
| `FRONTEND_BACKEND_UPSTREAM` | Upstream URL for Nginx proxying | N/A |

Sources: [README.md:27-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L27-L45), [README.zh-CN.md:27-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L27-L45)

## Authentication and Access Control

The dashboard implements an "Access Key Gate." Upon the first visit, the frontend blocks all views until the user provides a valid access key.

### Authentication Flow
The following diagram illustrates the authentication and session persistence logic:

```mermaid
sequenceDiagram
    participant U as User
    participant F as Frontend
    participant B as Backend API
    participant L as LocalStorage

    U->>+F: Access Dashboard
    F->>L: Check tlmc.session
    alt No Session
        F->>U: Show Unlock Screen
        U->>F: Enter Access Key
        F->>+B: POST /api/auth/login
        B-->>F: Opaque Session Token
        deactivate F
        F->>L: Store token in tlmc.session
    end
    F->>+B: GET /api/v1/* (with Bearer Token)
    B-->>F: Data Response
    F->>U: Render View
```

Once authenticated, the session token is sent in the `Authorization` header as a `Bearer` token for all subsequent API requests to `/api/v1/*`.

Sources: [README.md:54-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L54-L60), [README.zh-CN.md:54-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L54-L60)

## Core Architecture and Data Flow

The application is structured into "Monitor Views" for observation and "Control Views" for system management. Data is fetched using a custom `useResource` hook which supports polling for real-time updates.

### System Components

| Component | Purpose | Source File |
| :--- | :--- | :--- |
| `Overview` | Displays KPIs, lifecycle funnel, and active tasks. | [src/features/overview/OverviewPage.tsx](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/overview/OverviewPage.tsx) |
| `GitHub` | Manages Personal Access Tokens (PATs) and fork settings. | [src/features/github/GitHubPage.tsx](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/github/GitHubPage.tsx) |
| `Config` | Handles system-wide settings like concurrency and isolation. | [src/features/config/ConfigPage.tsx](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/config/ConfigPage.tsx) |
| `Tasks` | Monitors individual agent runs and artifact generation. | [src/features/tasks/TaskDetailPage.tsx](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskDetailPage.tsx) |

### Data Polling Logic
Critical views like the `Overview` and `TaskDetail` utilize automated polling to maintain up-to-date status without manual refreshes.

```mermaid
graph TD
    A[Component Mount] --> B{useResource Hook}
    B --> C[Initial Fetch]
    C --> D[Render Data]
    D --> E[Wait pollMs]
    E --> F[Background Reload]
    F --> D
    F -- Error --> G[Display Error Card]
    G --> H[Manual Retry]
    H --> F
```

Sources: [src/features/overview/OverviewPage.tsx:15-35](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/overview/OverviewPage.tsx#L15-L35), [src/features/tasks/TaskDetailPage.tsx:40-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskDetailPage.tsx#L40-L45)

## Feature Configuration

### GitHub Integration
The `GitHubPage` allows users to manage a pool of GitHub accounts. These accounts are used for syncing problems and submitting solutions via Pull Requests.

Key fields for GitHub configuration include:
- **GitHub ID**: The username associated with the PAT.
- **Fork Repo**: The repository where solutions will be pushed.
- **Token**: The PAT with `sync` and `submit` permissions.
- **Priority/Concurrency**: Settings to control the load on specific accounts.

Sources: [src/features/github/GitHubPage.tsx:25-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/github/GitHubPage.tsx#L25-L45), [README.md:72-74](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L72-L74)

### System Configuration
The slimmed `ConfigPage` manages static system and daemon parameters of AutoSolver (while all AI model selection, profiles, and `thinking_effort` settings live in the dedicated `AI & Routing` workbench at `#/routing`):
- **Parallelism & Polling**: `max_parallel`, `triage.batch_size`, `accounts.quota_cache_seconds`, `submit.mode`, `dry_run`, and sync/PR polling intervals.
- **Review Policy**: `review.mode`, `review.max_rounds`, and `review.independence` (`distinct_provider` | `distinct_model` | `none`).
- **Protected Operational Boundaries**: `isolation.*` (filesystem and network sandboxing), `upstream_repo`, `lean.*` toolchain settings, `accounts.*` refresh/cooldown timers, and `control.*` RPC timeouts.

Sources: [src/features/config/ConfigFullCoverage.test.tsx:10-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/config/ConfigFullCoverage.test.tsx#L10-L45), [src/features/config/ConfigAndRework.test.tsx:11-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/config/ConfigAndRework.test.tsx#L11-L25)

## User Interface Customization

The dashboard supports deep customization of the user experience through local storage persistence.

- **Three-State Theme**: Users can toggle between "Dark Carbon", "Light Academic Paper", and "System" modes. This is stored in `localStorage` under `tlmc.theme`.
- **Bilingual UI**: Supports English (`en`) and Simplified Chinese (`zh`), persisted under `tlmc.locale`.
- **Self-Hosted Assets**: All fonts (Geist, JetBrains Mono) and KaTeX styles are bundled locally to ensure the dashboard functions in air-gapped or privacy-sensitive environments.

Sources: [README.md:80-88](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L80-L88), [package.json:37-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/package.json#L37-L45), [README.zh-CN.md:79](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L79)

## Summary

Getting started with the TLMC AutoSolver Dashboard involves setting up the Node.js environment or deploying via Docker, followed by unlocking the interface using a configured access key. Once inside, users can configure AI model routing, manage GitHub credentials, and monitor the automated math-solving pipeline through the Overview and Task views. The system's architecture emphasizes local persistence for settings and real-time data synchronization with the AutoSolver backend.

---

## Related Chapters

- [Docker Deployment Strategies](./10-docker-deployment-strategies.md)
