---
title: "内置 MCP 服务器与工具集成"
outline: deep
---

# 内置 MCP 服务器与工具集成

<details>
<summary>关联源码文件</summary>

- [`dashboard-server/dashboard/mcp/tools.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py)
- [`dashboard-server/dashboard/mcp/views.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/views.py)

</details>

内置 MCP（Model Context Protocol）服务器是 TLMC AutoSolver 生态系统中的核心组件，挂载于 Dashboard Server 的 `/mcp` 路径下。它为外部 AI 客户端（如 Claude Code、Cursor、Antigravity 等）提供了一个标准化的、无状态的 JSON-RPC 2.0 接口，使其能够直接监控、操作和运维 `tlmc` 核心引擎，而无需在本地运行复杂的桥接程序。

该服务器实现了 77 个 1:1 映射的工具和多种只读资源，完整覆盖了从题目分诊、任务管理到 AI 路由配置的全栈功能。通过这种集成，开发者和 Agent 可以利用标准协议实现对数学竞赛自动化流水线的深度控制。

Sources: [dashboard-server/README.zh-CN.md:70-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L70-L100), [core/AGENTS.zh-CN.md:40-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L40-L50)

## 架构与通信流程

MCP 服务器采用无状态设计，能够完美适配多进程 Uvicorn 环境及 Apache 反向代理拓扑。其核心逻辑是将传入的 MCP 工具调用转换为签名的 Redis RPC 动作，并由 `tlmc run control` 进程进行处理。

### 数据流向图

```mermaid
graph TD
    subgraph External_Clients
        A[Claude Code]
        B["Cursor / IDE"]
    end

    subgraph Dashboard_Server
        C{"POST /mcp"}
        D["Auth & Validation"]
        E[Facade Mapper]
    end

    subgraph Core_Engine
        F[(Redis Streams)]
        G[tlmc run control]
        H[(PostgreSQL)]
    end

    A -- JSON-RPC --> C
    B -- JSON-RPC --> C
    C --> D
    D --> E
    E -- Signed RPC --> F
    F -- Consume --> G
    G -- Query/Write --> H
    G -- Response --> F
    F -- Reply --> E
    E -- Result --> C
```

Sources: [dashboard-server/README.zh-CN.md:70-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L70-L100), [core/AGENTS.zh-CN.md:40-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L40-L50)

### 关键设计特性
- **无状态性**：每个请求均为自包含调用，无需粘性会话或 SSE 长连接，支持 `DJANGO_WORKERS=2+` 的水平扩展。
- **签名控制通道**：通过 `TLMC_CONTROL_HMAC_KEY` 对 Redis Streams 中的消息进行签名，确保指令来源可靠。
- **自动脱敏**：在审计日志落库前，系统会自动递归脱敏 `api_key`、`token` 等敏感凭证字段。

Sources: [dashboard-server/README.md:77-103](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L77-L103), [dashboard-server/README.zh-CN.md:70-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L70-L100)

## 鉴权机制

与仅接受 Session Token 的 `/api/*` REST 接口（`POST /api/auth/login` 除外）不同，`/mcp` 端点支持 **Session Token + 静态 Access Key** 双模 Bearer 鉴权，确保外部接入的安全受控。

| 鉴权方式 | 描述 | 审计标识 |
| :--- | :--- | :--- |
| **Session Token** | 浏览器登录后获得的 30 天滑动有效期令牌 | `mcp:session-<id>` |
| **Access Key** | 通过 `set_access_key` 命令生成的静态密钥 | `mcp:access-key` |

安全防护措施包括：
1. **限流保护**：每分钟每 IP 最多允许 5 次失败尝试。
2. **缓存验证**：进程内提供 5 分钟的 SHA-256 摘要缓存，减少重复计算开销。

Sources: [dashboard-server/README.zh-CN.md:83-93](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L83-L93), [dashboard-server/README.md:83-93](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L83-L93)

## 工具与资源集成

MCP 服务器暴露了 77 个扁平化工具，分为只读查询和写操作两大类。

### 工具分类统计
- **只读工具 (37 个)** 与 **写操作工具 (40 个)**（合计 **77 个**）：其中 **71 个** 1:1 映射 AutoSolver Control RPC 动作（覆盖全部 70 条 `/api/v1/*` Facade 路由及 `artifacts_read_pdf`），其余 **6 个**为 Dashboard 本地工具（`dashboard_healthz`、`audit_logs_list`、`auth_me`、`auth_sessions_list`、`auth_session_revoke`、`auth_sessions_revoke_others`）。

Sources: [dashboard-server/README.zh-CN.md:95-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L95-L100), [dashboard-server/README.md:95-103](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L95-L103)

### 只读资源 (URI Scheme)
外部客户端可以通过 `tlmc://` 协议访问结构化只读数据：
- **静态资源**：`tlmc://status`（全局状态）、`tlmc://quota`（额度与花费池）、`tlmc://system/health`（7 个守护进程心跳与 Redis 水位线）、`tlmc://config`（当前静态配置）。
- **URI 模板**：`tlmc://problems/{id}`、`tlmc://tasks/{id}`、`tlmc://prs/{id}`、`tlmc://tasks/{task_id}/artifacts/{path}`（工作区文本产物）、`tlmc://tasks/{task_id}/report.pdf`（Base64 编码的编译后 PDF 报告）。

Sources: [dashboard-server/README.zh-CN.md:95-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L95-L100)

## 外部客户端配置

要将 TLMC 集成到 AI 终端或 IDE 中，需配置 MCP 服务的 URL 及鉴权头。

```json
{
  "mcpServers": {
    "tlmc": {
      "type": "http",
      "url": "https://<YOUR_SERVER_HOST>/mcp",
      "headers": {
        "Authorization": "Bearer <YOUR_ACCESS_KEY_OR_SESSION_TOKEN>"
      }
    }
  }
}
```

Sources: [dashboard-server/README.zh-CN.md:90-94](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L90-L94), [dashboard-server/README.md:90-94](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L90-L94)

## 审计与监控

所有通过 MCP 调用的写操作工具都会被记录到系统的 `AuditLog` 中。

### 审计流程
```mermaid
sequenceDiagram
    participant Client as MCP Client
    participant Server as Dashboard Server
    participant Audit as AuditLog (DB)
    participant Control as tlmc control

    Client->>+Server: tools/call (e.g., tasks_resume)
    Server->>Server: Redact sensitive fields
    Server->>+Control: Dispatch RPC via Redis
    Control-->>-Server: RPC Success
    Server->>Audit: Log action (method=MCP, path=/mcp/tasks_resume)
    Server-->>-Client: JSON-RPC Response
```

开发者可以通过 `GET /api/v1/audit-logs?method=MCP` 接口或直接使用 `audit_logs_list` MCP 工具来过滤和查看所有通过协议进行的运维操作。

Sources: [dashboard-server/README.zh-CN.md:95-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L95-L100), [dashboard-server/README.md:95-103](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L95-L103)

---

## 相关章节

- [基于 Redis Streams 的签名 RPC 通信](./08-redis-rpc-streams.md)
