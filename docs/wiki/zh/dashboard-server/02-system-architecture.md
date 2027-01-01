---
title: "系统架构综述"
outline: deep
---

# 系统架构综述

<details>
<summary>关联源码文件</summary>

- [`config/asgi.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/config/asgi.py)
- [`dashboard/facade.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/facade.py)
- [`dashboard/control_client.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/control_client.py)

</details>

TLMC AutoSolver Dashboard Server 是一个基于 Django 和 Uvicorn (ASGI) 构建的控制台后端服务。其核心目标是为 [TLMC AutoSolver](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver) 项目提供一个安全、可扩展且支持 AI 客户端直接接入的运维与监控界面。该系统通过 Redis Streams 异步控制通道与求解器（Solver）通信，实现了 Web UI、API 接口与底层执行逻辑的解耦。

系统架构的核心亮点在于其原生内置的无状态 Streamable HTTP MCP (Model Context Protocol) 服务器，允许外部 AI 客户端（如 Claude Code, Cursor）通过标准协议直接对系统进行监控与运维。

Sources: [README.zh-CN.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L1-L15), [README.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L1-L15)

## 核心组件架构

系统的整体架构由前端展示层、API 适配层、消息中间件以及底层求解器控制通道组成。

### 拓扑结构图

```mermaid
graph TD
    User(("管理员/用户"))
    AI_Client((AI 客户端))
    
    subgraph Dashboard_Server[Dashboard Server]
        Web_UI[Web 仪表盘]
        MCP_Server[HTTP MCP 服务器]
        Facade_API[Facade API 路由]
        Audit_Log[(审计日志)]
    end
    
    subgraph Middleware[中间件]
        Redis_Streams{Redis Streams}
        PostgreSQL[(PostgreSQL)]
    end
    
    subgraph Solver_Backend[求解器后端]
        Control_Daemon[tlmc run control]
    end

    User -- HTTP/Session --> Web_UI
    AI_Client -- HTTP/Bearer --> MCP_Server
    Web_UI -- Internal Call --> Facade_API
    MCP_Server -- RPC Mapping --> Facade_API
    Facade_API -- Signed RPC --> Redis_Streams
    Facade_API -- Write --> Audit_Log
    Redis_Streams -- Handle --> Control_Daemon
    Control_Daemon -- Read --> PostgreSQL
```

Sources: [README.zh-CN.md:71-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L71-L100), [README.md:77-103](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L77-L103)

## 关键技术模块

### 1. Facade API 与 Redis RPC 通道
系统所有的 `/api/v1/*` 请求均不直接操作数据库，而是通过 `dashboard/facade.py` 中的白名单映射为签名的 Redis RPC 动作。这种设计确保了 Web 服务器与求解器核心逻辑的物理隔离。

*   **安全脱敏**：在审计日志落库前，系统会自动递归脱敏 `api_key`、`token`、`oauth_token` 等敏感密钥字段。
*   **无状态处理**：Dashboard 无需求解器暴露 HTTP 端口，所有交互均通过 Redis 异步队列完成。

Sources: [README.zh-CN.md:71-81](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L71-L81), [dashboard/mcp/tools.py:1088-1110](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1088-L1110)

### 2. Streamable HTTP MCP 服务器
位于 `/mcp` 路径下的 MCP 服务器实现了 JSON-RPC 2.0 协议，支持 77 个扁平化工具（37 个只读，40 个写操作）。

| 组件类型 | 描述 | 示例 |
| :--- | :--- | :--- |
| **Tools** | 1:1 映射 Facade RPC 动作 | `problems_list`, `github_update` |
| **Resources** | 只读 URI 模板 (`tlmc://*`) | `tlmc://status`, `tlmc://tasks/{id}` |
| **Authentication** | 双模 Bearer 鉴权 | Session Token 或 静态 Access Key |

Sources: [README.zh-CN.md:83-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L83-L100), [dashboard/mcp/resources.py:1-53](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/resources.py#L1-L53), [dashboard/tests/test_mcp_tools.py:68-105](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/tests/test_mcp_tools.py#L68-L105)

### 3. 数据流与交互序列

以下展示了一个典型的 MCP 工具调用过程，从 AI 客户端发起请求到后端执行并记录审计日志的流程：

```mermaid
sequenceDiagram
    autonumber
    participant AI as AI 客户端
    participant MCP as MCP 服务器
    participant Facade as Facade 适配层
    participant Redis as Redis Streams
    participant Audit as 审计系统

    AI->>+MCP: POST /mcp (JSON-RPC)
    Note right of AI: 携带 Authorization Bearer
    MCP->>MCP: 鉴权与 Schema 校验
    MCP->>+Facade: 调用 rpc_action
    Facade->>+Redis: 发送签名 RPC 消息 (XADD tlmc:ctl:req)
    Redis-->>Facade: 返回执行结果 (BLPOP tlmc:ctl:rep:{id})
    Facade->>Audit: 递归脱敏并同步写入 AuditLog
    deactivate Facade
    Facade-->>MCP: 返回数据包
    deactivate MCP
    MCP-->>AI: 200 OK (application/json)
```

Sources: [README.zh-CN.md:83-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L83-L100), [dashboard/mcp/tools.py:66-116](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L66-L116), [dashboard/mcp/resources.py:80-93](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/resources.py#L80-L93)

## 安全与配置体系

系统采用严格的密钥管理机制，所有敏感配置均通过 `SK/sk.json` 或环境变量加载。

### 配置项概览

| 配置项 | 环境变量 | 说明 |
| :--- | :--- | :--- |
| `Django_Secret_Key` | `DJANGO_SECRET_KEY` | 用于 Django 签名的随机密钥 |
| `access_key_hash` | `DASHBOARD_ACCESS_KEY_HASH` | 访问密钥的 scrypt 哈希值 |
| `control_hmac_key` | `TLMC_CONTROL_HMAC_KEY` | 与 Solver 共享的 64 位十六进制签名密钥 |
| `redis_url` | `TLMC_REDIS_URL` | 必需。用于控制通道与状态探测 |
| `pg_url` | `TLMC_PG_URL` | 可选。用于 `/healthz` 的只读探测 |

Sources: [README.zh-CN.md:1-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L1-L45), [README.md:1-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L1-L45)

## 状态监控与健康检查

系统提供了一个直观的 Web 仪表盘（`index.html`）和 JSON 格式的 `/healthz` 接口，用于实时监控 ASGI 服务、PostgreSQL 和 Redis 的连接状态。

```python
# dashboard/mcp/tools.py 中的健康检查处理逻辑示例
def _handle_dashboard_healthz(_args: dict[str, Any], _auth: McpAuthContext) -> dict[str, Any]:
    return _collect_status()
```

Sources: [dashboard/templates/dashboard/index.html:117-153](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/templates/dashboard/index.html#L117-L153), [dashboard/mcp/tools.py:95-105](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L95-L105)

## 总结

TLMC AutoSolver Dashboard Server 通过 **Facade 模式** 实现了前后端解耦，利用 **Redis Streams** 保证了控制指令的安全传输。其 **MCP 服务器** 的引入，使得该架构不仅服务于人类用户，更能无缝集成到现代 AI 驱动的开发工作流中，体现了高度的模块化与前瞻性设计。

---

## 相关章节

- [Facade RPC 映射系统](./03-facade-rpc-system.md)
- [后端连接与健康检查](./06-backend-connectivity.md)
