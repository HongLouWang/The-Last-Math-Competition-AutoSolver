---
title: "项目简介与核心理念"
outline: deep
---

# 项目简介与核心理念

<details>
<summary>关联源码文件</summary>

- [`README.md`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md)
- [`README.zh-CN.md`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md)

</details>

TLMC AutoSolver（简称 `tlmc`）是一个面向 [The Last Math Competition](https://github.com/RSI-Labs/The-Last-Math-Competition) 的非官方自动化证明、确定性校验与独立评审流水线。该项目旨在通过集成多种 AI Agent（如 Prover 和 Reviewer）以及严格的本地校验机制，实现数学猜想的自动化形式化证明（使用 Lean 4）与报告生成。

项目在设计上强调**安全性**与**确定性**，默认启用保守模式（`dry_run: true`），确保在没有人工显式批准的情况下不会向上游提交任何代码。

Sources: [README.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L1-L15), [README.zh-CN.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L1-L15), [AGENTS.zh-CN.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L1-L10)

## 核心架构与工作流

TLMC 的核心架构基于独立任务的 Worker 状态机，每个猜想（Conjecture）都被视为一个独立的任务进行隔离处理。

### 任务处理流水线

流水线主要分为四个关键阶段：
1.  **Prover (证明者)**：使用 Lean 4 和 LaTeX 尝试证明或反驳猜想。
2.  **Deterministic Checker (确定性校验器)**：执行本地静态检查，包括禁用词扫描、Lean 构建、公理检查及 LaTeX 编译。
3.  **Independent Reviewer (独立评审者)**：在隔离沙箱中对证明结果进行人工/AI 评审。
4.  **Submission (提交)**：经过手动审批后，将结果提交至上游仓库。

```mermaid
graph TD
    A[Upstream Mirror] --> B[Scheduler]
    B --> C[Worker - Task Isolation]
    C --> D[1. Prover - Lean 4 + LaTeX]
    D --> E[2. Deterministic Checker]
    E --> F{"Check Passed?"}
    F -- No --> D
    F -- Yes --> G[3. Independent Reviewer]
    G --> H{"Review Approved?"}
    H -- No --> D
    H -- Yes --> I[4. READY_TO_SUBMIT]
    I --> J[Manual tlmc submit]
```

Sources: [README.md:18-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L18-L40), [README.zh-CN.md:18-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L18-L40)

### 关键设计决策

*   **AI 评审前的确定性门禁**：在消耗昂贵的评审模型额度前，本地工具链会拦截包含 `sorry`、`admit`、`native_decide`、额外公理或 LaTeX 编译错误的任务。
*   **独立评审沙箱**：评审过程在 `var/reviews/` 目录下进行，物理剥离了 Prover 的记忆和会话记录，确保评审的独立性。
*   **崩溃可恢复状态机**：持久化状态存储在 PostgreSQL 中，而心跳、锁和账号租约等临时状态存储在 Redis 中。

Sources: [README.md:42-53](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L42-L53), [README.zh-CN.md:42-53](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L42-L53), [AGENTS.zh-CN.md:85-95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L85-L95)

## 进程布局与职责

TLMC 由多个后台服务进程协同工作，通常由 `supervisord` 进行管理。

| 进程名称 | 入口命令 | 主要职责 |
| :--- | :--- | :--- |
| **account-manager** | `tlmc run account-manager` | `supervisord` 单实例守护进程：刷新 OAuth 令牌、预热额度快照、管理 429/1302 冷却及隔离失效凭据。 |
| **scheduler** | `tlmc run scheduler` | `supervisord` 单实例守护进程：检查暂停标志与配额槽位、同步上游题库、领取任务并派生 Worker。 |
| **resumer** | `tlmc run resumer` | `supervisord` 守护进程（每 60 秒）：重启崩溃任务、恢复暂停任务并重试待提交任务。 |
| **pr-tracker** | `tlmc run pr-tracker` | `supervisord` 守护进程：轮询已提交 PR 状态，并在合并或关闭时触发 `src/tlmc/hooks.py`。 |
| **pr-rework** | `tlmc run pr-rework` | `supervisord` 守护进程：检测被拒 PR、汇总可操作反馈并派生返工任务。 |
| **control** | `tlmc run control` | `supervisord` 守护进程：消费并处理来自 Dashboard/Terminal/内置 `/mcp` 的 HMAC 签名 Redis 控制通道 RPC 请求。 |
| **archiver** | `tlmc run archiver` | `supervisord` 守护进程：消费 `tlmc:archive:queue`，归档会话上下文并构建 `agent_steps` 全文索引。 |
| **worker** | `tlmc worker <task_id>` | 按任务在独立会话中派生的子进程：驱动单任务状态机（Prover -> Checker -> Reviewer -> Submit）。 |
| **triage** | `tlmc triage-batch` | 按需批处理子进程：对未评分题目进行快速评估并写入 `problems.triage_score`。 |

Sources: [AGENTS.md:30-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L30-L45), [AGENTS.zh-CN.md:32-48](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L32-L48)

## 统一 AI 路由与账号管理

TLMC 实现了一套复杂的 4 层 AI 路由机制，将路由拓扑与加密凭据统一存储在数据库中，支持毫秒级热更新。

1.  **供应商与模型 (Providers & Models)**：内置多种订阅制和按量计费供应商，支持详尽的计费规范（如缓存命中/未命中单价）。
2.  **推理账号池 (Account Pool)**：凭据使用 AES-256-GCM 加密存储，支持配额保护线和美元预算上限。
3.  **Agent 预设 (Profiles)**：定义特定 Agent 使用的模型和参数。
4.  **角色路由 (Role Routes)**：为不同角色（如 `prover`、`reviewer`）配置主备 Profile 链，支持软会话亲和性。

Sources: [AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95)

## 工作区与沙箱隔离

为了确保证明的严谨性，TLMC 为 Prover 和 Reviewer 创建了严格隔离的文件系统环境。

### 任务工作区结构
每个任务在 `var/runs/<problem>/<task>/` 下拥有独立目录：
*   `problem/ORIGINAL.md`: 原始猜想描述。
*   `submission/`: 存放最终交付物（Lean 项目、LaTeX 报告、README）。
*   `AGENTS.md`: 为 Agent 提供的任务指令。

Sources: [src/tlmc/workspace.py:96-115](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L96-L115), [templates/AGENTS.task.md:1-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.task.md#L1-L25)

### 评审沙箱
评审者只能访问 `submission/` 目录和规则文件，无法查看 Prover 的内部推理过程。

```mermaid
sequenceDiagram
    participant W as Worker
    participant P as Prover
    participant C as Checker
    participant R as Reviewer

    W->>+P: Create Workspace & Start Round
    P-->>W: Write result.json & submission/
    W->>+C: Run Deterministic Checks
    C-->>W: Return CheckResult (Tokens, Build, Axioms)
    alt Check Passed
        W->>+R: Create Review Sandbox
        R-->>W: Return Review Verdict (Pass/Fail)
    else Check Failed
        W->>P: Feedback & Retry
    end
```

Sources: [src/tlmc/workspace.py:118-135](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L118-L135), [templates/AGENTS.review.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L1-L15), [src/tlmc/demo.py:175-200](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L175-L200)

## 核心理念总结

TLMC AutoSolver 的核心理念在于**通过确定性工程手段约束概率性 AI 输出**。它不仅是一个 Agent 框架，更是一个完整的数学证明工程环境。通过将 AI 路由、账号调度、形式化验证工具链（Lean 4）和多层评审机制整合，TLMC 在保证数学严谨性的前提下，极大提升了处理大规模数学猜想的效率。

Sources: [README.zh-CN.md:1-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L1-L25), [AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95)

---

## 相关章节

- [系统核心架构](./03-core-architecture.md)
