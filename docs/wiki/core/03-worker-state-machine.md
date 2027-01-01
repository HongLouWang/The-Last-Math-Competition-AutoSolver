---
title: "Worker State Machine"
outline: deep
---

# Worker State Machine

<details>
<summary>Relevant Source Files</summary>

- [`src/tlmc/worker.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py)
- [`src/tlmc/states.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/states.py)

</details>

The Worker State Machine is the core execution engine of the `tlmc` pipeline. It is responsible for driving an individual task—representing a single attempt at a math conjecture—through a structured lifecycle of proving, verification, and submission. Each task is processed by an isolated worker instance that manages state transitions, interacts with AI agents, and enforces deterministic safety gates.

The state machine is designed to be crash-resilient, using PostgreSQL for persistent state and Redis for ephemeral coordination, heartbeats, and locks. It ensures that no submission reaches the upstream repository without passing both automated checks and independent human or AI review.

## State Lifecycle and Transitions

The lifecycle of a task is defined by a series of discrete states. The `Worker` class in `src/tlmc/worker.py` implements the logic for transitioning between these states based on the outcomes of various stages.

### Core States

| State | Description |
| :--- | :--- |
| `QUEUED` | Initial state when a task is claimed/created before workspace setup. |
| `PROVING` | The Prover agent is generating Lean 4 code, a LaTeX report, and `result.json`. |
| `CHECKING` | Deterministic gate runs (`forbidden_tokens`, `lake_build`, `axioms`, `latex`, `layout`, `scripts`). |
| `REVIEWING` | An independent AI reviewer audits the submission in an isolated sandbox. |
| `READY_TO_SUBMIT` | Passed review; waiting at the submission gate (`submit.mode = "manual"` or `dry_run`). |
| `SUBMITTED` | Branch pushed to fork and Pull Request opened upstream. |
| `UNPROVABLE` | Prover declared the conjecture unprovable with `UNPROVABLE.md` (>= 800 chars) and category. |
| `PAUSED_QUOTA` / `PAUSED_MANUAL` / `CRASHED` | Resumable non-terminal states (quota/rate-limit wait, operator pause, or recoverable crash). |
| `FAILED_BUDGET` / `FAILED_CRASH` / `ABORTED` | Terminal failure/abort states (max rounds/timeout, max crash retries, or solved upstream). |

Sources: [src/tlmc/states.py:1-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/states.py#L1-L40), [src/tlmc/worker.py:1-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py#L1-L50)

### Transition Flow Diagram

The following diagram illustrates the standard progression of a task through the state machine.

```mermaid
graph TD
    START((Start)) --> QUEUED[QUEUED]
    QUEUED --> PROVING[PROVING]
    PROVING --> CHECKING[CHECKING]
    CHECKING -- "Pass" --> REVIEWING[REVIEWING]
    CHECKING -- "Fail (Feedback)" --> PROVING
    REVIEWING -- "Accept" --> READY[READY_TO_SUBMIT]
    REVIEWING -- "Reject (Feedback)" --> PROVING
    READY -- "Approved & Submitted" --> SUBMITTED[SUBMITTED]
    PROVING -- "Unprovable" --> UNPROVABLE[UNPROVABLE]
```

Sources: [README.md:1-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L1-L60), [src/tlmc/worker.py:475-507](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py#L475-L507)

## Execution Stages

### 1. Proving Stage
In the `PROVING` state, the worker invokes a Prover agent. The agent is provided with a workspace containing the conjecture statement (`problem/ORIGINAL.md`) and a set of rules. The agent must produce a Lean 4 project and a LaTeX report. If the agent fails or requires multiple rounds, the worker manages the feedback loop.

Sources: [src/tlmc/workspace.py:75-124](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L75-L124), [templates/AGENTS.task.md:1-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.task.md#L1-L30)

### 2. Deterministic Checking
Once the Prover finishes, the worker transitions to `CHECKING`. This stage uses deterministic tools to ensure the submission meets the competition's technical requirements before wasting reviewer resources.
- **Forbidden Token Scan:** Checks for `sorry`, `admit`, `axiom`, etc.
- **Lean Build:** Executes `lake build` to ensure the code compiles.
- **Axiom Validation:** Runs `#print axioms` to ensure only allowed axioms (`propext`, `Classical.choice`, `Quot.sound`) are used.
- **LaTeX Compilation:** Ensures `report.tex` compiles to PDF.

Sources: [src/tlmc/worker.py:486-495](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py#L486-L495), [src/tlmc/demo.py:167-217](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L167-L217), [README.md:40-61](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L40-L61)

### 3. Independent Review
If checks pass, the task enters `REVIEWING`. The worker creates an isolated sandbox that contains only the `submission/` directory and the original problem. This prevents the reviewer from seeing the prover's internal thought process or intermediate logs, ensuring independence.

Sources: [src/tlmc/worker.py:497-507](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py#L497-L507), [README.md:49-117](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L49-L117)

## Error Handling and Resiliency

The Worker State Machine is built to handle infrastructure failures and quota limits gracefully.

### Pause and Retry Logic
Tasks can enter "Paused" states if external conditions prevent progress:
- `PAUSED_QUOTA`: Triggered when AI provider quota floors/budgets are exhausted (`QUOTA_RETRY = 15m` or provider `reset_at`) or all eligible accounts hit transient rate limits (`RATE_RETRY = 10m`).
- `PAUSED_MANUAL`: Set when interrupted or when global pause is `stop`.
- `CRASHED`: Set on unexpected runner crashes/unparseable verdicts until `resumer` retries (up to `resumer.max_crash_retries`).

The `resumer` process periodically checks these tasks and attempts to restart them once the cooldown period (e.g., 15 minutes for quota) has elapsed.

Sources: [src/tlmc/worker.py:60-70](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py#L60-L70), [AGENTS.md:34-66](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L34-L66)

### Heartbeats and Locking
To prevent multiple workers from processing the same task, the system uses Redis-based locks and heartbeats. If a worker process crashes, the `resumer` detects the missing heartbeat and re-queues the task based on its last persisted state in PostgreSQL.

Sources: [AGENTS.md:34-66](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L34-L66), [src/tlmc/worker.py:1-93](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py#L1-L93)

## Workspace Management

The `src/tlmc/workspace.py` module handles the physical directory structure for each task.

| Directory | Purpose |
| :--- | :--- |
| `problem/` | Contains the original statement and rework context. |
| `submission/` | The final output (Lean code, LaTeX, README). |
| `.tlmc/logs/` | Internal execution logs for the task. |
| `.tlmc/reviews/` | History of reviewer feedback and verdicts. |

Sources: [src/tlmc/workspace.py:75-124](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L75-L124), [AGENTS.zh-CN.md:1-68](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L1-L68)

## Summary

The Worker State Machine provides a robust framework for automating complex AI workflows. By enforcing a strict state-based progression and integrating deterministic verification with human-in-the-loop approval, it maintains high standards for mathematical proofs while remaining resilient to the instabilities of distributed systems and AI APIs.

---

## Related Chapters

- [Deterministic Verification Gate](./05-deterministic-checker.md)
- [Isolated AI Reviewer](./06-independent-reviewer.md)
