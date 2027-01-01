---
title: "AI Agent Adapters"
outline: deep
---

# AI Agent Adapters

<details>
<summary>Relevant Source Files</summary>

- [`src/tlmc/agents/spec.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/agents/spec.py)
- [`src/tlmc/agents/base.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/agents/base.py)
- [`src/tlmc/agents/zcode.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/agents/zcode.py)
- [`src/tlmc/agents/claudecode.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/agents/claudecode.py)

</details>

AI Agent Adapters in the `tlmc` project serve as the bridge between the core automation pipeline and various external AI coding agents. These adapters encapsulate the logic required to interact with specific CLI-based agents (such as `zcode`, `opencode`, `mcode`, `agy`, `claudecode`, and `codex`) or API-based providers. They handle environment preparation, credential injection, and result extraction, ensuring that the `worker` process can treat different AI models and tools through a unified interface.

The system is designed to support a multi-round "Prover-Reviewer" workflow. Adapters manage the lifecycle of an agent run, from setting up isolated workspaces to parsing the final `result.json` produced by the agent. This abstraction allows the project to support both subscription-based CLI tools and metered API providers seamlessly.

Sources: [src/tlmc/agents/spec.py:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/agents/spec.py#L1-L20), [AGENTS.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L1-L15), [src/tlmc/demo.py:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L1-L20)

## Architecture and Core Components

The adapter system is built on a hierarchy of classes and specifications that define how an agent should be executed. The core logic resides in the `AgentRunner` and its specialized implementations.

### Agent Specifications
The project defines a set of supported "Coding Agents" which are primarily CLI tools. These are categorized into subscription-based and open CLI tools.

| Agent ID | Type | Description |
|---|---|---|
| `zcode` | Open CLI | Z.ai coding agent |
| `opencode` | Open CLI | Open-source coding agent |
| `mcode` | Open CLI | MiniMax coding agent |
| `agy` | Subscription | Antigravity CLI |
| `claudecode` | Subscription | Anthropic Claude Code CLI |
| `codex` | Subscription | Codex CLI |

Sources: [src/tlmc/agents/spec.py:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/agents/spec.py#L1-L15), [src/tlmc/config.py:23-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/config.py#L23-L25), [AGENTS.md:89-102](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L89-L102)

### The Agent Runner
The `AgentRunner` is the primary interface for executing an AI agent. It handles the `AgentRequest`, which contains the workspace path, environment variables, and the specific prompt or task instructions.

```mermaid
graph TD
    Request[AgentRequest] --> Runner{AgentRunner}
    Runner -->|Proprietary OAuth Sandbox| PropCLI["agy / claudecode / codex CLI"]
    Runner -->|0600 Temp Overlay or OAuth| OpenCLI["zcode / opencode / mcode CLI"]
    PropCLI --> Result["AgentResult (output, session_id, 6-class tokens, failure)"]
    OpenCLI --> Result
    Result --> Worker["Worker: workspace.read_result(result.json) & compute_model_cost_usd()"]
```

Sources: [src/tlmc/agents/base.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/agents/base.py), [src/tlmc/demo.py:30-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L30-L45)

## Data Flow: Agent Execution Cycle

The execution of an agent follows a strict lifecycle coordinated between `AccountPool`, `AgentRunner`, and `Worker` to ensure isolation and reproducibility.

1.  **Lease & Sandbox Materialization:** `AccountPool.acquire_agent()` decrypts credentials (AES-256-GCM), prepares the `0700` account sandbox (`var/accounts/<provider>/<id>/home/` for `cli_oauth`) or `env_overrides`, and returns an `AccountLease`.
2.  **Config Overlay Setup:** Open CLI runners (`zcode`, `opencode`, `mcode`) generate per-run `0600` temporary config overlays when bound to metered API or `coding_plan_key` accounts, while proprietary CLIs (`agy`, `claudecode`, `codex`) strip third-party API variables.
3.  **Execution:** `AgentRunner.run()` spawns the CLI subprocess inside the isolated task workspace (`var/runs/<problem>/<task>/`) or review sandbox (`var/reviews/<task>/round-<n>/`) and parses the session ID, failure classification, and 6-class token usage.
4.  **Verdict & Costing:** `Worker` reads `result.json` (or the review verdict JSON) and computes `cost_usd` using `lease.model_pricing`.

```mermaid
sequenceDiagram
    autonumber
    participant W as Worker
    participant P as AccountPool
    participant A as AgentRunner
    participant S as Isolated CLI Subprocess
    
    W->>+P: acquire_agent(role, affinity_*, pinned_*)
    P->>P: Decrypt creds & materialize sandbox / env_overrides
    P-->>-W: AccountLease (env_overrides, model_pricing)
    W->>+A: run(AgentRequest)
    A->>+S: Spawn CLI Process (CWD: Task WS / Review Sandbox)
    S->>S: Generate Lean/LaTeX & write result.json
    S-->>-A: Exit + transcript / usage output
    A-->>-W: AgentResult (output, session_id, 6-class tokens, failure)
    W->>W: read_result(result.json) & compute_model_cost_usd()
    W->>P: release_agent(lease)
```

Sources: [src/tlmc/agents/base.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/agents/base.py), [src/tlmc/demo.py:167-217](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L167-L217), [AGENTS.md:55-94](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L55-L94)

## Unified 4-Layer AI Routing

Adapters interact with a 4-layer routing system stored in PostgreSQL to determine which account and model to use for a specific role (Prover or Reviewer).

*   **Providers:** Definitions for subscription (e.g., `zai_sub`) or metered API (e.g., `openai_chat`) services.
*   **Accounts:** Individual credentials with quota tracking and budget caps.
*   **Profiles:** Execution presets combining an agent, provider, model, and effort level.
*   **Role Routes:** Chains of profiles assigned to roles like `prover` or `reviewer`.

Sources: [src/tlmc/config.py:35-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/config.py#L35-L50), [AGENTS.md:89-102](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L89-L102), [AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95)

## Reviewer Adapters and Independence

A critical feature of the adapter system is the **Independent Reviewer Sandbox**. When an agent is acting as a reviewer, the adapter ensures it has no access to the prover's internal memory or session transcripts.

| Review Mode | Deterministic Checks | Session Type | Prior Review Provided |
|---|---|---|---|
| `layered_with_prior` | Yes | Fresh each round | Yes (`PRIOR_REVIEW.json`) |
| `layered_fresh` | Yes | Fresh each round | No |
| `gemini_only` | No | Fresh each round | No |

`AccountPool` (via `selector.py`) enforces `review.independence` by filtering candidate profiles/accounts so the reviewer uses a `distinct_provider` or `distinct_model` from the task's last prover run.

Sources: [src/tlmc/config.py:40-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/config.py#L40-L45), [AGENTS.md:78-87](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L78-L87), [src/tlmc/demo.py:175-190](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L175-L190)

## Demo and Fake Adapters

For testing and local development without AI accounts, the project provides a `FakeAgentRunner` and a `_DemoAdapter`. These simulate agent behavior by writing predefined Lean proofs and reports to the workspace.

```python
def _reviewer_approve(req: AgentRequest) -> AgentResult:
    # Simulates an independent reviewer approving a proof
    verdict = {
        "pass": True,
        "compiled": True,
        "semantic_match": True,
        "format_ok": True,
        "summary": "Demo proof verified: Main.lean proves demo_main.",
    }
    return ok_result("agy", text=json.dumps(verdict))
```

Sources: [src/tlmc/demo.py:175-190](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L175-L190), [src/tlmc/demo.py:110-125](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L110-L125)

## Summary

AI Agent Adapters provide the necessary abstraction to run a diverse set of AI tools within a unified mathematical formalization pipeline. By managing isolation, credential injection, and the routing of tasks between Provers and Reviewers, these adapters enable the `tlmc` core to scale across different AI providers while maintaining the integrity of the "Independent Review" design principle.

---

## Related Chapters

- [Unified 4-Layer AI Routing](./08-unified-ai-routing.md)
