---
title: "AI Routing & Account Management"
outline: deep
---

# AI Routing & Account Management

<details>
<summary>Relevant Source Files</summary>

- [`src/tlmc_terminal/ui/views/routing.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/routing.py)
- [`src/tlmc_terminal/ui/drawers/account_detail.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/drawers/account_detail.py)
- [`src/tlmc_terminal/utils/unicode_charts.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/utils/unicode_charts.py)

</details>

The AI Routing & Account Management system serves as the central control plane for managing inference resources within the TLMC AutoSolver pipeline. It provides a unified interface for configuring LLM providers, managing a pool of inference accounts with granular quota controls, defining agent profiles, and orchestrating role-based routing logic. This system ensures that the mathematical solver can dynamically select the most appropriate model and account based on availability, cost, and task requirements.

Sources: [src/tlmc_terminal/ui/views/routing.py:1-71](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/routing.py#L1-L71), [README.md:1-19](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L19)

## System Architecture

The management interface is organized into a four-layer hierarchy that separates the physical infrastructure (Providers) from the logical execution (Roles).

```mermaid
graph TD
    A[Role Routing] --> B[Agent Profiles]
    B --> C[Inference Accounts]
    C --> D["Providers & Models"]

    subgraph Logical Layer
    A
    B
    end

    subgraph Infrastructure Layer
    C
    D
    end
```

Sources: [src/tlmc_terminal/ui/views/routing.py:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/routing.py#L1-L10), [src/tlmc_terminal/i18n/en.py:295-335](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L295-L335)

### Core Components

| Component | Description |
| :--- | :--- |
| **Providers & Models** | Defines API endpoints (OpenAI, Anthropic, etc.), protocols, and specific model pricing (Input/Output/Cache rates). |
| **Accounts** | Individual credentials (API Keys, OAuth tokens) with specific usage limits, budgets, and priority settings. |
| **Profiles** | Decoupled configurations combining a specific coding agent CLI, a model ID, and thinking effort levels. |
| **Role Routing** | High-level orchestration that maps system roles (e.g., Prover, Reviewer) to ordered sequences of profiles. |

Sources: [src/tlmc_terminal/i18n/en.py:184-235](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L184-L235), [src/tlmc_terminal/ui/views/routing.py:45-71](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/routing.py#L45-L71)

## Provider & Model Management

Providers represent the base API infrastructure. Each provider contains a catalog of models, each with a detailed 6-rate pricing structure to track USD spend accurately across different caching states.

### Pricing Structure
The system tracks costs using six distinct rates per million tokens:
*   **Input/Output:** Standard prompt and completion rates.
*   **Cache Hit/Miss:** Rates for providers supporting prompt caching.
*   **Cache Write (30m/12h):** Specific rates for populating caches with different TTLs.

Sources: [src/tlmc_terminal/i18n/en.py:221-273](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L221-L273), [src/tlmc_terminal/i18n/zh.py:269-328](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L269-L328)

## Inference Account Pool

The account pool manages the lifecycle and health of individual credentials. Accounts can be in various states such as `active`, `cooldown`, `exhausted`, or `needs_reauth`.

### Quota and Budget Controls
Accounts support granular limits to prevent overages:
*   **Daily/Weekly Budgets:** Hard USD limits.
*   **Token/Request Limits:** Rate limiting at the account level.
*   **Priority:** Integer-based selection priority for the router.
*   **Concurrency:** Max parallel workers allowed for a specific account.

Sources: [src/tlmc_terminal/ui/views/routing.py:35-43](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/routing.py#L35-L43), [src/tlmc_terminal/i18n/en.py:258-311](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L258-L311)

## Routing Logic and Role Orchestration

The system uses a "Role Routing" mechanism to determine which AI profile should handle a specific task. Roles (like `prover` or `reviewer`) follow an ordered list of "Profile Steps".

```mermaid
sequenceDiagram
    participant R as Router
    participant P as Profile List
    participant A as Account Pool
    participant I as Inference API

    R->>+P: Request Profile for Role
    P-->>R: Return Ordered Steps
    loop For each Step
        R->>+A: Find Eligible Account
        alt Account Available
            A-->>R: Return Account + Key
            R->>+I: Execute Inference
            I-->>R: Result
            Note over R,I: Success
        else Account Exhausted
            A-->>R: Error/Skip
            Note over R: Try Next Step
        end
    end
```

Sources: [src/tlmc_terminal/i18n/en.py:258-311](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L258-L311), [src/tlmc_terminal/ui/views/routing.py:45-71](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/routing.py#L45-L71)

## Topology Management

The entire routing configuration (excluding secrets) can be exported or imported as a "Topology JSON". This allows for redacted sharing of complex routing setups.

### Topology Operations
*   **Export:** Generates a JSON object containing providers, profiles, and roles with redacted sensitive fields.
*   **Import:** Allows overwriting existing configurations or merging new ones from a local file or clipboard.
*   **Ambient Import:** Triggers `POST /api/v1/accounts/import-ambient` (`accounts.import_ambient`) to scan ambient CLI OAuth logins on the **AutoSolver server host** into `tlmc.accounts` (GitHub PATs are managed separately in `tlmc.github_accounts` via the `GitHub` view).

Sources: [src/tlmc_terminal/i18n/en.py:295-335](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L295-L335), [tests/test_tui_stage2_control_plane.py:62-88](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/tests/test_tui_stage2_control_plane.py#L62-L88)

## UI Implementation

The `RoutingView` is implemented as a `TabbedContent` widget within the Textual framework, providing a responsive 3-tier layout.

```python
class RoutingView(Vertical):
    """Unified 4-tab AI & Routing workspace replacing the legacy AccountsView."""
    def __init__(self, *, initial_state: dict[str, Any] | None = None) -> None:
        super().__init__(id="routing-view")
        # ... initialization of tabs and filters ...
```

Sources: [src/tlmc_terminal/ui/views/routing.py:45-71](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/routing.py#L45-L71), [src/tlmc_terminal/ui/theme.py:256-275](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/theme.py#L256-L275)

## Summary

The AI Routing & Account Management system provides a robust abstraction layer between the solver logic and the underlying AI providers. By decoupling models into profiles and orchestrating them through roles, the system achieves high resilience and cost-efficiency. The inclusion of detailed pricing, quota management, and topology portability makes it a critical component for large-scale automated mathematical proof generation.

Sources: [src/tlmc_terminal/ui/views/routing.py:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/routing.py#L1-L10), [README.md:1-19](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L19)

---

## Related Chapters

- [Problem & Task Management](./06-problem-task-management.md)
