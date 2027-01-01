---
title: "系统架构与数据流"
outline: deep
---

# 系统架构与数据流

<details>
<summary>关联源码文件</summary>

- [`src/App.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/App.tsx)
- [`src/auth/AuthGate.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/auth/AuthGate.tsx)
- [`src/app/AppShell.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/app/AppShell.tsx)

</details>

TLMC AutoSolver Dashboard Frontend 是一个基于 React、TypeScript 和 Vite 构建的 Web 控制台。其核心目标是为非官方项目 TLMC AutoSolver 提供一个可视化的管理界面，用于监控题目生命周期、管理 AI 推理账号、配置路由策略以及审批 GitHub PR 提交。该前端采用零外部 CDN 依赖设计，支持独立 Docker 部署，并通过 Nginx 或 Apache 与 Django 后端进行通信。

Sources: [README.zh-CN.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L1-L15), [package.json:1-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/package.json#L1-L30)

## 1. 整体架构概览

前端架构遵循现代单页应用（SPA）模式，通过 REST API 与后端控制平面交互。其设计重点在于高可用性的监控（Telemetry）和精细化的控制（Control）。

### 1.1 技术栈组成
*   **核心框架**: React 19 + TypeScript
*   **构建工具**: Vite 6
*   **样式系统**: Tailwind CSS 4 (使用 `tokens.css` 定义主题变量)
*   **国际化**: 自研 I18n 模块（支持中英双语）
*   **数学渲染**: KaTeX (用于渲染 Lean 猜想陈述)
*   **图标库**: Lucide React

Sources: [package.json:32-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/package.json#L32-L55), [src/styles/tokens.css:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/styles/tokens.css#L1-L20), [README.zh-CN.md:70-79](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L70-L79)

### 1.2 部署架构流图
前端支持通过 Docker 容器化部署，内部使用 Nginx 反向代理 API 请求。

```mermaid
graph TD
    User((用户浏览器))
    
    subgraph Frontend_Container [前端容器 - Nginx]
        Static["静态资源/Assets"]
        ConfigJS[config.js 运行时注入]
    end
    
    subgraph Backend_Services [后端服务]
        Django[Django Dashboard Server]
        Redis[("Redis 状态/缓存")]
        DB[(PostgreSQL 数据库)]
    end

    User -- "访问 /" --> Static
    User -- "加载配置" --> ConfigJS
    User -- "API 请求 /api/v1/*" --> Django
    Django <--> Redis
    Django -- "只读 /healthz 探测" --> DB
```
Sources: [README.zh-CN.md:20-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L20-L45)

## 2. 核心数据流与生命周期

系统围绕“题目（Problem）”和“任务（Task）”展开，数据流涵盖了从题目同步到最终 PR 提交的全过程。

### 2.1 题目生命周期漏斗
题目在系统中经历从同步、分诊、求解到提交的多个状态流转。

| 状态 (Local Status) | 描述 |
| :--- | :--- |
| `available` | 待领取，题目已从上游同步但尚未开始求解 |
| `in_progress` | 进行中，已有关联的求解任务正在运行 |
| `ready_to_submit` | 待审批，证明已通过校验，等待人工批准提交 |
| `submitted` | 已提 PR，已向上游仓库创建 Pull Request |
| `merged` | 已合并，证明已被上游采纳 |
| `unprovable` | 不可证，经 AI 评估为无法证明或证伪 |

Sources: [src/i18n/messages/zh.ts:1075-1085](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L1075-L1085), [README.zh-CN.md:55-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L55-L60)

### 2.2 任务执行与审阅流程
每个任务（Task）包含多个轮次（Round），每轮次都会触发确定性检查和 AI 独立审阅。

```mermaid
sequenceDiagram
    autonumber
    participant Agent as Prover Agent
    participant Checker as Deterministic Checker
    participant Reviewer as AI Reviewer
    participant DB as Backend/DB
    participant UI as Dashboard UI

    Agent->>+DB: 提交证明产物 (Main.lean/PDF)
    DB->>+Checker: 触发确定性检查矩阵
    Checker-->>DB: 返回编译/格式结果
    deactivate DB
    DB->>+Reviewer: 触发独立 AI 审阅
    Reviewer-->>DB: 返回语义一致性结论
    DB-->>UI: 轮询更新任务状态 (ACCEPTED/REJECTED)
    
    Note over UI: 若通过所有检查，进入待审批状态
    
    UI->>DB: 人工批准提交 (Approve)
    DB->>GitHub: 创建上游 PR
```
Sources: [src/features/tasks/TaskDetailPage.tsx:40-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskDetailPage.tsx#L40-L55), [src/i18n/messages/zh.ts:930-950](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L930-L950), [src/i18n/messages/zh.ts:1065-1070](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L1065-L1070)

## 3. 关键功能模块实现

### 3.1 动态配置与安全隔离
系统配置分为“普通配置”和“受保护配置”。修改受保护项（如 `isolation.*` 隔离沙箱开关、`upstream_repo` 上游仓库、`lean.*` 工具链参数）需要审计原因和二次确认。

*   **配置路径规则**: 支持可编辑前缀和受保护前缀的权限控制。
*   **变更审计**: 记录每次配置修改的 ID、操作者、时间及差异（Diff）。

Sources: [src/i18n/messages/zh.ts:415-450](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L415-L450), [src/features/config/ConfigFullCoverage.test.tsx:180-200](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/config/ConfigFullCoverage.test.tsx#L180-L200)

### 3.2 自动化路由与 Profile 系统
AI 推理请求通过路由系统分发，解耦了模型、服务商和账号。

| 组件 | 说明 | 来源文件 |
| :--- | :--- | :--- |
| **Providers** | 订阅源或按量 API 供应商（如 OpenAI, Anthropic） | [src/i18n/messages/zh.ts:860](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L860) |
| **Profiles** | 可复用的配置档，组合 CodingAgent + 模型 + 思考强度 | [src/i18n/messages/zh.ts:870](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L870) |
| **Role Routing** | 为 Triage/Prover/Reviewer 配置有序的主备配置档链 | [src/i18n/messages/zh.ts:900](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L900) |

### 3.3 GitHub 集成与凭据池
前端独立管理 GitHub 个人访问令牌（PAT），用于上游同步和 Fork 提交。系统监控 PAT 的速率限制（Rate Limit）并支持连通性测试。

Sources: [src/i18n/messages/zh.ts:925-945](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L925-L945), [src/components/domain/PrDetailSheet.tsx:45-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/components/domain/PrDetailSheet.tsx#L45-L60)

## 4. 监控与遥测 (Telemetry)

系统通过全局遥测条实时展示后端健康状况和运行模式。

*   **暂停级别 (Pause Level)**:
    *   `none`: 正常运行。
    *   `drain`: 排空模式，不领新题，等待活跃任务完成。
    *   `stop`: 急停模式，中止所有调度和任务。
*   **健康检查**: 监控 PostgreSQL 和 Redis 的连接状态。
*   **自动轮询**: 任务详情页和活动流支持自动刷新，确保数据的实时性。

Sources: [src/i18n/messages/zh.ts:85-115](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L85-L115), [src/features/tasks/TaskDetailPage.tsx:45-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskDetailPage.tsx#L45-L50)

## 5. 总结

TLMC Dashboard Frontend 通过严谨的状态机管理和多层级的审阅机制，确保了数学证明自动化求解过程的可控性。其架构设计充分考虑了 AI 推理的不确定性，通过“配置档-路由-账号”三层抽象实现了高度灵活的资源调度，同时利用受保护配置和审计日志保障了系统的操作安全。

Sources: [README.zh-CN.md:75-79](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L75-L79), [src/i18n/messages/zh.ts:1-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L1-L100)

---

## 相关章节

- [状态管理与 API 客户端](./04-state-management-api.md)
- [部署与环境配置](./10-deployment-guide.md)
