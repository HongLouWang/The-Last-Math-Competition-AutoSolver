---
title: "确定性校验机制"
outline: deep
---

# 确定性校验机制

<details>
<summary>关联源码文件</summary>

- [`core/src/tlmc/checker.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/checker.py)
- [`core/src/tlmc/lean_template.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/lean_template.py)

</details>

确定性校验机制（Deterministic Checker）是 TLMC AutoSolver 流水线中的核心质量门禁系统。它位于 Prover（证明生成器）之后、独立 AI 评审（Reviewer）之前，旨在通过本地工具链进行硬性规则检查，拦截低级错误或违规行为。

该机制的主要目的是在不消耗昂贵的 AI 评审模型额度的情况下，直接拦截如编译失败、使用禁用词（如 `sorry`）、公理违规或 LaTeX 编译错误等问题。只有通过了确定性校验的任务才会进入后续的 AI 评审阶段。

Sources: [core/README.zh-CN.md:37-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L37-L55), [core/README.md:1-29](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L1-L29)

## 校验工作流与架构

确定性校验作为一个独立的节点运行在每道猜想的任务 Worker 状态机中。它接收 Prover 生成的产物，并执行一系列预定义的自动化检查。

### 校验流程图

```mermaid
graph TD
    A[Prover 产物生成] --> B{确定性校验}
    B --> C[1. 禁用词扫描]
    C --> D[2. Lean 项目构建]
    D --> E[3. 公理检查]
    E --> F[4. LaTeX 编译]
    F --> G[5. 目录布局与体积检查]
    G --> G2["6. 可选 scripts/verify 执行"]
    G2 --> H{"全部 6 项通过?"}
    H -- 否 --> I[打回 Prover 修复]
    H -- 是 --> J[进入独立 AI 评审]
```

Sources: [core/README.zh-CN.md:37-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L37-L55), [core/AGENTS.zh-CN.md:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L1-L20)

## 核心校验项

确定性校验涵盖了从代码语法到合规性的多个维度，确保提交的证明在技术上是完整且符合比赛规则的。

### 1. 禁用词与安全扫描
系统会扫描 Lean 源代码，严禁出现任何逃避证明的关键字或不安全的操作。
*   **严禁词汇：** `sorry`, `admit`, `native_decide`
*   **严禁指令：** `axiom`, `unsafe`, `implemented_by`, `extern`, `opaque`

Sources: [core/templates/AGENTS.task.md:1-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.task.md#L1-L25), [core/templates/AGENTS.review.md:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L1-L20)

### 2. Lean 4 构建校验
在 `submission/lean` 目录下执行 `lake build`。
*   必须能够成功编译，且不允许运行 `lake update`。
*   Mathlib 环境预置，确保构建环境的确定性。

Sources: [core/templates/AGENTS.task.md:1-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.task.md#L1-L25), [core/templates/AGENTS.review.md:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L1-L20)

### 3. 公理检查 (Axiom Check)
对主定理运行 `#print axioms`。
*   **允许的公理：** 仅限 `propext`, `Classical.choice`, `Quot.sound`。
*   任何额外的自定义公理都会导致校验失败。

Sources: [core/templates/AGENTS.task.md:1-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.task.md#L1-L25), [core/templates/AGENTS.review.md:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L1-L20)

### 4. LaTeX 报告编译 (`latex`)
检查 `submission/report.tex` 是否可编译。
*   必须使用 `latexmk -pdf -interaction=nonstopmode -halt-on-error` 成功编译生成 `submission/report.pdf`。
*   英文行文质量、作者署名与数学语义一致性由后续独立 AI Reviewer 审查。

### 5. 目录布局与体积校验 (`layout`)
调用 `check_layout` 检查 `submission/` 目录必需文件与大小上限：
*   必须包含 `report.tex`、`report.pdf`、`README.md`、`lean/lean-toolchain`、`lean/Main.lean` 及 `lean/lakefile.toml`（或 `lakefile.lean`）。
*   排除 `.lake` 后，单文件大小不超过 `20 MB`，总大小不超过 `60 MB`。

### 6. 辅助验证脚本 (`scripts`)
*   若 `submission/scripts/verify` 存在且具备可执行权限，则在 `submission/` 下运行（超时 `1800s`），要求退出码为 `0`。

Sources: [core/templates/AGENTS.task.md:1-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.task.md#L1-L25), [core/templates/AGENTS.review.md:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L1-L20)

## 校验结果数据结构

校验结果以结构化的 JSON 形式记录，并反馈给 Agent 或展示在 Dashboard 中。

| 字段名 | 类型 | 描述 |
| :--- | :--- | :--- |
| `ok` | Boolean | 整体校验是否通过 |
| `items` | Array | 具体检查项的列表（如 `lake_build`） |
| `name` | String | 检查项名称 |
| `detail` | String | 失败时的详细错误信息或日志 |

Sources: [dashboard-frontend/src/styles/tokens.test.ts:47-65](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/styles/tokens.test.ts#L47-L65), [dashboard-frontend/src/i18n/messages/zh.ts:309-325](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L309-L325)

## 确定性门禁的意义

确定性校验不仅是质量保证手段，更是成本控制策略：
1.  **零成本拦截：** 在本地环境拦截 `sorry` 等错误，不消耗推理 Token。
2.  **物理隔离：** 校验在任务工作区（`var/runs/<problem>/<task>/`）执行，确保环境独立。
3.  **快速反馈：** 相比于 AI 评审，确定性校验能提供秒级的失败反馈，加速 Agent 的迭代修复。

Sources: [core/README.zh-CN.md:100-113](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L100-L113), [core/AGENTS.zh-CN.md:45-68](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L45-L68)

## 总结

确定性校验机制是 TLMC 项目实现“自动化证明”与“确定性校验”目标的技术基石。通过强制执行 Lean 4 编译规则、公理白名单和 LaTeX 编译检查，它确保了所有进入评审阶段的产物都具备基本的技术正确性，从而极大地提高了整个流水线的运行效率和可信度。

---

## 相关章节

- [任务 Worker 状态机](./03-state-machine-worker.md)
