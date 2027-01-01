---
title: "系统核心架构"
outline: deep
---

# 系统核心架构

<details>
<summary>关联源码文件</summary>

- [`src/tlmc/services/scheduler.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/services/scheduler.py)
- [`src/tlmc/services/loop.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/services/loop.py)
- [`src/tlmc/wiring.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/wiring.py)

</details>

TLMC AutoSolver 是一个面向 [The Last Math Competition](https://github.com/RSI-Labs/The-Last-Math-Competition) 的非官方自动化证明、校验与评审流水线。其核心架构设计旨在通过多层门禁（确定性校验与独立 AI 评审）确保生成的 Lean 4 证明和 LaTeX 报告的质量，同时通过状态机驱动的任务 Worker 实现崩溃可恢复的自动化流程。

Sources: [README.zh-CN.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L1-L15), [AGENTS.zh-CN.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L1-L10)

## 1. 任务状态机与核心流水线

系统为每个猜想（Conjecture）分配独立的任务 Worker，通过状态机驱动完整的生命周期。流水线分为四个主要阶段：证明生成、确定性校验、独立评审以及最终提交门禁。

### 1.1 核心处理流程图

```mermaid
graph TD
    A[Upstream Mirror] --> B[Scheduler]
    B --> C[Worker - Per Task]
    subgraph Worker_State_Machine
        C --> D[1. Prover]
        D --> E[2. Deterministic Checker]
        E -- Reject --> D
        E -- Pass --> F[3. Independent Reviewer]
        F -- Reject --> D
        F -- Pass --> G[4. READY_TO_SUBMIT]
    end
    G --> H[Manual Approval]
    H --> I[Submit to Upstream]
```
Sources: [README.zh-CN.md:17-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L17-L40), [README.md:31-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L31-L50)

### 1.2 阶段详解

| 阶段 | 职责描述 | 关键工具/产物 |
| :--- | :--- | :--- |
| **Prover (证明者)** | 编写 Lean 4 证明与 LaTeX 报告。 | Lean 4, LaTeX, `result.json` |
| **Deterministic Checker (确定性校验)** | 执行本地静态扫描与构建检查，拦截禁用词（如 `sorry`）及编译错误。 | `lake build`, `latexmk`, `#print axioms` |
| **Independent Reviewer (独立评审)** | 在沙箱环境中由 AI 评审员对证明的语义一致性进行审核。 | `AGENTS.review.md`, 独立沙箱 |
| **READY_TO_SUBMIT (待提交)** | 手动审批门禁，确认无误后执行 `tlmc submit`。 | `tlmc submit`, `report.pdf` |

Sources: [README.zh-CN.md:42-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L42-L55), [templates/AGENTS.task.md:1-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.task.md#L1-L30)

## 2. 进程布局与服务组件

TLMC 采用多进程架构，由 `supervisord` 进行统一管理。各组件通过 PostgreSQL 持久化状态，并通过 Redis 进行实时协调。

### 2.1 后台服务组件

| 进程名称 | 入口命令 | 核心职责 |
| :--- | :--- | :--- |
| **account-manager** | `tlmc run account-manager` | `supervisord` 单实例：刷新 OAuth 令牌、管理额度快照、隔离失效凭据。 |
| **scheduler** | `tlmc run scheduler` | `supervisord` 单实例：检查全局状态、同步上游题库、领取题目并派生 Worker。 |
| **resumer** | `tlmc run resumer` | `supervisord` 守护进程：每 60 秒恢复崩溃与暂停任务、重试待提交任务。 |
| **pr-tracker** | `tlmc run pr-tracker` | `supervisord` 守护进程：轮询已提交 PR 状态并在合并/关闭时触发钩子。 |
| **pr-rework** | `tlmc run pr-rework` | `supervisord` 守护进程：检测被拒 PR、汇总反馈并自动发起返工任务。 |
| **control** | `tlmc run control` | `supervisord` 守护进程：处理来自 Dashboard/Terminal/内置 `/mcp` 的签名 Redis 控制通道 RPC 请求。 |
| **archiver** | `tlmc run archiver` | `supervisord` 守护进程：异步归档上下文快照并构建 `agent_steps` 全文检索索引。 |
| **worker** | `tlmc worker <task_id>` | 按需派生的单任务子进程：执行 Prover -> Checker -> Reviewer -> Submit 状态机。 |
| **triage** | `tlmc triage-batch` | 按需批处理子进程：评估题目优先级并写入 `problems.triage_score`。 |

Sources: [AGENTS.zh-CN.md:33-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L33-L60), [AGENTS.md:36-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L36-L60)

### 2.2 交互时序图

```mermaid
sequenceDiagram
    participant S as Scheduler
    participant W as Worker
    participant R as Redis
    participant P as PostgreSQL

    S->>+P: 领取待处理猜想 (Claim Problem)
    P-->>S: 返回 Problem ID
    S->>+W: 启动 Worker (task_id)
    W->>R: 申请 Prover 账号租约 (acquire_agent)
    W->>W: 执行 Prover 阶段
    W->>R: 释放 Prover 账号租约 (release_agent)
    W->>W: 执行确定性校验 (不消耗 AI 租约)
    W->>P: 更新任务状态为 REVIEWING
    W->>R: 按独立性策略申请 Reviewer 租约
    W->>W: 在隔离沙箱执行独立评审
    W->>R: 释放 Reviewer 账号租约
    W->>P: 写入评审结果并更新任务状态
```
Sources: [AGENTS.zh-CN.md:33-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L33-L60), [src/tlmc/workspace.py:100-120](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L100-L120)

## 3. 存储与沙箱设计

系统严格区分持久化数据、临时状态与运行时工作区，确保任务间的隔离性。

### 3.1 数据存储分布

- **PostgreSQL (`tlmc` schema)**: 存储供应商信息、账号池、路由规则、任务状态、评审记录及全文索引。
- **Redis (前缀 `tlmc:`)**: 负责分布式锁、账号租约、心跳检测、自适应并发控制及控制通道。
- **本地文件系统 (`var/`)**:
    - `var/runs/<problem>/<task>/`: 任务主工作区。
    - `var/reviews/<task>/round-<n>/`: 物理剥离的评审沙箱，不包含 Prover 记忆。
    - `var/archive/`: 上下文归档与索引。

Sources: [AGENTS.zh-CN.md:62-90](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L62-L90), [src/tlmc/workspace.py:100-115](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L100-L115)

### 3.2 隔离边界

为了保证评审的独立性，系统在创建评审沙箱时会移除 `result.json`、Prover 的会话记录及 `tlmc ctx` 历史。评审员仅能看到原始题目、规则和 `submission/` 目录下的产物。

Sources: [src/tlmc/workspace.py:38-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L38-L55), [templates/AGENTS.review.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L1-L10)

## 4. AI 路由与账号管理

TLMC 实现了统一的 4 层 AI 路由架构，支持毫秒级热更新。

### 4.1 路由层级结构

```mermaid
graph TD
    A[Role Route] -->|"triage / prover / reviewer / rework"| B[Agent Profile]
    B -->|"provider_id + model_id"| C["Provider & Model Catalog"]
    C -->|"选取健康账号 / 可选 profile_accounts 限定"| D["Account Pool (AES-256-GCM)"]
```
Sources: [AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95), [README.zh-CN.md:170-180](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L170-L180)

### 4.2 计费与配额控制

系统支持每模型 6 项计费指标（Input, Output, Cache Hit/Miss/Write 等）。对于订阅制账号（如 `zai_sub`），系统执行配额保护线；对于按量 API，则通过 PostgreSQL 统计 `cost_usd` 执行预算上限。

Sources: [AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95), [AGENTS.md:102](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L102)

## 5. 证明环境集成 (Lean 4)

系统内置了对 Lean 4 和 Mathlib 的深度集成。通过 `LeanTemplate` 机制，系统会预先构建一个共享的 Mathlib 模板，并在每个任务启动时通过硬链接（Hard-link）方式快速初始化工作区。

### 5.1 Lean 项目初始化流程

```mermaid
graph TD
    A[Check .tlmc-stamp] -- Match --> B[Use Existing Template]
    A -- Mismatch --> C["Clean & Rebuild"]
    C --> D[lake update]
    D --> E[lake exe cache get]
    E --> F[lake build]
    F --> G[Write Stamp]
    G --> B
    B --> H["Link .lake/packages to Task WS"]
```
Sources: [src/tlmc/lean_template.py:40-64](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/lean_template.py#L40-L64)

## 总结

TLMC AutoSolver 的核心架构通过**状态机驱动的 Worker**、**多层确定性与语义门禁**以及**统一的加密 AI 路由池**，构建了一个高可靠、可扩展的自动化证明流水线。其设计重点在于确保 AI 生成内容的严谨性，并通过物理沙箱和独立评审机制最大程度减少幻觉和作弊风险。

Sources: [README.zh-CN.md:37-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L37-L60), [AGENTS.zh-CN.md:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L1-L20)

---

## 相关章节

- [任务状态机 (Worker Pipeline)](./04-worker-state-machine.md)
- [账号池与配额管理](./07-account-pool-management.md)
