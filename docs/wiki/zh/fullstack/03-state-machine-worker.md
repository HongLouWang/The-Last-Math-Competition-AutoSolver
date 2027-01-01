---
title: "任务 Worker 状态机"
outline: deep
---

# 任务 Worker 状态机

<details>
<summary>关联源码文件</summary>

- [`core/src/tlmc/worker.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py)
- [`core/src/tlmc/states.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/states.py)
- [`core/src/tlmc/workspace.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py)

</details>

任务 Worker 状态机是 TLMC AutoSolver 的核心执行引擎，负责驱动单个猜想（Conjecture）从领取任务到最终提交的完整生命周期。每个任务都在独立的 Worker 进程中运行，通过状态转移实现自动化证明生成、确定性校验、独立 AI 审阅以及人工审批流程。

Worker 采用严格的任务隔离机制，为每个任务分配独立的工作区（Workspace），并根据配置的角色路由（Role Routing）动态调度不同的 AI 模型执行特定阶段的任务。

## 核心架构与生命周期

Worker 状态机通过一系列有序的阶段（Stages）驱动任务运行。其高层逻辑分为证明生成、校验与审阅、以及提交三个主阶段。

### 任务执行流程图

```mermaid
graph TD
    Start((任务启动))
    
    subgraph Prover_Phase [证明生成阶段]
        InitWS[初始化工作区]
        RunProver[运行 Prover Agent]
        GenProof["生成 Lean/LaTeX 产物"]
    end
    
    subgraph Checker_Phase [确定性校验阶段]
        ScanWords[禁用词扫描]
        LakeBuild[Lean 编译校验]
        AxiomCheck[公理检查]
        LatexBuild[LaTeX 编译]
    end
    
    subgraph Review_Phase [独立审阅阶段]
        RunReviewer[运行 Reviewer Agent]
        GateCheck{"是否通过门禁?"}
        Rework[触发返工流程]
    end
    
    subgraph Submit_Phase [提交阶段]
        WaitApprove[等待人工审批]
        SubmitPR[向上游提交 PR]
    end

    Start --> InitWS
    InitWS --> RunProver
    RunProver --> GenProof
    GenProof --> ScanWords
    ScanWords --> LakeBuild
    LakeBuild --> AxiomCheck
    AxiomCheck --> LatexBuild
    LatexBuild --> RunReviewer
    RunReviewer --> GateCheck
    GateCheck -- 失败 --> Rework
    Rework --> RunProver
    GateCheck -- 通过 --> WaitApprove
    WaitApprove --> SubmitPR
    SubmitPR --> End((任务完成))
```
Sources: [core/README.zh-CN.md:105-120](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L105-L120), [core/AGENTS.zh-CN.md:35-43](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L35-L43), [core/src/tlmc/workspace.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py)

## 关键执行阶段详解

### 1. 工作区初始化 (Workspace Initialization)
在任务开始前，Worker 会在 `var/runs/<problem_id>/<task_id>/` 下创建隔离的文件系统环境。
- **目录结构**：包含 `problem/`（原始题目）、`submission/`（待提交产物）、`.tlmc/logs/`（执行日志）等。
- **环境隔离**：根据安全配置，Worker 可以启用文件系统和网络隔离沙箱，防止 Agent 访问未授权的资源。

Sources: [core/src/tlmc/workspace.py:98-105](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L98-L105), [core/AGENTS.zh-CN.md:55-65](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L55-L65)

### 2. 证明生成 (Prover)
Prover 阶段由配置的 AI 角色执行，目标是生成符合竞赛要求的 Lean 4 证明文件（`Main.lean`）和说明报告（`report.tex`）。
- **软会话亲和性**：Worker 尽可能保持账号亲和性，但在账号限流或额度耗尽时会自动切换。
- **产物生成**：生成的产物暂存在工作区的 `submission/` 目录中。

Sources: [core/AGENTS.zh-CN.md:85-90](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L85-L90), [core/src/tlmc/workspace.py:115-120](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L115-L120)

### 3. 确定性校验 (Deterministic Checker)
在 AI 生成产物后，Worker 会执行一系列硬性自动化检查，确保提交内容的合规性：
| 检查项 | 描述 |
| :--- | :--- |
| **禁用词扫描 (`forbidden_tokens`)** | 剥离注释后检查证明中是否包含 `sorry`, `admit`, `native_decide`, `axiom`, `unsafe`, `implemented_by`, `extern`, `opaque`。 |
| **Lake Build (`lake_build`)** | 执行 `lake build` 确保 Lean 代码可编译且无错误。 |
| **Axioms Check (`axioms`)** | 运行 `#print axioms` 确保主定理仅依赖 `propext`, `Classical.choice`, `Quot.sound`。 |
| **LaTeX 编译 (`latex`)** | 执行 `latexmk -pdf` 验证 `report.pdf` 是否能成功生成。 |
| **目录布局与体积 (`layout`)** | 校验必需文件齐全，且排除 `.lake` 后单文件 `<= 20 MB`、总计 `<= 60 MB`。 |
| **辅助脚本校验 (`scripts`)** | 若存在可执行的 `submission/scripts/verify` 则运行并要求退出码为 `0`。 |

Sources: [core/README.zh-CN.md:110-115](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L110-L115), [dashboard-frontend/src/i18n/messages/zh.ts:315-320](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L315-L320)

### 4. 独立 AI 审阅 (Independent Reviewer)
审阅阶段通过另一个独立的 AI 模型对 Prover 的产物进行交叉验证。
- **审阅门禁 (Review Gates)**：包括总体通过、编译通过、语义一致、格式合规四项指标。
- **审阅模式**：
    - `layered_with_prior`：每轮使用全新会话，但提供上一轮的审阅意见。
    - `layered_fresh`：完全隔离的全新会话。
- **独立性保证**：审阅沙箱不包含 Prover 的记忆或会话记录，确保评审的客观性。

Sources: [core/AGENTS.zh-CN.md:70-78](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L70-L78), [dashboard-frontend/src/i18n/messages/zh.ts:320-330](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L320-L330)

## 状态转移与异常处理

Worker 状态机具备健壮的错误恢复机制，由 `resumer` 进程监控。

### 状态转移序列图

```mermaid
sequenceDiagram
    autonumber
    participant S as Scheduler
    participant W as Worker
    participant R as Resumer
    participant DB as PostgreSQL
    
    S->>+W: 启动任务 (初始状态 QUEUED)
    W->>DB: 初始化工作区，状态转入 PROVING
    
    rect rgb(200, 220, 240)
        Note over W: 证明、确定性校验与独立审阅循环
        W->>W: 执行 Prover Agent
        W->>W: 执行 Deterministic Checks & Independent Reviewer
    end
    
    alt 校验或独立审阅未通过 (且未超 max_rounds)
        W->>DB: 递增轮次并附带反馈回退至 PROVING (超限则 FAILED_BUDGET)
    else 校验与独立审阅均通过
        W->>DB: 更新状态为 READY_TO_SUBMIT
    end
    
    Note over W: 等待人工指令
    
    opt 进程崩溃
        W-xW: 异常退出
        R->>DB: 检测心跳超时
        R->>+W: 重新拉起任务
        W->>DB: 从最后保存点恢复
    end
    
    W-->>S: 任务结束
```
Sources: [core/AGENTS.zh-CN.md:35-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L35-L45), [terminal/src/tlmc_terminal/i18n/zh.py:140-145](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L140-L145)

## 运维控制命令

开发者可以通过 `tlmc` CLI 直接干预 Worker 状态机：

- `tlmc task show <id>`：查看当前任务状态、轮次及产物。
- `tlmc task start <id>`：手动启动或恢复一个任务。
- `tlmc task pin/unpin <id>`：将任务固定到特定 AI 配置档进行调试。
- `tlmc submit <id>`：在 `READY_TO_SUBMIT` 状态下批准提交。
- `tlmc problem reset <id>`：重置题目状态，允许 Worker 重新从头开始。

Sources: [core/AGENTS.zh-CN.md:45-53](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L45-L53), [terminal/src/tlmc_terminal/i18n/zh.py:115-125](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L115-L125)

## 总结
任务 Worker 状态机通过高度结构化的流水线，将不确定的 AI 生成过程转化为可校验、可审计的自动化流程。其核心价值在于通过多层校验（确定性检查 + 独立 AI 审阅 + 人工门禁）确保了最终提交给上游竞赛仓库的证明质量。

---

## 相关章节

- [确定性校验机制](./05-deterministic-checker.md)
