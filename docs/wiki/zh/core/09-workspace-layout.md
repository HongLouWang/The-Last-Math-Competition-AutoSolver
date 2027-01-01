---
title: "工作区与沙箱隔离"
outline: deep
---

# 工作区与沙箱隔离

<details>
<summary>关联源码文件</summary>

- [`src/tlmc/workspace.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py)
- [`src/tlmc/isolation.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/isolation.py)
- [`src/tlmc/paths.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/paths.py)

</details>

TLMC AutoSolver 采用严格的工作区（Workspace）管理与沙箱（Sandbox）隔离机制，确保自动化证明流水线中的不同阶段（Prover、Checker、Reviewer）在物理和逻辑上保持独立。这种设计旨在防止信息泄露（如 Reviewer 看到 Prover 的思考过程）、保护宿主系统安全，并确保证明过程的确定性。

## 核心架构与隔离策略

TLMC 的隔离机制建立在“按任务隔离”的基础上。每个猜想（Conjecture）由独立的任务状态机驱动，其运行环境被限制在特定的目录结构中。

### 隔离级别与边界

系统根据配置提供不同层级的隔离：
1.  **物理路径隔离**：Prover 和 Reviewer 在不同的文件系统路径下工作。
2.  **信息屏蔽**：Reviewer 沙箱会剔除 Prover 的记忆、会话记录和中间结果。
3.  **确定性门禁**：在进入评审阶段前，必须通过本地工具链的确定性校验。

```mermaid
graph TD
    A[Upstream Mirror] --> B[Scheduler]
    B --> C[Task Worker]
    subgraph Workspace [Task Workspace]
        C --> D[Prover Stage]
        D --> E[Deterministic Checker]
        E --> F[Reviewer Sandbox]
    end
    F --> G{Verdict}
    G -- Reject --> D
    G -- Accept --> H[READY_TO_SUBMIT]
```
Sources: [README.zh-CN.md:37-113](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L37-L113), [src/tlmc/worker.py:475-507](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py#L475-L507)

## 工作区目录结构

工作区是任务运行的物理载体，通过 `create_task_workspace` 函数初始化。

| 目录/文件 | 说明 | 权限/可见性 |
| :--- | :--- | :--- |
| `problem/ORIGINAL.md` | 原始猜想描述文件 | 全阶段可见 |
| `problem/HISTORY.md` | 预渲染的猜想历史尝试摘要 | 仅在启用文件系统隔离时生成（替代被禁用的外部 `tlmc ctx` 命令） |
| `submission/lean/` | Lean 4 项目根目录，包含证明代码 | 全阶段可见 |
| `submission/report.tex` | LaTeX 报告源码 | 全阶段可见 |
| `.tlmc/logs/` | 运行日志 | Prover 阶段产生，Reviewer 不可见 |
| `.tlmc/reviews/` | 历史评审反馈 | 存储为 `round-n.json` |

Sources: [src/tlmc/workspace.py:75-124](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L75-L124), [AGENTS.zh-CN.md:45-95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L45-L95)

## Prover 阶段隔离

Prover（证明器）在 `var/runs/<problem>/<task>/` 目录下运行。其核心约束是只能在指定的 `submission/` 目录内进行交付。

### 交付物契约
Prover 必须在 `submission/` 目录下提供以下内容：
- **Lean 项目**：必须能通过 `lake build`，且严禁使用 `sorry`、`admit` 等禁用词。
- **LaTeX 报告**：必须能通过 `latexmk -pdf` 编译。
- **结果声明**：必须在工作区根目录写入 `result.json`。

```mermaid
sequenceDiagram
    participant W as Worker
    participant P as Prover Agent
    participant FS as File System
    
    W->>+FS: 创建工作区 (create_task_workspace)
    FS-->>W: 返回路径
    W->>+P: 启动 Prover 任务
    Note over P: 在 submission/ 编写代码
    P->>FS: 写入 result.json
    P-->>W: 任务完成
```
Sources: [templates/AGENTS.task.md:1-53](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.task.md#L1-L53), [src/tlmc/workspace.py:114-150](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L114-L150)

## Reviewer 沙箱机制

Reviewer（评审员）的隔离最为严格。系统通过 `create_review_sandbox`（在测试与逻辑中体现）或物理剥离方式创建评审环境。

### 评审沙箱特性
- **剥离记忆**：不包含 Prover 的会话记录（`agent_runs`）或 `result.json`。
- **独立提供商**：默认强制使用与 Prover 不同的模型提供商（`distinct_provider`）。
- **只读参考**：仅提供 `ORIGINAL.md`、`RULES.md` 和 `submission/` 交付物。

```mermaid
graph TD
    subgraph Prover_WS [Prover Workspace]
        P_LOG[".tlmc/logs"]
        P_RES[result.json]
        P_SUB["submission/"]
    end
    
    subgraph Review_SB [Reviewer Sandbox]
        R_SUB["submission/ 副本"]
        R_PRIOR[PRIOR_REVIEW.json]
    end
    
    P_SUB -- 复制 --> R_SUB
    Review_SB -.-> Review_SB_note["屏蔽 P_LOG、P_RES 与 Prover 会话记忆"]
```
Sources: [src/tlmc/worker.py:475-507](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py#L475-L507), [tests/test_workspace.py:48-93](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/tests/test_workspace.py#L48-L93), [templates/AGENTS.review.md:1-28](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L1-L28)

## 确定性校验门禁

在 Reviewer 介入之前，系统会运行 `Deterministic Checker`。这是为了节省评审模型额度并确保基础质量。

### 校验项清单
1.  **禁用词扫描 (`forbidden_tokens`)**：拦截 `sorry`, `admit`, `native_decide`, `axiom`, `unsafe`, `implemented_by`, `extern`, `opaque`。
2.  **构建校验 (`lake_build`)**：执行 `lake build` 确保 Lean 代码可编译。
3.  **公理检查 (`axioms`)**：运行 `#print axioms`，仅允许 `propext`, `Classical.choice`, `Quot.sound`。
4.  **文档编译 (`latex`)**：确保 LaTeX 报告可通过 `latexmk -pdf` 编译并生成 `report.pdf`。
5.  **目录布局与体积校验 (`layout`)**：验证必需交付文件齐全，且排除 `.lake` 后单文件 `<= 20 MB`、总体积 `<= 60 MB`。
6.  **验证脚本执行 (`scripts`)**：若存在可执行的 `submission/scripts/verify` 则自动运行并要求退出码为 `0`。

Sources: [README.zh-CN.md:37-113](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L37-L113), [templates/AGENTS.review.md:1-28](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L1-L28), [src/tlmc/worker.py:475-507](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py#L475-L507)

## 隔离配置与模式

用户可以通过 `config.json` 调整隔离强度。

| 配置项 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `isolation.enabled` | `true` | 是否启用全局沙箱隔离 |
| `review.mode` | `layered_with_prior` | 评审模式，决定是否向 Reviewer 提供上轮反馈 |
| `review.independence` | `distinct_provider` | 评审员独立性要求（不同供应商/不同模型/无） |

Sources: [src/tlmc/worker.py:475-507](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py#L475-L507), [tests/test_workspace.py:48-93](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/tests/test_workspace.py#L48-L93), [AGENTS.zh-CN.md:45-95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L45-L95)

## 总结

TLMC 的工作区与沙箱隔离机制通过物理路径分离（`var/runs` 与 `var/reviews`）、严格的交付物契约（`result.json`）以及自动化确定性校验，构建了一个多层的安全防御体系。这不仅保证了 AI 证明过程的严谨性，也通过防止信息污染提升了独立评审的有效性。

---

## 相关章节

- [任务状态机 (Worker Pipeline)](./04-worker-state-machine.md)
