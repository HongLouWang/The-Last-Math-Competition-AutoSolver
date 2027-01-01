---
title: "Problem & Task Management"
outline: deep
---

# Problem & Task Management

<details>
<summary>Relevant Source Files</summary>

- [`src/tlmc_terminal/ui/views/problem_detail.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/problem_detail.py)
- [`src/tlmc_terminal/ui/views/task_detail.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/task_detail.py)
- [`src/tlmc_terminal/ui/widgets/markdown_math.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/widgets/markdown_math.py)

</details>

The Problem & Task Management system is the core operational module of the TLMC Terminal, responsible for tracking the lifecycle of mathematical conjectures (Problems) and the execution units (Tasks) assigned to solve them. It provides a comprehensive interface for monitoring conjecture status, reviewing AI-generated proofs, managing rework limits, and triaging unprovable reports.

Sources: [src/tlmc_terminal/ui/views/problems.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/problems.py), [src/tlmc_terminal/ui/views/tasks.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/tasks.py)

## Problem Lifecycle and Catalog

The `ProblemsView` provides a paginated and filterable catalog of all conjectures synced from the upstream competition. It tracks both the local solver status and the upstream competition status.

### Problem States and Filtering
Problems are categorized by several status dimensions to facilitate efficient management:

| Status Type | Possible Values | Description |
| :--- | :--- | :--- |
| **Local Status** | `available`, `in_progress`, `ready_to_submit`, `submitted`, `merged`, `resubmit_exhausted`, `unprovable` | The state of the problem within the local AutoSolver pipeline. |
| **Triage Score** | Numeric range | A score indicating the priority or difficulty of a problem. |
| **Upstream Status** | Varies | The status of the problem on the official competition platform. |

Sources: [src/tlmc_terminal/ui/views/problems.py:23-33](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/problems.py#L23-L33), [src/tlmc_terminal/types.py:355-365](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/types.py#L355-L365)

### Data Flow: Problem Discovery
The following diagram illustrates how problem data is fetched and rendered in the TUI:

```mermaid
graph TD
    A[ProblemsView Mount] --> B{"API Client Available?"}
    B -- Yes --> C["GET /problems?query_params"]
    C --> D[Parse ProblemListItem]
    D --> E[Update DataTable]
    E --> F[Render Progress Bars]
    B -- No --> G[Abort Load]
```
Sources: [src/tlmc_terminal/ui/views/problems.py:45-62](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/problems.py#L45-L62), [src/tlmc_terminal/types.py:355-365](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/types.py#L355-L365)

## Problem Detail Architecture

The `ProblemDetailView` is a complex 65%/35% split view that provides deep insights into a specific conjecture, including its mathematical statement, associated tasks, and submission history.

### Components of Problem Detail
- **Conjecture Reader:** Uses `MarkdownMathView` to render LaTeX and Markdown statements.
- **Relational Tabs:** Organizes associated data into "Tasks", "Submissions", and "Rejections".
- **Operator Controls:** Allows manual intervention such as resetting a problem, unlocking rework limits, or saving new submission caps.
- **Unprovable Reports:** If a problem is marked as unprovable, the view fetches and renders `UNPROVABLE.md` content.

Sources: [src/tlmc_terminal/ui/views/problem_detail.py:1-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/problem_detail.py#L1-L40), [src/tlmc_terminal/ui/views/problem_detail.py:157-179](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/problem_detail.py#L157-L179)

### Rework and Operator Logic
The system implements guarded operations to prevent accidental state loss.

```mermaid
sequenceDiagram
    participant U as User
    participant V as ProblemDetailView
    participant A as API Client
    participant M as ConfirmModal

    U->>V: Click "Reset Problem"
    V->>+M: Push ConfirmModal
    M-->>V: ConfirmResult.YES
    V->>+A: POST /problems/{id}/reset
    A-->>V: 200 OK
    V->>V: refresh_data()
```
Sources: [src/tlmc_terminal/ui/views/problem_detail.py:340-356](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/problem_detail.py#L340-L356), [src/tlmc_terminal/i18n/en.py:125-130](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L125-L130)

## Task Execution and Monitoring

Tasks represent specific attempts by an AI agent to solve a problem. The `TaskDetailView` provides a multi-tab workspace to inspect these attempts.

### Task Detail Tabs
1. **Pipeline:** Shows the step-by-step execution of the agent.
2. **Artifacts:** Provides access to generated files, including PDF exports of proofs.
3. **Trace:** Displays the `AgentRunTrace` for debugging LLM interactions.
4. **Events:** Lists system-level events related to the task execution.

Sources: [src/tlmc_terminal/ui/views/task_detail.py:1-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/task_detail.py#L1-L50)

### Task Data Structure
The `TaskListItem` and `TaskDetailPayload` define the schema for task management:

| Field | Type | Description |
| :--- | :--- | :--- |
| `id` | `str` (UUID) | Unique identifier for the task. |
| `state` | `str` | Current execution state (e.g., running, paused, finished). |
| `outcome` | `str \| None` | The result of the task (e.g., proved, failed). |
| `round` | `int` | The current iteration count for the task. |
| `prover_model` | `str` | The LLM model assigned to this task. |
| `crash_count` | `int` | Number of times the task execution has failed. |

Sources: [src/tlmc_terminal/types.py:368-395](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/types.py#L368-L395)

### Task Interaction Flow
Tasks can be manually approved for submission or resumed after a crash/pause.

```mermaid
graph TD
    A[Task Detail] --> B{"Task State?"}
    B -- "ready_to_submit" --> C[Approve Submission]
    B -- "paused/crashed" --> D[Resume Task]
    C --> E[Confirm Modal]
    E -- Yes --> F["POST /api/v1/submissions/{task_id}/approve"]
    D --> G[Confirm Modal]
    G -- Yes --> H["POST /api/v1/tasks/{id}/resume"]
    F --> I[Refresh UI]
    H --> I
```
Sources: [src/tlmc_terminal/ui/views/task_detail.py:230-254](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/task_detail.py#L230-L254), [src/tlmc_terminal/i18n/en.py:135-145](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L135-L145)

## Summary

The Problem & Task Management module provides the essential TUI infrastructure for overseeing the AutoSolver's progress. By integrating mathematical rendering, real-time API polling, and guarded operator controls, it allows developers to monitor complex AI proof-generation pipelines and intervene when necessary to manage rework strategies or triage unprovable conjectures.

Sources: [src/tlmc_terminal/ui/views/problem_detail.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/problem_detail.py), [src/tlmc_terminal/ui/views/task_detail.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/task_detail.py)

---

## Related Chapters

- [AI Routing & Account Management](./07-ai-routing-accounts.md)
