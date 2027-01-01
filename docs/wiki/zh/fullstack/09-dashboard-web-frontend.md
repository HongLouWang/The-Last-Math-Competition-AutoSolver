---
title: "React Web 控制台前端"
outline: deep
---

# React Web 控制台前端

<details>
<summary>关联源码文件</summary>

- [`dashboard-frontend/src/App.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/App.tsx)
- [`dashboard-frontend/src/features/routing/RoutingPage.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/routing/RoutingPage.tsx)
- [`dashboard-frontend/src/auth/AuthGate.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/auth/AuthGate.tsx)

</details>

React Web 控制台前端是 TLMC AutoSolver 项目的官方图形化管理界面，旨在为用户提供直观的监控与控制能力。它通过对接 Django Dashboard Server 后端 API，实现了对自动化解题流水线、AI 路由配置、GitHub 凭据管理以及任务执行状态的全面可视化。

该前端采用现代化的技术栈构建，支持独立 Docker 部署，并内置了中英双语切换、深浅主题适配以及零外部 CDN 依赖的自托管静态资源，确保在隔离环境下的可用性。

## 技术架构与核心栈

前端基于 Vite 构建工具，采用 React 19 和 TypeScript 进行开发。其核心设计理念是“功能对齐”，即确保 Web 界面与终端 TUI 客户端在功能上达到 100% 的一致性。

### 核心技术选型

| 类别 | 技术组件 | 说明 |
| :--- | :--- | :--- |
| 核心框架 | React 19, TypeScript | 提供类型安全的组件化开发体验 |
| 构建工具 | Vite 6 | 高性能前端构建与开发服务器 |
| 样式处理 | Tailwind CSS 4 | 实用优先的 CSS 框架，用于快速 UI 布局 |
| UI 组件库 | Radix UI | 提供无障碍（Accessibility）的基础组件，如 Dialog, Tabs, Switch |
| 图标库 | Lucide React | 统一的矢量图标支持 |
| 数学渲染 | KaTeX | 高性能的 LaTeX 数学公式渲染 |
| 状态管理 | 自定义 Hooks (useResource) | 基于 Fetch API 的声明式资源获取与轮询机制 |

Sources: [dashboard-frontend/package.json:1-56](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/package.json#L1-L56), [dashboard-frontend/README.zh-CN.md:1-79](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L1-L79)

### 部署与代理流程

前端支持通过 Nginx 进行静态资源托管，并在开发环境下通过 Vite 代理将 API 请求转发至后端。

```mermaid
graph TD
    User((用户浏览器))
    Nginx["Nginx / Vite Dev Server"]
    Static["静态资源: JS/CSS/Fonts"]
    AuthGate{访问密钥门禁}
    Backend[Django Dashboard Server]

    User -- 访问 / --> Nginx
    Nginx -- 返回 --> Static
    Static -- 检查 Session --> AuthGate
    AuthGate -- 验证通过 --> User
    User -- API 请求 /api/v1/* --> Nginx
    Nginx -- 反向代理 --> Backend
```

Sources: [dashboard-frontend/README.zh-CN.md:20-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L20-L45)

## 核心功能模块

### 1. 监控与概览 (Overview)
概览页面提供系统的核心 KPI 监控，包括题目生命周期漏斗、活跃任务统计以及统一托管的推理额度使用情况。

*   **KPI 指标：** 实时显示已同步题目总数、运行中任务数、待审批任务数及已合并 PR 数。
*   **配额面板 (QuotaPanel)：** 监控美元花费池及 Token 消耗。
*   **实时动态：** 展示系统的近期审计日志与事件流。

Sources: [dashboard-frontend/src/features/overview/OverviewPage.tsx:1-48](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/overview/OverviewPage.tsx#L1-L48)

### 2. 任务与题目详情 (Tasks & Problems)
该模块是系统的核心交互点，支持对解题过程的深度检视。

*   **流水线检视 (RoundPipelineInspector)：** 可视化展示任务的轮次流转。
*   **Agent 追踪 (AgentTracePane)：** 记录 Agent 的推理步骤，包含 6 维 Token 统计及美元花费明细。
*   **数学渲染：** 使用 `MarkdownMath` 组件配合 KaTeX 渲染题目描述中的 LaTeX 公式。

```mermaid
sequenceDiagram
    participant U as 用户
    participant P as ProblemDetailPage
    participant A as API Client
    participant B as 后端服务

    U->>P: 点击题目详情
    P->>+A: GET /api/v1/problems/{id}
    A->>+B: 转发签名 RPC (problems.get -> Redis tlmc:ctl:*)
    B-->>A: 返回题目元数据 & 任务列表
    deactivate A
    A-->>P: 更新组件状态
    P->>P: 渲染 Markdown + KaTeX
    opt 获取不可解报告
        P->>+A: GET /api/v1/problems/{id}/unprovable-report
        A-->>P: 返回报告内容
    end
```

Sources: [dashboard-frontend/src/features/problems/ProblemDetailPage.tsx:1-70](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/problems/ProblemDetailPage.tsx#L1-L70), [dashboard-frontend/src/features/tasks/TaskDetailPage.tsx:1-57](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskDetailPage.tsx#L1-L57)

### 3. AI 路由与凭据管理 (AI & Routing)
前端提供了一个四页签联动的工作台，用于管理复杂的 AI 推理拓扑：

1.  **Providers & Models:** 配置 API 供应商（如 DeepSeek, OpenAI）及模型单价。
2.  **Accounts:** 管理推理账号，支持 OAuth 登录终端及预算设置。
3.  **Profiles:** 定义可复用的 Agent 配置预设。
4.  **Role Routing:** 配置不同角色（如 `triage`, `prover`）的主备路由链。

Sources: [dashboard-frontend/README.zh-CN.md:60-75](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L60-L75)

### 4. GitHub 凭据池
专门用于管理上游同步与 PR 提交的 GitHub 个人访问令牌 (PAT)。支持配置 Fork 目标、同步/提交权限开关，并内置连通性测试功能。

Sources: [dashboard-frontend/src/features/github/GitHubPage.tsx:1-68](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/github/GitHubPage.tsx#L1-L68)

## 安全与认证机制

前端实施了严格的访问控制策略，确保敏感操作的安全性。

### 认证流程
首次访问时，前端会通过 `AuthGate` 拦截所有视图。用户必须输入访问密钥，通过 `POST /api/auth/login` 验证后，获取的不透明会话令牌（Session Token）将存储在 `localStorage` 中。

```mermaid
sequenceDiagram
    participant B as 浏览器 (LocalStorage)
    participant F as 前端应用
    participant S as 后端 Server

    F->>B: 读取 tlmc.session
    alt 令牌不存在
        F->>F: 显示访问密钥解锁页面
        F->>S: POST /api/auth/login (Key)
        S-->>F: 返回 Session Token
        F->>B: 写入 tlmc.session
    end
    F->>S: 请求 /api/v1/* (Header: Authorization Bearer)
    S-->>F: 返回受保护数据
```

Sources: [dashboard-frontend/README.zh-CN.md:50-58](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L50-L58)

### 保护项审计
在修改系统核心配置（如隔离参数）时，前端会触发受保护项审计确认，要求用户提供修改原因并进行二次确认。

Sources: [dashboard-frontend/src/features/config/ConfigFullCoverage.test.tsx:179-227](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/config/ConfigFullCoverage.test.tsx#L179-L227)

## 国际化与主题适配

系统内置了完整的国际化方案，支持在不刷新页面的情况下切换语言和主题。

*   **多语言支持：** 通过 `I18nProvider` 提供 `en`（默认）和 `zh`（简体中文）支持。
*   **三态主题：** 支持“深色碳黑”、“浅色学术纸张”以及“跟随系统”三种模式。
*   **自托管字体：** 内置 `Geist Variable` 和 `JetBrains Mono Variable` 字体，确保在无外网环境下 UI 表现一致。

Sources: [dashboard-frontend/src/features/stats/StatsPage.tsx:1-57](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/stats/StatsPage.tsx#L1-L57), [dashboard-frontend/README.zh-CN.md:77-79](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L77-L79)

## 总结

React Web 控制台前端通过高度组件化的设计和声明式的资源管理，为 TLMC AutoSolver 提供了强大的运维管理能力。它不仅实现了对解题流水线的深度监控，还通过精细化的 AI 路由和凭据管理功能，确保了大规模自动化解题任务的可控性与安全性。

---

## 相关章节

- [Terminal TUI 终端客户端](./10-terminal-tui-client.md)
