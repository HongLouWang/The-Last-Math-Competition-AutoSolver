---
title: "Background Services & Process Layout"
outline: deep
---

# Background Services & Process Layout

<details>
<summary>Relevant Source Files</summary>

- [`src/tlmc/services/scheduler.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/services/scheduler.py)
- [`src/tlmc/services/account_manager.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/services/account_manager.py)
- [`src/tlmc/services/resumer.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/services/resumer.py)
- [`src/tlmc/services/pr_tracker.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/services/pr_tracker.py)

</details>

The `tlmc-core` system relies on a set of specialized background services to manage the lifecycle of mathematical conjecture solving. These services handle everything from account quota management and task scheduling to pull request tracking and automated rework. The architecture is designed to be crash-resilient, using PostgreSQL for persistent state and Redis for ephemeral coordination, heartbeats, and distributed locking.

Most services run as long-lived processes managed by `supervisord`, ensuring that the pipeline remains active even if individual workers or daemons encounter transient failures.

Sources: [AGENTS.md:37-46](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L37-L46), [README.md:49-51](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L49-L51)

## Process Architecture Overview

The system follows a distributed service model where specific responsibilities are decoupled into independent daemons. Coordination is achieved through a shared database and a Redis-based control plane.

```mermaid
graph TD
    subgraph "Control Plane"
        Redis["Redis: Locks/Streams"]
        DB[(PostgreSQL)]
    end

    subgraph "Core Services"
        AM[Account Manager]
        SCH[Scheduler]
        RES[Resumer]
    end

    subgraph "Task Execution"
        WRK[Worker Tasks]
        TRI[Triage Batch]
    end

    subgraph "Upstream Integration"
        PRT[PR Tracker]
        PRR[PR Rework]
    end

    AM --> Redis
    SCH --> DB
    SCH --> Redis
    RES --> DB
    WRK --> DB
    PRT --> DB
    PRR --> DB
    SCH -- spawns --> WRK
```

Sources: [AGENTS.md:40-66](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L40-L66), [README.md:139-144](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L139-L144)

## Core Background Services

The following table summarizes the primary background services and their specific roles within the `tlmc` ecosystem.

| Process | Entry Point | Primary Responsibility |
| :--- | :--- | :--- |
| **Account Manager** | `tlmc run account-manager` | Manages AI provider credentials, refreshes OAuth tokens, and monitors quotas. |
| **Scheduler** | `tlmc run scheduler` | Claims problems from the database and launches worker tasks based on available slots. |
| **Resumer** | `tlmc run resumer` | Restarts crashed tasks and resumes tasks paused due to quota or manual intervention. |
| **PR Tracker** | `tlmc run pr-tracker` | Monitors the status of submitted Pull Requests on GitHub. |
| **PR Rework** | `tlmc run pr-rework` | Detects rejected PRs and initiates the rework pipeline. |
| **Control** | `tlmc run control` | Handles RPC calls via Redis Streams for the Dashboard and Terminal clients. |
| **Archiver** | `tlmc run archiver` | Processes the archive queue to index agent transcripts and artifacts. |

Sources: [AGENTS.md:40-66](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L40-L66), [src/tlmc/rework/service.py:1-5](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/rework/service.py#L1-L5)

### Account Management and Quota Control

The `account-manager` is a singleton service protected by a Redis lock. It is responsible for the health of the inference account pool. It performs "pre-warming" of quota snapshots and quarantines accounts that require re-authentication (marked as `needs_reauth`).

Sources: [AGENTS.md:41-44](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L41-L44), [src/tlmc/services/account_manager.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/services/account_manager.py)

### Scheduling and Task Lifecycle

The `scheduler` acts as the primary orchestrator. It syncs with the upstream competition repository, evaluates "pause" flags, and checks for available concurrency slots before launching a `tlmc worker <task_id>` process for a specific conjecture.

```mermaid
sequenceDiagram
    participant S as Scheduler
    participant R as Redis
    participant D as Database
    participant W as Worker Process

    S->>+R: Acquire 'tlmc:lock:scheduler'
    S->>D: Sync upstream conjectures
    S->>D: Query 'available' problems (upstream 'open')
    S->>R: Check concurrency & account slots
    opt Slots Available
        S->>D: Create task in 'QUEUED' (problem -> 'in_progress')
        S-)W: Spawn 'tlmc worker <task_id>'
    end
    S->>R: Release lock
    deactivate R
```

Sources: [AGENTS.md:45-48](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L45-L48), [src/tlmc/services/scheduler.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/services/scheduler.py)

## Upstream Synchronization and Rework

The system integrates closely with GitHub to submit solutions and track their progress.

### PR Tracking and Hooks
The `pr-tracker` polls the GitHub API for updates on open Pull Requests. When a PR is merged or closed, it triggers hooks defined in `src/tlmc/hooks.py` to update the local task state.

Sources: [AGENTS.md:52-53](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L52-L53), [src/tlmc/services/pr_tracker.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/services/pr_tracker.py)

### Automated Rework Pipeline
The `pr-rework` service monitors for rejections. If a PR is closed without being merged, the service summarizes the feedback (using heuristics or AI agents) and creates a new rework task to attempt a fix.

Sources: [src/tlmc/rework/service.py:79-85](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/rework/service.py#L79-L85), [AGENTS.md:54-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L54-L55)

## Execution Workspaces and Sandboxing

Each background worker operates within a strictly defined directory structure to ensure isolation and prevent data leakage between tasks or rounds.

| Directory | Purpose |
| :--- | :--- |
| `var/runs/<problem>/<task>/` | Main workspace for the prover agent. |
| `var/reviews/<task>/round-<n>/` | Isolated sandbox for the AI reviewer (no prover memory). |
| `var/archive/` | Long-term storage for completed task transcripts. |
| `var/accounts/` | Home directories for CLI-based AI providers (e.g., `claudecode`). |

Sources: [src/tlmc/workspace.py:93-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L93-L100), [AGENTS.md:78-85](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L78-L85)

## Service Coordination via Redis

Redis is used for high-frequency state that does not require the overhead of PostgreSQL. This includes:
- **Heartbeats:** Monitoring the liveness of the `scheduler` and `account-manager`.
- **Locks:** Preventing multiple instances of singleton services from running.
- **Streams:** The `tlmc:ctl:*` channel used for the `control` service to communicate with external dashboards.
- **Semaphores:** Managing build concurrency for Lean 4 projects to prevent CPU exhaustion.

Sources: [AGENTS.md:72-76](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L72-L76), [README.md:144-150](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L144-L150)

## Summary

The background services of `tlmc-core` provide a robust framework for automated theorem proving. By separating concerns into distinct processes like the `scheduler`, `account-manager`, and `pr-rework`, the system can handle complex long-running tasks, manage expensive AI quotas, and recover from failures automatically. This process layout ensures that the "human-in-the-loop" only needs to intervene for final submission approvals.

Sources: [README.md:40-48](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L40-L48), [AGENTS.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L1-L10)

---

## Related Chapters

- [Worker State Machine](./03-worker-state-machine.md)
