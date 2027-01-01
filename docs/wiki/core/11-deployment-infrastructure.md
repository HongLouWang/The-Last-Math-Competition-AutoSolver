---
title: "Deployment & Infrastructure"
outline: deep
---

# Deployment & Infrastructure

<details>
<summary>Relevant Source Files</summary>

- [`docker/compose.app.yaml`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/docker/compose.app.yaml)
- [`docker/infra/compose.yaml`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/docker/infra/compose.yaml)
- [`config.example.json`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/config.example.json)

</details>

The TLMC AutoSolver infrastructure is designed as a containerized, distributed system capable of managing high-concurrency AI agent workflows. It leverages Docker for environment isolation, PostgreSQL for persistent state management, and Redis for ephemeral coordination and real-time control. The architecture supports both local development and production-grade deployments through modular Docker Compose configurations.

The system is built to handle the lifecycle of formal mathematical proofs, requiring a specialized toolchain including Lean 4 and LaTeX, which are integrated into the core application environment.

## Infrastructure Architecture

The project utilizes a decoupled architecture where the application logic is separated from the backing services. This allows for flexible deployment strategies, ranging from single-node Docker setups to connecting with external managed databases.

### System Components

The following diagram illustrates the high-level relationship between the core application, the infrastructure services, and the external interfaces.

```mermaid
graph TD
    subgraph AppContainer [TLMC App Container]
        Core["Core Engine / CLI"]
        Workers[Task Workers]
        Services[Background Services]
    end

    subgraph Infra [Infrastructure Services]
        PG[(PostgreSQL)]
        RD[(Redis)]
    end

    subgraph External [External Interfaces]
        GH[GitHub API]
        AI[AI Providers]
        DS["Dashboard / TUI"]
    end

    Core -- "State/Persistence" --> PG
    Workers -- "Locks/Leases" --> RD
    Services -- "Coordination" --> RD
    Core -- "Sync/Submit" --> GH
    Workers -- "Inference" --> AI
    DS -- "Redis Streams" --> RD
```
Sources: [README.md:139-179](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L139-L179), [AGENTS.md:34-66](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L34-L66), [docker/compose.app.yaml](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/docker/compose.app.yaml)

### Process Layout

Background services are managed via `supervisord` within the application container. This ensures that various specialized processes—such as the scheduler, account manager, and PR tracker—run concurrently and are automatically restarted if they fail.

| Process | Role |
| :--- | :--- |
| **account-manager** | Supervisord singleton: refreshes OAuth tokens, manages quotas/cooldowns, and quarantines `needs_reauth` credentials. |
| **scheduler** | Supervisord singleton: claims problems and launches worker processes based on available slots. |
| **resumer** | Supervisord daemon: restarts crashed tasks, resumes paused tasks, and retries pending submissions. |
| **pr-tracker** | Supervisord daemon: polls GitHub for PR status updates (merged/closed) and invokes `hooks.py`. |
| **pr-rework** | Supervisord daemon: detects rejected PRs, summarizes feedback, and spawns rework tasks. |
| **control** | Supervisord daemon: serves signed Redis RPC (`tlmc:ctl:req` / `tlmc:ctl:rep:<id>`) for Dashboard, Terminal, and `/mcp`. |
| **archiver** | Supervisord daemon: consumes `tlmc:archive:queue`, archives transcripts, and builds the `agent_steps` FTS index. |
| **worker** | Per-task subprocess (spawned in its own session): drives Prover -> Checker -> Reviewer -> Submit. |
| **triage** | On-demand batch subprocess (`tlmc triage-batch`): scores unscored problems into `problems.triage_score`. |

Sources: [AGENTS.md:34-66](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L34-L66), [AGENTS.zh-CN.md:34-66](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L34-L66)

## Deployment Modes

The system provides multiple deployment pathways to accommodate different environments and resource availability.

### Option A: Docker Compose (Recommended)

The standard deployment uses `docker compose` to orchestrate the application and its dependencies. The configuration is split into functional layers:

1.  **Core Infrastructure:** Defined in `docker/infra/compose.yaml`, containing PostgreSQL and Redis.
2.  **Application:** Defined in `docker/compose.app.yaml`, containing the main `tlmc` logic.
3.  **Unified Stack:** The root `compose.yaml` combines these for a one-click setup.

