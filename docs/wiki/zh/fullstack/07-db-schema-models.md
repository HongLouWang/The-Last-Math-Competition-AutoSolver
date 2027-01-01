---
title: "数据库 Schema 与持久化模型"
outline: deep
---

# 数据库 Schema 与持久化模型

<details>
<summary>关联源码文件</summary>

- [`core/src/tlmc/db/models.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/db/models.py)
- [`core/migrations/versions/0008_unified_ai_routing.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/migrations/versions/0008_unified_ai_routing.py)

</details>

TLMC AutoSolver 使用 PostgreSQL 作为核心持久化存储引擎，通过 SQLAlchemy ORM 管理复杂的自动化证明流水线状态。系统的数据库设计采用了高度模块化的 Schema，涵盖了从 AI 模型路由、账号配额管理到任务状态机追踪的全过程。

## 系统架构与数据流概述

TLMC 的持久化层不仅记录静态配置，还负责驱动 Worker 状态机的运行。其核心逻辑依赖于 PostgreSQL 存储任务的物理状态，并配合 Redis 进行实时信号量控制和分布式锁管理。

```mermaid
graph TD
    DB[(PostgreSQL)]
    
    subgraph Routing_Layer
        P[Providers]
        PM[Provider Models]
        A[Accounts]
        AP[Agent Profiles]
    end
    
    subgraph Task_Execution
        PR[Problems]
        T[Tasks]
        R[Rounds]
        AR[Agent Runs]
        AS[Agent Steps]
    end
    
    subgraph Audit_Layer
        CR[Config Revisions]
        RR[Routing Revisions]
        EV[Events]
    end

    P --> PM
    PM --> AP
    A --> AP
    AP --> T
    PR --> T
    T --> R
    R --> AR
    AR --> AS
    T --> EV
    DB --- Routing_Layer
    DB --- Task_Execution
    DB --- Audit_Layer
```
Sources: [core/AGENTS.zh-CN.md:49-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L49-L60), [core/src/tlmc/db/models.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/db/models.py)

## 核心模型分类

### 1. AI 路由与凭据管理
TLMC 引入了统一的 4 层 AI 路由体系，将执行器与具体的 AI 供应商解耦。

*   **Providers & Models**: 存储 AI 供应商（如 OpenAI, Anthropic）及其模型目录。支持每模型 6 项细粒度计费（输入、输出、缓存命中/未命中、缓存写入）。
*   **Accounts**: 存储加密后的 API Key 或 OAuth 令牌。使用 AES-256-GCM 加密存储。
*   **Agent Profiles**: 定义可复用的配置预设，将 CodingAgent（如 zcode, agy）与特定模型、思考强度（Thinking Effort）绑定。
*   **Role Routes**: 为不同角色（分诊、证明、审阅、返工）配置有序的 Profile 链。

Sources: [core/AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95), [core/src/tlmc/db/models.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/db/models.py)

### 2. 任务与证明流水线
记录从题目同步到 PR 提交的完整生命周期。

| 表名 | 描述 | 关键字段 |
| :--- | :--- | :--- |
| `problems` | 竞赛题目元数据 | `id`, `upstream_status`, `local_status`, `triage_score`, `unprovable_category` |
| `tasks` | 针对题目的具体尝试任务 | `id`, `state`, `outcome`, `round`, `affinity_account_id`, `pinned_profile_name` |
| `rounds` | 任务内部的迭代轮次 | `task_id`, `n`, `status`, `check_result`, `review_verdict`, `reviewer_provider` |
| `agent_runs` | Agent 的单次执行记录 | `role`, `provider_id`, `model`, `cost_usd`, `llm_calls`, `tool_calls`, `started_at`, `ended_at` |
| `artifacts` | 产物文件（Lean/PDF/归档）记录 | `task_id`, `agent_run_id`, `kind`, `path`, `sha256`, `bytes` |

Sources: [core/src/tlmc/db/models.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/db/models.py), [dashboard-frontend/src/i18n/messages/zh.ts:309-350](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L309-L350)

## 数据库实体关系 (ERD)

以下图表展示了核心实体间的关联逻辑，重点在于任务如何通过路由层获取推理资源。

```mermaid
erDiagram
    PROBLEM ||--o{ TASK : "contains"
    TASK ||--o{ ROUND : "executes"
    ROUND ||--o{ AGENT_RUN : "performs"
    AGENT_RUN ||--o{ AGENT_STEP : "logs"
    
    PROVIDER ||--o{ PROVIDER_MODEL : "offers"
    PROVIDER_MODEL ||--o{ AGENT_PROFILE : "used_by"
    ACCOUNT ||--o{ PROFILE_ACCOUNT : "belongs_to"
    AGENT_PROFILE ||--o{ PROFILE_ACCOUNT : "links"
    
    ROLE_ROUTE ||--o{ ROLE_ROUTE_STEP : "defines"
    ROLE_ROUTE_STEP }|--|| AGENT_PROFILE : "targets"
    
    TASK }o--o| AGENT_PROFILE : "optionally_pinned_to"
```
Sources: [core/src/tlmc/db/models.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/db/models.py), [core/AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95)

## 审计与安全性设计

TLMC 极其重视操作的可追溯性与敏感数据的安全性：

1.  **配置审计 (`config_revisions`)**: 记录系统配置的每一次变更，包括操作者、变更差异（Diff）以及针对受保护项的修改原因。
2.  **事件流 (`events`)**: 实时记录任务状态迁移、账号冷却、限流触发等系统事件。
3.  **全文索引 (`agent_steps`)**: `agent_steps` 表支持基于 PostgreSQL TSVector 的全文检索，允许开发者搜索历史 Agent 思考过程或错误日志。
4.  **凭据加密**: 数据库中的 `api_key`、`token` 等字段在落库前经过 AES-256-GCM 加密，主密钥由环境变量或 `SK/sk.json` 管理。

Sources: [core/AGENTS.zh-CN.md:11-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L11-L20), [core/AGENTS.zh-CN.md:85-95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L85-L95), [dashboard-frontend/src/i18n/messages/zh.ts:420-450](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L420-L450)

## 总结
TLMC 的数据库 Schema 设计实现了“配置即数据”的理念，通过复杂的路由表和状态追踪表，支撑起了高并发、可恢复的自动化证明流水线。这种设计不仅保证了任务在崩溃后能从断点恢复，还为多账号负载均衡和精细化成本控制提供了数据基础。

---

## 相关章节

- [统一 4 层 AI 路由与 6 项计费模型](./04-ai-routing-pricing.md)
