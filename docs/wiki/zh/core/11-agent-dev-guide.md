---
title: "开发者与 Agent 协作指南"
outline: deep
---

# 开发者与 Agent 协作指南

<details>
<summary>关联源码文件</summary>

- [`AGENTS.md`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md)
- [`AGENTS.zh-CN.md`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md)
- [`src/tlmc/agents/base.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/agents/base.py)

</details>

本指南旨在为参与 TLMC AutoSolver 项目的开发者和 Coding Agent 提供统一的工作规范、架构理解及协作流程。TLMC 是一个针对 [The Last Math Competition](https://github.com/RSI-Labs/The-Last-Math-Competition) 的自动化证明流水线，通过结合 Prover（证明者）、确定性校验器和独立 Reviewer（评审者）实现数学猜想的自动化处理。

Sources: [AGENTS.zh-CN.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L1-L10), [AGENTS.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L1-L10)

## 1. 核心协作原则与约定

为了确保系统的安全性和可维护性，所有开发者和 Agent 必须遵守以下核心约定：

### 1.1 安全与隐私
*   **严禁提交密钥**：令牌、密码、私有主机名或 IP 等敏感信息严禁入库。密钥应存放在 `SK/sk.json`（已忽略）或环境变量中。
*   **安全默认值**：系统默认启用安全保守模式（`dry_run: true`），除非人工批准，否则不会向上游推送。
*   **隔离边界**：运行时数据仅写入 `var/` 目录，严禁手工修改数据库 Schema。

### 1.2 语言与文档
*   **代码语言**：代码、注释、提交信息及主文档统一使用 **英文**。
*   **本地笔记**：机器专属的运维笔记应写入 `AGENTS.local.md`，不提交至仓库。

Sources: [AGENTS.zh-CN.md:13-27](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L13-L27), [AGENTS.md:13-27](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L13-L27)

## 2. 进程布局与生命周期

TLMC 系统由多个后台服务协同工作，主要由 `supervisord` 进行管理。

```mermaid
graph TD
    A[scheduler] -->|派生| B[worker]
    C[account-manager] -->|管理| D[账号池]
    B -->|请求租约| D
    E[resumer] -->|恢复| B
    F[pr-tracker] -->|跟踪| G[GitHub PR]
    J[pr-rework] -->|被拒返工| B
    K[archiver] -->|归档与索引| L[Archive / FTS]
    H[control] -->|签名 RPC| I["Dashboard / TUI / MCP"]
```

| 进程名称 | 入口命令 | 主要职责 |
| :--- | :--- | :--- |
| **account-manager** | `tlmc run account-manager` | `supervisord` 单实例：刷新 OAuth 令牌、预热额度、处理 429/1302 冷却、隔离失效凭据。 |
| **scheduler** | `tlmc run scheduler` | `supervisord` 单实例：同步上游题库、检查额度、为每个任务派生独立 Worker。 |
| **resumer** | `tlmc run resumer` | `supervisord` 守护进程：重启崩溃任务，恢复因额度或人工暂停的任务。 |
| **pr-tracker** | `tlmc run pr-tracker` | `supervisord` 守护进程：轮询已提交 PR 状态并在合并/关闭时触发钩子。 |
| **pr-rework** | `tlmc run pr-rework` | `supervisord` 守护进程：检测被拒 PR、汇总反馈并发起返工任务。 |
| **control** | `tlmc run control` | `supervisord` 守护进程：处理来自客户端的 HMAC 签名 Redis 控制通道 RPC 请求。 |
| **archiver** | `tlmc run archiver` | `supervisord` 守护进程：消费 `tlmc:archive:queue`，归档会话上下文并构建 `agent_steps` 全文索引。 |
| **worker** | `tlmc worker <id>` | 按需派生的单任务子进程：执行 Prover -> 校验 -> Reviewer -> Submit。 |
| **triage** | `tlmc triage-batch` | 按需批处理子进程：快速评估题目并写入 `problems.triage_score`。 |

Sources: [AGENTS.zh-CN.md:33-48](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L33-L48), [AGENTS.md:33-48](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L33-L48)

## 3. 任务工作流架构

每个数学猜想的处理都遵循严格的阶段性流转，确保在 AI 评审前通过确定性校验。

### 3.1 状态机流程
```mermaid
sequenceDiagram
    participant S as Scheduler
    participant W as Worker
    participant P as Prover (Agent)
    participant C as Checker (Deterministic)
    participant R as Reviewer (Agent)

    S->>+W: 初始化任务
    W->>+P: 运行 Prover 阶段
    Note over P: 编写 Lean 4 证明<br/>编写 LaTeX 报告
    P-->>W: 提交成果 (submission/)
    deactivate W
    W->>+C: 执行确定性校验
    Note over C: 扫描 sorry/admit<br/>lake build<br/>latexmk
    alt 校验失败
        C-->>W: 返回错误
        W->>P: 发起重试 (Round N+1)
    else 校验通过
        W->>+R: 运行独立评审阶段
        Note over R: 语义匹配检查<br/>公理检查
        R-->>W: 评审结果 (pass/fail)
    end
    W-->>S: 任务进入 READY_TO_SUBMIT
```

Sources: [AGENTS.zh-CN.md:3-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L3-L10), [src/tlmc/demo.py:167-217](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L167-L217), [templates/AGENTS.review.md:1-28](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L1-L28)

### 3.2 确定性校验项
在进入昂贵的 AI 评审之前，系统会执行以下硬性检查：
*   **禁止词扫描**：拦截 `sorry`、`admit`、`native_decide`、`unsafe` 等。
*   **构建检查**：执行 `lake build` 确保 Lean 代码可编译。
*   **公理检查**：运行 `#print axioms`，仅允许 `propext`、`Classical.choice`、`Quot.sound`。
*   **报告编译**：确保 `report.tex` 能通过 `latexmk` 生成 PDF。

Sources: [templates/AGENTS.review.md:10-18](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L10-L18), [src/tlmc/demo.py:196-210](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L196-L210)

## 4. 存储与目录结构

系统对数据存储进行了严格分类，区分了持久化状态、临时状态和沙箱环境。

| 类别 | 位置 | 说明 |
| :--- | :--- | :--- |
| **持久化状态** | PostgreSQL (`tlmc` schema) | 存储任务、账号、路由、提交记录等。 |
| **临时协调** | Redis (`tlmc:` 前缀) | 存储锁、心跳、账号租约、并发控制。 |
| **任务工作区** | `var/runs/<prob>/<task>/` | Prover 的工作目录，包含原始题目和 Agent 指南。 |
| **评审沙箱** | `var/reviews/<task>/round-n/` | 物理隔离的工作区，不包含 Prover 的记忆或会话记录。 |
| **账号沙箱** | `var/accounts/<provider>/...` | 仅用于 `cli_oauth` 账号的 Home 目录。 |

Sources: [AGENTS.zh-CN.md:52-68](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L52-L68), [src/tlmc/workspace.py:95-120](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L95-L120)

## 5. Agent 提示词与上下文管理

系统通过动态生成的 `AGENTS.md` 和 Prompt 引导 Agent 完成任务。

### 5.1 提示词逻辑
*   **初始提示词**：引导 Agent 阅读 `AGENTS.md`，决定猜想真伪，并生成 Lean 项目和报告。
*   **反馈提示词**：当评审失败时，将评审意见（Feedback）注入下一轮对话。
*   **隔离机制**：评审沙箱会剥离 Prover 的 `result.json` 和会话记录，确保评审的独立性（Independent Review）。

Sources: [src/tlmc/prompts.py:1-36](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/prompts.py#L1-L36), [src/tlmc/workspace.py:108-120](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L108-L120), [templates/AGENTS.review.md:1-8](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L1-L8)

### 5.2 历史学习
Agent 在开始任务前，被要求通过以下方式学习历史尝试：
*   **非隔离模式**：运行 `tlmc ctx history <problem_id>`。
*   **隔离模式**：读取 `problem/HISTORY.md`。

Sources: [src/tlmc/prompts.py:4-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/prompts.py#L4-L10), [src/tlmc/workspace.py:101-105](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L101-L105)

## 6. 总结

TLMC 的协作框架通过“确定性校验 + 独立 AI 评审”的双重门禁，确保了自动化证明的质量。开发者应关注 `tlmc` CLI 工具的使用（如 `tlmc status`、`tlmc doctor`），而 Agent 则需在受限的沙箱目录内，严格按照 `AGENTS.md` 的规范产出符合数学严谨性的证明成果。

Sources: [AGENTS.zh-CN.md:45-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L45-L50), [templates/AGENTS.review.md:21-28](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L21-L28)

---

## 相关章节

- [系统核心架构](./03-core-architecture.md)
