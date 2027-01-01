---
title: "Unified 4-Layer AI Routing"
outline: deep
---

# Unified 4-Layer AI Routing

<details>
<summary>Relevant Source Files</summary>

- [`src/tlmc/accounts/pool.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/accounts/pool.py)
- [`src/tlmc/routing/repo.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/routing/repo.py)
- [`src/tlmc/accounts/selector.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/accounts/selector.py)

</details>

The Unified 4-Layer AI Routing system is a centralized architecture within `tlmc` designed to manage AI model providers, inference accounts, execution presets, and role-based logic. By moving routing topology and encrypted credentials from static configuration files into a PostgreSQL database, the system enables hot-reloading of AI routing without restarting background daemons.

This architecture ensures that the Prover, Reviewer, and Triage components can seamlessly failover between accounts and providers while maintaining strict security boundaries and cost controls.

Sources: [AGENTS.md:89-94](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L89-L94), [migrations/versions/0008_unified_ai_routing.py:1-5](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/migrations/versions/0008_unified_ai_routing.py#L1-L5)

## Architecture Overview

The routing logic is structured into four distinct layers, each handled by specific database tables and managed through the `AccountPool`.

### The 4-Layer Hierarchy

1.  **Providers & Model Catalog:** Defines the connection parameters for subscription-based (e.g., `zai_sub`, `claude_sub`) or metered API providers (e.g., OpenAI, Anthropic, Gemini).
2.  **Inference Account Pool:** Stores encrypted credentials (AES-256-GCM) and tracks usage quotas or USD budgets.
3.  **Agent Profiles:** Execution presets that combine a specific coding agent (CLI) with a provider, model, and effort level.
4.  **Role Routing:** The final mapping that assigns prioritized chains of profiles to system roles like `prover` or `reviewer`.

Sources: [AGENTS.md:96-102](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L96-L102), [AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95)

### System Data Flow

The following diagram illustrates how a task request moves through the routing layers to select an active account.

```mermaid
graph TD
    Task[Task Request] --> Role[1. Role Routing]
    Role -->|Select Role: prover/reviewer| Profile[2. Agent Profile]
    Profile -->|Select Preset| Provider[3. Provider Catalog]
    Provider -->|Filter Models| Account[4. Account Pool]
    Account -->|Check Quota/Budget| Lease[Account Lease]
    Lease --> Execution[Agent Execution]
```

Sources: [AGENTS.md:102](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L102), [AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95)

## Layer 1: Providers and Model Catalog

The system supports two types of providers: built-in subscription services and metered APIs. Each provider entry in `tlmc.providers` manages the model catalog and pricing structures.

### Pricing and Costing
The routing system implements a 6-rate costing specification for USD budgeting. Rates are tracked per model in `tlmc.provider_models`:
*   Input tokens
*   Output tokens
*   Cache hits
*   Cache misses
*   Cache write (30m window)
*   Cache write (12h window)

Sources: [migrations/versions/0008_unified_ai_routing.py:1-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/migrations/versions/0008_unified_ai_routing.py#L1-L25), [AGENTS.md:96-101](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L96-L101)

## Layer 2: Inference Account Pool

Accounts are stored in `tlmc.accounts` with credentials encrypted using a master key (`TLMC_ACCOUNT_MASTER_KEY`). The system manages different quota types based on the provider type.

| Quota Type | Provider Category | Enforcement Mechanism |
| :--- | :--- | :--- |
| **Time-based** | Subscription (`zai_sub`, etc.) | 5h / weekly floors and token caps |
| **Budget-based** | Metered API (`openai`, etc.) | Daily / weekly USD budget caps |
| **Cooldown** | All | Automatic 429/1302 error handling |

Sources: [AGENTS.md:102](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L102), [AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95)

## Layer 3: Agent Profiles

Agent profiles (`tlmc.agent_profiles`) act as reusable execution presets. They bind a specific CLI tool to a model and provider.

*   **Locked Profiles:** CLIs like `agy`, `claudecode`, and `codex` are strictly locked to their official subscription providers.
*   **Open Profiles:** CLIs like `zcode`, `opencode`, and `mcode` can share metered API accounts or `coding_plan_key` accounts via temporary `0600` configuration overlays.

Sources: [AGENTS.md:102](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L102), [AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95)

## Layer 4: Role Routing and Affinity

Role routing (`tlmc.role_routes`) defines the primary and fallback chains for system operations.

### Role Definitions
*   **triage:** Low-cost assessment of conjectures.
*   **prover:** The primary agent generating Lean 4 proofs.
*   **reviewer:** An independent agent auditing the proof.
*   **rework:** Handling PR feedback and revisions.

### Soft Session Affinity
The Prover role utilizes **Soft Session Affinity** (`tasks.affinity_*`). This mechanism attempts to keep a task on the same account to maintain context but allows for seamless failover to a fallback profile if the primary account hits a quota limit or enters a cooldown period.

Sources: [AGENTS.md:102](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L102), [migrations/versions/0008_unified_ai_routing.py:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/migrations/versions/0008_unified_ai_routing.py#L1-L10)

## Database Schema

The routing system is backed by a set of relational tables in the `tlmc` schema.

```mermaid
erDiagram
    PROVIDERS ||--o{ PROVIDER_MODELS : contains
    PROVIDERS ||--o{ ACCOUNTS : owns
    PROVIDERS ||--o{ AGENT_PROFILES : used-by
    AGENT_PROFILES ||--o{ PROFILE_ACCOUNTS : links
    ROLE_ROUTES ||--o{ ROLE_ROUTE_STEPS : defines
    ROLE_ROUTE_STEPS }|--|| AGENT_PROFILES : targets
```

Sources: [migrations/versions/0008_unified_ai_routing.py:1-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/migrations/versions/0008_unified_ai_routing.py#L1-L50), [AGENTS.md:61-70](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L61-L70)

## Management and Operations

Routing can be managed via the `tlmc` CLI, allowing operators to update the topology without modifying `config.json`.

### Common Commands
*   `tlmc provider list`: View configured AI providers.
*   `tlmc account import-ambient`: Onboard local CLI logins into the managed pool.
*   `tlmc routing export|import`: Backup or migrate the routing topology.
*   `tlmc role list`: Inspect the current profile chains for each role.

Sources: [README.md:115-135](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L115-L135), [AGENTS.md:102](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L102), [README.zh-CN.md:117-137](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L117-L137)

## Summary

The Unified 4-Layer AI Routing system provides a robust, database-driven framework for managing complex AI interactions. By decoupling accounts from specific tasks and utilizing a tiered routing logic with soft affinity, `tlmc` ensures high availability and cost-efficiency for autonomous proving and review pipelines.

---

## Related Chapters

- [Database Schema & Persistence](./09-database-schema-persistence.md)
