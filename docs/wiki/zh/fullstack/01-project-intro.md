---
title: "项目简介与核心理念"
outline: deep
---

# 项目简介与核心理念

<details>
<summary>关联源码文件</summary>

- [`README.md`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md)
- [`core/README.zh-CN.md`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md)

</details>

TLMC AutoSolver 是一个专为 [The Last Math Competition](https://github.com/RSI-Labs/The-Last-Math-Competition) 设计的非官方全栈自动化流水线系统。其核心目标是通过集成先进的 Coding Agent 技术，实现数学猜想的自动证明、验证与提交。该系统不仅涵盖了从题目同步到 PR 提交的完整后端逻辑，还提供了功能完备的 Web 控制台和终端 TUI 客户端，形成了一套闭环的 AI 辅助数学研究工具链。

Sources: [core/README.zh-CN.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L1-L10), [core/AGENTS.zh-CN.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L1-L10), [dashboard-frontend/README.zh-CN.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L1-L10)

## 核心架构与组件布局

TLMC AutoSolver 采用分布式架构，通过 Redis 进行进程间协调与通信，PostgreSQL 存储持久化数据。系统由核心引擎（Core Engine）、监控服务端（Dashboard Server）以及多端客户端组成。

### 进程职责划分

系统的后台服务由 `supervisord` 管理，各进程各司其职，确保流水线的高效运行：

| 进程名称 | 入口命令 | 核心职责 |
| :--- | :--- | :--- |
| **account-manager** | `tlmc run account-manager` | `supervisord` 单实例：维护账号健康，刷新 OAuth 令牌，处理 429/1302 限流冷却与失效凭据隔离。 |
| **scheduler** | `tlmc run scheduler` | `supervisord` 单实例：题目领取与任务调度，管理并发槽位并派生单任务 Worker。 |
| **resumer** | `tlmc run resumer` | `supervisord` 守护进程：每 60 秒自动恢复崩溃或因配额/人工暂停的任务。 |
| **pr-tracker** | `tlmc run pr-tracker` | `supervisord` 守护进程：追踪已提交 GitHub PR 状态并触发 `hooks.py`。 |
| **pr-rework** | `tlmc run pr-rework` | `supervisord` 守护进程：检测被拒 PR、汇总反馈并发起返工任务。 |
| **control** | `tlmc run control` | `supervisord` 守护进程：消费并处理来自 Dashboard Server（REST 与内置 `/mcp`）和 CLI 的 HMAC 签名 Redis 控制通道 RPC 请求。 |
| **archiver** | `tlmc run archiver` | `supervisord` 守护进程：消费 `tlmc:archive:queue`，归档上下文并构建 `agent_steps` 全文索引。 |
| **worker** | `tlmc worker <task_id>` | 按任务在独立会话中派生的子进程：执行 Prover -> 校验 -> Reviewer -> Submit。 |
| **triage** | `tlmc triage-batch` | 按需批处理子进程：快速评估题目并写入 `problems.triage_score`。 |

Sources: [core/AGENTS.zh-CN.md:23-41](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L23-L41)

### 系统数据流向

以下图表展示了从发现新题目到最终提交 PR 的核心业务流向：

```mermaid
graph TD
    A[Upstream Repo] -->|tlmc sync| B("PostgreSQL: problems")
    B --> C{Scheduler}
    C -->|Pick Problem| D[Worker Process]
    D --> E["Prover Stage: Lean 4"]
    E --> F[Deterministic Check]
    F --> G[AI Reviewer Stage]
    G -->|Pass| H{"Manual/Auto Approval"}
    H -->|Approve| I[Submit PR]
    I --> J[GitHub Fork]
    J -->|PR Tracker| K["Merge/Close Hooks"]
```

Sources: [core/AGENTS.zh-CN.md:41-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L41-L45), [core/README.zh-CN.md:100-140](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L100-L140)

## 核心理念：四层 AI 路由与计费规范

为了应对多模型、多账号及复杂的配额限制，TLMC 引入了统一的四层 AI 路由机制，确保推理资源的最优分配。

### 路由层级结构

1.  **Provider (服务商)**：定义 API 端点、协议格式及 6 项模型计费单价。
2.  **Account (账号)**：具体的推理凭据，支持配额保护线、美元预算及连通性测试。
3.  **Profile (配置档)**：将 CodingAgent、服务商、模型及 Thinking Effort（思考强度）进行解耦组合。
4.  **Role Routing (角色路由)**：为流水线的不同阶段（Triage, Prover, Reviewer, Rework）配置有序的主备配置档链。

Sources: [dashboard-frontend/README.zh-CN.md:58-63](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L58-L63), [core/AGENTS.zh-CN.md:48-52](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L48-L52)

### 计费与配额管理

系统对 AI 消耗进行精细化统计，包括输入/输出 Token、缓存命中/未命中以及 30 分钟/12 小时的缓存写入量。这些数据通过 `AgentRunTraceSheet` 实时展示，并折算为 `cost_usd`（美元花费）。

Sources: [dashboard-frontend/src/i18n/messages/zh.ts:955-965](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L955-L965), [terminal/src/tlmc_terminal/i18n/zh.py:610-615](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L610-L615)

## 安全边界与沙箱隔离

TLMC AutoSolver 在设计上高度重视安全性，特别是在处理 AI 生成的代码和访问外部网络时。

*   **文件系统隔离**：Prover 和 Reviewer 在独立的工作区运行，权限严格限制。
*   **网络隔离**：支持封禁特定 URL 列表和已配置的仓库，防止提示词注入攻击导致的数据泄露。
*   **受保护配置**：修改高风险底层配置（`isolation.*`、`upstream_repo`、`lean.*`、`accounts.refresh_*`、`accounts.rate_limit_*`、`control.*`）需要显式传入 `confirm: true` 并记录非空审计原因（`reason`）。
*   **提交门禁**：默认采用 `manual` 提交模式，所有 Lean 证明和 PDF 报告必须经过人工核实后方可发起 PR。

Sources: [core/AGENTS.zh-CN.md:10-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L10-L20), [dashboard-frontend/src/i18n/messages/zh.ts:420-440](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L420-L440), [core/README.zh-CN.md:140-150](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L140-L150)

## 多端交互体验

项目提供了两套功能对齐的客户端，满足不同场景下的监控与控制需求：

### Web Dashboard (React + Vite)
提供丰富的可视化视图，包括题目生命周期漏斗、KPI 概览、Agent 运行轨迹（Trace）以及完整的 AI 路由配置工作台。支持深浅主题切换和中英双语。
Sources: [dashboard-frontend/README.zh-CN.md:45-75](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L45-L75)

### Terminal TUI (Rich + Textual)
专为终端爱好者设计，支持原生系统凭据库存储 Access Key，具备 100% 的功能对齐度，适合在远程服务器或无图形界面环境下使用。
Sources: [terminal/README.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L15)

## 总结

TLMC AutoSolver 不仅仅是一个脚本集，它是一套完整的自动化工程体系。通过**四层 AI 路由**解决了资源调度的灵活性，通过**确定性校验与 AI 审阅**保证了产物质量，通过**多端客户端**提升了运维效率。其核心理念在于将人类的监督与 AI 的高效生产力有机结合，在保障安全的前提下，挑战数学证明的自动化边界。

Sources: [core/README.zh-CN.md:155-163](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L155-L163), [core/AGENTS.zh-CN.md:65-68](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L65-L68)

---

## 相关章节

- [全栈系统拓扑架构](./02-system-topology.md)
