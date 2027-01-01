---
title: "快速上手指南"
outline: deep
---

# 快速上手指南

<details>
<summary>关联源码文件</summary>

- [`package.json`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/package.json)
- [`vite.config.ts`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/vite.config.ts)
- [`src/main.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/main.tsx)

</details>

本指南旨在为开发者和系统管理员提供 TLMC AutoSolver Dashboard Frontend 的快速入门说明。该前端是一个基于 React + TypeScript + Vite 构建的 Web 控制台，专门用于监控和控制 TLMC AutoSolver 自动化数学竞赛解题流水线。

通过本控制台，用户可以实时查看题目状态、管理 AI 推理账号、配置路由策略以及监控 GitHub PR 的提交进度。系统设计支持独立 Docker 部署，并能与 Django 后端无缝对接。

Sources: [README.zh-CN.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L1-L10), [package.json:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/package.json#L1-L10)

## 环境准备与本地开发

在开始之前，请确保本地环境已安装 Node.js（版本 >= 22）。

### 核心依赖项
项目使用了以下关键技术栈：
- **框架**: React 19 + TypeScript
- **构建工具**: Vite 6
- **样式**: Tailwind CSS 4
- **UI 组件**: Radix UI 
- **数学渲染**: KaTeX (支持 LaTeX 公式)

Sources: [package.json:15-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/package.json#L15-L50)

### 快速启动命令
```bash
# 安装依赖
npm install

# 启动开发服务器 (默认监听 http://127.0.0.1:5173)
npm run dev

# 执行单元测试
npm test

# 构建生产版本
npm run build
```
Sources: [README.zh-CN.md:15-22](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L15-L22)

## 部署架构

前端支持多种部署模式，主要通过 Nginx 进行静态资源分发和 API 反向代理。

### 部署流程示意图
```mermaid
graph TD
    User((用户浏览器))
    Nginx["Nginx 容器 :8012"]
    Django["Django 后端 :8011"]
    Redis[(Redis 缓存)]

    User -- 访问 / --> Nginx
    Nginx -- 静态资源 --> User
    Nginx -- 代理 /api/ --> Django
    Django -- 签名 RPC 控制通道 --> Redis
    Redis -- 委托 tlmc:control 执行 --> Solver[AutoSolver Core]
```

Sources: [README.zh-CN.md:24-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L24-L55)

### 关键环境变量
| 变量名 | 描述 | 默认值 |
| :--- | :--- | :--- |
| `FRONTEND_PORT` | 容器监听端口 | `8012` |
| `FRONTEND_API_BASE_URL` | 外部 API 源地址 | `""` (同源) |
| `FRONTEND_BACKEND_UPSTREAM` | 后端上游地址 | 无 |

Sources: [README.zh-CN.md:34-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L34-L40)

## 核心功能模块

### 1. 访问控制 (Auth Gate)
首次访问时，系统会拦截所有视图并显示访问密钥解锁页面。验证成功后，不透明会话令牌（Session Token）将存储在 `localStorage` 的 `tlmc.session` 中，后续请求将通过 `Authorization: Bearer <token>` 头部发送。

Sources: [README.zh-CN.md:57-62](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L57-L62), [src/i18n/messages/zh.ts:45-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L45-L60)

### 2. 任务监控与管理
用户可以在 `Tasks` 视图中检视解题流水线的详细过程，包括：
- **轮次流水线**: 查看 Agent 的执行步骤。
- **确定性校验**: 包含禁用词、`lake build` 编译、公理、LaTeX 编译、目录结构与无违规脚本共 6 项确定性校验矩阵（语义一致性位于独立 AI 审阅结论面板）。
- **Agent 轨迹**: 实时轮询 Token 消耗和美元花费明细。
- **调试固定 (Pin)**: 临时将任务固定到特定配置档进行排障。

Sources: [README.zh-CN.md:68-75](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L68-L75), [src/features/tasks/TaskDetailPage.tsx:40-57](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskDetailPage.tsx#L40-L57), [src/i18n/messages/zh.ts:945-960](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L945-L960)

### 3. 模型与路由配置
这是控制台的核心控制面板，包含四个联动页签：
- **Providers & Models**: 管理 API 供应商及单价。
- **Accounts**: 推理账号池，支持 OAuth 登录和连通性测试。
- **Profiles**: 定义 `CodingAgent` + 模型 + 思考强度的预设。
- **Role Routing**: 为分诊、证明、审阅等角色配置主备链。

Sources: [README.zh-CN.md:77-79](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L77-L79), [src/i18n/messages/zh.ts:856-910](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L856-L910)

## 交互流程：任务恢复与调试固定 (Pin / Unpin)

以下序列图展示了用户在前端界面手动干预任务（如恢复崩溃任务或将任务固定至指定配置档/账号排障）时的交互逻辑：

```mermaid
sequenceDiagram
    autonumber
    participant U as 用户 (User)
    participant F as 前端 (Frontend)
    participant B as 后端 API (Backend)

    U->>+F: 点击 "恢复任务" (Resume)
    F->>+B: POST /api/v1/tasks/{id}/resume
    B-->>F: 200 OK (任务状态更新)
    deactivate F
    F-->>U: 显示成功 Toast 提示

    U->>+F: 打开 "调试固定 (Pin)" 弹窗
    F->>U: 选择 Profile 与可选账号
    U->>F: 确认固定配置档
    F->>+B: POST /api/v1/tasks/{id}/pin
    B-->>F: 200 OK (任务已固定)
    deactivate F
    F-->>U: 更新任务详情视图（支持 POST /unpin 解除）
```

Sources: [src/features/tasks/TaskDetailPage.tsx:1-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/tasks/TaskDetailPage.tsx#L1-L50), [src/i18n/messages/zh.ts:325-345](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L325-L345)

## 系统配置与安全性

系统提供了一个受保护的配置页面 (`#/config`)，用于修改高风险安全参数。

### 受保护项变更流程
修改受保护配置（如 `isolation.*` 隔离沙箱参数、`upstream_repo` 上游仓库或 `lean.*` 工具链配置）时，必须遵循以下审计步骤：
1. 点击“解锁受保护项”。
2. 输入变更原因。
3. 勾选二次确认复选框。
4. 提交后系统会记录修订版本（Revision）和操作者。

Sources: [src/features/config/ConfigFullCoverage.test.tsx:179-200](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/config/ConfigFullCoverage.test.tsx#L179-L200), [src/i18n/messages/zh.ts:415-440](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L415-L440)

## 总结
TLMC AutoSolver Dashboard Frontend 通过 React 19 的现代化架构提供了高效的解题任务监控能力。开发者可以通过本地开发环境快速上手，并利用 Docker 实现生产环境的标准化部署。核心的路由与账号管理功能确保了自动化流水线在处理复杂数学题目时的灵活性与可控性。

Sources: [README.zh-CN.md:79](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L79)

---

## 相关章节

- [部署与环境配置](./10-deployment-guide.md)
