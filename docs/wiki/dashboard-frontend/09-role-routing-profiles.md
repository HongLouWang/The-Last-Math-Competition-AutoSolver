---
title: "Role Routing & Agent Profiles"
outline: deep
---

# Role Routing & Agent Profiles

<details>
<summary>Relevant Source Files</summary>

- [`src/features/routing/ProfilesTab.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/routing/ProfilesTab.tsx)
- [`src/features/routing/RoleRoutingTab.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/routing/RoleRoutingTab.tsx)
- [`src/features/routing/RoutingPage.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/routing/RoutingPage.tsx)

</details>

The Role Routing and Agent Profiles system serves as the orchestration layer for the AutoSolver pipeline. It decouples the execution logic (Coding Agents) from the underlying inference infrastructure (Account Providers and Models). This modular architecture allows administrators to define reusable execution environments called "Profiles" and assign them to specific stages of the problem-solving lifecycle, such as Triage, Proving, and Reviewing.

By utilizing this system, the dashboard can manage complex fallback chains, enforce provider independence during reviews, and apply granular subscription quota floors across different pipeline roles.

Sources: [README.md:71-78](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L71-L78), [src/i18n/messages/en.ts:530-545](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L530-L545)

## Agent Profiles

Agent Profiles are reusable configuration presets that pair a specific Coding Agent CLI with a model and provider. They act as the "who" and "how" of a task execution.

### Profile Components
A profile consists of several key technical attributes:
*   **Coding Agent:** The specific CLI tool used to execute the task (e.g., `zcode`, `agy`, `claudecode`).
*   **Provider:** The inference service host (e.g., DeepSeek, OpenRouter, or built-in subscriptions).
*   **Model:** The specific LLM identifier.
*   **Thinking Effort:** A native parameter for models supporting "thinking" or "reasoning" modes, allowing for varying levels of computational intensity.
*   **Account Allowlist:** An optional restriction to specific accounts within a provider's pool.

Sources: [src/i18n/messages/en.ts:530-545](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L530-L545), [src/types.ts:339](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/types.ts#L339), [src/features/routing/RoutingFeature.test.tsx:461-475](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/routing/RoutingFeature.test.tsx#L461-L475)

### Profile Data Structure
Profiles are defined by the `ProfileItem` interface, which includes metadata about their usage in the routing pipeline.

| Field | Type | Description |
| :--- | :--- | :--- |
| `name` | `string` | Unique identifier for the profile. |
| `coding_agent` | `string` | The CLI executor ID. |
| `provider_id` | `string` | Reference to the Account Provider. |
| `model_id` | `string` | The model string passed to the provider. |
| `thinking_effort` | `string \| null` | Intensity level for reasoning models. |
| `allowed_accounts` | `string[]` | Optional allow-list of account names (`empty` = any active account of the provider). |

Sources: [src/types.ts:487-497](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/types.ts#L487-L497), [src/features/routing/RoutingFeature.test.tsx:475-480](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/routing/RoutingFeature.test.tsx#L475-L480)

## Pipeline Role Routing

Role Routing defines the "where" of the execution by mapping specific pipeline stages (Roles) to ordered chains of Agent Profiles.

### Pipeline Roles
The system recognizes four primary roles in the problem-solving workflow:
1.  **Triage:** Initial assessment of the problem.
2.  **Prover:** The main execution phase attempting to solve the issue.
3.  **Reviewer:** The validation phase where AI reviews the proposed solution.
4.  **Rework:** The phase responsible for handling rejections and resubmissions.

Sources: [src/features/routing/RoleRoutingTab.tsx:21-26](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/routing/RoleRoutingTab.tsx#L21-L26), [src/i18n/messages/en.ts:900-905](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L900-L905)

### Routing Logic and Fallbacks
Each role can be configured with a "Profile Chain." If the primary profile fails or is unavailable due to quota limits, the system automatically falls back to subsequent profiles in the defined order. Alternatively, a role can be set to "Follow" another role (e.g., Rework following Triage), inheriting its configuration.

```mermaid
graph TD
    Start[Task Assigned to Role] --> CheckFollow{"Follows Other Role?"}
    CheckFollow -- Yes --> Inherit[Inherit Profile Chain]
    CheckFollow -- No --> Primary[Attempt Primary Profile]
    Primary -- Success --> End[Task Completed]
    Primary -- Failure/No Quota --> Fallback1[Attempt Fallback #1]
    Fallback1 -- Success --> End
    Fallback1 -- Failure --> FallbackN[Attempt Fallback #N]
    FallbackN -- All Failed --> Error[Role Execution Failed]
```

Sources: [src/features/routing/RoleRoutingTab.tsx:115-125](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/routing/RoleRoutingTab.tsx#L115-L125), [src/i18n/messages/en.ts:910-915](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L910-L915)

## Review Independence

A critical safety feature within the routing system is **Review Independence**. This ensures that the AI reviewing a solution is sufficiently distinct from the AI that generated it, reducing "echo chamber" effects or shared model biases.

### Independence Levels
The system supports three levels of independence, configured via the `review.independence` key:
*   **None:** No restrictions; the reviewer can use the same model/provider as the prover.
*   **Distinct Model:** The reviewer must use a different model ID than the prover.
*   **Distinct Provider:** The reviewer must use a different infrastructure provider than the prover.

Sources: [src/features/routing/RoleRoutingTab.tsx:138-145](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/routing/RoleRoutingTab.tsx#L138-L145), [src/i18n/messages/en.ts:925-930](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L925-L930)

## Configuration and Quota Management

Role routing integrates with the global adaptive quota system to ensure high-priority roles have guaranteed access to inference resources.

### Role-Specific Quotas
Administrators can define "Subscription Weekly Min (%)" and "Subscription 5h Min (%)" for each role. These values represent the floor of the total available subscription capacity that is reserved exclusively for that role, preventing one stage (like Triage) from exhausting resources needed for another (like Proving).

### API Interaction for Role Updates
Updates to role configurations are handled via `PUT` requests to the `/api/v1/roles/{role}` endpoint.

```mermaid
sequenceDiagram
    participant U as User (Frontend)
    participant A as API Gateway
    participant D as Database

    U->>+A: PUT /api/v1/roles/prover
    Note right of U: Payload includes steps, policy,<br/>and quota floors
    A->>+D: Update Role Configuration
    D-->>A: Success
    deactivate A
    A-->>U: 200 OK (routing.roleSaved)
    U->>U: Trigger onMutated() Refresh
```

Sources: [src/features/routing/RoleRoutingTab.tsx:110-130](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/routing/RoleRoutingTab.tsx#L110-L130), [src/i18n/messages/en.ts:918-922](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L918-L922), [src/features/config/ConfigFullCoverage.test.tsx:125-135](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/config/ConfigFullCoverage.test.tsx#L125-L135)

## Summary

The Role Routing & Agent Profiles system provides a robust framework for managing AI-driven workflows. By decoupling agents from models and implementing sophisticated fallback and independence logic, it ensures that the AutoSolver pipeline remains resilient, unbiased, and resource-efficient. The integration of quota floors directly into the routing tabs allows for dynamic balancing of computational resources across different stages of the software development lifecycle.

Sources: [README.md:71-78](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L71-L78), [src/features/routing/RoleRoutingTab.tsx:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/routing/RoleRoutingTab.tsx#L1-L20)

---

## Related Chapters

- [AI Providers & Models](./08-ai-providers-models.md)
