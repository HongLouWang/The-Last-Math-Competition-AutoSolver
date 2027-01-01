---
title: "状态管理与 API 客户端"
outline: deep
---

# 状态管理与 API 客户端

<details>
<summary>关联源码文件</summary>

- [`src/api/client.ts`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/api/client.ts)
- [`src/api/useResource.ts`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/api/useResource.ts)
- [`src/auth/token.ts`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/auth/token.ts)

</details>

本项目采用轻量化的状态管理架构，核心围绕 `api/client.ts` 封装的 Fetch 客户端以及 `api/useResource.ts` 提供的自定义 Hook 展开。该架构旨在处理 TLMC AutoSolver 前端与后端控制平面之间的高频异步通信，支持自动轮询、资源缓存以及基于 RESTful 风格的数据获取。

## 核心架构概述

前端状态管理主要分为两层：
1.  **通信层 (API Client)**：负责处理 HTTP 请求、鉴权令牌注入、错误捕获及响应解析。
2.  **资源管理层 (Resource Hooks)**：通过 `useResource` 封装组件级的数据生命周期，包括加载状态、错误处理、手动刷新及自动轮询逻辑。

### 数据流向图

以下图表展示了从 UI 组件发起请求到获取数据的完整流程：

```mermaid
graph TD
    UI[UI 组件]
    Hook[useResource Hook]
    Client[API Client]
    Server[后端 API]
    
    UI -- 调用 --> Hook
    Hook -- 发起请求 --> Client
    Client -- 注入 Token --> Client
    Client -- Fetch --> Server
    Server -- JSON 响应 --> Client
    Client -- 错误处理 --> Hook
    Hook -- 更新状态 --> UI
```
Sources: [src/api/client.ts](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/api/client.ts), [src/api/useResource.ts](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/api/useResource.ts)

## API 客户端实现

`api/client.ts` 是整个前端通信的基石。它封装了原生的 `fetch` API，并统一处理了以下逻辑：
-   **鉴权**：从 `localStorage` 获取 `tlmc.session` 令牌，并将其注入 `Authorization: Bearer <token>` 请求头。
-   **错误处理**：定义了 `ApiError` 类，包含 `status`（HTTP 状态码）、`code`（错误码）与 `detail`（错误详情）三个只读属性。
-   **请求方法**：`HttpMethod` 严格支持 `GET`、`POST`、`PUT` 和 `DELETE`。

### 关键数据结构

| 结构名称 | 类型 | 说明 |
| :--- | :--- | :--- |
| `ApiError` | Class | 包含 `status`、`code` 和 `detail` 属性的统一 API 异常类 |
| `tlmc.session` | localStorage key | 存储不透明会话令牌，用于 API 鉴权 |

Sources: [src/api/client.ts](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/api/client.ts), [README.zh-CN.md:46-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L46-L50)

## 资源管理 Hook (`useResource`)

`useResource` 是组件获取数据的主要接口。它不仅简化了异步代码，还内置了对复杂监控场景的支持。

### 核心功能特性
-   **自动轮询 (Polling)**：通过 `pollMs` 参数配置，支持定时刷新数据，适用于监控视图（如任务状态、配额信息）。
-   **加载状态追踪**：区分 `initialLoading`（首次加载）和 `isRefreshing`（后续刷新）。
-   **依赖触发**：当传入的 `path` 发生变化时，Hook 会自动重新获取资源。

### 序列化请求流程

```mermaid
sequenceDiagram
    participant C as Component
    participant H as useResource
    participant A as API Client
    
    C->>+H: useResource(path, { pollMs })
    H->>+A: api("GET", path)
    A-->>H: Response Data
    deactivate H
    H-->>C: { data, initialLoading: false }
    
    loop 轮询周期
        H->>+A: api("GET", path)
        A-->>H: New Data
        H-->>C: { data, isRefreshing: false }
    end
```
Sources: [src/api/useResource.ts](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/api/useResource.ts), [src/features/overview/OverviewPage.tsx:16-18](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/overview/OverviewPage.tsx#L16-L18)

## 业务场景应用

### 1. 任务详情与实时监控
在 `TaskDetailPage` 中，系统利用 `useResource` 实现了 15 秒一次的自动轮询，以确保用户能实时看到证明任务的最新状态和心跳。

```typescript
// 示例：任务详情页的资源获取
const { data, initialLoading, isRefreshing, reload } = useResource<TaskDetailPayload>(`tasks/${id}`, {
  pollMs: 15_000,
});
```
Sources: [src/features/tasks/TaskDetailPage.tsx:48-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskDetailPage.tsx#L48-L50)

### 2. 带参数的分页与筛选
在 `TasksPage` 和 `PullRequestsPage` 中，状态管理与路由紧密结合。通过 `useMemo` 构建带查询参数的路径，并将其传递给 `useResource`。

| 页面 | 资源路径示例 | 过滤参数 |
| :--- | :--- | :--- |
| 任务列表 | `tasks?limit=50&offset=0&state=PROVING` | `state`, `problem_id`, `offset` |
| PR 列表 | `prs?limit=50&offset=0&state=open` | `state`, `problem_id`, `offset` |

Sources: [src/features/tasks/TasksPage.tsx:64-69](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TasksPage.tsx#L64-L69), [src/features/prs/PullRequestsPage.tsx:50-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/prs/PullRequestsPage.tsx#L50-L55)

### 3. 条件资源获取
系统支持根据前一个请求的结果决定是否发起新的请求。例如在 `ProblemDetailPage` 中，只有当题目状态为 `unprovable` 时，才会去获取不可证报告。

```mermaid
graph TD
    Start[获取题目详情]
    Check{"状态是否为 unprovable?"}
    Fetch[获取不可证报告]
    Skip[跳过请求]
    
    Start --> Check
    Check -- 是 --> Fetch
    Check -- 否 --> Skip
```
Sources: [src/features/problems/ProblemDetailPage.tsx:43-48](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/problems/ProblemDetailPage.tsx#L43-L48)

## 总结

TLMC Dashboard 的状态管理通过 `useResource` 实现了声明式的数据获取模式，极大地降低了 UI 组件与异步逻辑的耦合。配合 `api/client` 的统一拦截机制，确保了在复杂的自动求解监控场景下，数据的实时性与安全性得到了有效保障。

Sources: [src/api/client.ts](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/api/client.ts), [src/api/useResource.ts](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/api/useResource.ts), [src/features/overview/OverviewPage.tsx](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/overview/OverviewPage.tsx)

---

## 相关章节

- [系统架构与数据流](./03-system-architecture.md)
