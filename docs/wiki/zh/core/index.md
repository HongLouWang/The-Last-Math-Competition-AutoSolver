---
title: "AutoSolver 核心引擎 (tlmc)"
outline: deep
---

# AutoSolver 核心引擎 (tlmc)

> Prover 证明生成 → Lean 4 / LaTeX 确定性校验 → 独立沙箱审核 → PR 提交与返工状态机、PostgreSQL 四层统一 AI 路由、6 项模型费率计费与上下文全文归档检索。

TLMC AutoSolver (tlmc) 是一个面向 The Last Math Competition 的非官方自动化证明、校验与评审流水线。它集成了 Lean 4 形式化证明、LaTeX 报告生成、确定性规则校验以及基于 AI 的独立评审机制。

## 章节目录与架构导览

### 项目概览

- [项目简介与核心理念](./01-project-intro.md)
- [快速上手指南](./02-quick-start.md)

### 系统架构与流程

- [系统核心架构](./03-core-architecture.md)
- [任务状态机 (Worker Pipeline)](./04-worker-state-machine.md)
- [确定性校验机制](./05-deterministic-checker.md)

### AI 模型与路由管理

- [统一 AI 路由与计费系统](./06-unified-ai-routing.md)
- [账号池与配额管理](./07-account-pool-management.md)

### 数据管理与存储

- [数据库模型与持久化](./08-database-schema.md)
- [工作区与沙箱隔离](./09-workspace-layout.md)

### 运维与开发指南

- [运维与 CLI 参考](./10-deployment-ops.md)
- [开发者与 Agent 协作指南](./11-agent-dev-guide.md)
