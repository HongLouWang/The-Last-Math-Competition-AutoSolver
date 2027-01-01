---
title: "MCP 服务器实现"
outline: deep
---

# MCP 服务器实现

<details>
<summary>关联源码文件</summary>

- [`dashboard/mcp/tools.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py)
- [`dashboard/mcp/resources.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/resources.py)
- [`dashboard/mcp/views.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/views.py)
- [`dashboard/mcp/auth.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/auth.py)

</details>

TLMC AutoSolver Dashboard Server 内置了一个符合 Model Context Protocol (MCP) 规范的无状态 Streamable HTTP 服务器。该服务器挂载于 `/mcp` 路径，允许外部 AI 客户端（如 Claude Code、Cursor、Antigravity 等）通过 JSON-RPC 2.0 协议直接监控和运维 `tlmc` 系统，而无需额外的本地桥接或端口开放。

该实现具有零新增第三方依赖、多 Worker 友好、双模鉴权等特性，完整覆盖了系统状态、任务管理、路由配置等 70 多个 Facade RPC 动作。

Sources: [README.zh-CN.md:76-80](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L76-L80), [dashboard/mcp/views.py:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/views.py#L1-L20)

## 架构概览与数据流

MCP 服务器采用无状态的 HTTP POST 请求模式，每个请求都是自包含的 JSON-RPC 2.0 调用。这种设计使其能够完美适配多进程 Uvicorn 环境及 Apache 反向代理，无需粘性会话。

### 核心处理流程

下表展示了从客户端发起请求到系统返回结果的完整路径：

```mermaid
graph TD
    A[AI 客户端] -->|POST /mcp| B(MCP View 调度器)
    B --> C{鉴权检查}
    C -->|失败| D[401 Unauthorized]
    C -->|成功| E[方法分发]
    E --> F[initialize]
    E --> G["tools/list & call"]
    E --> H["resources/list & read"]
    G --> I{Handler 类型}
    I -->|Local| J[Dashboard 本地逻辑]
    I -->|RPC| K[Redis Control Channel]
    K --> L[AutoSolver 后端执行]
    L --> K
    K --> G
    G --> B
    B --> A
```

Sources: [dashboard/mcp/views.py:40-80](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/views.py#L40-L80), [README.zh-CN.md:82-85](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L82-L85)

### 交互序列图

下述序列图描述了 AI 客户端调用一个涉及远程 RPC 的 MCP 工具时的详细步骤：

```mermaid
sequenceDiagram
    autonumber
    participant C as AI Client
    participant V as MCP View
    participant A as Auth Module
    participant T as Tool Handler
    participant R as Redis RPC

    C->>+V: POST /mcp (JSON-RPC 2.0)
    V->>+A: authenticate_mcp_request(headers)
    A-->>V: McpAuthContext (Actor/Mode)
    deactivate V

    alt Method is tools/call
        V->>+T: call_tool(name, arguments)
        T->>+R: client.call(rpc_action, args)
        R-->>T: RPC Result Data
        deactivate T
        T->>T: AuditLog (Redacted)
        T-->>V: Tool Result Payload
    else Method is resources/read
        V->>T: read_resource_payload(uri)
        T-->>V: Resource Content
    end

    V-->>C: 200 OK (JSON-RPC Response)
```

Sources: [dashboard/mcp/views.py:100-150](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/views.py#L100-L150), [dashboard/mcp/tools.py:1292-1320](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1292-L1320)

## 鉴权机制

MCP 服务器支持“双模 Bearer 鉴权”，通过 `Authorization: Bearer <secret>` 请求头进行身份验证。

| 鉴权模式 | 审计标识 (Actor) | 特点 |
| :--- | :--- | :--- |
| **Session Token** | `mcp:session-<id>` | 使用现有的 30 天滑动 Session 令牌。 |
| **Access Key** | `mcp:access-key` | 使用静态访问密钥，受每分钟每 IP 5 次失败限流保护。 |

系统在处理请求前会通过 `authenticate_mcp_request` 函数校验令牌，并生成 `McpAuthContext` 用于后续的权限控制和审计记录。

Sources: [dashboard/mcp/auth.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/auth.py), [README.zh-CN.md:86-88](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L86-L88)

## 工具 (Tools) 实现

系统暴露了 **77 个 1:1 扁平化 MCP 工具**，分为只读 (37个) 和写操作 (40个)。这些工具完整覆盖了 70 个 Facade RPC 动作以及本地审计和会话管理功能。

### 工具分类与定义

工具通过 `McpToolSpec` 结构体定义，包含名称、描述、输入 Schema 及审计行为。

- **Facade RPC 工具**：通过 `dashboard/facade.py` 映射到 Redis RPC 动作。
- **本地工具**：如 `dashboard_healthz`、`audit_logs_list`、`auth_me` 等，直接在 Dashboard 进程内处理。
- **PDF 处理**：`artifacts_read_pdf` 支持分块组装和 Base64 编码输出。

Sources: [dashboard/mcp/tools.py:1-80](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1-L80), [dashboard/mcp/tools.py:1259-1305](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1259-L1305)

### 审计与脱敏

所有“写”类型的工具调用都会自动记录到 `AuditLog` 中。在落库前，系统会递归脱敏敏感字段，如 `api_key`、`token`、`oauth_token` 等。

Sources: [dashboard/mcp/tools.py:1318-1324](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1318-L1324), [README.zh-CN.md:98-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L98-L100)

## 资源 (Resources) 实现

MCP 资源提供了一种只读的方式来访问系统状态和工件。

### 静态资源与模板

系统支持 `tlmc://` 协议的 URI 访问：

| URI 模式 | 说明 | MIME 类型 |
| :--- | :--- | :--- |
| `tlmc://status` | 流水线状态概览 | `application/json` |
| `tlmc://system/health` | 系统守护进程与 Redis 水位 | `application/json` |
| `tlmc://problems/{id}` | 题目详情与历史 | `application/json` |
| `tlmc://tasks/{task_id}/artifacts/{path}` | 任务文本工件 (Lean/TeX/JSON) | `text/plain` |
| `tlmc://tasks/{task_id}/report.pdf` | 编译后的 LaTeX 报告 | `application/pdf` |

Sources: [dashboard/mcp/resources.py:20-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/resources.py#L20-L50), [dashboard/mcp/resources.py:60-80](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/resources.py#L60-L80)

## 协议兼容性

服务器实现了 JSON-RPC 2.0 协议，并支持多个 MCP 协议版本：
- `2025-06-18` (默认)
- `2025-03-26`
- `2024-11-05`

在 `initialize` 阶段，服务器会根据客户端请求的版本进行协商。

Sources: [dashboard/mcp/views.py:22-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/views.py#L22-L25), [dashboard/mcp/views.py:45-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/views.py#L45-L55)

## 总结

MCP 服务器是 TLMC Dashboard Server 的核心组件之一，它通过将复杂的后端 RPC 动作封装为标准的 MCP 工具和资源，极大地提升了 AI 辅助运维的能力。其无状态的设计和严格的审计脱敏机制，确保了在提供强大功能的同时，兼顾了系统的安全性和可扩展性。

---

## 相关章节

- [Facade RPC 映射系统](./03-facade-rpc-system.md)
