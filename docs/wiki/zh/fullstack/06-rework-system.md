---
title: "PR 拒稿检测与自动返工流水线"
outline: deep
---

# PR 拒稿检测与自动返工流水线

<details>
<summary>关联源码文件</summary>

- [`core/src/tlmc/rework/service.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/rework/service.py)
- [`core/src/tlmc/rework/policy.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/rework/policy.py)
- [`core/src/tlmc/hooks.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/hooks.py)

</details>

PR 拒稿检测与自动返工流水线是 TLMC AutoSolver 的核心闭环机制，旨在处理 AI 生成的证明在提交至 GitHub 上游仓库后被驳回（Rejection）的情况。该流水线通过监控 PR 状态、汇总评审意见、并自动触发新一轮的 `rework` 任务，实现了从“提交-遭拒-反馈-修正”的自动化循环。

该系统主要由后台常驻进程 `pr-tracker` 和 `pr-rework` 驱动，并配合前端控制面板进行策略管理。它确保了即使在初次尝试失败时，系统也能根据 GitHub 上的反馈（如 Changes Requested）进行自我修正，提高最终合并成功率。

Sources: [core/AGENTS.zh-CN.md:44-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L44-L45), [core/README.zh-CN.md:173-175](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L173-L175)

## 核心架构与进程布局

自动返工流水线依赖于多个后台服务的协同工作，这些服务通过 PostgreSQL 数据库和 Redis 协调状态。

### 关键组件

| 进程名称 | 职责描述 |
| :--- | :--- |
| **pr-tracker** | 轮询已提交 PR 的状态；当 PR 被合并或关闭时触发后续钩子。 |
| **pr-rework** | 核心逻辑进程。检测被拒 PR、汇总 GitHub 评审反馈、并根据策略发起返工任务。 |
| **pr-rework (内置 Spawner)** | 在并发槽位允许时直接创建返工 Task (`QUEUED`, `local_status=in_progress`) 并拉起 Worker 子进程（不经由 `scheduler` 二次领取）。 |
| **control** | 提供接口供前端（Dashboard/Terminal）修改返工上限和审批模式。 |

Sources: [core/AGENTS.zh-CN.md:44-48](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L44-L48), [core/README.zh-CN.md:173-175](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L173-L175)

### 返工触发流程图

下表展示了从 PR 提交到触发返工的逻辑流转：

```mermaid
graph TD
    A[PR 已提交] --> B{pr-tracker 监控}
    B -- 已合并 --> C["任务完成/归档"]
    B -- 被关闭/要求修改 --> D[pr-rework 检测]
    D --> F[汇总反馈并写入 rejections 表]
    F --> E{检查提交次数上限与并发槽位}
    E -- 未达上限 --> G["创建返工 Task (QUEUED, in_progress)"]
    G --> H["pr-rework 直接派生 Worker"]
    E -- 已达上限 --> I[标记为 resubmit_exhausted]
```

Sources: [core/AGENTS.zh-CN.md:44-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L44-L50), [dashboard-frontend/src/i18n/messages/zh.ts:1075-1085](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L1075-L1085)

## 拒稿检测策略 (Rejection Detection)

系统支持多种拒稿检测方式，用户可以通过配置文件或前端界面进行调整。

### 检测模式
根据前端配置项，`rework.detect` 字段定义了何种情况被视为“拒稿”：
- **closed**: 仅当 PR 被直接关闭且未合并时触发。
- **changes_requested**: 当 GitHub 评审者给出“Request Changes”评价时触发。
- **both**: 以上两种情况均会触发返工流程。

Sources: [dashboard-frontend/src/features/rework/ReworkPage.tsx:49-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/rework/ReworkPage.tsx#L49-L50), [terminal/src/tlmc_terminal/i18n/zh.py:377-378](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L377-L378)

### 重新提交策略 (Resubmit Strategy)
当确定需要返工时，系统提供以下 `rework.resubmit_strategy` 策略：
- **new_pr**: 开启全新的分支并提交新的 PR。
- **update_or_new**: 尝试在原分支更新，若不可行则开新 PR。
- **reopen**: 尝试重新开启已关闭的 PR。

Sources: [dashboard-frontend/src/features/rework/ReworkPage.tsx:51](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/rework/ReworkPage.tsx#L51), [dashboard-frontend/src/i18n/messages/zh.ts:405-406](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L405-L406)

## 数据模型与状态流转

返工流水线涉及对 `Problem` 和 `Submission` 状态的精确控制。

### 题目本地状态 (Local Status)
在返工过程中，题目会经历以下状态变化：
- **submitted**: PR 已提交，正在等待上游审核或返工检测。
- **resubmit_exhausted**: 达到最大返工提交次数上限，不再自动创建返工任务。
- **in_progress**: `pr-rework` 已创建返工任务并拉起 Worker 执行修正（若运维手动执行 `tlmc problem reset` 则回到 `available`）。

Sources: [dashboard-frontend/src/i18n/messages/zh.ts:1075-1085](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L1075-L1085), [core/AGENTS.zh-CN.md:79-80](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L79-L80)

### 序列图：返工任务激活

```mermaid
sequenceDiagram
    participant GH as GitHub API
    participant T as pr-tracker
    participant R as pr-rework
    participant DB as PostgreSQL
    participant W as Worker 进程

    autonumber
    GH->>T: PR 状态更新 (Closed / Changes Requested)
    T->>DB: 更新 Submission 状态
    R->>DB: 扫描尚未生成 Rejection 的最新 Submission
    DB-->>R: 返回候选 Submission
    R->>GH: 拉取 PR 评审与评论并汇总诊断
    R->>DB: 写入 rejections 记录 (pending / reason_unknown)
    alt 未达提交上限且有空闲并发槽位
        R->>DB: create_rework_task (Task=QUEUED, Problem=in_progress, Rejection=reworking)
        R->>W: spawner.spawn_worker(task_id)
    else 达到提交上限
        R->>DB: 设置 Problem=resubmit_exhausted, Rejection=exhausted
    end
```

Sources: [core/AGENTS.zh-CN.md:44-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L44-L50), [dashboard-frontend/src/features/rework/ReworkPage.tsx:1-73](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/rework/ReworkPage.tsx#L1-L73), [dashboard-frontend/src/i18n/messages/zh.ts:381-400](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L381-L400)

## 配置与运维控制

用户可以通过 `config.json` 或 UI 界面对返工行为进行微调。

### 全局配置参数

| 配置项 (Path) | 类型 | 说明 |
| :--- | :--- | :--- |
| `rework.mode` | `string \| null` | 返工提交审批模式，可选 `"manual"`、`"auto"` 或 `null`（默认跟随 `submit.mode`）。 |
| `rework.max_submissions_per_problem` | int | 单个题目允许的最大返工提交次数。 |
| `rework.poll_minutes` | int | 返工轮询进程的检查间隔（分钟）。 |
| `rework.detect` | string | 拒稿检测触发条件。 |

Sources: [dashboard-frontend/src/features/rework/ReworkPage.tsx:21-26](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/rework/ReworkPage.tsx#L21-L26), [terminal/src/tlmc_terminal/i18n/zh.py:376-381](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L376-L381)

### 运维操作命令
通过 `tlmc` CLI 可以手动干预返工流程：
- `tlmc rework status`: 查看当前返工队列状态。
- `tlmc rework unlock <problem_id>`: 手动解锁已达到上限的题目，允许继续返工。
- `tlmc problem reset <id>`: 强制重置题目状态至 `available`。

Sources: [core/AGENTS.zh-CN.md:60-63](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L60-L63), [dashboard-frontend/src/i18n/messages/zh.ts:145-150](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L145-L150)

## 总结

PR 拒稿检测与自动返工流水线通过 `pr-tracker` 和 `pr-rework` 进程，将 GitHub 的外部反馈闭环引入 AI 证明生成流程。它不仅支持灵活的检测和提交策略，还通过严格的次数限制（`max_submissions`）和人工审批模式（`rework.mode`）确保了自动化过程的安全可控。该系统是 TLMC 项目实现高成功率证明提交的关键保障。

Sources: [core/AGENTS.zh-CN.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L1-L10), [core/README.zh-CN.md:173-180](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L173-L180)

---

## 相关章节

- [任务 Worker 状态机](./03-state-machine-worker.md)