```bash
# Deploying the full stack
docker compose up -d

# Deploying only infrastructure
./scripts/deploy.sh --infra-only
```
Sources: [README.md:49-117](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L49-L117), [tests/test_docker_configs.py:44-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/tests/test_docker_configs.py#L44-L100)

### Option B: Local Python Environment

For faster development cycles, the system can run directly on a host with Python 3.12+. This requires manually managed PostgreSQL and Redis instances.

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/tlmc init
.venv/bin/tlmc db upgrade
```
Sources: [README.md:96-158](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L96-L158), [AGENTS.md:1-46](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L1-L46)

## Data Persistence & State Management

The system distinguishes between persistent data, ephemeral coordination state, and runtime artifacts.

### Storage Locations

| Data Type | Storage Engine / Path | Description |
| :--- | :--- | :--- |
| **Persistent State** | PostgreSQL (`tlmc` schema) | Routing & account pools, problems, tasks, rounds, artifacts, revisions, and events. |
| **Coordination** | Redis (prefix `tlmc:`) | Heartbeats, locks, account leases, and the control channel. |
| **Secrets** | `SK/sk.json` / Env Vars | API keys, database URLs, and master encryption keys. |
| **Runtime Files** | `var/runs/` | Task-specific workspaces, including Lean code and LaTeX reports. |
| **Toolchains** | `var/lean-template/` | Prebuilt Mathlib and Lean 4 template environment. |

Sources: [AGENTS.md:68-102](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L68-L102), [AGENTS.zh-CN.md:68-95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L68-L95), [src/tlmc/lean_template.py:1-64](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/lean_template.py#L1-L64)

### Database Migrations

Database schema changes are managed through Alembic. The `tlmc db upgrade` command is used to bring the PostgreSQL schema to the latest version, which also seeds default providers and role routes.

Sources: [README.md:118-158](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L118-L158), [AGENTS.md:34-66](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L34-L66)

## Configuration & Environment

Configuration is handled through a hierarchy where environment variables take precedence over the `SK/sk.json` file and `config.json`.

### Key Environment Variables

| Variable | Description | Default / Example |
| :--- | :--- | :--- |
| `TLMC_PG_URL` | Full PostgreSQL connection string | `postgresql://tlmc:tlmc@127.0.0.1:5432/tlmc` |
| `TLMC_REDIS_URL` | Full Redis connection string | `redis://127.0.0.1:6379/0` |
| `TLMC_AUTOSTART` | Safety lock for background services | `0` (Disabled) |
| `TLMC_CODING_AGENTS` | Selection of agent CLIs to install | `all` |

Sources: [README.md:49-117](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L49-L117), [tests/test_docker_configs.py:44-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/tests/test_docker_configs.py#L44-L100)

### Security & Isolation

The infrastructure implements several security boundaries:
*   **Credential Encryption:** Sensitive tokens in PostgreSQL are encrypted using AES-256-GCM.
*   **Safety Lock:** Background services will not start unless the `var/autostart` file exists or `TLMC_AUTOSTART` is set.
*   **Reviewer Sandbox:** Review tasks are isolated in `var/reviews/` to prevent memory leakage between the prover and the reviewer.

Sources: [README.md:40-61](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L40-L61), [README.zh-CN.md:75-163](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L75-L163), [AGENTS.md:1-46](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L1-L46)

## Lean 4 Toolchain Infrastructure

A critical part of the infrastructure is the automated management of the Lean 4 environment. The system maintains a "template" directory that contains a prebuilt version of Mathlib to avoid redundant downloads and compilations for every task.

```mermaid
sequenceDiagram
    participant W as Worker
    participant T as Template Manager
    participant L as Lean/Lake
    
    W->>+T: Request Workspace
    T->>T: Check .tlmc-stamp
    alt Stamp Missing/Mismatch
        T->>L: lake update
        T->>L: lake exe cache get
        T->>L: lake build
        T->>T: Write new stamp
    end
    T-->>W: Template Path
    W->>W: Hard-link .lake/packages
```
Sources: [src/tlmc/lean_template.py:1-64](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/lean_template.py#L1-L64), [src/tlmc/workspace.py:75-124](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L75-L124)

## Summary

The TLMC AutoSolver infrastructure provides a robust, multi-layered environment for executing complex AI-driven formal verification tasks. By combining Docker containerization with a structured process layout and a centralized state management system (PostgreSQL/Redis), it ensures that the pipeline is both scalable and resilient. The inclusion of automated toolchain management for Lean 4 and LaTeX further streamlines the deployment process, allowing developers to focus on agent logic rather than environment configuration.

---

## Related Chapters

- [Quickstart & Installation](./02-quickstart-guide.md)
