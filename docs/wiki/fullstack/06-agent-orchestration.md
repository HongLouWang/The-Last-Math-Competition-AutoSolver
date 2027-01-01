---
title: "Agent Orchestration (zcode, agy, claudecode)"
outline: deep
---

# Agent Orchestration (zcode, agy, claudecode)

<details>
<summary>Relevant Source Files</summary>

- [`core/src/tlmc/agents/base.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/agents/base.py)
- [`core/src/tlmc/agents/zcode.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/agents/zcode.py)
- [`core/src/tlmc/agents/claudecode.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/agents/claudecode.py)

</details>

Agent Orchestration in the TLMC AutoSolver project refers to the management and execution of specialized AI agents—primarily `zcode`, `agy`, and `claudecode`—within a structured pipeline designed to solve mathematical conjectures. The system decouples the "Coding Agent" (the CLI executor) from the "Account Provider" and the "Model," allowing for flexible routing and multi-round verification.

Sources: [core/AGENTS.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L1-L15), [dashboard-frontend/src/i18n/messages/en.ts:530-535](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L530-L535)

## Orchestration Architecture

The orchestration logic is built around a multi-stage pipeline where different agents take on specific roles: Triage, Prover, Reviewer, and Rework. Each task is executed within an isolated workspace to prevent state leakage and ensure reproducibility.

### Agent Roles and Lifecycle

The pipeline follows a state machine transition from initial conjecture sync to final submission.

```mermaid
graph TD
    A[Sync Upstream] --> B[Triage Batch]
    B --> C["Worker: Prover Stage"]
    C --> D[Deterministic Checks]
    D --> E["Worker: Reviewer Stage"]
    E --> F{"Pass?"}
    F -- No --> G["Rework/Retry"]
    F -- Yes --> H[Ready to Submit]
    G --> C
    H --> I[Manual Approval]
    I --> J[GitHub Submission]
```

Sources: [core/AGENTS.md:48-65](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L48-L65), [core/README.md:139-158](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L139-L158), [terminal/src/tlmc_terminal/types.py:38-54](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/types.py#L38-L54)

### Supported Agent CLIs

The system supports several third-party and internal agent interfaces, each identified by a unique ID.

| Agent ID | Description | Native Thinking Support |
| :--- | :--- | :--- |
| `zcode` | Primary coding agent (Z.ai) | none to ultra_high |
| `agy` | Antigravity agent, often used for reviews | none to max |
| `claudecode` | Anthropic's Claude Code CLI | low to max |
| `mcode` | MiniMax Code CLI (open coding agent) | `off`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max` |
| `opencode` | OpenCode CLI (open coding agent) | `none`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max` |
| `codex` | OpenAI Codex CLI (locked to `codex_sub`) | `none`, `minimal`, `low`, `medium`, `high`, `xhigh` |

Sources: [terminal/src/tlmc_terminal/types.py:14-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/types.py#L14-L15), [terminal/src/tlmc_terminal/types.py:75-83](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/types.py#L75-L83)

## Workspace Isolation and Context Management

To maintain the integrity of the "Independent Review" process, the orchestrator creates strictly separated directories for each task and round.

### Directory Structure
- **Task Workspace:** `var/runs/<problem>/<task>/`
- **Review Sandbox:** `var/reviews/<task>/round-<n>/`
- **Account Sandbox:** `var/accounts/<provider>/<account_id>/home/`

Sources: [core/src/tlmc/workspace.py:101-105](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L101-L105), [core/AGENTS.md:85-95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L85-L95)

### The Reviewer Protocol
The `agy` agent is frequently used in the `Reviewer` role. It is instructed to judge only the contents of its specific sandbox, which includes the conjecture (`ORIGINAL.md`), rules (`RULES.md`), and the candidate `submission/` (Lean 4 code and LaTeX report). It is explicitly forbidden from accessing the Prover's internal logs or memory.

Sources: [core/templates/AGENTS.review.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L1-L10), [core/src/tlmc/demo.py:173-175](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L173-L175)

## Execution Flow: Prover to Reviewer

The following sequence diagram illustrates the interaction between the orchestrator and the agents during a standard task run.

```mermaid
sequenceDiagram
    participant S as Scheduler
    participant W as Worker (State Machine)
    participant P as Prover (zcode/claudecode)
    participant C as Deterministic Checker
    participant R as Reviewer (agy)

    S->>+W: Launch Task
    W->>+P: Request Proof (Round N)
    Note right of P: Writes Lean 4 & LaTeX
    P-->>W: Artifacts Generated
    deactivate W
    W->>+C: Run Layout & Token Checks
    C-->>W: CheckResult (Pass/Fail)
    W->>+R: Request Independent Audit
    Note over R: Compiles Lean, checks semantics
    R-->>W: JSON Verdict (pass: true/false)
    W-->>S: Task Status Update
```

Sources: [core/src/tlmc/demo.py:167-210](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L167-L210), [core/AGENTS.md:58-65](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L58-L65), [core/templates/AGENTS.review.md:24-28](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L24-L28)

## Configuration and Routing

Orchestration is controlled via `Agent Profiles`, which decouple the CLI from the underlying model. This allows an operator to run open CLIs (`zcode`, `opencode`, `mcode`) against any metered API provider (e.g., `deepseek`, `anthropic`) while keeping proprietary CLIs (`agy`, `claudecode`, `codex`) locked to their official subscription account pools (`agy`, `claude_sub`, `codex_sub`).

### Profile Attributes
- **Coding Agent:** The CLI binary to execute (e.g., `zcode`).
- **Account Provider:** The source of credentials (e.g., `zai_sub`, `openai_chat`).
- **Model:** The specific LLM to use.
- **Thinking Effort:** A scale (e.g., `low`, `medium`, `high`) that maps to the agent's native reasoning intensity.

Sources: [dashboard-frontend/src/i18n/messages/en.ts:530-540](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L530-L540), [terminal/src/tlmc_terminal/types.py:17-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/types.py#L17-L30)

### Routing Policies
The orchestrator uses selection policies to choose accounts for agent runs:
- `earliest_reset_balanced`: Prioritizes accounts whose rate limits reset soonest.
- `most_headroom`: Chooses accounts with the highest remaining quota.
- `priority_drain`: Exhausts specific accounts first.

Sources: [terminal/src/tlmc_terminal/types.py:31-33](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/types.py#L31-L33), [dashboard-frontend/src/i18n/messages/en.ts:505-510](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L505-L510)

## Summary

Agent Orchestration in TLMC AutoSolver provides a robust framework for managing complex AI workflows. By utilizing specialized agents like `zcode` for generation and `agy` for verification, and enforcing strict filesystem isolation and deterministic checks, the system ensures that mathematical proofs are both high-quality and independently verified before submission.

---

## Related Chapters

- [Unified 4-Layer AI Routing & Pricing](./05-unified-ai-routing.md)
