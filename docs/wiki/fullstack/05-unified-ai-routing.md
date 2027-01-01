---
title: "Unified 4-Layer AI Routing & Pricing"
outline: deep
---

# Unified 4-Layer AI Routing & Pricing

<details>
<summary>Relevant Source Files</summary>

- [`core/src/tlmc/routing/repo.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/routing/repo.py)
- [`core/src/tlmc/accounts/selector.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/accounts/selector.py)
- [`core/migrations/versions/0008_unified_ai_routing.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/migrations/versions/0008_unified_ai_routing.py)

</details>

The Unified 4-Layer AI Routing system is the central intelligence hub of the TLMC AutoSolver project. It manages how AI requests are directed from high-level roles (like "prover" or "reviewer") down to specific API providers and accounts. This system decoupling allows the project to support multiple model providers, complex pricing structures, and automated failover without hardcoding credentials or model logic into the core agent workflows.

The system is designed to be "hot-reloaded" across all background daemons via Redis signals, ensuring that updates to routing topology or account credentials take effect immediately without service restarts.

Sources: [core/AGENTS.md:89-93](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L89-L93), [core/README.md:1-16](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L1-L16)

## Architecture Overview

The routing logic is structured into four distinct layers that transform a functional requirement into an authenticated API call.

### The 4-Layer Hierarchy

1.  **Role Routing:** Maps a functional role (e.g., `triage`, `prover`) to an ordered chain of Agent Profiles.
2.  **Agent Profiles:** Defines a specific combination of a Coding Agent CLI (e.g., `zcode`, `agy`), a Provider, a Model, and a thinking effort level.
3.  **Providers & Models:** A catalog of available AI service providers and their supported models, including detailed 6-rate pricing metadata.
4.  **Account Pool:** A collection of encrypted credentials (API keys or OAuth tokens) associated with specific providers, managed with quota tracking and budget limits.

### System Topology Diagram

The following diagram illustrates the relationship between these layers and how they interact with the PostgreSQL schema.

```mermaid
graph TD
    Role[Role Routing]
    Profile[Agent Profiles]
    Provider["Providers & Models"]
    Account[Account Pool]
    
    Role -- "references" --> Profile
    Profile -- "references" --> Provider
    Profile -- "restricts to" --> Account
    Account -- "belongs to" --> Provider
    
    subgraph DB [PostgreSQL Schema: tlmc]
        direction TB
        T1[role_routes]
        T2[agent_profiles]
        T3[providers]
        T4[accounts]
    end
    
    Role -.-> T1
    Profile -.-> T2
    Provider -.-> T3
    Account -.-> T4
```
Sources: [core/AGENTS.md:89-102](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L89-L102), [core/migrations/versions/0008_unified_ai_routing.py:1-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/migrations/versions/0008_unified_ai_routing.py#L1-L40)

## Layer 1: Role Routing

Role routing is the entry point for the AutoSolver pipeline. Instead of agents requesting a specific model, they request a "Role". The system then evaluates the `role_routes` table to find the appropriate profile chain.

*   **Primary/Fallback Chains:** Roles support ordered steps. If the primary profile is exhausted (due to rate limits or quota), the system automatically falls back to the next profile in the chain.
*   **Soft Session Affinity:** For roles like "prover", the system attempts to maintain "Soft Affinity," keeping a task on the same account/model combination to maintain context, but failing over if necessary.
*   **Independence Enforcement:** The "Reviewer" role can enforce `review.independence` (e.g., `distinct_provider` or `distinct_model`) to ensure the AI reviewer is not the same as the prover.

Sources: [core/AGENTS.md:102](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L102), [core/migrations/versions/0008_unified_ai_routing.py:15-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/migrations/versions/0008_unified_ai_routing.py#L15-L20)

## Layer 2: Agent Profiles

Agent Profiles (`agent_profiles`) act as reusable execution presets. They decouple the CLI tool from the underlying model.

| Field | Description |
| :--- | :--- |
| `coding_agent` | The CLI tool to use (e.g., `zcode`, `opencode`, `mcode`, `agy`, `claudecode`). |
| `provider_id` | The ID of the provider in the catalog. |
| `model_id` | The specific model string (e.g., `deepseek-r1`). |
| `thinking_effort` | Preset for models supporting variable reasoning effort. |
| `profile_accounts` (join table) | Optional account subset pin restricting a profile to specific accounts of its provider. |

Sources: [core/AGENTS.md:100-102](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L100-L102), [dashboard-frontend/README.md:71-77](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L71-L77)

## Layer 3: Providers & 6-Rate Pricing

The system distinguishes between **Built-in Subscription Providers** (like `zai_sub` or `claude_sub`) and **Custom Metered API Providers** (like OpenAI or Anthropic).

### 6-Rate Costing Model
To accurately track spend across different caching strategies, the system implements a 6-rate pricing model for every entry in `provider_models`.

```mermaid
graph TD
    Pricing[6-Rate Model]
    Pricing --> Input[Input Tokens]
    Pricing --> Output[Output Tokens]
    Pricing --> CacheHit[Cache Hit]
    Pricing --> CacheMiss[Cache Miss]
    Pricing --> W30[Cache Write 30m]
    Pricing --> W12[Cache Write 12h]
```

Pricing is stored in USD per 1 million tokens. An explicit `0` indicates free usage (`$0`/1M), while `NULL` falls back within the model's 6-rate hierarchy (`cache_write_30m -> cache_write_12h -> cache_miss -> input -> 0`, `cache_hit -> cache_miss -> input -> 0`, and `output -> 0`).

Sources: [core/AGENTS.md:94-98](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L94-L98), [dashboard-frontend/src/i18n/messages/en.ts:777-840](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L777-L840), [core/migrations/versions/0008_unified_ai_routing.py:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/migrations/versions/0008_unified_ai_routing.py#L1-L10)

## Layer 4: Account Pool & Security

The `tlmc.accounts` table stores the actual credentials. For security, all sensitive fields (API keys, session tokens) are encrypted using **AES-256-GCM**.

### Managed Account Features
*   **Master Key:** Encryption requires a master key stored in `SK/sk.json` or the `TLMC_ACCOUNT_MASTER_KEY` environment variable.
*   **Quota Monitoring:** For subscription accounts, the `account-manager` daemon pre-warms quota snapshots and manages "cooldowns" after 429 (Rate Limit) or 1302 (Overload) errors.
*   **Budgeting:** Metered API accounts support daily and weekly USD budget caps, calculated as `SUM(agent_runs.cost_usd)`.

Sources: [core/AGENTS.md:98-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L98-L100), [core/AGENTS.md:55-70](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L55-L70), [terminal/README.md:1-19](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L19)

## Data Flow: Resolving a Request

The following sequence diagram shows how a worker resolves a model request into an authenticated environment.

```mermaid
sequenceDiagram
    participant W as Worker
    participant R as Routing Engine
    participant DB as PostgreSQL
    participant RD as Redis
    
    W->>+R: Request Role ("prover")
    R->>DB: Query role_routes & steps
    DB-->>R: Profile Chain [P1, P2]
    
    loop For each Profile
        R->>DB: Get Profile P1 (Model, Provider)
        R->>RD: Check Account Leases/Quotas
        RD-->>R: Account A1 Available
        alt Account Found
            R-->>W: Return (A1, Model, Pricing)
        else Exhausted
            Note over R: Try next profile
        end
    end
    
    W->>W: Execute CLI with 0600 Config Overlay
    W->>RD: Update Usage Counters
```
Sources: [core/AGENTS.md:102](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L102), [core/src/tlmc/accounts/selector.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/accounts/selector.py), [core/src/tlmc/routing/repo.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/routing/repo.py)

## Summary of Database Schema

The unified routing system relies on the following tables within the `tlmc` schema:

| Table | Purpose |
| :--- | :--- |
| `providers` | Defines API protocols, built-in/custom flags, and base URLs. |
| `provider_models` | Catalog of models and their 6-rate USD pricing. |
| `accounts` | Encrypted (AES-256-GCM) AI credentials, health/cooldown state, and quota/USD caps. |
| `agent_profiles` / `profile_accounts` | Reusable `(coding_agent, provider_id, model_id, thinking_effort)` presets and optional account subset pins. |
| `role_routes` / `role_route_steps` | Ordered primary/fallback profile chains for `triage`, `prover`, `reviewer`, and `rework`. |
| `routing_revisions` | Audit snapshots of routing topology modifications. |
| `github_accounts` | Separate encrypted PAT pool for upstream sync and PR submission. |

Sources: [core/AGENTS.md:71-85](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L71-L85), [core/migrations/versions/0008_unified_ai_routing.py:1-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/migrations/versions/0008_unified_ai_routing.py#L1-L50)

The Unified 4-Layer AI Routing & Pricing system provides the necessary abstraction to run a large-scale autonomous solver across diverse AI infrastructures while maintaining strict cost control and operational security.

---

## Related Chapters

- [Agent Orchestration (zcode, agy, claudecode)](./06-agent-orchestration.md)
