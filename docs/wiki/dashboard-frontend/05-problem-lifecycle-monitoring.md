---
title: "Problem Lifecycle Monitoring"
outline: deep
---

# Problem Lifecycle Monitoring

<details>
<summary>Relevant Source Files</summary>

- [`src/features/overview/OverviewPage.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/overview/OverviewPage.tsx)
- [`src/features/problems/ProblemsPage.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/problems/ProblemsPage.tsx)
- [`src/components/domain/MarkdownMath.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/components/domain/MarkdownMath.tsx)

</details>

Problem Lifecycle Monitoring is the core system within the TLMC Dashboard for tracking mathematical conjectures from initial synchronization to final upstream submission. It provides real-time visibility into the "AutoSolver" pipeline, which handles problem claiming, AI-driven proof generation, deterministic verification, and human-in-the-loop approval.

The system is organized around a "Lifecycle Funnel" that categorizes problems based on their current state in the pipeline, ranging from raw synced conjectures to merged pull requests in the upstream repository.

## Pipeline Architecture and Data Flow

The monitoring system aggregates data from the AutoSolver backend, presenting a unified view of problem states, active tasks, and submission statuses. The frontend utilizes a polling mechanism (typically every 15-30 seconds) to ensure telemetry and resource data remain current.

```mermaid
graph TD
    A[Upstream Repo] -->|Sync| B(Synced Problems)
    B --> C{Triage}
    C -->|Available| D[Task Scheduling]
    D --> E[AI Prover Rounds]
    E --> F{Verification}
    F -->|Passed| G[Ready to Approve]
    G -->|Manual Action| H[Live Submit]
    H --> I[Upstream PR]
    I -->|Merge| J("Merged / Submitted")
```

Sources: [src/features/overview/OverviewPage.tsx:18-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/overview/OverviewPage.tsx#L18-L30), [README.md:61-65](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L61-L65), [src/i18n/messages/en.ts:111-120](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L111-L120)

## Key Monitoring Components

### 1. Overview Dashboard (KPIs & Funnel)
The `OverviewPage` serves as the primary entry point for monitoring. It displays high-level Key Performance Indicators (KPIs) and a "Problems Lifecycle Funnel" to visualize the distribution of problems across the pipeline.

| KPI | Description | Source Field |
| :--- | :--- | :--- |
| Problems Synced | Total number of problems tracked locally | `data.problems` (reduced) |
| Active Tasks | Currently running solver or reviewer tasks | `data.running.length` |
| Ready to Approve | Tasks that passed all checks and await submission | `data.tasks.READY_TO_SUBMIT` |
| Merged / Submitted | Finalized problems successfully pushed upstream | `data.problems.merged/submitted` |

Sources: [src/features/overview/OverviewPage.tsx:25-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/overview/OverviewPage.tsx#L25-L30), [src/i18n/messages/en.ts:112-116](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L112-L116)

### 2. Problem Detail & Triage Diagnostics
Each problem has a dedicated detail view providing deep inspection of its mathematical statement (rendered via KaTeX), triage results, and historical attempts.

*   **Triage Score:** An AI-generated confidence score (0.0 to 1.0) indicating the likelihood of the problem being solvable.
*   **Unprovable Reports:** If a problem is flagged as "unprovable," the system fetches a specialized report from `problems/{id}/unprovable-report`.
*   **Foreign PR Detection:** The system monitors if external contributors have already opened PRs for the same problem upstream to avoid redundant work.

Sources: [src/features/problems/ProblemDetailPage.tsx:44-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/problems/ProblemDetailPage.tsx#L44-L50), [src/i18n/messages/en.ts:197-210](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L197-L210), [src/features/problems/ProblemsFeature.test.tsx:148-160](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/problems/ProblemsFeature.test.tsx#L148-L160)

### 3. Task Execution & Round Pipeline
Tasks represent specific attempts to solve a problem. The `TaskDetailPage` monitors the "Rounds Timeline," where each round consists of AI generation and deterministic checks.

```mermaid
sequenceDiagram
    participant W as Worker
    participant C as Checks
    participant R as AI Reviewer
    participant D as Dashboard
    autonumber
    W->>+C: Run Deterministic Matrix
    C-->>W: Pass/Fail Results
    W->>+R: Request Independent Review
    R-->>W: Verdict (Semantic Match, etc.)
    W-)D: Update Task State (READY_TO_SUBMIT)
    Note over D: User views Approval Banner
```

Sources: [src/features/tasks/TaskDetailPage.tsx:48-52](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskDetailPage.tsx#L48-L52), [src/i18n/messages/en.ts:285-310](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L285-L310), [README.md:66-70](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L66-L70)

## Submission and Rework Control

The lifecycle includes mechanisms for manual intervention and error recovery.

### Manual Approval Flow
When a task reaches the `READY_TO_SUBMIT` state, it enters a "manual approval" gate. Operators must confirm the submission, which triggers the creation of a real Pull Request if `dry_run` is false.

Sources: [src/features/tasks/TaskDetailPage.tsx:60-75](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskDetailPage.tsx#L60-L75), [src/i18n/messages/en.ts:285-292](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L285-L292)

### Rework and Reset Logic
*   **Unlock Rework:** If a problem hits its submission limit, operators can manually increase the `rework_max_submissions` or `effective_rework_limit`.
*   **Reset Problem:** This action reverts a problem's local status to `available`, allowing the scheduler to claim it again while preserving existing task history.

Sources: [src/features/problems/ProblemDetailPage.tsx:55-65](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/problems/ProblemDetailPage.tsx#L55-L65), [src/i18n/messages/en.ts:220-235](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L220-L235)

## External Integration Monitoring

The system tracks the relationship between local tasks and external GitHub entities.

### GitHub Proof Links
The utility `buildGithubProofLinks` derives direct URLs to the generated Lean code, LaTeX reports, and PDF artifacts hosted on the fork or upstream repositories.

```typescript
// Example of link derivation logic
const links = buildGithubProofLinks({
  forkRepo: "Alice/The-Last-Math-Competition",
  branch: "submission-00000000001",
  commitSha: "deadbeef1234",
  submissionDir: "submissions/00000000001",
  problemId: "00000000001",
});
```
Sources: [src/utils/githubLinks.test.ts:6-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/utils/githubLinks.test.ts#L6-L20), [src/components/domain/PrDetailSheet.tsx:45-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/components/domain/PrDetailSheet.tsx#L45-L55)

### Pull Request Tracking
The `PullRequestsPage` and `PrDetailSheet` monitor the status of upstream PRs, including states like `open`, `merged`, `closed`, or `superseded`.

Sources: [src/features/prs/PullRequestsPage.tsx:17-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/prs/PullRequestsPage.tsx#L17-L30), [src/i18n/messages/en.ts:175-185](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L175-L185)

## Summary
Problem Lifecycle Monitoring in TLMC Dashboard provides a structured environment for managing the complex transition of mathematical conjectures through an automated AI pipeline. By combining high-level KPI overviews with granular task-round inspections and manual control gates, it ensures that only verified and approved proofs are submitted to the upstream competition repository.

---

## Related Chapters

- [Task Execution & Tracing](./06-task-execution-tracing.md)
