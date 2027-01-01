---
title: "审计日志与安全机制"
outline: deep
---

# 审计日志与安全机制

<details>
<summary>关联源码文件</summary>

- [`dashboard/middleware.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/middleware.py)
- [`dashboard/views_audit.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/views_audit.py)
- [`dashboard/management/commands/set_access_key.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/management/commands/set_access_key.py)
- [`dashboard/auth.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/auth.py)

</details>

TLMC Dashboard Server 构建了一套严密的审计日志与安全防御体系，旨在保护非官方数学竞赛自动求解器（AutoSolver）的控制平面。该系统通过双模鉴权、敏感字段脱敏、Redis 签名 RPC 通道以及本地 SQLite 审计日志，确保所有运维操作（尤其是通过 MCP 协议进行的远程调用）均可追溯且符合安全规范。

## 核心安全架构

系统的安全设计遵循“最小暴露面”原则。Dashboard Server 作为无状态的 Web/MCP 服务，不直接暴露求解器的 HTTP 端口，也不直接写入 PostgreSQL 生产数据库，而是通过签名的 Redis Streams 进行指令下发。

### 访问控制与鉴权

系统支持两种主要的鉴权模式，通过 `Authorization: Bearer <secret>` 请求头进行验证：

1.  **Session 令牌**：通过浏览器登录（`POST /api/auth/login`）获取的 30 天滑动有效期令牌。
2.  **Access Key**：静态访问密钥，主要用于 MCP 客户端（如 Claude Code, Cursor）的长期授权。

Sources: [README.zh-CN.md:83-91](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L83-L91), [README.md:89-97](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L89-L97)

### 安全防御流程

```mermaid
graph TD
    Client[客户端请求] --> Auth["鉴权检查 (/api/* 查 Session；/mcp 双模 + 5m SHA-256 缓存)"]
    Auth --> RateLimit["静态密钥失败限流 (每分钟每 IP 5 次)"]
    RateLimit --> Facade[Facade / MCP 白名单与参数校验]
    Facade --> Redis["发送签名 Redis RPC 并获取状态码"]
    Redis --> Redact[递归敏感字段脱敏]
    Redact --> Audit[同步写入 SQLite AuditLog]
```
Sources: [README.zh-CN.md:92-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L92-L100), [README.md:98-103](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L98-L103)

## 审计日志系统 (AuditLog)

审计日志系统记录了所有通过 API 或 MCP 接口进行的写操作。日志存储在本地 SQLite 数据库中，并提供专门的工具进行检索。

### 敏感数据脱敏机制

在日志存入数据库之前，系统会自动递归扫描请求体，并对以下敏感字段进行脱敏处理：
- `api_key`
- `coding_plan_key`
- `monitor_api_key`
- `oauth_token`
- `token` (如 GitHub PAT)

Sources: [README.zh-CN.md:100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L100), [dashboard/mcp/tools.py:1088-1110](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1088-L1110), [dashboard/tests/test_mcp_tools.py:170-175](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/tests/test_mcp_tools.py#L170-L175)

### 审计日志字段定义

| 字段名 | 类型 | 描述 |
| :--- | :--- | :--- |
| `ts` | DateTime | 操作发生的时间戳 |
| `method` | String | 操作协议类型，如 "MCP", "POST", "PUT" |
| `path` | String | 请求路径，MCP 模式下为 `/mcp/<tool_name>` |
| `status` | Integer | HTTP 状态码或业务返回码 (如 200, 401, 409) |
| `session_id` | Integer | 关联的会话 ID |
| `detail` | JSON/Text | 脱敏后的请求参数与执行细节 |

Sources: [dashboard/mcp/tools.py:1213-1242](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1213-L1242), [dashboard/tests/test_mcp_tools.py:185-190](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/tests/test_mcp_tools.py#L185-L190)

## MCP 安全集成

Model Context Protocol (MCP) 是本项目安全机制的核心应用场景。Dashboard Server 暴露了 77 个扁平化工具，其中 40 个写操作工具受到严格审计。

### 鉴权上下文处理

MCP 请求在处理时会携带 `McpAuthContext`，记录操作者身份（Actor）。

```mermaid
sequenceDiagram
    participant C as MCP Client
    participant S as Dashboard Server
    participant A as AuditLog
    participant R as Redis Stream

    C->>+S: POST /mcp (JSON-RPC 2.0)
    S->>S: 验证 Bearer Token
    alt 鉴权失败
        S-->>C: 401 Unauthorized
    else 鉴权成功
        S->>S: 匹配 McpToolSpec 并校验输入 Schema
        S->>+R: 发送签名 RPC (rpc_action)
        R-->>S: 返回执行结果与状态码
        deactivate S
        S->>S: 递归敏感字段脱敏 (Redaction)
        S->>+A: 同步记录 AuditLog (method="MCP")
        A-->>S: OK
        S-->>C: 返回 JSON 响应
    end
```
Sources: [dashboard/mcp/tools.py:1-80](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1-L80), [dashboard/mcp/auth.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/auth.py), [dashboard/tests/test_mcp_tools.py:180-195](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/tests/test_mcp_tools.py#L180-L195)

### 审计检索工具

开发人员可以使用 `audit_logs_list` 工具通过 MCP 协议反向查询审计记录：

```python
# 示例：查询 MCP 协议产生的错误记录
# Sources: [dashboard/mcp/tools.py:1213-1242]
McpToolSpec(
    name="audit_logs_list",
    description="Query Dashboard Server local SQLite AuditLog entries...",
    kind="read",
    local_handler=_handle_audit_logs_list,
    input_schema=obj_schema({
        "limit": int_prop(minimum=1, maximum=200),
        "method": str_prop(max_length=8, nullable=True),
        "status": int_prop(nullable=True),
        "q": str_prop(description="Substring filter over path and detail")
    })
)
```
Sources: [dashboard/mcp/tools.py:1213-1242](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1213-L1242)

## 密钥管理与配置安全

系统通过 `SK/sk.json` 文件管理所有敏感配置，该文件被 git 忽略以防泄露。

- **共享密钥 (control_hmac_key)**：用于 Redis RPC 签名的 64 位十六进制密钥，必须与 AutoSolver 侧保持一致。
- **CORS 策略**：显式配置 `cors_allowed_origins`，严禁使用 `*` 通配符。
- **Redis ACL**：建议为控制通道配置专用 Redis 账号，权限限制为 `~tlmc:ctl:* (-@all +xadd +blpop +ping)`。

Sources: [README.zh-CN.md:71-82](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L71-L82), [README.md:77-88](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L77-L88)

## 总结

TLMC Dashboard Server 的审计与安全机制通过**前置脱敏、强制审计、双模鉴权**以及**签名通信**，在提供便捷的 MCP 远程运维能力的同时，最大限度地降低了凭证泄露和非法操作的风险。所有关键写操作均在本地 SQLite 中留存不可篡改（在应用层逻辑下）的记录，为系统监控与故障排查提供了坚实的数据基础。

---

## 相关章节

- [配置与密钥管理](./09-configuration-secrets.md)
