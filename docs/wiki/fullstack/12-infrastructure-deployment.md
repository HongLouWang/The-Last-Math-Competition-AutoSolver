---
title: "Infrastructure & Docker Deployment"
outline: deep
---

# Infrastructure & Docker Deployment

<details>
<summary>Relevant Source Files</summary>

- [`core/compose.yaml`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/compose.yaml)
- [`core/docker/infra/compose.yaml`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/docker/infra/compose.yaml)

</details>

The TLMC AutoSolver project utilizes a containerized architecture to manage a complex pipeline for automated math competition solving. The infrastructure is designed to be modular, supporting both "one-click" full-stack deployments and standalone component execution. It integrates a Python-based core engine, a Django-based dashboard server, a React frontend, and persistent storage layers using PostgreSQL and Redis.

Sources: [core/README.md](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md), [dashboard-frontend/README.md](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md), [dashboard-server/README.md](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md)

## Deployment Architecture

The system supports multiple deployment topologies, ranging from local Python environments to multi-container Docker orchestration. The primary production-ready method is Docker Compose, which wires together the core solver, the web-based dashboard, and the necessary infrastructure services.

### System Component Overview

The following diagram illustrates the relationship between the various infrastructure components and their communication channels:

```mermaid
graph TD
    subgraph Client_Layer
        TUI[Terminal TUI]
        Web[Web Dashboard]
    end

    subgraph Application_Layer
        Core["Core Engine / Worker"]
        DServer[Dashboard Server]
    end

    subgraph Storage_Layer
        PG[(PostgreSQL)]
        RD[(Redis)]
    end

    Web -- HTTP/API --> DServer
    TUI -- HTTP/API --> DServer
    DServer -- "Signed RPC (tlmc:ctl:req / rep)" --> RD
    RD -- "XREADGROUP / RPUSH" --> Core
    Core -- SQL --> PG
    Core -- "Locks, Leases, Semaphores & Queues" --> RD
    DServer -. "Optional /healthz probe" .-> PG
    DServer -- Health Check --> RD
```

Sources: [core/README.md:139-179](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L139-L179), [dashboard-server/README.md:1-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L1-L60), [terminal/README.md:1-19](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L19)

## Docker Orchestration

The project provides several Docker Compose files to cater to different deployment needs. These configurations manage environment variables, volume persistence, and service dependencies.

### Compose File Variants

| File | Purpose | Key Services |
| :--- | :--- | :--- |
| `compose.yaml` | Unified Core + Infra deployment | `postgres`, `redis`, `app` |
| `docker/infra/compose.yaml` | Standalone infrastructure only | `postgres`, `redis` |
| `docker/compose.app.yaml` | Core application container only (external DB/Redis) | `app` |
| `docker/compose.dashboard.yaml` | Dashboard control plane & Web UI | `dashboard`, `frontend` |

Sources: [core/tests/test_docker_configs.py:44-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/tests/test_docker_configs.py#L44-L100)

### Core Engine Configuration (`tlmc`)
The core engine container is responsible for running the solver workers. It requires access to the PostgreSQL database for state persistence and Redis for heartbeats, locks, and the control channel.

*   **Security Lock:** The background services in the core container will not autostart unless the `var/autostart` file exists.
*   **Environment Variables:** Critical variables include `TLMC_PG_URL`, `TLMC_REDIS_URL`, and `TLMC_CONTROL_HMAC_KEY`.

Sources: [core/README.md:139-179](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L139-L179), [core/tests/test_docker_configs.py:44-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/tests/test_docker_configs.py#L44-L100)

## Database & State Management

The infrastructure relies on two primary data stores to maintain crash-resilient state and coordinate distributed tasks.

### Persistence Layer Logic

```mermaid
sequenceDiagram
    participant W as Worker (Core)
    participant R as Redis
    participant P as PostgreSQL

    W->>+P: Update Task State (Alembic)
    P-->>W: Success
    W->>+R: Update Heartbeat/Lease
    R-->>W: Success
    Note over W,R: Control via Redis Streams (tlmc:ctl:*)
```

*   **PostgreSQL:** Stores persistent state including problem data, task history, and encrypted credentials (AES-256-GCM).
*   **Redis:** Handles ephemeral data such as heartbeats, build semaphores, account leases, and the signed control channel (`tlmc:ctl:*`).

Sources: [core/README.zh-CN.md:75-163](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L75-L163), [core/README.md:40-61](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L40-L61)

## Dashboard Infrastructure

The dashboard is split into a backend server and a frontend UI, which can be deployed together or independently.

### Dashboard Server (Django)
The server acts as the API gateway. It communicates with the AutoSolver core over Redis Streams.
*   **Secrets:** Sensitive configurations like `Django_Secret_Key` and `allowed_hosts` are managed via `SK/sk.json`.
*   **Static Assets:** In production, static files are typically served via an external web server like Apache or Nginx.

Sources: [dashboard-server/README.md:1-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L1-L60)

### Dashboard Frontend (React + Nginx)
The frontend is packaged in an Nginx-based container (`nginx:1.27-alpine`).
*   **Reverse Proxy:** The internal Nginx can be configured to proxy `/api/` and `/healthz` requests to the backend upstream via `FRONTEND_BACKEND_UPSTREAM`.
*   **Self-Hosted Assets:** The deployment is designed for "Zero-CDN" operation, bundling all fonts (Geist, JetBrains Mono) and math typesetting (KaTeX) locally.

Sources: [dashboard-frontend/README.md:1-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L1-L60), [dashboard-frontend/README.zh-CN.md:1-79](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L1-L79)

## Security and Isolation

Infrastructure deployment includes several layers of security to protect against prompt injection and unauthorized access:

1.  **Filesystem Isolation:** Prover tasks can be run in isolated filesystems to prevent cross-task contamination.
2.  **Access Key Gate:** The frontend requires a `POST /api/auth/login` verification before granting access to the UI.
3.  **Credential Encryption:** All inference and GitHub credentials are stored in PostgreSQL using AES-256-GCM encryption.
4.  **Deterministic Gates:** Local checks (e.g., for `sorry` or build failures) are performed before involving AI reviewers to save quota and prevent leakage.

Sources: [core/README.md:40-61](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L40-L61), [dashboard-frontend/README.md:51-77](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L51-L77), [core/README.zh-CN.md:75-163](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L75-L163)

## Summary

The TLMC AutoSolver infrastructure provides a robust, containerized environment for mathematical proof generation. By leveraging Docker Compose, the project ensures that the core engine, stateful databases, and management interfaces are correctly wired with appropriate security boundaries and persistence mechanisms. The modular design allows for flexible scaling, from single-host Docker setups to distributed environments using standalone components.

---

## Related Chapters

- [Getting Started & Quickstart](./02-getting-started.md)
