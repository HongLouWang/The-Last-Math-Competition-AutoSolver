---
title: "PR Rework & Feedback Loop"
outline: deep
---

# PR Rework & Feedback Loop

<details>
<summary>Relevant Source Files</summary>

- [`core/src/tlmc/rework/service.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/rework/service.py)
- [`core/src/tlmc/rework/policy.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/rework/policy.py)

</details>

The PR Rework & Feedback Loop is a critical subsystem in the TLMC-AutoSolver that handles the lifecycle of rejected Pull Requests (PRs). When an upstream PR is closed or receives changes requested by a maintainer, the Rework Service detects these events, summarizes the reasons for rejection using AI or heuristics, and spawns new rework tasks to address the feedback. This creates a closed-loop system where the "prover" agent can iterate on its Lean proofs based on real-world maintainer feedback.

## Architecture Overview

The rework system consists of a background service (`ReworkService`) that monitors the state of submissions and a set of UI components in the Dashboard and Terminal for manual oversight. It integrates with the GitHub pool to fetch comments and the workspace manager to prepare the environment for subsequent attempts.

```mermaid
graph TD
    A[GitHub Upstream] -- PR Closed/Rejected --> B[Rework Collector]
    B -- Raw Rejection Data --> C[Summarizer]
    C -- Action Items & Context --> D[Rework Service]
    D -- New Task --> E[Workspace Manager]
    E -- REWORK.md + Files --> F[Prover Agent]
    F -- New Submission --> A
```
    
Sources: [core/src/tlmc/rework/service.py:1-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/rework/service.py#L1-L30), [core/src/tlmc/workspace.py:143-150](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L143-L150), [core/README.md:139-179](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L139-L179)

## Rework Detection and Summarization

The `ReworkService` performs periodic "ticks" to identify submissions that require rework. Detection is governed by a policy (configured via `rework.detect`) which can target closed PRs, PRs with "Changes Requested" status, or both.

### Summarization Strategies
Once a rejection is detected, the system uses one of several summarizers to distill the feedback into actionable items for the next agent run:
- **ChainSummarizer / ManagedAgentSummarizer:** Uses LLMs to analyze GitHub comments and PR state.
- **HeuristicSummarizer:** Uses predefined rules to categorize rejections.
- **Action Items:** The final output includes a list of specific tasks (e.g., "Update Finset lemma") presented to the agent.

Sources: [core/src/tlmc/rework/service.py:31-77](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/rework/service.py#L31-L77), [dashboard-frontend/src/features/rework/ReworkPage.tsx:40-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/rework/ReworkPage.tsx#L40-L60)

### Rejection Context Formatting
The system formats the history of the problem into a `REWORK.md` file. This file includes the previous PR URL, the attempt number, the category of rejection (e.g., `lean_error`), and the summarized action items.

Sources: [core/src/tlmc/rework/service.py:53-72](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/rework/service.py#L53-L72), [core/src/tlmc/workspace.py:143-150](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L143-L150)

## Workspace Preparation for Rework

When a rework task is spawned, the `workspace.py` module handles the physical setup of the agent's directory. Unlike a fresh task, a rework task inherits context from the previous failed attempt.

### File Inheritance and Rework Context
1.  **REWORK.md:** A new file is created in the `problem/` directory containing the summarized feedback.
2.  **File Copying:** Allow-listed files from the previous submission (e.g., Lean source files) are copied to the new workspace to prevent the agent from starting from scratch.
3.  **AGENTS.md Update:** The agent instructions are updated to reflect the new round and the presence of rework context.

Sources: [core/src/tlmc/workspace.py:114-150](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L114-L150), [core/templates/AGENTS.task.md:1-53](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.task.md#L1-L53)

## Rework Policies and Configuration

The behavior of the rework loop is highly configurable through the system settings. These settings can be managed via the Web Dashboard or the Terminal TUI.

| Configuration Field | Description | Default/Options |
| :--- | :--- | :--- |
| `rework.mode` | Determines whether rework task submissions auto-submit or require manual approval (`null` inherits `submit.mode`). | `"manual"`, `"auto"`, or `null` |
| `rework.detect` | Which GitHub PR states trigger the rework flow. | `closed`, `changes_requested`, `both` |
| `rework.resubmit_strategy` | How the new submission should be handled on GitHub. | `new_pr`, `update_or_new`, `reopen` |
| `max_submissions_per_problem` | The global limit for how many times a single problem can be reworked. | Integer (e.g., 10) |
| `poll_minutes` | Frequency of checking GitHub for PR status updates. | Integer (minutes) |

Sources: [dashboard-frontend/src/features/rework/ReworkPage.tsx:40-73](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/rework/ReworkPage.tsx#L40-L73), [terminal/src/tlmc_terminal/i18n/en.py:392-445](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L392-L445)

## Sequence: The Rework Loop

The following sequence diagram illustrates the interaction between the core service, the database, and the external GitHub environment during a rework cycle.

```mermaid
sequenceDiagram
    autonumber
    participant S as ReworkService (pr-rework)
    participant DB as PostgreSQL
    participant GH as GitHub API
    participant W as Worker Process

    S->>DB: Query latest Submissions (pr_state in open/closed, no Rejection yet)
    DB-->>S: Candidate submissions
    S->>GH: collect_raw() PR reviews & comments (on detect match)
    GH-->>S: Raw feedback payload
    S->>S: ChainSummarizer (ManagedAgentSummarizer -> HeuristicSummarizer)
    S->>DB: Insert Rejection (status = pending or reason_unknown)
    alt Effective submission limit reached
        S->>DB: Mark Problem local_status = resubmit_exhausted, Rejection = exhausted
    else Concurrency slot available & Rejection = pending
        S->>DB: create_rework_task (Task=QUEUED, Rejection=reworking)
        S->>W: Spawn tlmc worker <task_id>
        W->>W: create_task_workspace() + write_rework_files(REWORK.md, prev files)
    end
```

Sources: [core/src/tlmc/rework/service.py:1-77](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/rework/service.py#L1-L77), [core/src/tlmc/workspace.py:143-150](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L143-L150), [core/src/tlmc/submitter.py:1-85](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/submitter.py#L1-L85)

## Operator Controls

Operators can intervene in the rework loop through the "Rework" page in the dashboard or the "PR Rework" view in the terminal.

### Unlocking Rework
When a problem reaches the `max_submissions_per_problem` limit, it is marked as "Exhausted." Operators can manually "Unlock Rework" for a specific problem, which increments the submission cap or resets it, allowing the agent to try again.

### Manual Triage
In `manual` mode, rejections are queued for operator review. The operator can inspect the "AI Rejection Diagnosis" and the "Action Items" before approving the creation of a new rework task.

Sources: [dashboard-frontend/src/features/rework/ReworkPage.tsx:1-73](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/rework/ReworkPage.tsx#L1-L73), [terminal/src/tlmc_terminal/ui/views/rework.py:1-54](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/rework.py#L1-L54), [terminal/src/tlmc_terminal/i18n/en.py:114-162](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L114-L162)

## Summary

The PR Rework & Feedback Loop transforms the linear proof generation process into an iterative cycle. By capturing maintainer feedback from GitHub and injecting it back into the agent's workspace via `REWORK.md`, the system enables the AutoSolver to correct formalization errors, address missing lemmas, and refine its mathematical arguments until the proof is successfully merged.

---

## Related Chapters

- [Core Engine & Worker State Machine](./04-core-engine-state-machine.md)
