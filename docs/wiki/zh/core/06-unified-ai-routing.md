---
title: "统一 AI 路由与计费系统"
outline: deep
---

# 统一 AI 路由与计费系统

<details>
<summary>关联源码文件</summary>

- [`src/tlmc/routing/repo.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/routing/repo.py)
- [`src/tlmc/routing/cache.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/routing/cache.py)
- [`migrations/versions/0008_unified_ai_routing.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/migrations/versions/0008_unified_ai_routing.py)

</details>

统一 AI 路由与计费系统是 TLMC AutoSolver 的核心基础设施，负责管理所有 AI 供应商、推理账号、Agent 预设以及任务角色的分发逻辑。该系统通过 PostgreSQL 持久化存储路由拓扑与加密凭据，并利用 Redis 实现毫秒级的热更新，确保系统在无需重启的情况下即可完成账号切换与负载均衡。

该系统解决了多供应商（如 OpenAI, Anthropic, Gemini 等）与多账号类型（订阅制与按量计费）在自动化流水线中的统一调度问题，并内置了精细的计费模型以监控美元成本与配额消耗。

## 系统架构与四层路由模型

TLMC 采用扁平化且具有层级关系的四层路由架构，将物理账号与逻辑角色解耦。

### 路由层级结构

1.  **供应商与模型目录 (Providers & Models)**：定义 API 接入点及各模型的计费单价。
2.  **推理账号池 (Account Pool)**：存储加密的凭据（API Key 或 Session），并跟踪配额/预算状态。
3.  **Agent 预设 (Agent Profiles)**：将特定的 Agent 类型与供应商、模型及推理参数（如思维强度）绑定。
4.  **角色路由 (Role Routes)**：为不同的任务角色（如 `prover`、`reviewer`）配置有序的主备 Profile 链。

```mermaid
graph TD
    Role[角色路由 Role Routes]
    Role --> |1. 匹配角色| Step[路由步骤 Route Steps]
    Step --> |2. 选择预设| Profile[Agent 预设 Profiles]
    Profile --> |3. 关联账号| Account[推理账号 Accounts]
    Account --> |4. 归属供应商| Provider[供应商 Providers]
    
    subgraph Billing[计费与配额]
        Account -.-> |监控用量| Quota["配额/预算管理"]
    end
```
Sources: [AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95), [docs/operations.zh-CN.md](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/docs/operations.zh-CN.md)

## 计费模型与成本监控

系统支持对每个模型定义 6 项详细的美元单价，涵盖了现代大模型 API 的各种计费维度。

### 计费维度表

| 计费项 | 说明 | `NULL` 回退逻辑（显式 `0` 均表示免费） |
| :--- | :--- | :--- |
| `input` | 每百万标准未缓存输入 Token 美元单价 | `NULL` 视为 `0` |
| `output` | 每百万输出 Token 美元单价 | `NULL` 视为 `0` |
| `cache_miss` | 缓存未命中输入单价 | 回退至 `input` |
| `cache_hit` | 缓存命中读取单价 | 回退至有效 `cache_miss` 单价 |
| `cache_write_12h` | 12 小时长效（默认）缓存写入单价 | 回退至有效 `cache_miss` 单价 |
| `cache_write_30m` | 30 分钟短效（TTL <= 30m）缓存写入单价 | 回退至有效 `cache_write_12h` 单价 |

Sources: [AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95), [src/tlmc/routing/repo.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/routing/repo.py)

### 账号类型与限额保护

系统根据供应商性质采取不同的限额策略：
*   **订阅制供应商**：如 `zai_sub`、`claude_sub`。执行 `5h` 或 `weekly` 配额保护线，防止账号因过度使用被封禁。
*   **按量 API 供应商**：如 `openai_chat`、`deepseek`。通过计算 `SUM(agent_runs.cost_usd)` 执行日/周美元预算上限。

Sources: [AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95)

## 核心组件与交互流程

路由系统通过 `AccountPool` 进行统一调度，并利用 Redis 维护状态戳以实现热重载。

### 路由解析序列图

当 Worker 需要启动一个 AI 任务（如 `prover`）时，会经历以下解析过程：

```mermaid
sequenceDiagram
    participant W as Worker
    participant C as RoutingCache
    participant P as AccountPool
    participant R as Redis
    participant DB as PostgreSQL

    W->>+C: resolve_role("prover")
    C->>R: 检查 tlmc:routing:gen 戳
    alt 戳已过期
        C->>DB: 重新加载路由拓扑
        C->>C: 更新本地缓存
    end
    C-->>W: 返回有序 Profile 链
    
    W->>+P: 申请账号租约 (acquire_agent)
    P->>P: 过滤已耗尽/冷却/超预算账号
    P->>P: 执行独立性检查 (review.independence)
    P-->>-W: 返回已就绪的 AccountLease (沙箱/环境变量与计费信息)
```
Sources: [src/tlmc/routing/cache.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/routing/cache.py), [src/tlmc/routing/repo.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/routing/repo.py), [AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95)

## 独立性检查与安全隔离

为了保证评审的客观性，系统在路由层面强制执行独立性过滤（Review Independence）。

### 评审隔离策略
*   **`distinct_provider`**：评审模型必须来自与证明模型不同的供应商（默认策略）。
*   **`distinct_model`**：评审模型必须与证明模型不同。
*   **`none`**：不强制隔离。

此外，评审沙箱会物理剥离 Prover 的记忆、会话记录及 `tlmc ctx` 上下文，确保评审过程不受干扰。

Sources: [AGENTS.zh-CN.md:84-88](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L84-L88), [README.zh-CN.md:49-51](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L49-L51)

## 数据库 Schema 概览

路由系统的持久化状态存储在 PostgreSQL 的 `tlmc` schema 中。

| 表名 | 职责 |
| :--- | :--- |
| `providers` | 存储供应商配置及 API 类型 |
| `provider_models` | 存储模型清单及 6 项计费单价 |
| `accounts` | 存储 AES-256-GCM 加密的 AI 凭据及配额/预算状态 |
| `agent_profiles` / `profile_accounts` | 定义 Agent 运行预设（模型、参数、供应商）及可选账号子集绑定 |
| `role_routes` | 定义任务角色（`triage`/`prover`/`reviewer`/`rework`）的路由入口 |
| `role_route_steps` | 具体的路由步骤，定义有序主备 Profile 优先级链 |
| `routing_revisions` | 记录路由拓扑变更的审计修订快照 |
| `github_accounts` | 独立加密管理的 GitHub PAT 凭据池（用于 `sync` 与 `submit`） |

Sources: [AGENTS.zh-CN.md:72-76](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L72-L76), [src/tlmc/routing/repo.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/routing/repo.py)

## 总结

统一 AI 路由与计费系统通过解耦角色与账号，为 TLMC 提供了极高的灵活性。它不仅支持复杂的成本控制和配额管理，还通过硬性的路由隔离机制保证了 AI 自动化证明流水线的严谨性。开发者可以通过 `tlmc routing export|import` 命令轻松迁移或备份整套路由配置。

---

## 相关章节

- [账号池与配额管理](./07-account-pool-management.md)
