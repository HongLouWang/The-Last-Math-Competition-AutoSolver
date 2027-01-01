---
title: "Security Boundaries & Isolation"
outline: deep
---

# Security Boundaries & Isolation

<details>
<summary>Relevant Source Files</summary>

- [`src/tlmc/isolation.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/isolation.py)
- [`src/tlmc/accounts/sandbox.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/accounts/sandbox.py)

</details>

The TLMC-Core system implements a multi-layered security architecture designed to isolate AI agents (provers and reviewers) from the host environment and from each other. This is critical to prevent prompt injection attacks, unauthorized access to competition secrets, and "cheating" where a reviewer might inadvertently access a prover's internal logic or memory.

The isolation strategy covers three primary domains:
1.  **Filesystem Isolation:** Restricting agents to specific task or sandbox directories.
2.  **Network Isolation:** Blocking access to external URLs and internal infrastructure.
3.  **Logical/Reviewer Isolation:** Ensuring reviewers operate in a "zero-knowledge" environment relative to the prover's internal process.

## Architecture Overview

The isolation system is managed through a centralized configuration that defines boundaries for different stages of the pipeline (triage, prover, reviewer).

```mermaid
graph TD
    Config[Settings Configuration]
    Config --> Triage[Triage Stage]
    Config --> Prover[Prover Stage]
    Config --> Reviewer[Reviewer Stage]

    Prover --> FS_P[Filesystem Sandbox]
    Prover --> Net_P[Network Blocklist]

    Reviewer --> FS_R[Review Sandbox]
    Reviewer --> Net_R[Network Blocklist]
    Reviewer --> Logic_R[Reviewer Independence]
```

Sources: [src/tlmc/isolation.py:1-75](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/isolation.py#L1-L75), [docs/threat-model.md](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/docs/threat-model.md)

## Filesystem Isolation

Agents are strictly confined to a task-specific workspace. For provers, this is the `var/runs/<problem>/<task>/` directory. For reviewers, a separate "sandbox" is created to prevent access to the prover's internal logs or `result.json`.

### Workspace Structure
When a task is created, the system initializes a structured directory tree:
- `problem/`: Contains the original conjecture and rework context.
- `submission/`: The only directory intended for agent deliverables (Lean code, LaTeX).
- `.tlmc/`: Internal logs and metadata, hidden or stripped during review.

Sources: [src/tlmc/workspace.py:75-124](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L75-L124), [src/tlmc/demo.py:167-217](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L167-L217)

### Review Sandbox Creation
The `create_review_sandbox` function (referenced in tests) ensures that a reviewer only sees the necessary files. It explicitly excludes:
- Prover session transcripts.
- Internal `result.json` files.
- Local memory/history files (`tlmc ctx`).

Sources: [tests/test_workspace.py:48-93](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/tests/test_workspace.py#L48-L93), [templates/AGENTS.review.md:1-28](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L1-L28)

## Network Isolation

The system employs a `NetworkBlocklist` and `LocalFilterProxy` to control outbound traffic. This prevents agents from exfiltrating data or accessing forbidden repositories during the competition.

### Blocklist Mechanism
The isolation specification allows for:
- **Blocked URLs:** Specific domains or repository paths (e.g., GitHub mirrors).
- **Configured Repositories:** Automatic blocking of the competition and solver repositories.

Sources: [src/tlmc/isolation.py:30-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/isolation.py#L30-L60), [tests/test_isolation.py:1-75](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/tests/test_isolation.py#L1-L75)

### Execution Flow
Isolated execution is handled via the `isolated_execution` context manager, which applies the filesystem and network constraints before the agent process starts.

```mermaid
sequenceDiagram
    participant W as Worker
    participant I as Isolation Manager
    participant P as Agent Process

    W->>+I: build_isolation_spec(stage)
    I-->>W: Spec (FS=True, Net=True)
    W->>+I: isolated_execution(spec)
    I->>I: Apply FS Sandbox
    I->>I: Start Network Proxy
    I->>+P: Spawn Process (CWD=Sandbox)
    P->>P: Execute Task
    P-->>I: Exit
    deactivate I
    I->>I: Cleanup Proxy
    I-->>W: Done
```

Sources: [src/tlmc/isolation.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/isolation.py), [src/tlmc/worker.py:475-507](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py#L475-L507)

## Reviewer Independence

A core security boundary is the "Independence Gate" between the prover and the reviewer. This is enforced through both technical and procedural means.

| Feature | Implementation | Purpose |
| :--- | :--- | :--- |
| **Directory Stripping** | `var/reviews/<task>/round-n/` | Removes prover memory and transcripts. |
| **Provider Independence** | `review.independence: "distinct_provider"` | Uses a different AI model/provider for review. |
| **Deterministic Gate** | `Checker` module | Rejects `sorry`, `admit`, and build failures before AI review. |
| **Axiom Control** | `#print axioms` | Only `propext`, `Classical.choice`, and `Quot.sound` are permitted. |

Sources: [README.md:40-61](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L40-L61), [templates/AGENTS.review.md:1-28](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L1-L28), [src/tlmc/demo.py:167-217](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L167-L217)

## Deterministic Security Gates

Before a task reaches a human or AI reviewer, it must pass a "Deterministic Gate." This gate checks for forbidden Lean tokens and environment violations that could compromise the integrity of the proof.

### Forbidden Tokens
The system scans for keywords that bypass the Lean kernel's verification:
- `sorry`, `admit`
- `native_decide`
- `unsafe`, `implemented_by`
- `axiom`, `extern`, `opaque`

Sources: [templates/AGENTS.task.md:1-53](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.task.md#L1-L53), [src/tlmc/demo.py:167-217](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L167-L217)

## Summary

Security in TLMC-Core is not a single feature but a combination of filesystem sandboxing, network filtering, and strict data-flow control between agent roles. By enforcing a "manual gate" (`tlmc submit`) and isolating the reviewer's environment, the system ensures that AI-generated proofs are both technically valid and independently verified without cross-contamination of internal agent states.

---

## Related Chapters

- [Workspace & Artifact Management](./10-workspace-management.md)
- [Isolated AI Reviewer](./06-independent-reviewer.md)
