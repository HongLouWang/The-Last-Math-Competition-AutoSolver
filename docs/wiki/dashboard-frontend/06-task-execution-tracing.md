---
title: "Task Execution & Tracing"
outline: deep
---

# Task Execution & Tracing

<details>
<summary>Relevant Source Files</summary>

- [`src/features/tasks/TaskDetailPage.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskDetailPage.tsx)
- [`src/features/tasks/AgentTracePane.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/AgentTracePane.tsx)
- [`src/features/tasks/RoundPipelineInspector.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/RoundPipelineInspector.tsx)
- [`src/components/domain/AgentRunTraceSheet.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/components/domain/AgentRunTraceSheet.tsx)

</details>

Task Execution & Tracing encompasses the lifecycle, monitoring, and forensic analysis of automated prover tasks within the system. This module provides real-time visibility into the agent's progress, diagnostic data for failed attempts, and the management of multi-round execution pipelines. It serves as the central hub for operators to inspect deterministic checks, AI-generated reviews, and low-level agent transcripts.

The system tracks tasks from their initial creation through various states such as `READY_TO_SUBMIT`, `PAUSED_MANUAL`, or `CHECK_FAILED`, allowing for manual intervention like task resumption or account rebinding when necessary.

## Task Lifecycle and State Management

Tasks represent individual attempts to solve a specific problem. Each task progresses through a state machine that determines its availability for execution, review, or submission.

### Task States and Transitions

The execution flow is governed by the `state` field of a task. Key states include:

| State | Description |
| :--- | :--- |
| `READY_TO_SUBMIT` | The task has passed all checks and is awaiting manual approval or automated submission. |
| `PAUSED_MANUAL` | The task has been halted by an operator and requires a manual resume action. |
| `CHECK_FAILED` | One or more deterministic checks (e.g., forbidden tokens) failed during the pipeline. |
| `RUNNING` | An active worker is currently executing the task. |
| `QUEUED` | The task is in the queue waiting for an available worker. |

