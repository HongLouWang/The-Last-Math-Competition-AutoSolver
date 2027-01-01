---
title: "数据模型与本地存储"
outline: deep
---

# 数据模型与本地存储

<details>
<summary>关联源码文件</summary>

- [`dashboard/models.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/models.py)
- [`dashboard/migrations/0001_initial.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/migrations/0001_initial.py)

</details>

TLMC AutoSolver Dashboard Server 作为一个控制台后端，其数据模型与本地存储设计旨在提供轻量级的状态监控、审计追踪以及与核心求解器（AutoSolver）的异步通信。系统主要依赖 Django 内置的 SQLite 进行本地元数据持久化，同时利用 Redis 作为实时控制通道。

## 核心架构概述

Dashboard Server 的架构核心在于“无状态”的 Web 服务与“有状态”的分布式求解器之间的解耦。本地存储主要负责记录管理类数据（如审计日志、会话），而业务数据（如题目、任务）则通过 Redis RPC 实时获取。

```mermaid
graph TD
    A["Client / MCP"] --> B[Django Web Server]
    B --> C{Local Storage}
    B --> D{Remote Control}
    C --> E[(SQLite DB)]
    D --> F[(Redis Streams)]
    F --> G[AutoSolver Core]
    E --> H[Audit Logs]
    E --> I[Sessions]
    E --> J[Login Attempts]
```

Sources: [README.md:77-103](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L77-L103), [README.zh-CN.md:71-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L71-L100)

## 数据模型定义

系统在 `dashboard/models.py` 中定义了三个核心模型，用于处理安全性、访问控制和操作审计。

### 1. 审计日志 (AuditLog)
用于记录所有通过 API 或 MCP 接口执行的写操作。为了安全起见，系统会自动脱敏敏感字段（如 `api_key`, `token`）。

| 字段 | 类型 | 描述 |
| :--- | :--- | :--- |
| `ts` | DateTime | 操作发生的时间戳 |
| `session` | ForeignKey | 可空外键关联 `Session`（静态密钥直连 `/mcp` 时为空，鉴权模式记入 `detail.auth`） |
| `method` | String | 请求方法（POST, PUT, DELETE, MCP 等） |
| `path` | String | 请求路径或 `/mcp/<tool_name>` |
| `status` | Integer | HTTP 状态码或操作结果状态 |
| `detail` | JSON | 请求参数与执行元数据（10 类敏感键已递归脱敏） |

Sources: [dashboard/models.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/models.py), [dashboard/mcp/tools.py:126-151](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L126-L151)

### 2. 会话管理 (Session)
支持 30 天滑动有效期的 Bearer 令牌鉴权。

| 字段 | 类型 | 描述 |
| :--- | :--- | :--- |
| `token_digest` | String | 会话令牌的 SHA-256 十六进制摘要（绝不存储明文令牌） |
| `created_at` | DateTime | 创建时间 |
| `last_seen_at` | DateTime | 最后活跃时间（每满 5 分钟滑动续期 30 天 `expires_at`） |
| `expires_at` | DateTime | 会话过期时间 |
| `ip` | GenericIP | 客户端 IP 地址 |
| `revoked` | Boolean | 会话是否已被手动或轮换密钥吊销 |

Sources: [dashboard/models.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/models.py), [dashboard/mcp/tools.py:126-151](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L126-L151)

### 3. 登录尝试记录 (LoginAttempt)
用于防御暴力破解，限制每个 IP 每分钟最多尝试 5 次。

Sources: [README.md:88-92](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L88-L92), [dashboard/models.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/models.py)

## 外部连接与健康监测

Dashboard 并不直接拥有业务数据库的写权限，而是通过只读连接或 RPC 监控系统状态。

### 数据库连接拓扑
系统通过 `SK/sk.json` 配置连接到外部的 PostgreSQL 和 Redis。

```mermaid
sequenceDiagram
    participant U as User
    participant D as Dashboard
    participant R as Redis
    participant P as PostgreSQL
    U->>+D: Access /healthz
    D->>+R: PING
    R-->>D: PONG (Latency)
    deactivate D
    D->>+P: Check Schema 'tlmc'
    P-->>D: Schema Present
    D-->>U: 200 OK (JSON Status)
```

Sources: [dashboard/templates/dashboard/index.html:117-153](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/templates/dashboard/index.html#L117-L153), [README.md:15-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L15-L25)

## MCP 资源与数据映射

系统通过 Model Context Protocol (MCP) 将内部状态和远程数据映射为可供 AI 客户端读取的资源。

### 静态与动态资源映射
`dashboard/mcp/resources.py` 定义了如何将 URI 映射到具体的控制动作。

| URI 模板 | 描述 | 对应 RPC 动作 |
| :--- | :--- | :--- |
| `tlmc://status` | 管道状态概览 | `status` |
| `tlmc://config` | 活动静态配置 | `config.get` |
| `tlmc://problems/{id}` | 题目详情与历史 | `problems.get` |
| `tlmc://tasks/{id}` | 任务状态与回合 | `tasks.get` |

Sources: [dashboard/mcp/resources.py:1-53](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/resources.py#L1-L53)

## 存储安全性与脱敏逻辑

在处理数据持久化（尤其是审计日志）时，系统实现了严格的脱敏机制，确保敏感信息不会进入本地 SQLite 数据库。

```python
# 示例：在记录审计日志前对敏感字段进行递归脱敏
# 涉及字段：api_key, coding_plan_key, monitor_api_key, oauth_token, token
def _handle_audit_logs_list(args: dict[str, Any], _auth: McpAuthContext) -> dict[str, Any]:
    # 过滤与查询逻辑
    qs = AuditLog.objects.order_by("-ts", "-id")
    # ...
```

Sources: [dashboard/mcp/tools.py:126-151](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L126-L151), [README.zh-CN.md:71-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L71-L100)

## 总结

数据模型与本地存储模块在本项目中充当了“观察者”和“看门人”的角色。通过 SQLite 存储必要的管理元数据，并结合 Redis 实时控制通道，系统实现了对大规模分布式求解任务的轻量化监控与审计，同时保证了凭据处理的安全性。

---

## 相关章节

- [审计日志与安全机制](./05-audit-and-security.md)
