---
title: "Introduction to TLMC AutoSolver"
outline: deep
---

# Introduction to TLMC AutoSolver

<details>
<summary>Relevant Source Files</summary>

- [`README.md`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md)

</details>

TLMC AutoSolver is an unofficial, autonomous full-stack pipeline designed for proving, verifying, and reviewing mathematical conjectures from [The Last Math Competition](https://github.com/RSI-Labs/The-Last-Math-Competition). It integrates formal verification using Lean 4, LaTeX report generation, and a multi-layered AI routing system to automate the end-to-end workflow of mathematical problem-solving.

The project is structured as a unified multi-repository workspace comprising a core engine, a Django-based control plane, a React web dashboard, and a cross-platform terminal interface. It prioritizes safety through "dry-run" defaults and manual submission gates, ensuring that no code is pushed upstream without explicit human approval.

Sources: [README.md:1-16](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L1-L16), [core/README.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L1-L15), [core/AGENTS.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L1-L10)

## System Architecture

The TLMC AutoSolver ecosystem consists of four primary components that interact over secure channels to manage the lifecycle of a mathematical proof.

### Core Engine (root repository)
The heart of the system, responsible for the autonomous proving pipeline. It utilizes Lean 4 and Mathlib for formal proofs and LaTeX for documentation. It manages background services via `supervisord`, including schedulers, account managers, PR trackers, and control daemons.
Sources: [README.md:3-9](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L3-L9), [core/AGENTS.md:33-46](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L33-L46)

### Dashboard Server (`The-Last-Math-Competition-AutoSolver-Dashboard-Server/`)
A Django and Uvicorn (ASGI) backend that acts as the control plane. It communicates with the core engine exclusively via an HMAC-SHA256 signed Redis Streams RPC channel. It also hosts a Model Context Protocol (MCP) server for tool integration.
Sources: [README.md:10-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L10-L15), [dashboard-server/README.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L1-L15)

### Dashboard Frontend (`The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/`)
A React-based web application providing a visual interface for monitoring task progress, inspecting PDF reports, and managing AI routing configurations. It features a zero-CDN architecture for self-hosted deployments.
Sources: [README.md:16-21](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L16-L21), [dashboard-frontend/README.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L1-L10)

### Terminal TUI (`The-Last-Math-Competition-AutoSolver-Terminal/`)
A cross-platform Python client built with Rich and Textual. It offers 100% functional parity with the web dashboard, including native OS keyring integration for secure credential storage.
Sources: [README.md:22-27](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L22-L27), [terminal/README.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L10)

## The Proving Pipeline

Each conjecture is processed by an isolated per-task worker state machine. The pipeline follows a strict sequence of formalization, verification, and review.

```mermaid
graph TD
    A[Upstream Mirror] --> B[Scheduler]
    B --> C[Worker Task]
    subgraph Worker Pipeline
        C --> D[1. Prover]
        D --> E[2. Deterministic Checker]
        E --> F[3. AI Reviewer]
        F --> G[4. READY TO SUBMIT]
    end
    G --> H[Manual Approval]
    H --> I[Upstream PR]
```

Sources: [core/README.md:20-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L20-L40), [core/README.zh-CN.md:18-35](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L18-L35)

### Pipeline Stages

| Stage | Description |
| :--- | :--- |
| **Prover** | Generates Lean 4 code and a LaTeX report using AI agents. |
| **Deterministic Checker** | Scans for forbidden tokens (e.g., `sorry`, `axiom`), runs `lake build`, and verifies LaTeX compilation. |
| **AI Reviewer** | An independent AI agent in a sandbox audits the proof for semantic matches and logical consistency. |
| **Submission Gate** | A manual block requiring the operator to run `tlmc submit` after inspecting artifacts. |

Sources: [core/README.md:41-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L41-L55), [core/AGENTS.md:3-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L3-L10)

## AI Routing and Account Management

TLMC AutoSolver features a sophisticated 4-layer AI routing system to manage diverse inference providers and costs.

### Routing Layers
1.  **Provider:** The underlying API source (e.g., DeepSeek, OpenAI, Anthropic).
2.  **Account:** Specific credentials or subscription instances.
3.  **Profile:** Reusable presets combining agents, models, and effort levels.
4.  **Role:** Mapping specific tasks (triage, prover, reviewer) to prioritized profile chains.

Sources: [README.md:7-9](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L7-L9), [core/README.md:112-130](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L112-L130), [dashboard-frontend/README.md:65-70](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L65-L70)

### Sequence: Task Execution and Routing
The following diagram illustrates how the scheduler claims a task and leases an account for the worker.

```mermaid
sequenceDiagram
    autonumber
    participant S as Scheduler
    participant R as Redis (Locks/Leases)
    participant DB as PostgreSQL
    participant W as Worker

    S->>R: Check pause flags & available_slots("prover")
    S->>+DB: Claim available problem (create Task in QUEUED)
    DB-->>-S: Task ID Assigned
    S->>+W: Spawn Worker Process (tlmc worker <task_id>)
    W->>DB: Resolve RoleRoute (via RoutingCache / tlmc:routing:gen)
    W->>R: Acquire Account Lease (tlmc:acct:leases:<account_id>)
    W->>W: Execute Proving / Reviewing Round
    W->>-R: Release Account Lease
```

Sources: [core/AGENTS.md:33-46](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L33-L46), [core/README.md:49-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L49-L55)

## Security and Safety

The project implements several layers of safety to prevent unauthorized upstream actions and protect credentials.

*   **Dry Run Mode:** Enabled by default (`dry_run: true`). The system will not push branches or open PRs unless explicitly configured.
*   **Manual Gates:** Tasks reaching the final stage stay in `READY_TO_SUBMIT` until a human operator approves them.
*   **Credential Encryption:** All inference and GitHub tokens are stored in PostgreSQL encrypted with AES-256-GCM.
*   **Sandbox Isolation:** AI reviewers operate in a stripped workspace (`var/reviews/`) without access to the prover's transcripts or memory.
*   **Secret Management:** Secrets are loaded from `SK/sk.json` (git-ignored) or environment variables, never committed to the repository.

Sources: [core/README.md:5-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L5-L15), [core/README.md:49-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L49-L55), [core/AGENTS.md:16-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L16-L25), [dashboard-server/README.md:17-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L17-L25)

## Data Model and Persistence

The system relies on PostgreSQL for persistent state and Redis for transient coordination.

| Component | Technology | Usage |
| :--- | :--- | :--- |
| **Persistent State** | PostgreSQL (`tlmc`) & Dashboard SQLite | PostgreSQL stores problems, tasks, AI routing tables, revisions/events, and encrypted credentials; Dashboard SQLite stores sessions, login attempts, and UI/MCP audit logs. |
| **Coordination** | Redis | Distributed locks, heartbeats, account leases, and the control RPC channel. |
| **File Storage** | Local Filesystem | Task workspaces, Lean/LaTeX artifacts, and logs under the `var/` directory. |

Sources: [core/README.md:53-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L53-L55), [README.md:3-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L3-L15), [core/AGENTS.md:23-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L23-L25)

---

## Related Chapters

- [Full-Stack Topology & Data Flow](./03-full-stack-topology.md)