Sources: [src/features/tasks/TasksFeature.test.tsx:24-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TasksFeature.test.tsx#L24-L30), [src/types.ts:258-265](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/types.ts#L258-L265), [src/i18n/messages/en.ts:283-285](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L283-L285)

### Execution Flow Diagram

The following diagram illustrates the high-level flow of a task from execution to the approval stage.

```mermaid
graph TD
    Start([Task Created])
    Start --> Claimed[Claimed by Worker]
    Claimed --> Executing[Agent Execution]
    Executing --> Pipeline[Round Pipeline]
    Pipeline --> Checks{Deterministic Checks}
    Checks -- Fail --> Pause["PAUSED / CHECK_FAILED"]
    Checks -- Pass --> Review{AI Review}
    Review -- Issues Found --> Pause
    Review -- Pass --> Ready[READY_TO_SUBMIT]
    Ready --> Approval{Manual Approval}
    Approval -- Approved --> Submit[Upstream Submission]
    Pause --> Resume[Manual Resume]
    Resume --> Executing
```
Sources: [src/features/tasks/TaskDetailPage.tsx:45-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskDetailPage.tsx#L45-L60), [src/features/tasks/TasksFeature.test.tsx:24-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TasksFeature.test.tsx#L24-L50), [src/i18n/messages/en.ts:283-300](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L283-L300)

## Round Pipeline & Verification

Tasks are executed in "Rounds." Each round consists of an agent run followed by a verification pipeline that includes deterministic checks and independent AI reviews.

### Deterministic Checks
These are automated, rule-based validations performed on the artifacts produced by the prover. Common checks include:
- **Forbidden Tokens:** Ensuring the proof does not contain disallowed keywords (e.g., `sorry`).
- **Axioms:** Validating the axioms used in the formal proof.
- **Compilation:** Verifying that the code (e.g., Lean) compiles correctly.
- **Format:** Checking for adherence to project formatting standards.

Sources: [src/features/tasks/TasksFeature.test.tsx:45-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TasksFeature.test.tsx#L45-L50), [src/i18n/messages/en.ts:307-312](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L307-L312)

### AI Review Verdict
After deterministic checks, an independent AI reviewer evaluates the submission. The verdict includes:
- **Semantic Match:** Whether the proof matches the original conjecture.
- **Summary:** A high-level overview of the proof's quality.
- **Issues:** A list of specific problems found, categorized by severity, with fix hints.

Sources: [src/features/tasks/TasksFeature.test.tsx:82-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TasksFeature.test.tsx#L82-L100), [src/types.ts:232-245](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/types.ts#L232-L245)

## Agent Tracing and Telemetry

The system provides deep visibility into the internal operations of the prover agent through the Agent Trace interface.

### Trace Components
1. **Agent Runs:** A task may involve multiple agent runs. Each run is tracked with its status (e.g., `Live`, `Running`, `Unarchived`).
2. **Transcript Steps:** Individual actions taken by the agent, such as tool calls or "thinking" steps.
3. **Token Usage:** Detailed accounting of input, output, and cache usage (30m/12h cache writes, hits, and misses).
4. **Cost Tracking:** The monetary cost associated with the LLM calls for each run.

Sources: [src/features/tasks/TaskArtifactsAndTrace.test.tsx:514-540](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskArtifactsAndTrace.test.tsx#L514-L540), [src/i18n/messages/en.ts:339-355](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L339-L355), [src/types.ts:258-265](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/types.ts#L258-L265)

### Sequence of Trace Retrieval

```mermaid
sequenceDiagram
    participant UI as Task Detail UI
    participant API as Backend API
    participant DB as Trace Store

    UI->>+API: GET /api/v1/tasks/:id
    API-->>UI: TaskDetailPayload (Rounds & Metadata)
    
    opt User selects Agent Trace Tab
        UI->>+API: GET /api/v1/ctx/runs?task_id=:id
        API-->>UI: List of Agent Runs
        
        UI->>+API: GET /api/v1/ctx/runs/:runId/steps?kind=...
        API->>+DB: Query steps
        DB-->>API: Step data
        deactivate API
        API-->>UI: Transcript Steps
    end
```
Sources: [src/features/tasks/TaskArtifactsAndTrace.test.tsx:514-560](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskArtifactsAndTrace.test.tsx#L514-L560), [src/features/tasks/TaskDetailPage.tsx:45-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskDetailPage.tsx#L45-L55)

## Artifact Exploration

The system allows operators to inspect files generated during task execution. Artifacts can be sourced from the active `workspace` or from specific historical `rounds`.

- **Source Selection:** Operators can toggle between the current workspace and previous round snapshots.
- **File Preview:** Supports text-based code viewing (e.g., `Main.lean`) and PDF rendering for reports (`report.pdf`).
- **Truncation:** Large files are truncated in the preview to maintain performance.

Sources: [src/features/tasks/TaskArtifactsAndTrace.test.tsx:514-529](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskArtifactsAndTrace.test.tsx#L514-L529), [src/i18n/messages/en.ts:330-338](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L330-L338)

## Operator Actions

Operators have several tools to manage stuck or failing tasks:

| Action | Description | API Endpoint |
| :--- | :--- | :--- |
| **Resume Task** | Restarts a paused or crashed task from its last saved stage. | `POST /api/v1/tasks/:id/resume` |
| **Pin Task** | Binds a task to a specific prover profile or account to ensure consistency during debugging. | `POST /api/v1/tasks/:id/pin` |
| **Unpin Task** | Removes account affinity, allowing the scheduler to route the task automatically. | `POST /api/v1/tasks/:id/unpin` |
| **Approve Submission** | Finalizes a task and triggers the creation of an upstream Pull Request. | `POST /api/v1/submissions/:id/approve` |

Sources: [src/features/tasks/TaskArtifactsAndTrace.test.tsx:452-493](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskArtifactsAndTrace.test.tsx#L452-L493), [src/features/tasks/TasksFeature.test.tsx:245-250](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TasksFeature.test.tsx#L245-L250), [src/i18n/messages/en.ts:285-300](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L285-L300)

## Data Structures

### TaskDetailPayload
The primary data structure for task information, combining metadata, round history, and linked submissions.

```typescript
export interface TaskDetailPayload extends TaskListItem {
  resume_stage: string | null;
  resume_after: string | null;
  rework_context: string | null;
  rounds: TaskRoundItem[];
  submission: TaskSubmissionBadge | SubmissionSummary | null;
  events: Array<{ id: number; type: string; payload: Record<string, unknown>; ts: string | null }>;
}
```
Sources: [src/types.ts:258-265](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/types.ts#L258-L265)

---

## Related Chapters

- [Problem Lifecycle Monitoring](./05-problem-lifecycle-monitoring.md)
