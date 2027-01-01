---
title: "Database Schema & Persistence"
outline: deep
---

# Database Schema & Persistence

<details>
<summary>Relevant Source Files</summary>

- [`src/tlmc/db/models.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/db/models.py)
- [`src/tlmc/redis_state.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/redis_state.py)
- [`migrations/env.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/migrations/env.py)

</details>

The TLMC AutoSolver utilizes a dual-persistence architecture to manage the lifecycle of mathematical conjectures, agent tasks, and infrastructure state. Persistent, relational data is stored in a **PostgreSQL** database under the `tlmc` schema, managed via SQLAlchemy ORM and Alembic migrations. Ephemeral coordination state, including locks, heartbeats, and real-time usage counters, is maintained in **Redis**.

This system ensures crash-resilience by tracking every transition of a task's state machine and provides a full-text index of agent interactions for auditability and rework analysis.

## Core Persistence Architecture

The project distinguishes between long-term historical records and short-term operational signals. PostgreSQL serves as the "Source of Truth" for the state machine, while Redis handles high-frequency coordination.

### Persistence Layers

| Layer | Technology | Primary Role |
| :--- | :--- | :--- |
| **Relational Store** | PostgreSQL | Stores problems, tasks, rounds, agent runs, credentials (encrypted), and configuration revisions. |
| **Ephemeral Store** | Redis | Manages pause flags, heartbeats, account leases, build semaphores, and the control channel. |
| **Migration Engine** | Alembic | Handles schema evolution, such as adding rework tracking and submission attempt counters. |

Sources: [AGENTS.md:73-82](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L73-L82), [src/tlmc/redis_state.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/redis_state.py)

### Database Connectivity and Session Management
The system uses SQLAlchemy engines with a specific `schema_translate_map` to handle the `tlmc` schema dynamically, which is particularly useful during testing and demo modes where isolated schemas (e.g., `tlmc_demo`) are required.

```python
def make_engine(url: str, schema: str = "tlmc") -> Engine:
    return create_engine(
        url,
        execution_options={"schema_translate_map": {"tlmc": schema if schema != "public" else None}},
        pool_pre_ping=True,
    )
```
Sources: [src/tlmc/db/session.py:15-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/db/session.py#L15-L20), [src/tlmc/demo.py:32-35](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L32-L35)

## Entity Relationship Overview

The schema is designed around the lifecycle of a mathematical problem, from upstream synchronization to final Pull Request submission.

### Core Data Model Diagram
The following diagram illustrates the hierarchical relationship between problems, tasks, and the granular steps taken by AI agents.

```mermaid
graph TD
    Problem["Problem (Conjecture)"]
    Task["Task (State Machine Instance)"]
    Round["Round (Review Cycle)"]
    AgentRun["Agent Run (Prover/Reviewer)"]
    AgentStep["Agent Step (FTS Index)"]
    Submission["Submission (PR Record)"]

    Problem -- "1:N" --> Task
    Task -- "1:N" --> Round
    Round -- "1:N" --> AgentRun
    AgentRun -- "1:N" --> AgentStep
    Task -- "1:1" --> Submission
    Submission -- "1:1" --> Rejection["Rejection (Feedback)"]
```
Sources: [src/tlmc/db/models.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/db/models.py), [migrations/versions/0003_rework.py:46-56](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/migrations/versions/0003_rework.py#L46-L56)

### Key Database Tables

| Table | Description |
| :--- | :--- |
| `problems` | Tracks upstream conjectures, triage scores, and rework limits. |
| `tasks` | Represents a specific attempt to solve a problem; tracks current state and rework context. |
| `rounds` | Groups agent actions within a single prover-reviewer feedback loop. |
| `agent_runs` | Records specific executions of AI agents (e.g., a Prover writing Lean code). |
| `submissions` | Tracks Pull Requests opened upstream, including attempt numbers for reworks. |
| `providers` / `provider_models` | Layer 1 catalog of built-in subscription & metered API providers and 6-rate per-model USD pricing. |
| `accounts` | Layer 2 encrypted (AES-256-GCM) AI inference credentials, health/cooldown state, and quota/USD budget caps. |
| `agent_profiles` / `profile_accounts` | Layer 3 reusable `(coding_agent, provider_id, model_id, thinking_effort)` presets and optional account pins. |
| `role_routes` / `role_route_steps` / `routing_revisions` | Layer 4 ordered primary/fallback profile chains for `triage`, `prover`, `reviewer`, `rework`, plus audit history. |
| `github_accounts` | Dedicated encrypted GitHub PAT pool (`github_id`, `fork_repo`, `can_sync`, `can_submit`). |

Sources: [AGENTS.md:73-77](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L73-L77), [migrations/versions/0003_rework.py:28-44](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/migrations/versions/0003_rework.py#L28-L44)

## State Machine Persistence

The `tasks` table is the heart of the persistence layer, recording the `state` of each solver instance. Transitions are logged to ensure that a crashed worker can be resumed by the `resumer` service.

### Task Lifecycle Flow
This sequence demonstrates how the database records the transition from a raw conjecture to a submitted proof.

```mermaid
sequenceDiagram
    participant S as Scheduler
    participant DB as PostgreSQL
    participant W as Worker
    participant R as Redis

    S->>+DB: Claim Problem (Create Task in QUEUED)
    DB-->>S: Success
    S->>+W: Spawn Worker(task_id)
    W->>+R: Acquire Account Lease
    R-->>W: Lease Granted
    deactivate W
    W->>+DB: Record AgentRun (Prover)
    DB-->>W: ID Created
    Note over W,DB: Deterministic Checks & Review
    W->>+DB: Transition to READY_TO_SUBMIT
    DB-->>W: Updated
    W->>R: Release Lease
    deactivate R
```
Sources: [src/tlmc/demo.py:202-220](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L202-L220), [AGENTS.md:40-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L40-L50), [src/tlmc/redis_state.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/redis_state.py)

## Schema Evolution (Migrations)

Schema changes are handled via Alembic. A critical evolution in the system was the addition of **Rework Tracking**, which allows the system to handle rejected Pull Requests by spawning new tasks based on previous feedback.

### Rework and Submission Tracking
Migration `0003_rework` introduced fields to link tasks and submissions to their predecessors:
- `tasks.rework_of_submission_id`: Links a new task to the PR that failed.
- `submissions.attempt_no`: Tracks how many times a solution has been submitted.
- `rejections`: A dedicated table for storing structured feedback from upstream maintainers.

Sources: [migrations/versions/0003_rework.py:28-61](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/migrations/versions/0003_rework.py#L28-L61)

## Redis Coordination State

While PostgreSQL handles the "what," Redis handles the "now." It is used for distributed locking and high-concurrency counters that do not require relational integrity.

### Redis Key Patterns
| Key Pattern | Purpose |
| :--- | :--- |
| `tlmc:pause` | Global pause flag (`none`, `drain`, or `stop`). |
| `tlmc:lock:*` | Distributed locks for singleton services (`scheduler`, `account-manager`, `pr-rework`, `ctl:lock`, `triage`). |
| `tlmc:acct:leases:*` | Sorted-set concurrency leases per AI account (`tlmc:acct:leases:<account_id>`). |
| `tlmc:ctl:*` | Redis Streams used for the RPC control channel. |
| `tlmc:routing:gen` | Generation stamp for hot-reloading AI routing configurations. |

Sources: [src/tlmc/redis_state.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/redis_state.py), [AGENTS.md:79-82](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L79-L82)

## Security and Encryption

Sensitive data within the database, specifically in the `accounts` table, is never stored in plaintext. Credentials (API keys, OAuth tokens) are encrypted using **AES-256-GCM**.

- **Master Key:** Derived from `TLMC_ACCOUNT_MASTER_KEY` or `SK/sk.json`.
- **Encryption Flow:** `MasterKeyRing` encrypts JSON credential blobs (binding the account UUID as AES-GCM AAD) before persisting them to `accounts.encrypted_credentials` (and `github_accounts.encrypted_token`).
- **Integrity:** Each encrypted record includes a SHA-256 hash of the credentials for verification.

Sources: [src/tlmc/demo.py:215-225](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L215-L225), [README.md:110-115](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L110-L115), [AGENTS.md:18-22](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L18-L22)

---

## Related Chapters

- [Unified 4-Layer AI Routing](./08-unified-ai-routing.md)
