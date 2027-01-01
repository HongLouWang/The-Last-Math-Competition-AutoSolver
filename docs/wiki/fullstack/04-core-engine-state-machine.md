---
title: "Core Engine & Worker State Machine"
outline: deep
---

# Core Engine & Worker State Machine

<details>
<summary>Relevant Source Files</summary>

- [`core/src/tlmc/worker.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py)
- [`core/src/tlmc/states.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/states.py)
- [`core/src/tlmc/services/scheduler.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/services/scheduler.py)

</details>

The Core Engine of TLMC AutoSolver is an autonomous pipeline designed to solve mathematical conjectures from "The Last Math Competition" using a multi-stage, isolated worker state machine. It orchestrates AI agents to write Lean 4 proofs and LaTeX reports, performs deterministic verification, and manages independent peer reviews before any submission is made upstream.

The system is built to be crash-resilient and secure, utilizing PostgreSQL for persistent state management and Redis for real-time coordination, heartbeats, and locking. Safety is a primary design goal, enforced through "dry run" defaults and manual approval gates for all external submissions.

Sources: [core/README.md:1-29](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L1-L29), [core/README.md:49-61](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L49-L61), [README.md:1-16](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L1-L16)

## Architecture Overview

The engine operates as a collection of background services managed by `supervisord`. Each conjecture identified by the system is assigned an isolated per-task worker state machine. This isolation ensures that failures or resource leaks in one task do not affect others.

### Key Services

| Process | Role |
| :--- | :--- |
| **Account Manager** | Supervisord singleton: manages AI provider credentials, OAuth tokens, quota snapshots, and cooldowns. |
| **Scheduler** | Supervisord singleton: claims problems, checks pause flags/slots, syncs upstream, and spawns per-task workers. |
| **Resumer** | Supervisord daemon: restarts crashed tasks, resumes paused tasks, and retries pending submissions. |
| **PR Tracker** | Supervisord daemon: polls submitted PRs and invokes `src/tlmc/hooks.py` on merge or close. |
| **PR Rework** | Supervisord daemon: detects rejected PRs, summarizes actionable feedback, and spawns rework tasks. |
| **Control** | Supervisord daemon: serves HMAC-signed Redis RPC (`tlmc:ctl:req` / `tlmc:ctl:rep:<id>`) for external clients. |
| **Archiver** | Supervisord daemon: consumes `tlmc:archive:queue`, archives transcripts, and builds the `agent_steps` FTS index. |
| **Worker** | Per-task subprocess (spawned in its own session): drives Proving -> Checking -> Reviewing -> Submit. |
| **Triage** | On-demand batch subprocess (`tlmc triage-batch`): scores unscored problems into `problems.triage_score`. |

Sources: [core/AGENTS.md:33-46](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L33-L46), [README.md:1-16](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L1-L16)

## Worker State Machine Lifecycle

The worker follows a strictly defined 4-stage lifecycle to ensure proof validity and independence of review.

```mermaid
graph TD
    A[1. Prover Stage] --> B{Deterministic Check}
    B -- Fail --> A
    B -- Pass --> C[2. Independent Reviewer]
    C -- Reject --> A
    C -- Approve --> D[3. READY_TO_SUBMIT]
    D --> E[4. Manual Approval Gate]
    E --> F[Upstream Submission]
```

Sources: [core/README.md:40-61](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L40-L61), [core/README.md:1-29](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L1-L29)

### 1. Prover Stage
The Prover agent (e.g., `zcode`, `opencode`) is tasked with generating a Lean 4 proof and a corresponding LaTeX report. This stage operates within a dedicated workspace.

### 2. Deterministic Verification
Before any human or AI reviewer sees the proof, the engine performs automated checks:
- **Forbidden Tokens:** Scans for `sorry`, `admit`, `native_decide`, `axiom`, `unsafe`, `implemented_by`, `extern`, and `opaque`.
- **Build Verification:** Executes `lake build` to ensure the Lean code compiles.
- **Axiom Check:** Runs `#print axioms` to ensure only `propext`, `Classical.choice`, and `Quot.sound` are used.
- **LaTeX Check:** Verifies that `report.pdf` can be generated cleanly via `latexmk -pdf`.
- **Layout & Size Check (`layout`):** Verifies required files (`report.tex`, `report.pdf`, `README.md`, `lean/lean-toolchain`, `lean/Main.lean`, `lean/lakefile.toml`) and enforces `<= 20 MB` per file / `<= 60 MB` total.
- **Verification Script (`scripts`):** Runs `submission/scripts/verify` if present and executable.

Sources: [core/README.md:49-61](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L49-L61), [core/src/tlmc/demo.py:186-206](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L186-L206), [README.md:1-16](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L1-L16)

### 3. Independent Reviewer
If deterministic checks pass, the task moves to an independent AI reviewer (e.g., `agy`). The reviewer operates in a "clean room" sandbox (`var/reviews/<task>/round-<n>/`) where:
- Prover memory and session transcripts are stripped.
- The reviewer defaults to a different model provider than the prover to ensure independence.
- The reviewer must verify semantic match and formatting.

Sources: [core/README.md:49-61](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L49-L61), [core/src/tlmc/demo.py:173-184](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L173-L184)

### 4. Submission Gate
Once approved by the reviewer, the task enters the `READY_TO_SUBMIT` state. It remains here until a human operator explicitly executes `tlmc submit <task_id>`.

Sources: [core/README.md:40-61](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L40-L61), [core/README.md:139-179](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L139-L179)

## Workspace Management

The engine maintains strict filesystem organization for every task to ensure reproducibility and auditability. Workspaces are created under `var/runs/<problem_id>/<task_id>/`.

### Workspace Structure
- `problem/ORIGINAL.md`: The original conjecture statement.
- `submission/`: Contains the final `lean/` source and `report.pdf`.
- `.tlmc/logs/`: Detailed execution logs for the task.
- `.tlmc/reviews/`: Records of AI reviewer interactions and verdicts.

Sources: [core/src/tlmc/workspace.py:98-110](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L98-L110), [core/README.md:139-179](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L139-L179)

## Data Flow and Coordination

The interaction between the core engine and its components is managed through a combination of PostgreSQL for long-term state and Redis for transient coordination.

```mermaid
sequenceDiagram
    participant S as Scheduler
    participant W as Worker
    participant R as Redis
    participant DB as PostgreSQL
    participant A as AI Provider

    S->>+DB: Claim Problem
    DB-->>S: Task ID Assigned
    S->>+W: Launch Worker(Task ID)
    W->>R: Set Heartbeat & Lock
    W->>A: Prover Request (Lean/LaTeX)
    A-->>W: Generated Proof
    W->>W: Run Deterministic Checks
    alt Checks Pass
        W->>A: Reviewer Request (Isolated)
        A-->>W: Approval/Rejection
    end
    W->>DB: Update Task State
    W->>-R: Release Lock
```

Sources: [core/README.md:49-61](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L49-L61), [core/AGENTS.md:33-46](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L33-L46), [core/src/tlmc/demo.py:209-241](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L209-L241)

## Configuration and Safety

The engine's behavior is governed by `config.json` and `SK/sk.json`. Key safety parameters include:
- `dry_run`: When `true`, no real PRs are created.
- `submit.mode`: Defaults to `manual`, requiring human intervention.
- `isolation`: Controls filesystem and stage-level isolation for agents.

Sources: [core/AGENTS.md:1-46](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L1-L46), [core/src/tlmc/workspace.py:111-124](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L111-L124), [core/src/tlmc/demo.py:219-230](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L219-L230)

---

## Related Chapters

- [Deterministic Verification & Checker](./07-verification-pipeline.md)
- [Agent Orchestration (zcode, agy, claudecode)](./06-agent-orchestration.md)
