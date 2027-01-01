---
title: "确定性校验机制"
outline: deep
---

# 确定性校验机制

<details>
<summary>关联源码文件</summary>

- [`src/tlmc/checker.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/checker.py)
- [`src/tlmc/lean_template.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/lean_template.py)

</details>

确定性校验机制（Deterministic Checker）是 `tlmc` 自动化流水线中的核心技术门禁。其主要目的是在调用昂贵的 AI 评审模型（Reviewer）之前，通过本地工具链对 Prover 生成的证明进行自动化、确定性的质量检查。该机制能够有效拦截包含非法关键字、无法编译或违反公理约束的提交，从而节省推理额度并提高整体成功率。

该机制作为 Prover 任务完成后的第一道防线，确保只有在技术上“合法”的证明才会进入独立评审阶段。如果校验失败，系统会自动将失败反馈（如编译错误日志）发送回 Prover，触发下一轮修复。

Sources: [README.zh-CN.md:24-34](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L24-L34), [AGENTS.zh-CN.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L1-L10), [src/tlmc/worker.py:486-492](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py#L486-L492)

## 核心工作流

确定性校验位于 Prover 状态机与 Reviewer 状态机之间。Worker 进程在接收到 Prover 提交的 `result.json` 后，会立即触发该校验逻辑。

```mermaid
graph TD
    A[Prover 完成任务] --> B{确定性校验}
    B -- 失败 (Fail) --> C[发送反馈至 Prover]
    C --> A
    B -- 通过 (Pass) --> D[进入独立评审阶段]
    D --> E{Reviewer 审批}
    E -- 拒绝 --> C
    E -- 批准 --> F[READY_TO_SUBMIT]
```

Sources: [README.zh-CN.md:37-113](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L37-L113), [src/tlmc/worker.py:486-492](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py#L486-L492)

## 校验项目清单

确定性校验涵盖了从代码扫描到环境编译的多个维度，共产生 **6** 个独立的 `CheckItem`：

### 1. 禁用词扫描 (Forbidden Token Scan)
系统会扫描 Lean 源代码，严禁出现任何逃避证明义务或引入不安全代码的关键字。

| 禁用词 | 描述 |
| :--- | :--- |
| `sorry`, `admit` | 严禁未完成的证明占位符 |
| `native_decide` | 禁止使用原生判定（可能引入非确定性） |
| `axiom` | 禁止自定义公理（除系统允许的三个公理外） |
| `unsafe` | 禁止不安全代码块 |
| `implemented_by`, `extern` | 禁止外部函数调用 |
| `opaque` | 禁止不透明定义（影响证明展开） |

Sources: [templates/AGENTS.task.md:14-17](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.task.md#L14-L17), [src/tlmc/demo.py:191-193](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L191-L193)

### 2. Lean 项目构建 (`lake build`)
校验器会进入 `submission/lean` 目录执行构建命令。此步骤确保所有的 Lean 证明在数学上是自洽的，且依赖关系正确。系统要求 Mathlib 必须是预构建的，不允许在校验期间运行 `lake update`。

Sources: [templates/AGENTS.review.md:10-12](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L10-L12), [src/tlmc/demo.py:198-200](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L198-L200)

### 3. 公理合规性检查 (`#print axioms`)
在主定理上运行 `#print axioms` 命令，严格限制证明过程中使用的公理。仅允许以下三个标准公理：
- `propext`
- `Classical.choice`
- `Quot.sound`

Sources: [templates/AGENTS.task.md:17-19](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.task.md#L17-L19), [templates/AGENTS.review.md:12-14](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L12-L14)

### 4. LaTeX 报告编译
Prover 必须提交 `report.tex` 报告。校验器使用 `latexmk -pdf` 进行编译，确保生成的 `report.pdf` 格式正确且能够清晰解释 Lean 证明的逻辑。

Sources: [templates/AGENTS.task.md:20-22](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.task.md#L20-L22), [src/tlmc/demo.py:196-197](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L196-L197)

### 5. 目录布局与体积校验 (`layout`)
调用 `check_layout` 校验 `submission/` 下必须存在 `report.tex`、`report.pdf`、`README.md`、`lean/lean-toolchain`、`lean/Main.lean` 以及 `lean/lakefile.toml`（或 `lakefile.lean`），且排除 `.lake` 后单文件不超过 `20 MB`、总大小不超过 `60 MB`。

### 6. 辅助验证脚本执行 (`scripts`)
若 `submission/scripts/verify` 存在且具备可执行权限，校验器会在 `submission/` 下运行该脚本（超时 `1800s`），要求退出码为 `0`。

Sources: [templates/AGENTS.task.md:12-26](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.task.md#L12-L26), [src/tlmc/demo.py:202-203](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L202-L203)

## 校验逻辑实现

在 `src/tlmc/worker.py` 中，`_check` 方法负责调用具体的校验器并处理结果。

```mermaid
sequenceDiagram
    participant W as Worker
    participant C as Checker
    participant DB as PostgreSQL
    
    W->>+C: 调用校验器 (workspace, main_theorem)
    C->>C: 执行禁用词扫描 (forbidden_tokens)
    C->>C: 运行 lake build (lake_build)
    C->>C: 检查公理输出 (axioms)
    C->>C: 编译 LaTeX (latex)
    C->>C: 校验目录布局与体积上限 (layout)
    C->>C: 执行可选 scripts/verify (scripts)
    C-->>W: 返回 CheckResult (ok, items, feedback)
    
    W->>DB: 记录校验结果至 tlmc.rounds
    
    alt 校验通过
        W->>W: 状态转移至 REVIEWING
    else 校验失败
        W->>W: 状态转移至 PROVING (附带反馈)
    end
```

Sources: [src/tlmc/worker.py:486-492](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/worker.py#L486-L492), [src/tlmc/demo.py:188-205](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L188-L205)

## 校验模式配置

系统支持通过 `config.json` 中的 `review.mode` 调整校验与评审的协作模式：

| 模式 | 确定性校验行为 | 说明 |
| :--- | :--- | :--- |
| `layered_with_prior` | 启用 | 默认模式。校验通过后进入评审，评审会参考前一轮意见。 |
| `layered_fresh` | 启用 | 校验通过后进入评审，评审不参考前一轮意见。 |
| `gemini_only` | 禁用 | 跳过本地确定性校验，直接由 AI 模型进行评审。 |

Sources: [AGENTS.zh-CN.md:58-63](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L58-L63)

## 总结

确定性校验机制是 `tlmc` 实现高效自动证明的关键。它通过强制执行 Lean 4 和 LaTeX 的严苛标准，将大部分低级错误（如语法错误、遗漏证明步骤、非法公理）拦截在本地环境。这不仅保证了提交给上游竞赛仓库的证明质量，也为后续的 AI 独立评审提供了可靠的技术基础。

Sources: [README.zh-CN.md:44-48](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L44-L48), [AGENTS.zh-CN.md:1-5](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L1-L5)

---

## 相关章节

- [任务状态机 (Worker Pipeline)](./04-worker-state-machine.md)
