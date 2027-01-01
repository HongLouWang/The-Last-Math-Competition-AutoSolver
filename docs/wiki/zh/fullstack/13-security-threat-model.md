---
title: "威胁模型与安全边界"
outline: deep
---

# 威胁模型与安全边界

<details>
<summary>关联源码文件</summary>

- [`core/src/tlmc/isolation.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/isolation.py)
- [`core/src/tlmc/accounts/sandbox.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/accounts/sandbox.py)

</details>

TLMC AutoSolver 作为一个自动化证明流水线，其核心设计目标是在利用大语言模型（LLM）的推理能力的同时，防止恶意或意外的提示词注入、资源滥用以及对竞赛规则的违反。本页面详细介绍了系统的安全架构、物理隔离机制以及针对敏感配置的保护措施。

系统的安全边界主要由**沙箱隔离**、**确定性校验门禁**、**独立评审机制**以及**受保护配置审计**四部分组成。

Sources: [core/README.zh-CN.md:1-27](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L1-L27), [docs/threat-model.zh-CN.md](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/docs/threat-model.zh-CN.md)

## 核心安全架构与数据流

TLMC 采用多层防御架构，确保 Agent 在受限的环境中运行，且其产物在提交至上游仓库前必须通过多重自动化与人工审计。

```mermaid
graph TD
    A[Upstream Mirror] --> B[Scheduler]
    B --> C[Worker State Machine]
    subgraph Sandbox [隔离沙箱]
        C --> D[Prover Agent]
        D --> E[Deterministic Checker]
    end
    E -- 拦截非法公理/sorry --> D
    E -- 通过校验 --> F[Independent Reviewer]
    F -- 独立物理环境 --> G{Manual Approval}
    G -- tlmc submit --> H[Upstream PR]
```

Sources: [core/README.zh-CN.md:37-113](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L37-L113), [core/AGENTS.zh-CN.md:1-68](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L1-L68)

## 物理与逻辑隔离机制

为了防止 Prover Agent 访问敏感信息或在不同任务间产生信息泄露，系统实施了严格的隔离策略。

### 1. 工作区隔离
每个任务（Task）拥有独立的物理目录。`workspace.py` 负责创建这些隔离环境，确保 Agent 只能看到当前命题相关的上下文。

*   **任务工作区**：`var/runs/<problem>/<task>/`
*   **评审沙箱**：`var/reviews/<task>/round-<n>/`。该目录物理剥离了 Prover 的记忆、会话记录和 `tlmc ctx`。
*   **账号沙箱**：对于 `cli_oauth` 账号，系统在 `var/accounts/` 下创建权限为 `0700` 的独立 Home 目录。

Sources: [core/src/tlmc/workspace.py:75-124](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L75-L124), [core/AGENTS.zh-CN.md:45-95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L45-L95)

### 2. 网络与文件系统隔离
系统支持通过配置启用更高级别的隔离：
*   **文件系统隔离**：限制 Agent 对宿主机文件系统的访问。
*   **网络过滤隔离 (`LocalFilterProxy`)**：在允许 Agent 正常访问外部 LLM API 的前提下，通过本地 HTTP/HTTPS 过滤代理拦截对受禁 URL 与代码仓库的请求。
*   **屏蔽 URL 列表 (`blocked_urls`)**：默认显式拦截竞赛上游仓库 `github.com/RSI-Labs/The-Last-Math-Competition` 与本求解器仓库地址，防止 Agent 检索上游解答或系统源码。

