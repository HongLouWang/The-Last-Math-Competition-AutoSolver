---
title: "项目简介与愿景"
outline: deep
---

# 项目简介与愿景

<details>
<summary>关联源码文件</summary>

- [`README.md`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md)
- [`README.zh-CN.md`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md)

</details>

TLMC AutoSolver Dashboard Frontend 是一个基于 React、TypeScript 和 Vite 构建的现代化 Web 控制台前端。它是为非官方项目 **TLMC AutoSolver**（针对 [The Last Math Competition](https://github.com/RSI-Labs/The-Last-Math-Competition) 比赛）量身定制的运维与监控界面。该前端旨在为复杂的数学竞赛题目自动化求解流程提供直观的状态展示、资源管理和人工审批干预能力。

该系统不仅支持通过 Docker 独立部署，还能与 Django Dashboard Server 后端无缝对接，实现对大规模 AI 智能体（Agent）集群的精细化控制。

Sources: [README.zh-CN.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L1-L15), [package.json:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/package.json#L1-L10)

## 核心愿景与设计目标

TLMC AutoSolver 的愿景是通过高度自动化的流水线，利用多种 AI 模型协同解决复杂的数学证明问题。前端控制台作为这一愿景的“神经中枢”，承载了以下核心目标：

*   **全生命周期监控**：从题目分诊（Triage）、证明生成（Proving）到 AI 审阅（Reviewing）及最终提交（Submission）的全流程可视化。
*   **资源与配额管理**：实时监控多服务商（如 OpenAI, Claude, GLM 等）的 API 配额、Token 消耗及美元成本。
*   **人工干预与审批**：在关键节点（如向上游仓库提交 PR）引入人工审批机制，确保产物质量。
*   **高可用与零依赖**：采用零外部 CDN 设计，所有静态资源（字体、KaTeX 等）均本地化打包，支持私有化环境部署。

Sources: [README.zh-CN.md:65-78](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L65-L78), [src/i18n/messages/zh.ts:1059-1080](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L1059-L1080)

## 系统架构与技术栈

前端采用典型的现代单页应用（SPA）架构，强调类型安全和高性能渲染。

### 技术栈概览

| 组件类型 | 技术选型 | 说明 |
| :--- | :--- | :--- |
| 核心框架 | React 19 + TypeScript | 提供组件化开发与严格类型检查 |
| 构建工具 | Vite 6 | 实现极速的热更新与高效打包 |
| 样式处理 | Tailwind CSS 4 | 响应式布局与原子化样式 |
| UI 组件库 | Radix UI | 提供无障碍、可定制的底层组件（如 Dialog, Tabs, Switch） |
| 数学渲染 | KaTeX + React Markdown | 渲染复杂的数学公式与题目陈述 |
| 图标库 | Lucide React | 统一的矢量图标系统 |

Sources: [package.json:25-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/package.json#L25-L55), [README.zh-CN.md:73-78](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L73-L78)

### 部署架构

前端支持多种灵活的部署模式，以适应不同的网络环境。

```mermaid
graph TD
    User(("管理员/用户"))
    
    subgraph Frontend_Container [前端容器 - Nginx]
        Static["静态资源/Assets"]
        ConfigJS["运行时配置 /config.js"]
        Proxy[Nginx 反向代理]
    end
    
    subgraph Backend_Services [后端服务]
        Django[Django API Server]
        Redis[("Redis 状态/配额")]
        PG[(PostgreSQL 数据库)]
    end

    User -- 访问端口 8012 --> Static
    Static -- 调用 API --> Proxy
    Proxy -- 转发 /api --> Django
    Django -- 只读健康探测 --> PG
    Django -- 签名 RPC 控制通道 --> Redis
```

Sources: [README.zh-CN.md:23-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L23-L50)

## 核心功能模块

### 1. 监控与统计视图
系统提供了多维度的运行状态监控，帮助运维人员快速识别流水线瓶颈。

*   **运行总览 (Overview)**：展示核心 KPI（已同步题目、活跃任务、待审批提交）及题目生命周期漏斗。
*   **统计分析 (Stats)**：按天趋势分析 Token 用量、费用支出及各模型的成功率。
*   **活动日志 (Activity)**：全局事件流，涵盖状态流转、账号配额变动及审计日志。

Sources: [src/i18n/messages/zh.ts:82-153](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L82-L153), [src/i18n/messages/zh.ts:986-1057](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L986-L1057)

### 2. 任务求解流水线
这是系统的核心业务逻辑，每个任务（Task）都会经历严格的阶段控制。

```mermaid
sequenceDiagram
    participant T as Triage (分诊)
    participant P as Prover (证明器)
    participant C as Checker (确定性检查)
    participant R as Reviewer (AI 审阅)
    participant H as Human (人工审批)

    T->>+P: 分配题目与 Profile
    P->>+C: 生成证明产物 (Lean/PDF)
    C-->>P: 检查结果 (禁用词/编译/公理/LaTeX/布局/脚本 6 项)
    deactivate P
    P->>+R: 提交至审阅阶段
    R-->>P: 审阅结论 (通过/驳回)
    alt 自动通过
        P->>H: 进入待审批队列
    else 需重做
        P->>P: 触发 Rework 流程
    end
```

Sources: [src/i18n/messages/zh.ts:233-339](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L233-L339), [src/features/tasks/TaskDetailPage.tsx:1-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskDetailPage.tsx#L1-L50)

### 3. 模型与路由控制 (AI & Routing)
系统引入了 `Agent Profile` 概念，实现了模型、执行器与账号的解耦配置。

*   **Providers & Models**：管理 API 供应商及单价。
*   **Accounts**：管理具体的账号凭据，支持 OAuth 登录与连通性测试。
*   **Role Routing**：为 `triage`、`prover`、`reviewer` 等角色配置有序的主备降级链。

Sources: [README.zh-CN.md:58-63](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L58-L63), [src/i18n/messages/zh.ts:856-920](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L856-L920)

## 安全与配置管理

系统对敏感配置项实施了分级保护机制：

*   **访问控制**：首次访问需通过访问密钥（Access Key）解锁，会话令牌存储于 `localStorage`。
*   **受保护配置**：修改高风险参数（如隔离沙箱开关 `isolation.*`、上游仓库 `upstream_repo`、Lean 工具链 `lean.*`）需填写审计原因并进行二次确认（`dry_run` 演练模式属于普通可编辑项）。
*   **审计记录**：所有配置变更均记录修订版本（Revision），支持历史差异对比。

Sources: [README.zh-CN.md:52-56](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L52-L56), [src/i18n/messages/zh.ts:400-486](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L400-L486)

## 总结

TLMC AutoSolver Dashboard Frontend 不仅仅是一个数据展示工具，它是一个集成了复杂逻辑路由、多模型协同调度和精细化成本控制的 AI 智能体运维平台。通过 React 19 的高效渲染和严谨的 TypeScript 类型定义，它为数学竞赛自动化求解提供了坚实的基础设施支撑。

Sources: [README.zh-CN.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L1-L10), [package.json:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/package.json#L1-L15)

---

## 相关章节

- [系统架构与数据流](./03-system-architecture.md)
