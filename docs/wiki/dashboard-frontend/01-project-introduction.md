---
title: "Project Introduction"
outline: deep
---

# Project Introduction

<details>
<summary>Relevant Source Files</summary>

- [`README.md`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md)
- [`README.zh-CN.md`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md)

</details>

The TLMC AutoSolver Dashboard Frontend is a web-based control console built with React, TypeScript, and Vite. It serves as the user interface for the **The Last Math Competition (TLMC) AutoSolver** project, specifically designed to monitor and manage automated AI agents that solve mathematical problems, generate Lean proofs, and submit LaTeX reports. The dashboard provides real-time visibility into the problem lifecycle, agent execution traces, and GitHub pull request (PR) statuses.

Sources: [README.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L1-L10), [README.zh-CN.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L1-L10)

## System Architecture

The frontend is designed as a standalone Single Page Application (SPA) that interacts with a Django-based Dashboard Server via a REST API. It supports containerized deployment using Nginx and can be integrated into a larger infrastructure involving Apache reverse proxies.

### Component Interaction Flow

The following diagram illustrates how the frontend interacts with the backend and external services like GitHub.

```mermaid
graph TD
    User[User Browser]
    FE[React Frontend]
    Auth[Access Key Gate]
    API[Django API Server]
    DB[("PostgreSQL / Redis")]
    AS[AutoSolver Daemon]
    GH[GitHub API]

    User --> FE
    FE --> Auth
    Auth -- "POST /api/auth/login" --> API
    FE -- "Authorization: Bearer" --> API
    API <--> DB
    AS <--> DB
    FE -- "Proof Links" --> GH
```

Sources: [README.md:54-65](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L54-L65), [README.zh-CN.md:45-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L45-L55)

## Core Functional Modules

The dashboard is divided into Monitor Views for observation and Control Views for system management.

### Monitor Views
These views provide insights into the current state of the mathematical problem-solving pipeline.

| View | Description | Key Features |
| :--- | :--- | :--- |
| **Overview** | High-level KPI dashboard. | Lifecycle funnel, active tasks, and quota spending. |
| **Problems** | Problem management interface. | KaTeX rendering, triage notes, and `UNPROVABLE.md` inspection. |
| **Tasks** | Detailed execution tracking. | Pipeline inspector, artifact explorer, and agent traces. |
| **Pull Requests** | GitHub submission tracking. | PR status, merge history, and proof link generation. |

Sources: [README.md:71-85](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L71-L85), [src/features/overview/OverviewPage.tsx:15-35](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/overview/OverviewPage.tsx#L15-L35)

### Control Views
These views allow operators to configure the AI agents and infrastructure.

*   **AI & Routing:** Manages AI providers (e.g., OpenAI, Anthropic), model pricing, and role-based routing (Triage, Prover, Reviewer).
*   **GitHub:** Manages Personal Access Tokens (PAT), fork configurations, and rate limits.
*   **System & Config:** Monitors daemon heartbeats, Redis watermarks, and system-wide safety isolation knobs.

Sources: [README.md:86-88](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L86-L88), [src/features/github/GitHubPage.tsx:17-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/github/GitHubPage.tsx#L17-L40)

## Data Flow: Problem to Submission

The system follows a structured sequence from identifying a problem to submitting a verified proof.

```mermaid
sequenceDiagram
    participant U as User
    participant F as Frontend
    participant A as API Server
    participant G as GitHub

    U->>+F: View Problem Detail
    F->>+A: GET /api/v1/problems/{id}
    A-->>F: Problem Data + Tasks
    deactivate F
    F->>+A: GET /api/v1/tasks/{id}/artifacts
    A-->>F: Lean/PDF Artifacts
    U->>F: Click "View Main.lean"
    F->>G: Redirect to GitHub Blob URL
    Note over F,G: URL built via buildGithubProofLinks
```

Sources: [src/features/problems/ProblemDetailPage.tsx:147-181](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/problems/ProblemDetailPage.tsx#L147-L181), [src/features/tasks/ArtifactExplorerPane.tsx:30-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/ArtifactExplorerPane.tsx#L30-L55), [src/utils/githubLinks.ts:58-76](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/utils/githubLinks.ts#L58-L76)

## Technical Implementation Details

### GitHub Link Generation
The frontend dynamically constructs links to GitHub repositories to allow users to inspect the code and reports generated by AI agents. This logic handles various repository structures, including forks and upstream mirrors.

Sources: [src/utils/githubLinks.ts:1-76](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/utils/githubLinks.ts#L1-L76)

### Internationalization and Theming
The application supports a bilingual interface (English and Simplified Chinese) and a three-state theme system (Dark Carbon, Light Academic Paper, and System).

*   **Localization:** Persisted in `localStorage` as `tlmc.locale`.
*   **Theming:** Persisted in `localStorage` as `tlmc.theme`.
*   **Assets:** All fonts (Geist, JetBrains Mono) and KaTeX styles are self-hosted to ensure zero external CDN dependencies.

Sources: [README.md:88](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L88), [src/i18n/messages/en.ts:67-133](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L67-L133), [src/i18n/messages/zh.ts:922-1015](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L922-L1015)

## Deployment Configuration

The frontend can be configured via environment variables or a runtime `config.js` file.

| Variable | Description | Default |
| :--- | :--- | :--- |
| `FRONTEND_PORT` | Port the Nginx container listens on. | `8012` |
| `FRONTEND_API_BASE_URL` | External API source address. | `""` (Same origin) |
| `VITE_API_BASE` | Build-time API base URL. | Defined in `.env` |

Sources: [README.md:38-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L38-L50), [README.zh-CN.md:25-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L25-L40)

## Summary
The TLMC AutoSolver Dashboard Frontend provides a robust, localized, and themeable interface for managing complex AI-driven mathematical proof workflows. By integrating deeply with GitHub and providing granular visibility into agent traces and artifacts, it enables developers and researchers to monitor the "The Last Math Competition" automation pipeline effectively.

---

## Related Chapters

- [Frontend Architecture](./03-frontend-architecture.md)