Sources: [dashboard-frontend/src/i18n/messages/zh.ts:458-551](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L458-L551), [dashboard-frontend/src/features/config/ConfigFullCoverage.test.tsx:179-227](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/config/ConfigFullCoverage.test.tsx#L179-L227)

## 确定性校验门禁 (Deterministic Checker)

在消耗昂贵的 AI 评审额度前，系统会执行一系列确定性检查，拦截违反竞赛规则的行为。

| 检查项 | 描述 | 拦截目标 |
| :--- | :--- | :--- |
| **禁用词扫描 (`forbidden_tokens`)** | 剥离注释后扫描 Lean 源码非法关键字 | `sorry`, `admit`, `native_decide`, `axiom`, `unsafe`, `implemented_by`, `extern`, `opaque` |
| **构建校验 (`lake_build`)** | 在 `submission/lean` 下编译验证 | `lake build` 编译失败或超时 |
| **公理检查 (`axioms`)** | 运行 `#print axioms` 验证主定理依赖公理 | 除 `propext`, `Classical.choice`, `Quot.sound` 外的任何公理 |
| **LaTeX 编译 (`latex`)** | 运行 `latexmk -pdf` 编译报告 | LaTeX 编译失败或缺失 `report.pdf`（语言与语义由 AI Reviewer 审查） |
| **目录布局 (`layout`)** | 校验必需交付文件与体积上限 | 缺失必需文件，或单文件 `> 20 MB` / 总大小 `> 60 MB` |
| **验证脚本 (`scripts`)** | 执行可选的 `submission/scripts/verify` | 可执行验证脚本退出码非 `0` |

Sources: [core/README.zh-CN.md:37-113](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L37-L113), [core/templates/AGENTS.review.md:1-28](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L1-L28)

## 受保护配置与审计

系统将配置分为“普通可编辑项”（如 `max_parallel`、`dry_run`、`submit.*`）和“受保护配置”（`isolation.*`、`upstream_repo`、`lean.*`、`accounts.refresh_*`、`accounts.rate_limit_*`、`control.*`）。修改受保护配置需要显式解锁（`confirm: true`）并记录非空审计原因（`reason`）。

```mermaid
sequenceDiagram
    participant U as Operator
    participant F as Frontend
    participant B as Backend
    participant D as AutoSolver Control / PG

    U->>F: 点击 "解锁受保护项"
    F-->>U: 显示审计原因输入框
    U->>F: 输入原因并确认变更
    F->>+B: PUT /api/v1/config (含 patch, confirm: true & reason)
    B->>B: 校验 Session Token 并通过签名 Redis RPC 转发 config.patch
    B->>D: tlmc run control 原子更新 config.json 并写入 config_revisions / events
    B->>B: 写入本地 SQLite AuditLog
    B-->>-F: 返回更新后的配置快照与修订号
    F-->>U: 显示保存成功
```

Sources: [dashboard-frontend/src/features/config/ConfigFullCoverage.test.tsx:179-227](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/config/ConfigFullCoverage.test.tsx#L179-L227), [dashboard-frontend/src/i18n/messages/zh.ts:381-486](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L381-L486)

## 凭据安全管理

TLMC 严禁将密钥提交至代码库。所有敏感凭据均采用工业级加密存储。

*   **存储位置**：`SK/sk.json`（被 git 忽略）或环境变量。
*   **加密算法**：采用 **AES-256-GCM** 加密存储推理账号和 GitHub PAT。
*   **主密钥**：由 `TLMC_ACCOUNT_MASTER_KEY` 或 `SK/sk.json` 中的 `account_master_key` 管理。
*   **权限控制**：`SK/` 目录和账号沙箱目录权限严格设置为 `0600` 或 `0700`。

Sources: [core/README.zh-CN.md:75-163](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L75-L163), [core/AGENTS.zh-CN.md:1-68](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L1-L68), [core/AGENTS.zh-CN.md:77-95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L77-L95)

## 总结

TLMC 的威胁模型建立在“不信任 Agent 输出”的基础之上。通过物理隔离确保 Agent 无法触及系统核心，通过确定性校验确保产物合规，再通过受保护配置的审计机制确保操作员的行为可追溯。这种多层防御机制有效地保障了自动化证明流水线的安全性与公正性。

---

## 相关章节

- [多环境部署与运维指南](./12-deployment-guide.md)
