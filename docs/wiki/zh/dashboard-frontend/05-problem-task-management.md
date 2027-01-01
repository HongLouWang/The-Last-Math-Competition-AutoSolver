---
title: "题目与任务监控"
outline: deep
---

# 题目与任务监控

<details>
<summary>关联源码文件</summary>

- [`src/features/tasks/TaskDetailPage.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskDetailPage.tsx)
- [`src/features/tasks/AgentTracePane.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/AgentTracePane.tsx)
- [`src/features/problems/ProblemsPage.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/problems/ProblemsPage.tsx)
- [`src/features/overview/LifecycleFunnelBar.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/overview/LifecycleFunnelBar.tsx)

</details>

题目与任务监控模块是 TLMC AutoSolver Dashboard 的核心功能，旨在为用户提供对数学命题（Problems）及其求解任务（Tasks）生命周期的全方位可视化管理。该模块涵盖了从题目同步、分诊评分、任务调度到最终 PR 提交的完整流程。

通过该监控体系，开发者和运维人员可以实时追踪 Agent 的运行轨迹、检查确定性矩阵结果、审阅 AI 结论，并对异常任务进行干预（如固定账号、恢复任务或重置题目）。

## 题目监控体系

题目监控主要负责展示命题的状态、难度估计及分诊诊断信息。

### 题目生命周期与状态
题目在系统中经历多个状态流转，包括本地状态（Local Status）和上游状态（Upstream Status）。

```mermaid
graph TD
    A[已同步题目] --> B{分诊 Triage}
    B -- 评分低 --> C["可能为假/定义模糊"]
    B -- 评分高 --> D[待领取 Available]
    D --> E[任务执行中]
    E -- 成功 --> F[已证明 Proved]
    E -- 失败/不可证 --> G[不可证 Unprovable]
    F --> H[提交 PR]
```

Sources: [src/i18n/messages/zh.ts:233-264](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L233-L264), [README.zh-CN.md:51-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L51-L60)

### 题目详情与分诊诊断
题目详情页提供了数学公式的渲染（KaTeX）以及深度的分诊信息。

