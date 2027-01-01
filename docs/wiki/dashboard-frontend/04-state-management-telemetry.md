---
title: "State Management & Telemetry"
outline: deep
---

# State Management & Telemetry

<details>
<summary>Relevant Source Files</summary>

- [`src/app/TelemetryContext.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/app/TelemetryContext.tsx)
- [`src/api/useResource.ts`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/api/useResource.ts)
- [`src/api/client.ts`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/api/client.ts)

</details>

The state management and telemetry system in the TLMC Dashboard provides real-time monitoring and control over the AutoSolver daemon. It facilitates a reactive UI by combining global telemetry status—covering system health, task execution, and resource quotas—with a robust resource-fetching hook that handles polling, caching, and manual refreshes.

This architecture ensures that operators have a live view of the "Problems Lifecycle Funnel" and the "Adaptive Quota & Account Pool," allowing for emergency stops or configuration adjustments based on real-time feedback from the backend.

## Telemetry Architecture

The telemetry system is centered around a `TelemetryContext` that provides a global "heartbeat" for the application. It monitors the connectivity of the control channel (PostgreSQL and Redis) and tracks the operational state of the AutoSolver.

### Data Flow and Synchronization

Telemetry data is fetched periodically to update the global state. Components consume this state to display banners, health indicators, and KPI metrics.

```mermaid
graph TD
    A[Backend API] -- JSON Payload --> B(TelemetryContext)
    B -- Context Provider --> C[Global Telemetry Bar]
    B -- Context Provider --> D[Overview Page]
    B -- Context Provider --> E[Task Detail Page]
    C -- Action: Stop/Resume --> A
    D -- KPI Calculation --> F[KPI Strip]
```

Sources: [src/app/TelemetryContext.tsx](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/app/TelemetryContext.tsx), [src/features/overview/OverviewPage.tsx:14-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/overview/OverviewPage.tsx#L14-L30), [src/i18n/messages/en.ts:79-105](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L79-L105)

### Telemetry Status Indicators

The system tracks several critical health and operational states, which are reflected in the UI through specific localized messages and banners.

| State | UI Indicator | Description |
| :--- | :--- | :--- |
| **Dry Run** | `telemetry.dryRun` | Upstream PR creation is simulated (dry_run = true). |
| **Live Submit** | `telemetry.liveSubmit` | Approved submissions open real pull requests upstream. |
| **Drain Mode** | `telemetry.drainMode` | Stop claiming new problems; wait for active tasks to finish. |
| **Pause Stop** | `telemetry.pauseStop` | Scheduling, rework, and resumer are halted. |
| **Health OK** | `telemetry.healthOk` | Database (PG) and Redis connections are functional. |
| **Degraded** | `telemetry.healthDegraded` | Control channel is temporarily unreachable. |

Sources: [src/i18n/messages/en.ts:79-110](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L79-L110), [src/types.ts](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/types.ts)

## Resource Management and Polling

State management for specific entities (Tasks, Problems, Pull Requests) is handled by the `useResource` hook. This hook manages the lifecycle of an API request, including initial loading states, error handling, and background polling.

### The `useResource` Hook

The `useResource` hook is the primary interface for fetching data. It supports a `pollMs` option to enable automatic background refreshing.

```mermaid
sequenceDiagram
    participant C as Component
    participant UR as useResource Hook
    participant API as API Client

    C->>+UR: useResource(path, { pollMs: 15000 })
    UR->>+API: GET /api/v1/{path}
    API-->>UR: Data Payload
    deactivate UR
    UR-->>C: { data, loading, error }

    loop Polling Interval
        UR->>+API: GET /api/v1/{path} (Background)
        API-->>UR: Updated Data
        UR-->>C: { data (updated) }
    end

    Note over C,UR: User triggers manual reload
    C->>UR: reload()
    UR->>API: GET /api/v1/{path}
```

Sources: [src/api/useResource.ts](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/api/useResource.ts), [src/features/tasks/TaskDetailPage.tsx:46-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskDetailPage.tsx#L46-L50)

### Global Refresh Mechanism

The application utilizes a custom DOM event `tlmc:refresh` to trigger a re-fetch across multiple independent resource hooks. This is often used after a successful mutation (e.g., approving a task or updating config) to ensure the UI is synchronized.

Sources: [src/features/overview/OverviewPage.tsx:18-22](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/overview/OverviewPage.tsx#L18-L22), [src/features/tasks/TaskDetailPage.tsx:1-57](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskDetailPage.tsx#L1-L57)

## KPI and Lifecycle Tracking

The `OverviewPage` aggregates telemetry and resource data to calculate high-level Key Performance Indicators (KPIs).

### Problem Lifecycle Funnel

The "Lifecycle Funnel" represents the state of all problems synced from the upstream source. The frontend calculates these totals by reducing the `problems` object found in the telemetry data.

```typescript
// Example of KPI calculation in OverviewPage
const data = status.data;
const totalSynced = data ? Object.values(data.problems).reduce((acc, n) => acc + n, 0) : 0;
const activeCount = data ? data.running.length : 0;
const readyCount = data ? (data.tasks.READY_TO_SUBMIT ?? 0) : 0;
```

Sources: [src/features/overview/OverviewPage.tsx:25-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/overview/OverviewPage.tsx#L25-L30), [src/i18n/messages/en.ts:117-122](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L117-L122)

### Active Task Monitoring

Active tasks are tracked via the `running` array in the telemetry payload. Each task item includes metadata such as its current round, state, and whether it is "alive" (actively being processed by a worker).

| Field | Description | Source |
| :--- | :--- | :--- |
| `colTask` | Task ID or Name | `overview.colTask` |
| `colState` | Current execution state (e.g., PROVING) | `overview.colState` |
| `colRound` | Current iteration number | `overview.colRound` |
| `colAlive` | Boolean indicating if a worker is attached | `overview.colAlive` |

Sources: [src/features/overview/OverviewPage.tsx:32-48](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/overview/OverviewPage.tsx#L32-L48), [src/i18n/messages/en.ts:123-130](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L123-L130)

## Quota and Spend Management

The telemetry system also monitors the "Adaptive Quota & Account Pool." This includes tracking "Healthy Slots" and financial metrics like USD spend.

### Managed Account Pool State

The frontend fetches quota and spend telemetry via `useResource<QuotaPayload>("quota")`. AutoSolver operates exclusively on the unified `mode: "managed"` account pool (`QuotaPanel.tsx` retains a read-only compatibility branch for historical `single_account` snapshots), surfacing per-role healthy slots, active leases (`active_leases / max_concurrent`), subscription 5-hour/weekly remaining windows and token counters, and metered API daily/weekly USD spend against budget caps.

```mermaid
graph TD
    A[Quota Resource] --> B["Managed Pool (mode = 'managed')"]
    B --> C["Per-Role Healthy Slots"]
    B --> D["Subscription 5h / Weekly Windows & Tokens"]
    B --> E["Metered Daily / Weekly USD Spend vs Budgets"]
```

Sources: [src/features/overview/OverviewPage.tsx:16](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/overview/OverviewPage.tsx#L16), [src/i18n/messages/en.ts:131-133](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L131-L133), [src/types.ts](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/types.ts)

## Summary

State management in this project is a hybrid approach combining global telemetry for system-wide status and localized resource hooks for entity-specific data. The `TelemetryContext` acts as the primary source of truth for the daemon's health and control state, while `useResource` provides a standardized, pollable interface for interacting with the REST API. This ensures that the dashboard remains responsive and accurate even during high-intensity automated solving operations.

---

## Related Chapters

- [Frontend Architecture](./03-frontend-architecture.md)
