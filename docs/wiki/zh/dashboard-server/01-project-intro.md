---
title: "项目简介"
outline: deep
---

# 项目简介

<details>
<summary>关联源码文件</summary>

- [`README.md`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md)
- [`README.zh-CN.md`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md)

</details>

TLMC AutoSolver Dashboard Server 是一个基于 Django 和 Uvicorn (ASGI) 构建的控制台后端服务。该项目专门为非官方项目 **TLMC AutoSolver**（针对 The Last Math Competition 竞赛的自动求解流水线）提供监控、运维及 API 支持。它通过签名 Redis Streams 控制通道与求解器通信，实现了无状态的 Web 服务与有状态求解逻辑的解耦。

项目核心功能包括提供 70 个 Facade 路由的 API 接口、内置无状态 Streamable HTTP MCP 服务器，以及支持双模 Bearer 鉴权的安全访问机制。

Sources: [README.zh-CN.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L1-L10), [README.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L1-L10)

## 系统架构与数据流

Dashboard Server 充当了外部客户端（浏览器、AI 客户端）与底层求解器（AutoSolver）之间的中介。其架构设计强调安全性与无状态性，不直接操作 PostgreSQL 写入，而是通过 Redis RPC 动作下发指令。

### 核心交互流程

下表展示了请求从客户端到达并最终由求解器处理的流程：

```mermaid
graph TD
    Client["客户端/浏览器/MCP"]
    Auth[鉴权与限流层]
    Facade["dashboard/facade.py"]
    Redis[(Redis Streams)]
    Solver[tlmc run control]
    Audit["审计日志/脱敏"]

    Client --> Auth
    Auth --> Facade
    Facade --> Redis
    Redis --> Solver
    Solver -- 响应 --> Redis
    Redis -- 返回 --> Facade
    Facade --> Audit
    Audit --> Client
```
Sources: [README.zh-CN.md:71-81](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L71-L81), [README.md:80-90](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L80-L90)

### 关键组件说明

| 组件名称 | 功能描述 | 核心文件/配置 |
| :--- | :--- | :--- |
| **Django ASGI** | 提供高性能异步 Web 服务，支持多 Worker 部署。 | `config.asgi:application` |
| **Facade 路由** | 包含 70 个白名单映射路由，涵盖状态、统计、题目、任务等。 | `dashboard/facade.py` |
| **Redis RPC** | 使用签名 Redis Streams 作为控制通道，实现跨进程通信。 | `TLMC_REDIS_URL` |
| **MCP Server** | 原生内置 HTTP MCP 服务器，支持 AI 工具调用。 | `dashboard/mcp/` |
| **安全层** | 自动脱敏 `api_key`、`token` 等敏感字段并记录审计日志。 | `README.zh-CN.md:71-81` |

Sources: [README.zh-CN.md:71-81](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L71-L81), [README.md:46-83](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L46-L83), [dashboard/templates/dashboard/index.html:130-173](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/templates/dashboard/index.html#L130-L173)

## MCP 服务器 (Model Context Protocol)

Dashboard Server 内置了零依赖的无状态 Streamable HTTP MCP 服务器，挂载于 `/mcp`。这使得外部 AI 客户端（如 Claude Code, Cursor）可以直接监控和运维 `tlmc` 系统。

### MCP 工具与资源

系统暴露了 77 个扁平化工具和多种只读资源：

*   **工具 (Tools):** 包含 37 个只读工具和 40 个写操作工具，完整覆盖了 Facade RPC 动作。
*   **资源 (Resources):** 提供 `tlmc://status`、`tlmc://config`、`tlmc://tasks/{id}` 等 URI 模板。

```mermaid
sequenceDiagram
    participant AI as AI Client (Cursor/Claude)
    participant MCP as MCP Server (/mcp)
    participant CTL as Control Client
    participant Redis as Redis (tlmc:ctl)

    autonumber
    AI->>+MCP: POST /mcp (JSON-RPC 2.0)
    Note right of MCP: 验证 Bearer Token / Access Key
    MCP->>+CTL: 调用 rpc_action (如 problems.list)
    CTL->>+Redis: XADD 指令 (签名)
    Redis-->>CTL: BLPOP 响应
    deactivate CTL
    CTL-->>MCP: 返回结果数据
    deactivate MCP
    Note over MCP: 递归脱敏敏感字段
    MCP-->>AI: 200 OK (application/json)
```
Sources: [dashboard/mcp/tools.py:300-326](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L300-L326), [dashboard/mcp/resources.py:1-53](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/resources.py#L1-L53), [README.zh-CN.md:83-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L83-L100)

## 安全与配置

项目采用严格的安全策略，所有敏感配置均通过 `SK/sk.json` 或环境变量加载。

### 鉴权机制
1.  **Session 令牌:** 30 天滑动有效期的 Bearer 令牌，用于浏览器访问。
2.  **Access Key:** 静态访问密钥，支持 SHA-256 摘要缓存保护，主要用于 MCP 客户端。
3.  **限流:** `LoginAttempt` 限制每分钟每 IP 最多 5 次失败尝试。

### 关键配置项
| 配置项 | 环境变量 | 说明 |
| :--- | :--- | :--- |
| `Django_Secret_Key` | `DJANGO_SECRET_KEY` | Django 签名密钥。 |
| `control_hmac_key` | `TLMC_CONTROL_HMAC_KEY` | 64 位十六进制共享密钥，用于 Redis RPC 签名。 |
| `redis_url` | `TLMC_REDIS_URL` | 必需。建议使用受限 ACL 账号。 |
| `cors_allowed_origins`| `DJANGO_CORS_ALLOWED_ORIGINS`| 显式前端来源白名单。 |

Sources: [README.md:12-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L12-L30), [README.zh-CN.md:46-70](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L46-L70)

## 开发与部署

项目支持本地开发、独立 Docker 部署以及宿主机 Docker + Apache 反向代理部署。

### 部署拓扑
```mermaid
graph TD
    Internet((Internet))
    Apache["Apache 反代 :8080"]
    Uvicorn["Uvicorn Workers :8011"]
    Static[静态资源目录]
    DB[("SQLite/PG")]
    R[(Redis)]

    Internet --> Apache
    Apache --> Uvicorn
    Apache --> Static
    Uvicorn --> DB
    Uvicorn --> R
```
Sources: [README.md:46-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L46-L60), [README.zh-CN.md:46-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L46-L60)

### 持续集成 (CI)
项目在 GitHub Actions 中配置了自动化的 Lint 和测试流水线：
*   **Ruff:** 执行代码风格检查。
*   **Gitleaks:** 扫描代码库中的潜在密钥泄露。
*   **Django Tests:** 运行单元测试以确保逻辑正确性。

Sources: [.github/workflows/ci.yml:1-58](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/.github/workflows/ci.yml#L1-L58)

## 总结

TLMC AutoSolver Dashboard Server 是一个安全、无状态且高度可扩展的后端管理系统。通过将复杂的求解逻辑外包给 Redis RPC 通道，并原生集成 MCP 协议，它为 TLMC 自动求解流水线提供了一个现代化的监控与操作界面，同时确保了核心凭据的安全与审计合规。

---

## 相关章节

- [系统架构综述](./02-system-architecture.md)
