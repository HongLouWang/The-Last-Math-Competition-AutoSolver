---
title: "任务状态机 (Worker Pipeline)"
outline: deep
---

# 任务状态机 (Worker Pipeline)

<details>
<summary>关联源码文件</summary>

- [`src/tlmc/worker.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py)
- [`src/tlmc/states.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/states.py)
- [`templates/AGENTS.task.md`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.task.md)

</details>

任务状态机（Worker Pipeline）是 TLMC AutoSolver 的核心执行引擎。它为每个猜想（Conjecture）分配一个独立的 Worker 实例，驱动其经历从证明生成、确定性校验到独立评审，并最终进入人工审批提交的完整生命周期。该系统采用基于 PostgreSQL 持久化的状态机设计，具备崩溃可恢复性，并严格执行物理沙箱隔离以确保证明的独立性与安全性。

Sources: [README.zh-CN.md:37-61](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L37-L61), [src/tlmc/worker.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py)

## 核心架构与流程

Worker 状态机通过 `tlmc worker <task_id>` 命令启动，负责管理单个任务（Task）的执行逻辑。其核心流程分为四个主要阶段：证明（Proving）、校验（Checking）、评审（Reviewing）和待提交（Ready to Submit）。

### 状态转换流程图

```mermaid
graph TD
    S0[QUEUED] -->|初始化工作区| S1[PROVING]
    S1 -->|生成结果| S2[CHECKING]
    S1 -->|判定不可解| S_UN[UNPROVABLE]
    S2 -->|校验失败| S1
    S2 -->|校验通过| S3[REVIEWING]
    S3 -->|评审打回| S1
    S3 -->|评审通过| S4[READY_TO_SUBMIT]
    S4 -->|手动执行| S5[SUBMITTED]
    
    style S4 fill:#f9f,stroke:#333,stroke-width:4px
```

Sources: [src/tlmc/worker.py:475-507](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py#L475-L507), [README.zh-CN.md:37-61](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L37-L61)

## 关键执行阶段详解

### 1. 证明阶段 (Proving)
在此阶段，Worker 调用配置的 Prover Agent（如 Lean 4 + LaTeX 工具链）在独立的任务工作区内编写证明。
- **工作区创建**：Worker 会在 `var/runs/<problem>/<task>/` 下创建包含 `problem/`、`submission/` 和 `.tlmc/` 的目录结构。
- **隔离边界**：严格限制 Agent 仅能在任务目录内操作，无法访问宿主仓库或其他任务的私有数据。

Sources: [src/tlmc/workspace.py:100-124](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L100-L124), [AGENTS.zh-CN.md:45-95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L45-L95)

### 2. 确定性校验阶段 (Checking)
在进入昂贵的 AI 评审之前，系统会执行本地确定性校验，以节省模型额度并拦截低级错误。
- **扫描项**：检查 `sorry`、`admit`、`native_decide` 等禁用词。
- **构建校验**：执行 `lake build` 验证 Lean 证明是否可编译，以及 `latexmk` 验证报告是否可生成。
- **反馈机制**：若校验失败，Worker 会将错误信息反馈给 Prover 并回退至 `PROVING` 状态进行修复。

Sources: [src/tlmc/worker.py:488-495](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py#L488-L495), [README.zh-CN.md:45-61](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L45-L61)

### 3. 独立评审阶段 (Reviewing)
评审阶段通过物理剥离 Prover 的记忆和会话记录，确保评审的客观性。
- **沙箱隔离**：评审在 `var/reviews/<task>/round-<n>/` 运行，不包含 `result.json` 或 Prover 的原始上下文。
- **路由策略**：默认强制使用与 Prover 不同的模型提供商（`distinct_provider`）。
- **多轮迭代**：支持 `layered_with_prior` 模式，在下一轮隔离评审沙箱中向 Reviewer 提供其上一轮的评审结论（`PRIOR_REVIEW.json`），以便核查问题修复情况并重新全量审计。

Sources: [src/tlmc/worker.py:497-507](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py#L497-L507), [AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95), [src/tlmc/workspace.py:38-96](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L38-L96)

### 4. 提交门禁 (Ready to Submit)
这是任务完成自动化流程后的最后一道人工防线。
- **手动审批**：除非 `submit.mode` 设为 `auto`（不推荐），否则系统会停留在 `READY_TO_SUBMIT` 状态，等待用户执行 `tlmc submit <task_id>`。
- **产物检查**：用户需复核 `submission/` 目录下的 Lean 证明与 `report.pdf`。

Sources: [README.zh-CN.md:142-182](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L142-L182), [AGENTS.zh-CN.md:45-95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L45-L95)

## 数据目录结构

Worker 在运行过程中维护复杂的目录结构以确保隔离性：

| 目录路径 | 说明 |
| :--- | :--- |
| `var/runs/<problem>/<task>/` | 任务主工作区，存放 Prover 生成的源码和报告 |
| `var/reviews/<task>/round-<n>/` | 评审沙箱，存放特定轮次的独立评审上下文 |
| `var/archive/<problem>/<task>/` | 归档目录，用于存储 Agent 运行的历史记录和索引 |
| `var/accounts/<provider>/<id>/` | 账号沙箱，隔离不同 AI 账号的本地配置文件 |

Sources: [AGENTS.zh-CN.md:45-95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L45-L95), [src/tlmc/workspace.py:100-124](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L100-L124)

## 异常处理与恢复机制

Worker 具备崩溃可恢复性（Crash-resilient），主要依赖以下机制：
- **状态持久化**：所有状态转换均记录在 PostgreSQL 的 `tlmc.tasks` 和 `tlmc.rounds` 表中。
- **Redis 协调**：使用 Redis 存储心跳、任务锁和账号租约，防止多个 Worker 冲突。
- **Resumer 进程**：后台 `resumer` 服务会定期检查并重启因系统崩溃或超时而中断的任务。

Sources: [README.zh-CN.md:45-61](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L45-L61), [AGENTS.zh-CN.md:45-95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L45-L95), [tests/test_worker_soft_affinity_and_rework.py:56-96](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/tests/test_worker_soft_affinity_and_rework.py#L56-L96)

## 总结

任务状态机通过严密的流程控制和物理隔离，实现了数学猜想证明的自动化流水线。它不仅通过确定性校验降低了运行成本，还通过独立评审机制保证了证明的质量，最后通过人工审批门禁确保了向上游提交内容的安全性与合规性。

---

## 相关章节

- [确定性校验机制](./05-deterministic-checker.md)
- [工作区与沙箱隔离](./09-workspace-layout.md)
