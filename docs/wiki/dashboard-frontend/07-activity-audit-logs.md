---
title: "Activity & Audit Logs"
outline: deep
---

# Activity & Audit Logs

<details>
<summary>Relevant Source Files</summary>

- [`src/features/activity/ActivityPage.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/activity/ActivityPage.tsx)
- [`src/features/overview/RecentActivityCard.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/overview/RecentActivityCard.tsx)

</details>

The Activity & Audit Logs system provides a comprehensive observability layer for the TLMC Dashboard. It tracks real-time system events, state transitions, and administrative actions to ensure transparency in the automated solving pipeline. The system is divided into two primary streams: **Events**, which capture automated system behaviors and task progress, and the **Audit Log**, which records manual interventions and API requests performed by users.

## System Architecture

The activity monitoring system follows a reactive pattern where the frontend polls or "tails" event streams from the backend API. It integrates with the global telemetry state to provide high-level KPIs on `OverviewPage` while offering deep-dive forensics on `ActivityPage`.

### Data Flow Overview

The following diagram illustrates how events and audit logs flow from the backend to the various UI components.

```mermaid
graph TD
    subgraph Backend
        DB[("PostgreSQL / Redis")]
        API[API v1 Endpoints]
    end

    subgraph Activity_Feature
        AP[ActivityPage]
        AL[Audit Log Tab]
        ET[Events Tab]
    end

    subgraph Contextual_Views
        PD[ProblemDetailPage]
        TD[TaskDetailPage]
        OV[OverviewPage]
    end

    DB --> API
    API -- "GET /api/v1/events" --> ET
    API -- "GET /api/v1/audit-logs" --> AL
    API -- "Recent Events" --> OV
    API -- "Task Events" --> TD
```
Sources: [src/features/activity/ActivityPage.tsx:100-120](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/activity/ActivityPage.tsx#L100-L120), [src/features/overview/OverviewPage.tsx:15-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/overview/OverviewPage.tsx#L15-L30), [src/features/tasks/TaskDetailPage.tsx:45-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskDetailPage.tsx#L45-L55)

## Event Categories and Classification

Events are categorized to allow users to filter through high-velocity system data. Each category is associated with specific UI styling and status indicators.

| Category | Description | UI Visual Style |
| :--- | :--- | :--- |
| `transitions` | State changes in problems or tasks | Muted/Subtle |
| `accounts` | Provider, model, and quota updates | Warning (Yellow) |
| `prs_sync` | GitHub Pull Request and sync operations | OK (Green) |
| `errors` | System failures, crashes, or API errors | Error (Red) |
| `audit_ctl` | Manual control actions and configuration changes | Info (Blue) |

Sources: [src/features/activity/ActivityPage.tsx:56-72](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/activity/ActivityPage.tsx#L56-L72), [src/i18n/messages/en.ts:155-163](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L155-L163)

## Live Tail and Event Streaming

The `ActivityPage` implements a "Live Tail" feature that allows operators to monitor system progress in real-time.

### Event Polling Logic
The frontend maintains a `cursorRef` to track the last received event ID. When `liveTail` is enabled, the system automatically fetches newer records and appends them to a buffer, capped at `MAX_BUFFER` (500) to prevent memory issues.

```mermaid
sequenceDiagram
    participant U as User
    participant F as ActivityPage (Frontend)
    participant B as API (/api/v1/events)

    U->>+F: Enable Live Tail
    loop Every Poll Interval
        F->>+B: GET events (after_id=cursor)
        B-->>F: EventItem[] + next_after_id
        deactivate F
        F->>F: Update cursorRef
        F->>F: Prepend to events list
        opt Buffer > 500
            F->>F: Slice oldest events
        end
    end
    U->>F: Disable Live Tail (Pause)
```
Sources: [src/features/activity/ActivityPage.tsx:95-126](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/activity/ActivityPage.tsx#L95-L126)

## Audit Logging

The Audit Log specifically tracks user-initiated actions and administrative changes. Unlike the general event stream, the audit log focuses on API request metadata.

### Audit Log Attributes
*   **Timestamp:** Precision ISO format converted to UTC.
*   **Session:** The user session identifier associated with the action.
*   **Method:** The write protocol or HTTP verb (`POST`, `PUT`, `DELETE`, or `MCP`).
*   **Path:** The specific API endpoint targeted.
*   **Status:** The resulting HTTP status code.
*   **Detail:** A JSON payload or string describing the specific changes or parameters of the request.

Sources: [src/features/activity/ActivityPage.tsx:171-185](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/activity/ActivityPage.tsx#L171-L185), [src/i18n/messages/en.ts:168-174](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/en.ts#L168-L174)

## Data Formatting and Utilities

To ensure readability across different views, the system uses standardized formatting functions for timestamps and complex data payloads.

### Formatting Functions

*   **`formatEventTs(iso)`**: Converts ISO strings to `YYYY-MM-DD HH:mm:ssZ` format.
*   **`formatVal(v)`**: Truncates long strings or JSON objects to 64 characters with an ellipsis (`…`) for table displays.
*   **`formatAuditDetail(detail)`**: Safely stringifies audit metadata or returns a placeholder if empty.

Sources: [src/features/activity/ActivityPage.tsx:74-93](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/activity/ActivityPage.tsx#L74-L93), [src/features/tasks/TaskDetailPage.tsx:26-42](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskDetailPage.tsx#L26-L42)

## Component Integration

Activity data is contextually injected into specific entity views to provide a localized history of actions.

### Task and Problem Detail Integration
*   **TaskDetailPage:** Displays "Recent Task Events" specific to a single task ID, including round transitions and check results.
*   **ProblemDetailPage:** Shows submission history and rework attempts, allowing operators to trace why a problem moved through different lifecycle states.
*   **OverviewPage:** Features a `RecentActivityCard` that provides a snapshot of the latest global events.

Sources: [src/features/tasks/TaskDetailPage.tsx:325-327](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskDetailPage.tsx#L325-L327), [src/features/problems/ProblemDetailPage.tsx:60-68](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/problems/ProblemDetailPage.tsx#L60-L68), [src/features/overview/RecentActivityCard.tsx](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/overview/RecentActivityCard.tsx)

## Summary

The Activity & Audit Logs serve as the primary diagnostic tool for the TLMC Dashboard. By separating automated system events from manual audit trails, the system allows developers and operators to distinguish between expected machine behavior and human intervention. The use of live-tailing, categorized filtering, and contextual placement within Task and Problem views ensures that high-volume data remains actionable and organized.
