---
title: "Introduction to TLMC AutoSolver"
outline: deep
---

# Introduction to TLMC AutoSolver

<details>
<summary>Relevant Source Files</summary>

- [`README.md`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md)
- [`AGENTS.md`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md)

</details>

TLMC AutoSolver (`tlmc`) is an unofficial autonomous pipeline designed for proving, verifying, and reviewing conjectures from [The Last Math Competition](https://github.com/RSI-Labs/The-Last-Math-Competition). It utilizes a multi-agent architecture where AI agents act as provers and reviewers, governed by deterministic gates and isolated sandboxes to ensure formal correctness and semantic alignment.

The system is built to be crash-resilient and secure, employing a "manual-by-default" submission policy. It integrates Lean 4 for formal verification and LaTeX for human-readable reporting, providing a complete end-to-end workflow from upstream synchronization to pull request submission.

Sources: [README.md:1-29](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L1-L29), [AGENTS.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L1-L15)

## Core Architecture and Workflow

The AutoSolver operates using an isolated per-task worker state machine. Each conjecture follows a structured path from discovery to potential submission.

### Task Pipeline Flow

The pipeline is divided into four primary stages, ensuring that AI resources are not wasted on syntactically incorrect or non-compiling proofs.

```mermaid
graph TD
    A[Upstream Mirror] --> B[Scheduler]
    B --> C[Worker - Per Task]
    C --> D[1. Prover - Lean 4 + LaTeX]
    D --> E[2. Deterministic Checker]
    E -- Reject --> D
    E -- Pass --> F[3. Independent Reviewer]
    F -- Reject --> D
    F -- Accept --> G[4. READY_TO_SUBMIT]
    G --> H[Manual Approval Gate]
    H --> I[tlmc submit]
```

Sources: [README.md:31-48](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L31-L48), [README.md:40-61](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L40-L61)

### Key Design Principles

| Principle | Description |
|---|---|
| **Deterministic Gating** | Local checks intercept `sorry`, `admit`, forbidden axioms, and build failures before AI review to save quota. |
| **Independent Review** | Reviewers operate in a sandbox stripped of prover memory, transcripts, and prior results. |
| **Crash-Resilience** | Persistent state is stored in PostgreSQL, while coordination (locks, heartbeats) uses Redis. |
| **Safe Defaults** | The system defaults to `dry_run: true` and `manual` submission mode to prevent unauthorized upstream changes. |

Sources: [README.md:40-61](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L40-L61), [AGENTS.md:25-35](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L25-L35)

## Process Layout and Services

The system runs several background services managed by `supervisord`. These services coordinate account management, task scheduling, and PR tracking.

| Process | Entry Point | Role |
|---|---|---|
| **account-manager** | `tlmc run account-manager` | Supervisord singleton: refreshes OAuth tokens, pre-warms quota snapshots, manages 429/1302 cooldowns, and quarantines `needs_reauth` credentials. |
| **scheduler** | `tlmc run scheduler` | Supervisord singleton: checks pause flags and account slots, syncs upstream, claims problems, and spawns per-task workers. |
| **resumer** | `tlmc run resumer` | Supervisord daemon (every 60 s): restarts crashed tasks, resumes `PAUSED_QUOTA` / `PAUSED_MANUAL` tasks, and retries pending submissions. |
| **pr-tracker** | `tlmc run pr-tracker` | Supervisord daemon: polls submitted PRs and triggers `src/tlmc/hooks.py` on merge/close. |
| **pr-rework** | `tlmc run pr-rework` | Supervisord daemon: detects rejected PRs, summarizes feedback, and spawns rework tasks. |
| **control** | `tlmc run control` | Supervisord daemon: serves HMAC-SHA256 signed Redis RPC (`tlmc:ctl:req` / `tlmc:ctl:rep:<id>`) for Dashboard, Terminal, and `/mcp`. |
| **archiver** | `tlmc run archiver` | Supervisord daemon: consumes `tlmc:archive:queue`, archives transcripts/snapshots, and builds the `agent_steps` FTS index. |
| **worker** | `tlmc worker <task_id>` | Per-task subprocess (spawned in its own session): drives Prover -> Checker -> Reviewer -> Submit. |
| **triage** | `tlmc triage-batch` | On-demand batch subprocess: scores unscored problems into `problems.triage_score`. |

Sources: [AGENTS.md:37-53](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L37-L53)

## Workspace and Sandbox Isolation

The system creates specific directory structures for tasks and reviews to maintain isolation boundaries.

### Workspace Creation
The `create_task_workspace` function initializes the environment for a prover, including the original statement, rules, and a prebuilt Lean 4 project.

```python
def create_task_workspace(
    base: Path,
    problem_id: str,
    task_id: str,
    statement_md: str,
    rules_md: str,
    settings: Settings,
    template: Path,
    *,
    github_id: str | None = None,
) -> Path:
    ws = base / problem_id / task_id
    for d in ("problem", "submission/scripts", ".tlmc/logs", ".tlmc/reviews"):
        (ws / d).mkdir(parents=True, exist_ok=True)
    (ws / "problem" / "ORIGINAL.md").write_text(statement_md, encoding="utf-8")
    (ws / "RULES.md").write_text(rules_md, encoding="utf-8")
    # ... isolation logic ...
    return ws
```
Sources: [src/tlmc/workspace.py:92-110](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L92-L110)

### Review Sandbox
The reviewer sandbox is a "physical" stripping of the prover's context. It contains only the `ORIGINAL.md`, `RULES.md`, and the `submission/` directory.

```mermaid
sequenceDiagram
    participant W as Worker
    participant S as Sandbox Manager
    participant R as Reviewer Agent
    W->>S: Create Sandbox from Task Workspace
    S->>S: Strip result.json & transcripts
    S->>S: Inject PRIOR_REVIEW.json (if applicable)
    W->>R: Launch Reviewer in Sandbox
    R-->>W: Return JSON (pass/fail + issues)
    Note over W,R: Reviewer cannot see Prover's internal notes.
```

Sources: [AGENTS.md:79-88](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L79-L88), [templates/AGENTS.review.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L1-L10)

## Formal Verification with Lean 4

The core of the "proving" capability relies on a shared, prebuilt Mathlib template. Task projects hard-link to this template to avoid redundant builds and `lake update` calls.

### Lean Template Management
The `ensure_template` function manages the toolchain and Mathlib versioning.

```python
def ensure_template(cfg: LeanCfg, root: Path | None = None, runner: Runner = run_cmd) -> Path:
    root = root or lean_template_dir()
    # ... check stamp ...
    (root / "lean-toolchain").write_text(cfg.toolchain + "\n")
    (root / "lakefile.toml").write_text(render_lakefile(cfg.mathlib_tag))
    _step(runner, ["lake", "update"], root, 3600)
    _step(runner, ["lake", "exe", "cache", "get"], root, 3600)
    _step(runner, ["lake", "build"], root, 7200)
    return root
```
Sources: [src/tlmc/lean_template.py:38-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/lean_template.py#L38-L55)

### Prover Deliverables
The prover agent is required to produce:
1. **Lean 4 Project:** Located in `submission/lean/`. Must compile and pass axiom checks.
2. **LaTeX Report:** Located in `submission/report.tex`. Must explain the formalization.
3. **result.json:** A machine-readable verdict (proved, disproved, or unprovable).

Sources: [templates/AGENTS.task.md:10-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.task.md#L10-L40)

## Data Persistence and Coordination

TLMC uses a dual-database approach for state management.

| Storage | Type | Data Examples |
|---|---|---|
| **PostgreSQL** | Persistent | Problems, tasks, agent runs, encrypted accounts, routing topology. |
| **Redis** | Ephemeral | Heartbeats, locks, account leases, build semaphores, control channel. |
| **Filesystem** | Runtime | `var/runs/` (workspaces), `var/mirror/` (git repos), `var/logs/`. |

Sources: [AGENTS.md:55-77](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L55-L77)

---

## Related Chapters

- [Worker State Machine](./03-worker-state-machine.md)
