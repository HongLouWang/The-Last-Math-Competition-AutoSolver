---
title: "后端连接与健康检查"
outline: deep
---

# 后端连接与健康检查

<details>
<summary>关联源码文件</summary>

- [`dashboard/backends.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/backends.py)
- [`dashboard/views.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/views.py)

</details>

后端连接与健康检查模块是 TLMC AutoSolver Dashboard Server 的核心组件，负责监控 Django 服务及其依赖的后端服务（PostgreSQL 和 Redis）的连通性。该系统通过提供 JSON 接口、网页仪表盘以及 MCP 工具，确保运维人员和自动化系统能够实时掌握服务的运行状态。

该模块的主要职责是探测配置的数据库和缓存服务是否可用，并根据探测结果返回相应的健康状态码。这对于容器化部署（如 Docker 健康检查）和反向代理（如 Apache）的稳定性至关重要。

## 架构与数据流

健康检查系统采用拉取（Pull）模式。当客户端请求健康检查接口时，后端会即时触发对 PostgreSQL 和 Redis 的探测逻辑。

### 探测逻辑流程

```mermaid
graph TD
    A[客户端请求] --> B{请求类型}
    B -->|GET /healthz| C[调用 _collect_status]
    B -->|GET /| D[调用 index 视图]
    B -->|MCP Tool| E[handle_dashboard_healthz]
    C --> F[探测 PostgreSQL]
    C --> G[探测 Redis]
    F --> H[整合状态 Payload]
    G --> H
    H --> I{"require_backends=1?"}
    I -->|是| J{"后端异常?"}
    J -->|是| K[返回 503 Degraded]
    J -->|否| L[返回 200 OK]
    I -->|否| L
    D --> M[渲染 index.html 模板]
```
Sources: [dashboard/views.py:14-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/views.py#L14-L50), [dashboard/mcp/tools.py:102-104](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L102-L104)

## 核心探测组件

系统通过 `dashboard.backends` 模块实现对外部服务的轻量级探测。

### PostgreSQL 探测
探测逻辑通过尝试建立连接并检查特定的 `tlmc` schema 是否存在来判断数据库状态。如果未配置 `TLMC_PG_URL`，系统将标记为未配置（not configured）而非错误。
Sources: [dashboard/backends.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/backends.py), [dashboard/views.py:18-19](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/views.py#L18-L19)

### Redis 探测
Redis 探测对于本项目至关重要，因为 Redis 承载了签名 RPC 控制通道（`tlmc:ctl:*`）。探测器会发送 `PING` 命令并检查响应。
Sources: [dashboard/views.py:20-21](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/views.py#L20-L21), [README.zh-CN.md:73-75](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L73-L75)

### 探测状态数据结构
每次探测都会返回一个包含以下字段的字典：

| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `configured` | Boolean | 是否在 `SK/sk.json` 或环境变量中配置了连接字符串 |
| `ok` | Boolean | 探测是否成功（连接正常且响应符合预期） |
| `error_type` | String | 如果失败，记录异常类型（如 `OperationalError`） |
| `schema_present` | Boolean | (仅限 Postgres) 目标数据库中是否存在所需的 schema |

Sources: [dashboard/views.py:38-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/views.py#L38-L45), [dashboard/tests/test_basic.py:89-98](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/tests/test_basic.py#L89-L98)

## 访问接口

### 1. JSON 健康检查接口 (`/healthz`)
这是主要的自动化集成接口。

- **URL:** `/healthz`
- **参数:** `require_backends=1` (可选)。如果携带此参数且任一已配置的后端连接失败，接口将返回 HTTP 503。
- **默认行为:** 即使后端故障也返回 HTTP 200，以确保容器在后端瞬时重启时不会被编排系统误杀。

Sources: [dashboard/views.py:30-48](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/views.py#L30-L48)

### 2. 网页仪表盘 (Landing Page)
提供直观的视觉反馈，通过不同颜色的状态标签（Badge）显示服务状态。

```mermaid
graph TD
    subgraph UI_Components
    T1[Django ASGI 状态]
    T2[PostgreSQL 状态]
    T3[Redis 状态]
    end
    T1 --> B1{badge-ok}
    T2 --> B2{"badge-ok/warn/err"}
    T3 --> B3{"badge-ok/warn/err"}
```
Sources: [dashboard/templates/dashboard/index.html:105-155](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/templates/dashboard/index.html#L105-L155)

### 3. MCP 工具与资源
Dashboard Server 内置了 Model Context Protocol (MCP) 支持，允许 AI 客户端直接查询健康状态。

- **工具:** `dashboard_healthz` 调用后端探测逻辑并返回 JSON 结果。
- **资源:** `tlmc://status` 和 `tlmc://system/health` 提供系统守护进程和 Redis 水位线的只读视图。

Sources: [dashboard/mcp/tools.py:102-104](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L102-L104), [dashboard/mcp/resources.py:22-27](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/resources.py#L22-L27)

## 配置与安全性

健康检查所需的敏感信息均从 `SK/sk.json` 加载，或通过环境变量覆盖。

| 配置项 | 环境变量 | 说明 |
| :--- | :--- | :--- |
| `pg_url` | `TLMC_PG_URL` | PostgreSQL 连接字符串，用于 `/healthz` 探测 |
| `redis_url` | `TLMC_REDIS_URL` | Redis 连接字符串，用于控制通道和健康检查 |

Sources: [README.zh-CN.md:14-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L14-L25), [README.zh-CN.md:85-90](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L85-L90)

## 审计与监控
所有的写操作（包括通过 MCP 触发的操作）都会记录到 `AuditLog` 中。健康检查虽然通常是读操作，但系统会监控 `LoginAttempt` 以防止针对认证接口的暴力破解，每分钟每 IP 限制 5 次失败尝试。
Sources: [README.zh-CN.md:100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L100), [dashboard/mcp/tools.py:133-145](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L133-L145)

## 总结
后端连接与健康检查模块为 TLMC AutoSolver 提供了一层稳健的监控保障。通过解耦 Django 服务状态与后端依赖状态（通过 `require_backends` 参数），它既满足了容器编排的灵活性需求，又为运维人员提供了详尽的故障诊断信息。

---

## 相关章节

- [系统架构综述](./02-system-architecture.md)
