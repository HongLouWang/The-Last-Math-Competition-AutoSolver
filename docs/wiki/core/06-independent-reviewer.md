---
title: "Isolated AI Reviewer"
outline: deep
---

# Isolated AI Reviewer

<details>
<summary>Relevant Source Files</summary>

- [`src/tlmc/reviewer.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/reviewer.py)
- [`templates/AGENTS.review.md`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md)
- [`templates/review.schema.json`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/review.schema.json)

</details>

The **Isolated AI Reviewer** is a critical security and quality assurance component of the `tlmc` pipeline. Its primary purpose is to provide an objective, third-party audit of conjectures solved by the Prover agent. By operating within a strict sandbox that strips away the Prover's internal thought process, session transcripts, and intermediate files, the Reviewer ensures that the final submission (Lean 4 proof and LaTeX report) is semantically correct, follows competition rules, and compiles successfully without relying on "hidden" context.

Sources: [README.md:40-61](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L40-L61), [AGENTS.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L1-L15), [templates/AGENTS.review.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L1-L10)

## Architecture and Isolation Boundaries

The Reviewer operates under a "Zero-Knowledge" principle regarding the Prover's internal state. When a task moves from the Prover to the Reviewer, a dedicated workspace is created that is physically separated from the Prover's working directory.

### Sandbox Construction
The system creates a review sandbox at `var/reviews/<task>/round-<n>/`. This directory is populated only with the essential files required for verification:
*   `ORIGINAL.md`: The original conjecture statement.
*   `RULES.md`: The competition rules.
*   `submission/`: The candidate proof (Lean) and report (LaTeX).
*   `PRIOR_REVIEW.json`: (Optional) Feedback from previous review rounds to allow for iterative fixes.

Sources: [src/tlmc/workspace.py:38-46](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L38-L46), [AGENTS.md:55-94](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L55-L94), [tests/test_workspace.py:48-93](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/tests/test_workspace.py#L48-L93)

### Isolation Flow
The following diagram illustrates how the system transitions from a Prover's workspace to an isolated Reviewer environment.

```mermaid
graph TD
    A[Prover Workspace] -->|Task Finished| B{Deterministic Checker}
    B -->|Pass| C[Create Review Sandbox]
    B -->|Fail| A
    C -->|Strip| D[Remove result.json]
    C -->|Strip| E[Remove Prover Memory]
    C -->|Strip| F[Remove Session Transcripts]
    D & E & F --> G[Isolated Reviewer Environment]
    G -->|Execute| H[AI Reviewer Agent]
```
Sources: [src/tlmc/worker.py:475-507](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py#L475-L507), [README.md:40-61](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L40-L61), [src/tlmc/workspace.py:114-150](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L114-L150)

## Reviewer Responsibilities

The Reviewer agent is tasked with four primary verification pillars as defined in the system templates.

| Pillar | Verification Requirements |
| :--- | :--- |
| **Compilation** | Must run `lake build` successfully. No forbidden axioms (e.g., `sorry`, `admit`, `unsafe`) allowed. |
| **Semantic Match** | Ensure the Lean theorem states exactly the conjecture or its negation (no trivialized statements). |
| **Report Quality** | `report.tex` must compile to PDF, be written in English, and match the Lean development. |
| **Format** | Adherence to `RULES.md`, including LaTeX source and auxiliary code reproducibility. |

Sources: [templates/AGENTS.review.md:1-28](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L1-L28), [src/tlmc/demo.py:167-217](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L167-L217)

## Data Flow and Result Schema

The Reviewer communicates its findings through a structured JSON object. This ensures the `tlmc` worker can programmatically decide whether to approve the task for submission or send it back to the Prover for rework.

### Sequence of Review Execution
The `worker.py` orchestrates the transition and execution of the reviewer.

```mermaid
sequenceDiagram
    participant W as Worker
    participant S as Sandbox Manager
    participant R as AI Reviewer
    participant D as Database

    W->>+S: create_review_sandbox(task_id, round)
    S-->>W: Sandbox Path (Isolated)
    W->>+R: Execute Review Agent (Role: reviewer)
    Note over R: Judge only submission/ folder
    R-->>W: Return JSON Verdict
    W->>D: Save Review Result
    alt verdict.accepted (pass & compiled & semantic_match & format_ok & no blocker/major issues)
        W->>D: Transition to READY_TO_SUBMIT
    else Rejected
        W->>D: Transition to PROVING (Round N+1 with feedback)
    end
```
Sources: [src/tlmc/worker.py:475-507](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py#L475-L507), [src/tlmc/workspace.py:114-150](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L114-L150), [templates/AGENTS.review.md:1-28](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L1-L28)

### Output Contract
The Reviewer must return a JSON object following this structure:
```json
{
  "pass": "boolean",
  "compiled": "boolean",
  "semantic_match": "boolean",
  "format_ok": "boolean",
  "issues": [
    {
      "severity": "blocker | major | minor",
      "location": "string",
      "description": "string",
      "fix_hint": "string"
    }
  ],
  "summary": "string"
}
```
Sources: [templates/AGENTS.review.md:25-28](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L25-L28), [src/tlmc/demo.py:167-217](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L167-L217)

## Review Modes

The system supports different operational modes for the reviewer, configured via `config.json`.

| Mode | Description |
| :--- | :--- |
| `layered_with_prior` | Default. Deterministic checks run first; Reviewer receives feedback from previous rounds. |
| `layered_fresh` | Deterministic checks run first; Reviewer starts with no prior context each round. |
| `gemini_only` | Skips deterministic checks and goes straight to AI review (typically for specific model testing). |

In addition, `review.independence` (default `"distinct_provider"`, options `"distinct_provider" | "distinct_model" | "none"`) enforces at the `AccountPool` level that the Reviewer uses a different provider or model than the task's last Prover run (`tasks.last_prover_provider_id` / `last_prover_model`).

Sources: [AGENTS.md:55-94](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L55-L94), [src/tlmc/worker.py:475-507](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py#L475-L507)

## Summary

The Isolated AI Reviewer acts as a gatekeeper within the `tlmc` ecosystem. By enforcing physical and informational isolation between the Prover and the Reviewer, the system mitigates the risk of "hallucination confirmation" where an agent might overlook its own errors. The use of deterministic pre-checks (forbidden token scanning) combined with high-level AI semantic analysis provides a robust multi-layered defense against invalid mathematical submissions.

Sources: [README.md:40-61](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L40-L61), [AGENTS.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L1-L15), [src/tlmc/demo.py:167-217](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L167-L217)

---

## Related Chapters

- [Worker State Machine](./03-worker-state-machine.md)
- [Security Boundaries & Isolation](./12-security-isolation.md)
