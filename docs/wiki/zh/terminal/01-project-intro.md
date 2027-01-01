---
title: "项目简介"
outline: deep
---

# 项目简介

<details>
<summary>关联源码文件</summary>

- [`README.md`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md)
- [`README.zh-CN.md`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md)

</details>

**The-Last-Math-Competition-AutoSolver-Terminal**（简称 tlmc-terminal）是一个基于 Python 开发的跨平台终端用户界面（TUI）客户端。该项目使用 **Rich** 和 **Textual** 库构建，旨在为 [TLMC AutoSolver](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver) 提供一个功能完备的命令行交互界面。它实现了与 Web 端仪表盘完全一致的功能，支持自动化数学竞赛解题流水线的监控、管理与配置。

Sources: [README.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L10), [README.zh-CN.md:1-5](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L1-L5)

## 核心功能与特性

项目通过 TUI 提供了从题目同步、任务调度到 PR 提交的全生命周期管理功能。

### 1. 终端交互体验
*   **多语言支持**：内置中英文双语切换功能。
*   **主题定制**：支持深色、浅色及跟随系统的主题模式。
*   **响应式布局**：根据终端宽度（>=120, 90–119, <90 列）自动调整三级布局。
*   **快捷键驱动**：通过快捷键 `1-9`、`0`、`s`（统计）和 `g`（GitHub 池）快速跳转全部 12 个功能模块。

Sources: [README.md:25-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L25-L30), [src/tlmc_terminal/i18n/zh.py:476-512](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L476-L512), [src/tlmc_terminal/i18n/en.py:462-484](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L462-L484)

### 2. 安全与凭据管理
*   **原生凭据存储**：利用系统级 Keyring（macOS Keychain, Windows Credential Manager, Linux SecretService）安全存储 Access Key，避免明文存储。
*   **TLS 安全**：支持自签名证书的 SHA-256 指纹固定（TOFU）和自定义 CA 证书包。
*   **会话管理**：支持多服务器配置切换及会话吊销。

Sources: [README.md:12-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L12-L20), [src/tlmc_terminal/i18n/zh.py:52-85](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L52-L85)

## 系统架构与模块

### 业务逻辑流程

tlmc-terminal 作为客户端，通过 79 个 HTTP 接口（70 个 `/api/v1/*` Facade 路由 + 9 个鉴权/审计/PDF/健康检查路由）与后端通信，涵盖了从题目获取到最终证明提交的完整流程。

```mermaid
graph TD
    A["用户登录/认证"] --> B[服务器健康检查]
    B --> C[题目与分诊管理]
    C --> D[任务调度与监控]
    D --> E[AI 证明生成轨迹]
    E --> F["人工审批/自动提交"]
    F --> G[GitHub PR 跟踪]
    G --> H[统计与审计]
```

Sources: [README.md:22-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L22-L30), [src/tlmc_terminal/i18n/zh.py:92-153](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L92-L153)

### 核心功能模块划分

| 模块名称 | 快捷键 | 功能描述 |
| :--- | :--- | :--- |
| **总览 (Overview)** | `1` | 显示 KPI 指标、生命周期漏斗、活跃任务及配额用量。 |
| **题库 (Problems)** | `2` | 题目搜索、分诊评分查看、本地与上游状态同步。 |
| **任务 (Tasks)** | `3` | 任务流水线监控、产物浏览（PDF/Lean 代码）、Agent 轨迹回溯。 |
| **PR 提交 (PRs)** | `4` | 跟踪拉取请求状态、处理拒稿、分支管理。 |
| **AI 与路由** | `7` | 管理供应商、模型计费、账号池及 Agent 配置集 (Profiles)。 |
| **GitHub 池** | `g` | 管理用于同步和提交的加密 PAT 凭据。 |
| **配置中心** | `0` | 并发控制、审稿策略、沙箱隔离等系统级参数调节。 |

