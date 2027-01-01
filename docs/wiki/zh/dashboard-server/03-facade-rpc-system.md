---
title: "Facade RPC 映射系统"
outline: deep
---

# Facade RPC 映射系统

<details>
<summary>关联源码文件</summary>

- [`dashboard/facade.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/facade.py)
- [`dashboard/control_client.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/control_client.py)

</details>

Facade RPC 映射系统是 TLMC Dashboard Server 的核心通信层，负责将外部的 HTTP 接口请求或 MCP（Model Context Protocol）工具调用转换为内部受保护的、经过签名的 Redis RPC 动作。该系统充当了前端控制台与后端解算器（Solver）之间的安全网关，确保所有操作都经过白名单过滤、签名验证以及敏感数据脱敏。

通过这种架构，Dashboard Server 无需直接访问 PostgreSQL 数据库或暴露解算器的 HTTP 端口，实现了组件间的解耦与安全隔离。

Sources: [dashboard/facade.py:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/facade.py#L1-L10), [README.zh-CN.md:71-80](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L71-L80)

## 1. 核心架构与数据流

Facade 系统的设计基于“白名单映射”机制。所有的外部请求首先进入 `dashboard/facade.py` 中定义的路由表，匹配成功后被封装为 Redis Streams 消息发送至 `tlmc:ctl:*` 通道。

### 1.1 系统交互流程

以下图表展示了一个典型的请求从触发到执行的生命周期：

```mermaid
graph TD
    User["用户/AI 客户端"]
    HTTP[HTTP API 接口]
    MCP[MCP 协议接口]
    Facade[Facade 路由映射]
    ControlClient[Control Client]
    Redis[(Redis Streams)]
    Solver[TLMC Solver Control]

    User --> HTTP
    User --> MCP
    HTTP --> Facade
    MCP --> Facade
    Facade --> ControlClient
    ControlClient --> Redis
    Redis --> Solver
    Solver -- 响应 --> Redis
    Redis -- 返回 --> ControlClient
    ControlClient -- 脱敏处理 --> Facade
    Facade -- JSON 响应 --> User
```

Sources: [dashboard/facade.py:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/facade.py#L1-L20), [README.zh-CN.md:81-90](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L81-L90)

### 1.2 异步 RPC 调用序列

系统使用 `ControlClient` 处理同步等待的异步 RPC 调用，并应用严格的超时控制（读操作 10s，写操作 30s）。

```mermaid
sequenceDiagram
    participant F as Facade / MCP
    participant C as ControlClient
    participant R as Redis (tlmc:ctl)
    participant S as Solver

    autonumber
    F->>+C: call(action, body, actor)
    Note over C: 生成唯一请求 ID & 签名
    C->>+R: XADD tlmc:ctl:req (发送请求)
    R->>+S: 监听并处理
    S-->>R: LPUSH tlmc:ctl:rep:{id} (写入结果)
    deactivate R
    C->>+R: BLPOP tlmc:ctl:rep:{id} (阻塞等待)
    R-->>C: 返回响应数据
    deactivate C
    C->>F: 返回结果 (或抛出 Timeout)
```

Sources: [dashboard/facade.py:18-22](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/facade.py#L18-L22), [dashboard/control_client.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/control_client.py)

## 2. 路由映射机制

Facade 系统通过 `_Route` 数据结构定义了 70 个以上的白名单路由。每个路由精确定义了 HTTP 方法、正则表达式路径、对应的内部 RPC 动作名称以及参数映射关系。

### 2.1 路由定义结构

| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `method` | `str` | HTTP 方法 (GET, POST, PUT, DELETE) |
| `pattern` | `re.Pattern` | 用于匹配 URL 的正则表达式 |
| `action` | `str` | 映射到的内部 RPC 动作标识 (如 `problems.list`) |
| `kind` | `str` | 动作类型："read" (只读) 或 "write" (写入/修改) |
| `param_map` | `dict` | 将正则捕获组映射为 RPC 请求体中的键 |

Sources: [dashboard/facade.py:25-33](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/facade.py#L25-L33)

### 2.2 典型路由示例

系统涵盖了从状态监控到复杂配置修改的全方位功能：

| 路径模式 | RPC 动作 | 类型 | 功能描述 |
| :--- | :--- | :--- | :--- |
| `^status$` | `status` | read | 获取流水线全局状态 |
| `^problems$` | `problems.list` | read | 过滤并列出题目 |
| `^config$` | `config.patch` | write | 修改系统配置 |
| `^routing/import$` | `routing.import` | write | 导入路由拓扑 |
| `^pause$` | `pause.set` | write | 设置全局暂停级别 |

Sources: [dashboard/facade.py:36-66](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/facade.py#L36-L66)

## 3. 安全与审计脱敏

Facade 系统不仅负责路由，还承担了关键的安全防护任务。

### 3.1 敏感字段脱敏

在所有操作记录到 `AuditLog`（审计日志）之前，系统会自动递归扫描并脱敏以下敏感字段：
- `api_key`
- `coding_plan_key`
- `monitor_api_key`
- `oauth_token`
- `token`

Sources: [README.zh-CN.md:78-81](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L78-L81), [dashboard/facade.py:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/facade.py#L1-L10)

### 3.2 鉴权与限流

- **分层鉴权**：`/api/v1/*` HTTP Facade 仅接受 30 天滑动 Session Bearer 令牌；`/mcp` 同时支持 Session 令牌与静态 Access Key 双模鉴权。
- **限流保护**：登录接口 `/api/auth/login` 与 `/mcp` 静态密钥直连受 `LoginAttempt` 保护，每分钟每 IP 限制 5 次失败尝试。
- **HMAC 签名**：所有发送至 Redis 的控制指令均使用 `control_hmac_key` 进行签名，防止指令篡改。

Sources: [README.zh-CN.md:88-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L88-L100)

## 4. MCP 工具集成

Facade RPC 系统被完整地暴露为 MCP 工具，允许 AI 客户端（如 Claude Code, Cursor）直接调用。

### 4.1 工具分类统计

根据测试用例和定义，MCP 层实现了与 Facade 1:1 的扁平化映射：

- **总工具数**：77 个
  - **只读工具 (Read)**：37 个 (对应 `kind="read"`)
  - **写入工具 (Write)**：40 个 (对应 `kind="write"`)
- **覆盖率**：完整覆盖了 70 个 Facade RPC 动作，并额外增加了 7 个本地工具（如审计日志查询、PDF 组装等）。

Sources: [dashboard/mcp/tools.py:1-80](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/tools.py#L1-L80), [dashboard/tests/test_mcp_tools.py:72-85](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/tests/test_mcp_tools.py#L72-L85)

### 4.2 资源映射 (URI Templates)

除了工具调用，系统还提供了只读资源映射，通过 `tlmc://` 协议访问：

| URI 模板 | 说明 | MIME 类型 |
| :--- | :--- | :--- |
| `tlmc://status` | 全局状态概览 | application/json |
| `tlmc://problems/{id}` | 题目详情与历史 | application/json |
| `tlmc://tasks/{id}` | 任务生命周期与回合 | application/json |
| `tlmc://tasks/{task_id}/report.pdf` | 编译后的 LaTeX 报告 | application/pdf |

Sources: [dashboard/mcp/resources.py:18-70](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/mcp/resources.py#L18-L70)

## 5. 总结

Facade RPC 映射系统是 TLMC 项目中实现“无状态 Web 端控制有状态后端”的关键。它通过严格的路由白名单、Redis 签名通信以及自动化的审计脱敏，构建了一个既灵活又安全的管理平面。无论是通过传统的 HTTP API 还是现代的 MCP 协议，所有操作最终都汇聚于此映射层，确保了系统行为的一致性与可追溯性。

Sources: [dashboard/facade.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/facade.py), [README.zh-CN.md](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md)

---

## 相关章节

- [MCP 服务器实现](./04-mcp-server-integration.md)
