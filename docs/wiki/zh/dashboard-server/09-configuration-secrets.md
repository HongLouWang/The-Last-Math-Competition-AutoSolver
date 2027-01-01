---
title: "配置与密钥管理"
outline: deep
---

# 配置与密钥管理

<details>
<summary>关联源码文件</summary>

- [`config/settings.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/config/settings.py)
- [`config/secrets.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/config/secrets.py)

</details>

TLMC AutoSolver Dashboard Server 采用集中式的密钥管理机制，所有敏感配置均通过外部 JSON 文件或环境变量注入。该系统确保了后端服务与求解器（Solver）之间的安全通信，并为外部 AI 客户端提供了基于 MCP（Model Context Protocol）的安全访问通道。

## 核心配置文件 (`SK/sk.json`)

项目的主要配置信息存储在 `SK/sk.json` 文件中。该文件被 Git 忽略以防止密钥泄露。系统在启动时会加载此文件，并支持通过环境变量进行覆盖。

### 关键配置项说明

| 配置项 | 环境变量覆盖 | 描述 |
| :--- | :--- | :--- |
| `Django_Secret_Key` | `DJANGO_SECRET_KEY` | 用于 Django 签名和加密的随机密钥。 |
| `allowed_hosts` | `DJANGO_ALLOWED_HOSTS` | 允许的 HTTP Host 请求头列表。 |
| `csrf_trusted_origins` | `DJANGO_CSRF_TRUSTED_ORIGINS` | CSRF 保护的受信任来源列表。 |
| `pg_url` | `TLMC_PG_URL` | 只读 PostgreSQL 数据库连接字符串，用于健康检查。 |
| `redis_url` | `TLMC_REDIS_URL` | 必需的 Redis 连接，用于 RPC 控制通道和健康检查。 |
| `control_hmac_key` | `TLMC_CONTROL_HMAC_KEY` | 64 位十六进制共享密钥，用于对 Redis RPC 消息进行 HMAC 签名。 |
| `access_key_hash` | `DASHBOARD_ACCESS_KEY_HASH` | 浏览器访问密钥的 scrypt 哈希值。 |

Sources: [README.zh-CN.md:12-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L12-L25), [README.md:12-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L12-L25), [README.zh-CN.md:84-91](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L84-L91)

## 身份验证与访问控制

系统支持双模身份验证机制，主要用于 Web 界面访问和 MCP 远程调用。

### 访问密钥 (Access Key)
管理员可以通过运行 `python manage.py set_access_key` 生成或轮换共享的访问密钥。该操作会生成 scrypt 哈希并存入 `SK/sk.json`，同时吊销所有现有会话。

### 鉴权流程
1. **浏览器登录**：通过 `POST /api/auth/login` 提交明文密钥，换取为期 30 天的滑动 Session 令牌。
2. **MCP 鉴权**：支持 `Authorization: Bearer <secret>` 头部，secret 可以是有效的 Session 令牌或静态 Access Key。

```mermaid
graph TD
    A[客户端请求] --> B{"包含 Bearer Token?"}
    B -- 否 --> C[拒绝访问 401]
    B -- 是 --> D{"Token 类型?"}
    D -- Session Token --> E[验证 Session 有效性]
    D -- Access Key --> F[验证 SHA-256 摘要缓存]
    E -- 成功 --> G[授予访问权限]
    F -- 成功 --> G
    E -- 失败 --> H[记录失败并限流]
    F -- 失败 --> H
```

Sources: [README.zh-CN.md:81-88](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L81-L88), [README.md:84-91](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L84-L91), [README.zh-CN.md:100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L100)

## Redis RPC 控制通道与脱敏

Dashboard Server 作为一个中转层，不直接修改数据库，而是通过签名的 Redis RPC 动作与 `tlmc run control` 通信。

### 敏感数据自动脱敏
在审计日志（AuditLog）落库前，系统会自动递归脱敏以下敏感字段：
- `api_key`
- `coding_plan_key`
- `monitor_api_key`
- `oauth_token`
- `token` (GitHub PAT)

Sources: [README.zh-CN.md:92-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L92-L100), [dashboard/mcp/tools.py:779-796](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L779-L796), [dashboard/mcp/tools.py:1088-1110](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1088-L1110)

## MCP 工具与资源配置

系统内置了 77 个 MCP 工具，涵盖了 70 个 Facade RPC 动作。这些工具分为只读（Read）和写入（Write）两类，并带有严格的 JSON Schema 校验。

### 工具分类统计
| 类型 | 数量 | 描述 |
| :--- | :--- | :--- |
| 只读工具 (Read) | 37 | 获取状态、列表、统计等信息。 |
| 写入工具 (Write) | 40 | 更新配置、管理账号、触发任务等。 |
| **总计** | **77** | 1:1 覆盖 Facade 路由。 |

Sources: [dashboard/tests/test_mcp_tools.py:72-80](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/tests/test_mcp_tools.py#L72-L80), [README.zh-CN.md:100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L100)

### 静态资源 URI
系统通过 `tlmc://` 协议暴露只读资源，方便 AI 客户端直接获取系统状态。

```mermaid
sequenceDiagram
    participant Client as AI 客户端 (Cursor/Claude)
    participant MCP as MCP 服务器 (/mcp)
    participant Redis as Redis Streams
    participant Solver as TLMC Solver (Control)

    Client->>+MCP: POST /mcp (JSON-RPC 2.0)
    Note over MCP: 验证 Bearer Token
    MCP->>+Redis: XADD (签名 RPC 请求)
    Redis->>+Solver: 处理请求
    Solver-->>Redis: 返回结果
    deactivate Redis
    Redis-->>MCP: BLPOP (获取响应)
    deactivate MCP
    Note over MCP: 记录审计日志 (脱敏)
    MCP-->>Client: 200 OK (JSON 结果)
```

Sources: [dashboard/mcp/resources.py:22-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/resources.py#L22-L30), [README.zh-CN.md:100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L100), [dashboard/mcp/tools.py:1-40](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1-L40)

## 部署环境配置

项目支持 Docker 独立部署或宿主机部署，通过环境变量控制运行时行为。

### 运行时环境变量
- `DJANGO_DEBUG`: 是否开启调试模式（生产环境应关闭）。
- `DJANGO_WORKERS`: Uvicorn 工作进程数（建议 2+ 以支持并发）。
- `DJANGO_DB_PATH`: SQLite 数据库路径（用于存储 Session 和审计日志）。
- `DJANGO_STATIC_ROOT`: 静态资源收集路径。

Sources: [README.zh-CN.md:27-31](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L27-L31), [README.md:27-31](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L27-L31)

## 总结
TLMC Dashboard Server 的配置体系以安全为核心，通过 `SK/sk.json` 隔离密钥，利用 Redis HMAC 签名确保指令来源可靠，并结合 MCP 协议提供了标准化的运维接口。其自动脱敏机制和双模鉴权为多用户、多工具的协作环境提供了坚实的安全保障。

---

## 相关章节

- [部署指南](./08-deployment-guide.md)