Sources: [README.md:22-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L22-L30), [src/tlmc_terminal/i18n/zh.py:476-482](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L476-L482), [src/tlmc_terminal/i18n/en.py:462-475](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L462-L475)

## 数据流与交互序列

以下展示了用户在终端中处理一个数学题目证明任务的典型交互序列：

```mermaid
sequenceDiagram
    participant U as 用户 (User)
    participant T as TUI 客户端
    participant S as 后端服务器
    participant G as GitHub

    autonumber
    U->>+T: 按 '2' 进入题库并选择题目
    T->>+S: GET /api/v1/problems/{id}
    S-->>T: 返回题目详情与分诊分
    deactivate T
    U->>T: 恢复暂停或崩溃任务
    T->>+S: POST /api/v1/tasks/{id}/resume
    Note over S: 委托 AutoSolver 恢复任务执行
    S-->>T: 任务状态更新 (Running)
    U->>T: 查看 Agent 轨迹
    T->>+S: GET /api/v1/ctx/runs?task_id={id}
    S-->>T: 返回运行列表与步骤明细
    U->>T: 审批并提交 PR
    T->>+S: POST /api/v1/submissions/{task_id}/approve
    S->>+G: AutoSolver 创建上游 Pull Request
    G-->>S: PR 链接
    deactivate S
    S-->>T: 提交成功响应
```

Sources: [src/tlmc_terminal/i18n/zh.py:136-200](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L136-L200), [src/tlmc_terminal/i18n/zh.py:355-421](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L355-L421), [tests/test_i18n_and_utils.py:60-80](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/tests/test_i18n_and_utils.py#L60-L80)

## 关键技术实现

### 1. 国际化 (i18n) 实现
系统通过 `Translator` 类加载 `zh.py` 和 `en.py` 中的字典。每个键值对对应 UI 中的一个标签或提示信息。

```python
# src/tlmc_terminal/i18n/zh.py 示例
"stats.usage": "用量：总 token {total}（输入 {input} / 输出 {output}）· 费用 ${cost} · 运行 {runs} · LLM 调用 {llm} · 工具调用 {tools}",
"taskDetail.approveConfirmDesc": "确认以 {mode} 模式审批提交题目 {problemId}（任务 {taskShort}，第 #{round} 轮）？",
```
Sources: [src/tlmc_terminal/i18n/zh.py:143](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L143), [src/tlmc_terminal/i18n/zh.py:612](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L612), [tests/test_tui_stage4_lean_and_i18n.py:96-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/tests/test_tui_stage4_lean_and_i18n.py#L96-L100)

### 2. 统计与监控指标
系统实时计算并展示多维度的运行数据，包括模型成功率、Token 消耗和费用。

| 统计维度 | 包含指标 |
| :--- | :--- |
| **命题结果** | 证明、证否、无法证明、进行中 |
| **评审统计** | 轮次通过率、Task 通过率、平均接受轮次 |
| **用量统计** | 输入/输出 Token、缓存命中率、LLM/工具调用次数 |
| **费用统计** | 每日/每周预算消耗、按模型/Agent 的成功率 |

Sources: [src/tlmc_terminal/i18n/zh.py:590-631](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L590-L631), [src/tlmc_terminal/i18n/en.py:589-625](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L589-L625)

## 总结

tlmc-terminal 为 TLMC 竞赛提供了一个高效、安全且专业化的生产力工具。它通过 TUI 架构解决了 Web 端在弱网或远程 SSH 环境下的局限性，同时利用 Python 的 Rich 生态提供了精美的可视化反馈（如 Braille 趋势图、Unicode 漏斗图等），是 AutoSolver 生态系统中的重要组成部分。

Sources: [README.md:1-5](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L5), [tests/test_i18n_and_utils.py:50-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/tests/test_i18n_and_utils.py#L50-L55)

---

## 相关章节

- [系统架构设计](./02-system-architecture.md)