| 字段 | 描述 | 来源文件 |
| :--- | :--- | :--- |
| 分诊评分 (Triage Score) | 对题目可证明性的初步评估得分 | [src/i18n/messages/zh.ts:245](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L245) |
| 难度估计 | AI 对题目难度的量化预测 | [src/i18n/messages/zh.ts:246](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L246) |
| 不可证报告 | 详细记录题目为何被判定为无法证明的原因 | [src/features/problems/ProblemDetailPage.tsx:178](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/problems/ProblemDetailPage.tsx#L178) |
| 外部 PR 提示 | 监控上游仓库中其他贡献者是否已开启相关 PR | [src/i18n/messages/zh.ts:251](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L251) |

Sources: [src/features/problems/ProblemDetailPage.tsx:147-181](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/problems/ProblemDetailPage.tsx#L147-L181), [src/i18n/messages/zh.ts:233-264](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L233-L264)

## 任务监控与执行轨迹

任务（Task）是题目求解的具体执行单元。监控模块提供了对任务轮次、Agent 轨迹和产物的深度检视。

### 任务执行流程监控
每个任务由多个轮次（Rounds）组成，每轮包含证明生成、确定性检查和 AI 审阅。

```mermaid
sequenceDiagram
    participant S as Scheduler
    participant A as Agent (Prover)
    participant C as Checker
    participant R as Reviewer
    participant U as UI (Dashboard)

    S->>+A: 启动求解任务
    A->>A: 生成证明 (Main.lean)
    A->>+C: 触发确定性检查
    C-->>A: 返回检查矩阵 (6项)
    deactivate A
    A->>+R: 提交 AI 独立审阅
    R-->>A: 返回审阅结论与评分
    A-->>S: 轮次结束
    S->>U: 更新任务状态与轨迹数据
    U->>U: 渲染 Pipeline 视图
```

Sources: [src/features/tasks/TaskDetailPage.tsx:1-57](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskDetailPage.tsx#L1-L57), [src/features/tasks/TasksFeature.test.tsx:1-62](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TasksFeature.test.tsx#L1-L62)

### 确定性检查矩阵
系统对 Agent 生成的产物进行 6 项严格的确定性校验（`ChecksMatrix.tsx`），全部通过后才会进入独立 AI 审阅（`ReviewVerdictPane.tsx` 负责 `semantic_match` 语义一致性判定）：

| 检查项 | 说明 |
| :--- | :--- |
| `forbidden_tokens`（禁用词检查） | 检查是否存在 `sorry`、`admit`、`native_decide`、自定义 `axiom`、`unsafe` 等禁用项 |
| `lake_build`（Lean 编译检查） | Lean 4 代码是否能在标准环境中通过 `lake build` 编译 |
| `axioms`（公理检查） | 通过 `#print axioms` 核实证明未引入额外非标公理 |
| `latex`（LaTeX 编译检查） | `latexmk` 是否成功编译生成无报错的 `report.pdf` |
| `layout`（目录布局检查） | `submission/` 目录文件结构与命名是否符合上游竞赛规范 |
| `scripts`（脚本合规检查） | 确保提交目录未混入违规辅助脚本或不允许的可执行文件 |

Sources: [src/i18n/messages/zh.ts:315-325](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L315-L325), [src/features/tasks/TasksFeature.test.tsx:76-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TasksFeature.test.tsx#L76-L100)

## 任务干预与运维操作

监控模块不仅提供查看功能，还允许用户在必要时进行手动干预。

### 任务恢复与重置
*   **恢复任务 (Resume):** 当任务因环境问题崩溃或被手动暂停时，可以从已保存的阶段继续执行。
*   **重置题目 (Reset):** 将题目状态重置为 `available`，允许调度器重新分配。
*   **解锁重做 (Unlock Rework):** 提高题目的尝试上限，允许在达到默认失败次数后继续尝试。

Sources: [src/i18n/messages/zh.ts:335-345](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L335-L345), [src/features/problems/ProblemDetailPage.tsx:165-175](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/problems/ProblemDetailPage.tsx#L165-L175)

### 调试与固定 (Pinning)
为了排查特定模型或账号的问题，运维人员可以使用“固定”功能。

```mermaid
graph TD
    A[暂停的任务] --> B{固定操作 Pin}
    B --> C[指定 Profile]
    B --> D[指定特定账号]
    C & D --> E[任务恢复执行]
    E --> F[强制使用选定资源]
    F --> G[解除固定 Unpin]
```

Sources: [src/i18n/messages/zh.ts:945-955](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L945-L955), [README.zh-CN.md:65-70](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L65-L70)

## 技术实现细节

### 数据获取与轮询
任务详情页使用 `useResource` 钩子进行数据获取，并配置了 15 秒的自动轮询机制，以保证轨迹数据的实时性。

```typescript
// src/features/tasks/TaskDetailPage.tsx
const { data, error, initialLoading, isRefreshing, reload } = useResource<TaskDetailPayload>(`tasks/${id}`, {
  pollMs: 15_000,
});
```
Sources: [src/features/tasks/TaskDetailPage.tsx:48-51](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskDetailPage.tsx#L48-L51)

### 筛选与联动
系统支持通过 URL Hash 同步筛选条件，如题目 ID、任务状态等，方便在不同页面间跳转时保持上下文。

Sources: [src/features/stage1/FiltersAndLinks.test.tsx:30-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/stage1/FiltersAndLinks.test.tsx#L30-L50)

## 总结
题目与任务监控模块通过结构化的 Pipeline 视图、详尽的 Agent 轨迹记录以及灵活的运维干预手段，构建了 TLMC AutoSolver 的核心管理闭环。它不仅提高了命题求解的透明度，也为复杂数学证明任务的自动化执行提供了可靠的监控保障。

---

## 相关章节

- [AI 模型路由与配置](./06-ai-routing-config.md)
