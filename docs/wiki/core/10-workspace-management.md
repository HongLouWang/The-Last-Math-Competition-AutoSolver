---
title: "Workspace & Artifact Management"
outline: deep
---

# Workspace & Artifact Management

<details>
<summary>Relevant Source Files</summary>

- [`src/tlmc/workspace.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py)
- [`src/tlmc/paths.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/paths.py)
- [`src/tlmc/archiver/service.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/archiver/service.py)

</details>

The Workspace and Artifact Management system in `tlmc` provides a structured environment for AI agents (Provers and Reviewers) to operate while ensuring data integrity, isolation, and auditability. It manages the lifecycle of a task's physical directory, the generation of required files (like Lean 4 projects and LaTeX reports), and the archival of results into persistent storage.

This system acts as the bridge between the high-level task state machine and the low-level filesystem operations required to execute formal verification workflows.

## Workspace Lifecycle and Structure

Workspaces are transient directories created for specific tasks under the `var/runs/` directory. Each workspace is isolated to prevent cross-contamination between different conjectures or task attempts.

### Directory Layout
A standard task workspace contains several subdirectories and files required for the agent's operation:

| Path | Description |
|:---|:---|
| `problem/` | Contains the original problem statement (`ORIGINAL.md`) and rework context if applicable. |
| `submission/` | The primary output directory containing the Lean 4 project and LaTeX report. |
| `submission/lean/` | A fully instantiated Lean 4 project based on a provided template. |
| `.tlmc/logs/` | Storage for execution logs from agent CLIs (e.g., `zcode`). |
| `.tlmc/reviews/` | Stores JSON feedback from previous review rounds. |
| `AGENTS.md` | Instructions and isolation boundaries rendered for the AI agent. |

Sources: [src/tlmc/workspace.py:100-112](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L100-L112), [AGENTS.md:75-85](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L75-L85)

### Workspace Creation Flow
The creation of a workspace involves rendering templates and instantiating toolchains.

```mermaid
graph TD
    A[Start Create Workspace] --> B{"Isolation Enabled?"}
    B -- Yes --> C[Render Isolated AGENTS.md]
    B -- No --> D[Render CLI-based AGENTS.md]
    C --> E[Create Directory Skeleton]
    D --> E
    E --> F[Instantiate Lean Project]
    F --> G[Render report.tex]
    G --> H[Copy .zcode Config]
    H --> I[Workspace Ready]
```

Sources: [src/tlmc/workspace.py:98-136](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L98-L136), [tests/test_workspace.py:30-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/tests/test_workspace.py#L30-L45)

## Artifact Management

Artifacts are the persistent outputs of a task, including proofs, reports, and metadata. The system distinguishes between "live" workspace files and "archived" snapshots.

### Prover Results and Validation
Before a task can transition to the checking or reviewing phase, its workspace must contain a valid `result.json` that adheres to a strict schema.

| Field | Type | Description |
|:---|:---|:---|
| `verdict` | Enum | One of `proved`, `disproved`, or `unprovable`. |
| `main_theorem` | String | The name of the Lean theorem (required for proved/disproved). |
| `unprovable_category` | Enum | Category of failure (required if verdict is `unprovable`). |
| `formalization_notes` | String | Additional context provided by the agent. |

Sources: [src/tlmc/workspace.py:53-68](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L53-L68), [tests/test_workspace.py:46-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/tests/test_workspace.py#L46-L55)

### Archival and Snapshots
The `archiver` service consumes the `tlmc:archive:queue` to create compressed snapshots of workspaces. This ensures that even if a `var/runs/` directory is cleaned up, the historical state of every round is preserved.

```mermaid
sequenceDiagram
    participant W as Worker
    participant R as Redis (Queue)
    participant A as Archiver
    participant P as PostgreSQL
    participant FS as Filesystem (Archive)

    W->>P: Update Task State
    W->>R: Push to tlmc:archive:queue
    A->>R: Pop Archive Request
    A->>FS: Create .tar.zst Snapshot
    A->>P: Register Artifact Metadata
    Note over A,FS: Snapshot excludes .lake and large binaries
```

Sources: [src/tlmc/worker.py:475-485](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py#L475-L485), [tests/test_control_artifacts.py:68-75](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/tests/test_control_artifacts.py#L68-L75), [AGENTS.md:46-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L46-L50)

## Isolation Boundaries

Isolation is a critical feature of the workspace management system, designed to prevent agents from accessing sensitive host information or other tasks.

### Filesystem Isolation
When isolation is active, the workspace is configured to block access to parent directories and local mirrors. This is communicated to the agent via the `AGENTS.md` file and enforced by the execution environment.

```python
# Example of isolation section rendering
isolation_section = PROVER_ISOLATION_SECTION if settings.isolation.stage_active("prover") else ""
(ws / "AGENTS.md").write_text(
    _render(
        "AGENTS.task.md",
        problem_id=problem_id,
        task_id=task_id,
        isolation_section=isolation_section,
        # ...
    ),
    encoding="utf-8"
)
```
Sources: [src/tlmc/workspace.py:113-125](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L113-L125), [tests/test_workspace.py:58-65](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/tests/test_workspace.py#L58-L65)

### Reviewer Sandboxes
Reviewers operate in a "sandbox" which is a stripped-down version of the prover's workspace. It removes prover-specific memory, session transcripts, and internal `tlmc` context to ensure an independent audit.

Sources: [src/tlmc/worker.py:495-505](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py#L495-L505), [tests/test_workspace.py:68-78](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/tests/test_workspace.py#L68-L78)

## Environment Diagnostics (tlmc doctor)

The `tlmc doctor` and `tlmc init` commands manage the global environment and ensure the `var/` directory and configuration files are correctly initialized.

| Check | Description |
|:---|:---|
| `init_workspace` | Generates `config.json`, `SK/sk.json` (with 0600 permissions), and the `var/` skeleton. |
| `doctor` | Validates PostgreSQL/Redis connectivity, toolchain availability (Lean 4, LaTeX), and filesystem sandbox capabilities. |

Sources: [src/tlmc/doctor.py:58-85](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/doctor.py#L58-L85), [AGENTS.md:28-32](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L28-L32)

## Summary

The Workspace & Artifact Management system provides the foundational infrastructure for `tlmc`. By automating the creation of standardized Lean 4 environments, enforcing strict result schemas, and implementing robust archival and isolation strategies, it enables the project to scale AI-driven formal verification while maintaining a high degree of reliability and security.

---

## Related Chapters

- [Security Boundaries & Isolation](./12-security-isolation.md)
