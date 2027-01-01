---
title: "数据库模型与持久化"
outline: deep
---

# 数据库模型与持久化

<details>
<summary>关联源码文件</summary>

- [`src/tlmc/db/models.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/db/models.py)
- [`src/tlmc/accounts/models.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/accounts/models.py)

</details>

TLMC AutoSolver 采用多层持久化架构，将长期状态、任务元数据、AI 路由配置与凭据存储在 PostgreSQL 中，而将高频协调状态、分布式锁和心跳信息存储在 Redis 中。这种设计确保了系统在崩溃后具有强大的恢复能力，并支持多实例间的并发控制。

## 核心持久化架构

TLMC 的数据存储分为持久化状态（PostgreSQL）、临时协调状态（Redis）以及文件系统存储（`var/` 目录）三个部分。PostgreSQL 作为事实上的单一真理来源（Single Source of Truth），管理着从 AI 供应商配置到任务执行结果的所有核心数据。

```mermaid
graph TD
    A[TLMC Core Engine] --> B{持久化层}
    B --> C[PostgreSQL]
    B --> D[Redis]
    B --> E["文件系统 var/"]
    
    subgraph PostgreSQL
    C1[AI 路由与账号]
    C2[任务与猜想状态]
    C3[审计日志与事件]
    end
    
    subgraph Redis
    D1[分布式锁与租约]
    D2[自适应并发控制]
    D3[控制通道 RPC]
    end
    
    subgraph VarDir
    E1[任务工作区]
    E2[账号沙箱]
    E3[归档与日志]
    end
```
Sources: [AGENTS.zh-CN.md:45-68](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L45-L68), [README.zh-CN.md:37-113](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L37-L113)

## 数据库表结构与模型

TLMC 在 PostgreSQL 的 `tlmc` schema 下维护了一套复杂的表结构，涵盖了自动化流水线的各个环节。

### 持久化表分类

| 类别 | 包含的表 | 功能描述 |
| :--- | :--- | :--- |
| **AI 路由系统** | `providers`, `provider_models`, `accounts`, `agent_profiles`, `profile_accounts`, `role_routes`, `role_route_steps`, `routing_revisions` | 管理 AI 供应商、模型 6 项计费、加密凭据、4 层路由逻辑及路由变更修订历史。 |
| **任务执行** | `problems`, `tasks`, `rounds`, `agent_runs`, `agent_steps` | 记录猜想同步、任务状态机流转、Agent 运行步骤及全文索引。 |
| **产出与反馈** | `artifacts`, `submissions`, `rejections` | 存储生成的证明文件元数据、提交记录及被拒反馈。 |
| **系统管理** | `github_accounts`, `quota_snapshots`, `sync_runs`, `config_revisions`, `events` | 管理 GitHub 凭据池、额度快照、同步历史及系统事件。 |

Sources: [AGENTS.zh-CN.md:47-58](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L47-L58), [AGENTS.md:58-69](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L58-L69)

### 任务与 Agent 运行关系

每个猜想（Problem）可以关联多个任务（Task），每个任务由多个轮次（Round）组成，而每个轮次包含多次 Agent 运行（AgentRun）。

```mermaid
graph TD
    Problem[Problem] -->|1:N| Task[Task]
    Task -->|1:N| Round[Round]
    Round -->|1:N| AgentRun[AgentRun]
    AgentRun -->|1:N| AgentStep[AgentStep]
    AgentRun -->|1:N| Artifact[Artifact]
```
Sources: [AGENTS.zh-CN.md:47-58](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L47-L58), [tests/test_control_artifacts.py:1-56](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/tests/test_control_artifacts.py#L1-L56)

## 临时协调与 Redis 存储

Redis 用于处理高性能、易失性的协调数据。所有键名均带有 `tlmc:` 前缀以防冲突。

*   **分布式锁与心跳：** 确保 `scheduler` 和 `account-manager` 等单实例进程的唯一性。
*   **账号租约：** 在多个 Worker 间分配受限的 AI 账号资源。
*   **控制通道：** 通过 Redis Streams 实现 Dashboard 与核心引擎间的签名 RPC 通信（`tlmc:ctl:*`）。
*   **热更新：** 使用 `tlmc:routing:gen` 代数戳实现 AI 路由配置的毫秒级无重启重载。

Sources: [AGENTS.zh-CN.md:59-63](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L59-L63), [AGENTS.md:70-74](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L70-L74)

## 文件系统持久化 (`var/`)

除了数据库，非结构化的大型数据和运行环境被持久化在 `var/` 目录下。

| 路径 | 描述 | 权限/特性 |
| :--- | :--- | :--- |
| `var/runs/<p>/<t>/` | 任务工作区，包含 Lean 项目和 LaTeX 源码。 | 运行时动态创建 |
| `var/accounts/` | 账号沙箱，存储 `cli_oauth` 类型的登录态。 | 权限 `0700` |
| `var/archive/` | 归档目录，存储历史轮次的上下文快照。 | 压缩存储 (zst) |
| `var/mirror/` | 竞赛仓库的本地镜像（upstream 与 origin）。 | Git 仓库 |

Sources: [AGENTS.zh-CN.md:65-72](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L65-L72), [src/tlmc/workspace.py:75-124](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L75-L124)

## 安全与加密

TLMC 对敏感数据执行严格的持久化安全策略：
1.  **凭据加密：** 所有存储在 `tlmc.accounts` 和 `tlmc.github_accounts` 中的令牌和密钥均使用 AES-256-GCM 算法加密。
2.  **主密钥管理：** 加密所需的主密钥（`account_master_key`）存储在 `SK/sk.json` 中或通过环境变量 `TLMC_ACCOUNT_MASTER_KEY` 注入，严禁进入版本控制。
3.  **沙箱隔离：** 账号家目录和评审环境在文件系统层面进行物理隔离，防止信息泄露。

Sources: [AGENTS.zh-CN.md:10-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L10-L15), [AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95), [README.zh-CN.md:105-110](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L105-L110)

## 数据流转示例：从任务创建到归档

```mermaid
sequenceDiagram
    participant S as Scheduler
    participant DB as PostgreSQL
    participant R as Redis
    participant W as Worker
    participant A as Archiver

    autonumber
    S->>DB: 查询待处理 Problem
    S->>DB: 创建 Task 记录 (初始状态 QUEUED)
    S->>+W: 启动 Worker (task_id)
    W->>DB: 初始化工作区，状态转入 PROVING 并创建 Round
    W->>R: 申请账号租约 (tlmc:acct:leases:<account_id>)
    R-->>W: 授予租约
    W->>DB: 记录 AgentRun (含 6 类 Token 与 cost_usd)
    W->>-R: 推送归档任务 (tlmc:archive:queue)
    R->>A: 消费归档队列
    A->>DB: 解析写入 AgentStep (全文索引)、llm_calls/tool_calls 与 Artifact 元数据
    A->>文件系统: 存储 zst 归档文件
```
Sources: [AGENTS.zh-CN.md:36-43](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L36-L43), [tests/test_control_artifacts.py:42-89](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/tests/test_control_artifacts.py#L42-L89)

## 总结

TLMC 的持久化设计充分考虑了分布式环境下的数据一致性与安全性。通过 PostgreSQL 承载复杂的业务逻辑模型，Redis 负责高性能的并发协调，以及文件系统处理大规模的构建产物，系统实现了一个既能应对进程崩溃又能灵活扩展 AI 资源的稳健架构。所有核心配置均支持热更新，极大地提升了运维效率。

---

## 相关章节

- [系统核心架构](./03-core-architecture.md)
