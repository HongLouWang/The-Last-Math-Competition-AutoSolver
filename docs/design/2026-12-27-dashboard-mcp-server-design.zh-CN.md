# TLMC AutoSolver — Dashboard Streamable HTTP MCP 服务器架构设计规范

[English](./2026-12-27-dashboard-mcp-server-design.md)

- **日期：** 2026-12-27
- **状态：** 已实现（现行规范）
- **演进基础：**
  - `docs/design/2026-12-23-dashboard-control-and-pr-rework-design.zh-CN.md`
  - `docs/design/2026-12-25-dashboard-v2-fullstack-completion-design.zh-CN.md`
  - `docs/design/2026-12-26-unified-ai-routing-and-account-design.zh-CN.md`
- **覆盖范围：**
  1. `The-Last-Math-Competition-AutoSolver-Dashboard-Server`（`dashboard/mcp/` 无状态 Streamable HTTP `/mcp` 与 `/mcp/` 端点、双模 Bearer 鉴权、76 个 1:1 扁平 MCP 工具、只读 MCP 资源、敏感凭证脱敏审计、单元测试套件与接入文档）
  2. `The-Last-Math-Competition-AutoSolver`（主仓库架构设计规范与运维文档同步）

---

## 1. 背景与设计目标

为了让外部 AI 编码与运维客户端（如 Antigravity、Claude Code、Claude Desktop、Cursor 等）能够通过标准 Model Context Protocol (MCP) 直接观测 `tlmc` 运行态势、审阅 Lean 4 / LaTeX 证明产物与智能体执行轨迹、治理四层 AI 路由与凭证池、调度求解任务及审批人工 PR 提交，我们在 `Dashboard-Server` 上原生内置远端 Streamable HTTP MCP 服务。

### 1.1 核心目标

1. **客户端零安装远端接入（`/mcp`）：** 直接集成在 `Dashboard-Server` 的 ASGI 服务中暴露 `/mcp`（Streamable HTTP），客户端仅需配置 URL 与 `Authorization: Bearer <secret>` 请求头即可接入，无需在本地安装桥接脚本，也无需在服务器新开防火墙端口。
2. **多 Worker 与反向代理无状态兼容：** 采用符合 MCP Streamable HTTP 规范的无状态 JSON-RPC 传输模式，在 `Uvicorn` 多进程（`DJANGO_WORKERS=2+`）与 Apache `mod_proxy_http` 反代拓扑下无需粘性会话，彻底规避跨进程内存 `Mcp-Session-Id` 丢失与长连接 SSE 缓冲断连问题。
3. **零数据库迁移的双兼容 Bearer 鉴权：** 不引入新 Token 表，同时支持**现有 30 天滑动 `Session` 令牌**（`mcp:session-<id>`）与**静态 `Access Key`**（`mcp:access-key`，复用 `LoginAttempt` 防爆破限流并配备 5 分钟进程内 SHA-256 摘要校验缓存）。
4. **76 个 1:1 扁平独立工具（100% 业务对齐）：** 将 `Dashboard-Server` 全部业务能力（70 个 AutoSolver 控制通道动作——含分块组装的 `report.pdf` 读取——外加 6 个 Dashboard 本地健康探测、审计查询与会话治理动作）1:1 映射为参数扁平、强类型 JSON Schema 校验并附带标准安全注解（`annotations`）的独立 MCP Tools。
5. **全链路密钥脱敏与审计对齐：** 允许通过 MCP 创建或更新携带 `api_key`、`coding_plan_key`、`monitor_api_key`、`oauth_token` 及 GitHub PAT `token` 的账号凭证，同时在写入 `AuditLog`（`method="MCP"`, `path="/mcp/<tool_name>"`）前强制递归脱敏所有敏感字段，且永不回显任何已存明文密钥。

### 1.2 非目标与保留的安全不变量

- **不暴露核心求解器 HTTP 端口、不直写主库 PostgreSQL：** `AutoSolver` 继续保持零 HTTP 监听端口；MCP 的所有核心读写均经由 HMAC-SHA256 签名的 Redis Streams 控制通道（`tlmc:ctl:req` / `tlmc:ctl:rep:*`）完成。
- **不挂载至流水线内部沙箱智能体：** 本 MCP 服务严格定位于外部**运维控制与观测平面（Operator MCP）**。内部受 `isolation.py` 隔离的 Prover / Reviewer / Triage 智能体不会获得 Dashboard 凭证，且继续受项目路径与配置域名封锁保护。
- **零新增第三方 Python 运行时依赖：** 完全基于 Python 3.12 标准库与 Django 现有 HTTP/ORM 栈实现（`requirements.txt` 保持不变）。
- **保留受保护配置修改守卫：** `config_patch` 继续强制要求对受保护配置键（`isolation.*`、`upstream_repo`、`lean.*`、`accounts.refresh_*`、`accounts.rate_limit_*`、`control.*`）显式传入 `confirm: true` 与非空 `reason`。

---

## 2. 系统架构与请求数据流

```mermaid
sequenceDiagram
    participant Client as 外部 MCP 客户端
    participant Apache as Apache 反向代理 (:8080 / HTTPS)
    participant MCP as Dashboard-Server /mcp (Uvicorn Worker)
    participant SQLite as Dashboard SQLite (Session / LoginAttempt / AuditLog)
    participant Redis as 签名 Redis Streams (tlmc:ctl:*)
    participant Control as AutoSolver (tlmc run control)

    Client->>Apache: POST /mcp (Authorization: Bearer <token_or_key>)
    Apache->>MCP: 转发 JSON-RPC 2.0 请求
    MCP->>SQLite: 校验 Session 令牌 或 限流保护下的静态 Access Key
    alt 凭证缺失或无效
        MCP-->>Client: HTTP 401 Unauthorized (或限流 429 Retry-After: 60)
    else 鉴权通过 (mcp:session-<id> 或 mcp:access-key)
        alt 协议握手与元数据发现 (initialize, ping, tools/list, resources/list)
            MCP-->>Client: HTTP 200 application/json (JSON-RPC 响应)
        else 工具调用或资源读取 (tools/call, resources/read)
            MCP->>Redis: 通过 ControlClient 发送签名 RPC (或查询本地 SQLite)
            Redis->>Control: 校验 HMAC + 时间戳 + Nonce 并执行 Action
            Control-->>Redis: 返回签名响应 (200 数据 或 业务错误)
            Redis-->>MCP: 验签并解析响应
            opt 写操作工具 (共 40 个写工具)
                MCP->>SQLite: 写入 AuditLog(method="MCP", path="/mcp/<tool>", 脱敏 detail)
            end
            MCP-->>Client: HTTP 200 application/json (MCP 工具结果 / isError)
        end
    end
```

### 2.1 `Dashboard-Server` 代码模块划分

| 文件路径 | 职责说明 |
|---|---|
| `dashboard/mcp/__init__.py` | 包入口，导出 `mcp_endpoint` 视图。 |
| `dashboard/mcp/auth.py` | 双模 Bearer 鉴权器（`McpAuthContext`）、基于 `LoginAttempt` 的 IP 防爆破限流、以及静态 `Access Key` 的 5 分钟进程内 SHA-256 摘要校验缓存。 |
| `dashboard/mcp/schemas.py` | JSON Schema 构建辅助函数与严格入参校验器（类型、枚举、数值区间校验，以及对齐 `_StrictBody` 的未知字段拒绝）。 |
| `dashboard/mcp/tools.py` | 全部 76 个扁平 `McpToolSpec` 的注册表（名称、描述、`inputSchema`、`annotations`、读写类别与执行分派），复用 `dashboard/facade.py` 的控制客户端、PDF 组装与脱敏逻辑。 |
| `dashboard/mcp/resources.py` | 只读 MCP 资源列表（`resources/list`）、URI 模板列表（`resources/templates/list`）与读取处理器（`resources/read`）。 |
| `dashboard/mcp/views.py` | 无状态 Streamable HTTP Django 视图，处理 `POST /mcp`（及 `/mcp/`）、单条/批量/通知 JSON-RPC 2.0 报文，并对 `GET`/`DELETE` 返回 `405`。 |
| `dashboard/urls.py` | 注册 `path("mcp", ...)` 与 `path("mcp/", ...)`。 |
| `dashboard/facade.py` | 导出公共 `get_control_client()`、`assemble_task_pdf_bytes()`、`sanitize_audit_payload()` 与 `build_audit_detail()`，使 REST 与 MCP 共用唯一实现。 |
| `dashboard/tests/test_mcp.py` | 完整单元测试（握手协商、双模鉴权与限流缓存、全部 76 个工具 Schema 与调用透传、密钥脱敏审计、`report.pdf` 二进制资源、错误码覆盖）。 |

---

## 3. 无状态 Streamable HTTP 协议规范

### 3.1 HTTP 方法与请求头规则

- **路由兼容：** 同时挂载 `/mcp` 与 `/mcp/`（`@csrf_exempt`），防止客户端配置多带或少带尾部斜杠时触发 Django `301` 重定向导致 `POST` 请求体丢失。
- **`POST /mcp`：**
  - 请求体大小上限 `MAX_BODY_BYTES = 1024 * 1024`（1 MiB），超限返回 HTTP `413` JSON `{"error": "payload_too_large", "detail": "body exceeds 1 MiB"}`。
  - 在解析和执行任何 JSON-RPC 方法（包括 `initialize`）之前强制校验 `Authorization: Bearer <secret>`；缺失或无效一律返回 HTTP `401` JSON `{"error": "unauthorized"}`。
  - 支持单条 JSON-RPC 2.0 对象或非空 JSON-RPC 2.0 批量数组：
    - 若报文仅包含 JSON-RPC 通知（无 `"id"` 字段，如 `notifications/initialized`、`notifications/cancelled`），按 MCP Streamable HTTP 规范返回 **HTTP `202 Accepted`** 空响应体；
    - 若报文包含至少一条请求（带 `"id"` 字段），返回 **HTTP `200 OK`**（`Content-Type: application/json`，`Cache-Control: no-store`），单条输入对应单条 JSON-RPC 响应对象，批量输入对应响应数组。
- **`GET /mcp` 与 `DELETE /mcp`：**
  - 先完成 Bearer 鉴权（未授权返回 `401`），随后按 MCP 无状态服务端规范返回 **HTTP `405 Method Not Allowed`**（`Allow: POST, OPTIONS`），明确告知客户端无需建立长连接 SSE 监听流，也无需发送会话销毁请求。
- **`OPTIONS /mcp`：** 由 `django-cors-headers` 按白名单 `CORS_ALLOWED_ORIGINS` 处理（绝不开放 `*`）。

### 3.2 支持的 JSON-RPC 2.0 方法

| 方法名 | 行为规范 |
|---|---|
| `initialize` | 协议版本协商：若客户端 `params.protocolVersion` 属于 `{"2025-06-18", "2025-03-26", "2024-11-05"}` 则原样回显，否则返回 `"2025-06-18"`。声明 `capabilities: {"tools": {"listChanged": false}, "resources": {"subscribe": false, "listChanged": false}}` 与 `serverInfo: {"name": "tlmc-dashboard-mcp", "version": "1.0.0"}`。 |
| `notifications/initialized` | 客户端初始化完成通知，返回 `202 Accepted`。 |
| `notifications/cancelled` | 客户端取消通知，返回 `202 Accepted`。 |
| `ping` | 心跳探测，返回 `{}`。 |
| `tools/list` | 单页完整返回全部 76 个工具定义 `{"tools": [...]}`（含 `name`、`description`、`inputSchema`、`annotations`）。 |
| `tools/call` | 校验 `params.name` 与 `params.arguments`（缺省 `{}`），执行工具，对写工具写入脱敏 `AuditLog`；成功返回 `{"content": [...], "structuredContent": ..., "isError": false}`，业务错误返回 `{"content": [{"type": "text", "text": ...}], "isError": true}`。 |
| `resources/list` | 返回静态根资源列表（`tlmc://status`、`tlmc://quota`、`tlmc://system/health`、`tlmc://config`）。 |
| `resources/templates/list` | 返回参数化资源模板列表（`tlmc://problems/{id}`、`tlmc://tasks/{id}`、`tlmc://tasks/{task_id}/artifacts/{path}`、`tlmc://tasks/{task_id}/report.pdf`、`tlmc://prs/{id}`）。 |
| `resources/read` | 解析 `params.uri` 并返回 `{"contents": [{"uri": ..., "mimeType": ..., "text": ...}]}`（`report.pdf` 返回 base64 `"blob"`）。 |

---

## 4. 双模 Bearer 鉴权与防爆破缓存机制

`authenticate_mcp_request(request)` 从 `Authorization: Bearer <raw_secret>` 提取凭证并构造 `McpAuthContext`：

```python
@dataclass(frozen=True)
class McpAuthContext:
    mode: Literal["session", "access_key"]
    session: Session | None
    actor: str          # "mcp:session-<pk>" 或 "mcp:access-key"
    ip: str
```

### 4.1 校验优先级与安全细节

1. **优先匹配 `Session` 会话表（SHA-256 索引快速查找）：**
   - 计算 `digest = token_digest(raw_secret)` 查询 `Session.objects.filter(token_digest=digest, revoked=False, expires_at__gt=now).first()`。
   - 命中时复用与 `TokenAuthMiddleware` 一致的 1 小时节流滑动续期逻辑（续期 `SESSION_TTL_DAYS`），返回 `McpAuthContext(mode="session", session=sess, actor=f"mcp:session-{sess.pk}", ip=ip)`。
2. **回退匹配静态 `Access Key`（防爆破限流 + SHA-256 摘要短时缓存）：**
   - 若服务端未配置 `settings.ACCESS_KEY_HASH`，直接返回 `401 Unauthorized`。
   - 检查 `LoginAttempt`：若当前客户端 IP 在最近 60 秒内失败次数 `>= 5`（`MAX_FAILURES_PER_MINUTE`），直接返回 **HTTP `429 Too Many Requests`**（附 `Retry-After: 60`）。
   - 查询进程内缓存 `_VERIFIED_KEY_CACHE: dict[tuple[str, str], float]`，键为 `(token_digest(raw_secret), stored_hash)`（绝不在内存中保存明文 Key）：
     - 命中且未超过 `time.monotonic()`（TTL 300 秒，容量上限 64 条）时，免除重复执行高 CPU 开销的 `scrypt`，直接放行并返回 `actor="mcp:access-key"`；
     - 未命中时调用常量时间 `verify_key(raw_secret, stored_hash)`：校验通过则写入 300 秒摘要缓存并放行；校验失败则记录 `LoginAttempt(ip=ip, ok=False)` 与 `AuditLog(status=401, method="MCP", detail={"ip": ip, "auth": "invalid_bearer"})`，返回 `401`。
   - 由于缓存键绑定了 `stored_hash`，一旦管理员通过 `manage.py set_access_key` 轮换密钥，旧缓存立即自动失效。

---

## 5. 全量 1:1 扁平工具目录（共 76 个：36 个只读 + 40 个写入）

所有工具名将控制通道 Action 名称中的 `.` 统一替换为 `_`，严格满足 `^[a-z0-9_]{1,64}$`。所有工具的 `inputSchema` 均声明 `additionalProperties: false`，并携带标准 MCP `annotations`：
- 只读工具：`{"readOnlyHint": true, "destructiveHint": false, "idempotentHint": true, "openWorldHint": false}`
- 写入工具：`{"readOnlyHint": false, "destructiveHint": <删除/重置/吊销/覆盖类为 true>, "idempotentHint": <bool>, "openWorldHint": <含外部网络探测时为 true>}`

### 5.1 全局态势、系统健康与启停控制（7 个：6 读 / 1 写）

| 工具名称 | 类别 | 底层目标 | 参数说明（`*` 为必填） |
|---|---|---|---|
| `status` | 读 | RPC `status` | *(无)* |
| `quota` | 读 | RPC `quota` | *(无)* |
| `system_health` | 读 | RPC `system.health` | *(无)* |
| `sync_runs_list` | 读 | RPC `sync_runs.list` | `limit` (1..200, 默认 50), `offset` (>=0, 默认 0) |
| `events_list` | 读 | RPC `events.list` | `after_id` (>=0, 默认 0), `limit` (1..200, 默认 100) |
| `dashboard_healthz` | 读 | 本地 `/healthz` 探针 | *(无)* — 通过 `dashboard.backends` 探测 PG 与 Redis 连通性 |
| `pause_set` | 写 | RPC `pause.set` | `level*` (`"none"` \| `"drain"` \| `"stop"`) |

### 5.2 猜想题目、求解任务、PR 与返工控制（15 个：8 读 / 7 写）

| 工具名称 | 类别 | 底层目标 | 参数说明（`*` 为必填） |
|---|---|---|---|
| `problems_list` | 读 | RPC `problems.list` | `local_status`, `upstream_status`, `triaged` (bool), `min_triage` (0..1), `max_triage` (0..1), `q`, `limit` (1..200, 默认 50), `offset` (>=0, 默认 0) |
| `problems_get` | 读 | RPC `problems.get` | `id*` (1..11 位字符串，如 `"20260300001"`) |
| `problems_unprovable_report` | 读 | RPC `problems.unprovable_report` | `id*` (1..11 位字符串) |
| `problems_reset` | 写 | RPC `problems.reset` | `id*` (1..11 位字符串) |
| `tasks_list` | 读 | RPC `tasks.list` | `state`, `problem_id`, `limit` (1..200, 默认 50), `offset` (>=0, 默认 0) |
| `tasks_get` | 读 | RPC `tasks.get` | `id*` (任务 UUID 字符串) |
| `tasks_resume` | 写 | RPC `tasks.resume` | `task_id*` (任务 UUID) |
| `tasks_pin` | 写 | RPC `tasks.pin` | `task_id*` (UUID), `profile_name*` (1..64), `account_name` (1..64, 可选) |
| `tasks_unpin` | 写 | RPC `tasks.unpin` | `task_id*` (UUID) |
| `prs_list` | 读 | RPC `prs.list` | `state`, `problem_id`, `has_rejection` (bool), `limit` (1..200, 默认 50), `offset` (>=0, 默认 0) |
| `prs_get` | 读 | RPC `prs.get` | `id*` (整数 >=1，PR 编号) |
| `rework_settings` | 读 | RPC `rework.settings` | *(无)* |
| `rework_unlock` | 写 | RPC `rework.unlock` | `problem_id*` (1..11), `limit` (整数 >=1, 可选) |
| `rework_set_limit` | 写 | RPC `rework.set_limit` | `problem_id*` (1..11), `limit` (整数 \| null, >=1, 可选) |
| `submissions_approve` | 写 | RPC `submissions.approve` | `task_id*` (任务 UUID) |

### 5.3 证明产物与智能体上下文检索（6 个：6 读 / 0 写）

| 工具名称 | 类别 | 底层目标 | 参数说明（`*` 为必填） |
|---|---|---|---|
| `artifacts_list` | 读 | RPC `artifacts.list` | `task_id*` (UUID), `source` (默认 `"workspace"`，或 `"round-<n>"`) |
| `artifacts_read_text` | 读 | RPC `artifacts.read_text` | `task_id*` (UUID), `path*` (相对路径，如 `"submission/Main.lean"`), `source` (默认 `"workspace"`) |
| `artifacts_read_pdf` | 读 | RPC `artifacts.read_pdf_chunk`（分块组装） | `task_id*` (UUID), `source` (默认 `"workspace"`), `include_base64` (bool, 默认 `false`)。始终返回 `{"task_id", "source", "size_bytes", "sha256"}`；当 `include_base64=true` 时额外附加 MCP `resource` 内容块（`mimeType: "application/pdf"`, `blob: "<base64>"`，上限 20 MiB）。 |
| `ctx_runs` | 读 | RPC `ctx.runs` | `task_id`, `problem_id`, `role`, `agent`, `limit` (1..200, 默认 50), `offset` (>=0, 默认 0) |
| `ctx_steps` | 读 | RPC `ctx.steps` | `run_id*` (整数 >=1), `kind` (`"thinking"` \| `"text"` \| `"tool_call"` \| `"tool_result"`), `limit` (1..200, 默认 100), `offset` (>=0, 默认 0) |
| `ctx_search` | 读 | RPC `ctx.search` | `q*` (非空检索词), `problem_id`, `task_id`, `agent`, `kind`, `limit` (1..100, 默认 30) |

### 5.4 供应商与 6 费率模型目录（8 个：2 读 / 6 写）

| 工具名称 | 类别 | 底层目标 | 参数说明（`*` 为必填） |
|---|---|---|---|
| `routing_capabilities` | 读 | RPC `routing.capabilities` | *(无)* |
| `providers_list` | 读 | RPC `providers.list` | `kind` (`"subscription"` \| `"metered_api"`), `enabled_only` (bool, 默认 `false`) |
| `providers_create` | 写 | RPC `providers.create` | `id*`, `display_name*`, `protocol*`, `base_url*`, `custom_headers` (对象), `enabled` (默认 `true`), `models` (6 费率模型数组) |
| `providers_update` | 写 | RPC `providers.update` | `id*`, `display_name`, `protocol`, `base_url`, `custom_headers`, `enabled` |
| `providers_delete` | 写 | RPC `providers.delete` | `id*` |
| `providers_discover_models` | 写 | RPC `providers.discover_models` | `provider_id*`, `account_name`, `api_key` *(审计自动脱敏)*, `save` (默认 `true`) |
| `providers_upsert_model` | 写 | RPC `providers.upsert_model` | `provider_id*`, `model_id*`, `display_name`, `input_per_1m_usd`, `output_per_1m_usd`, `cache_hit_per_1m_usd`, `cache_miss_per_1m_usd`, `cache_write_30m_per_1m_usd`, `cache_write_12h_per_1m_usd`, `source` (默认 `"manual"`) |
| `providers_delete_model` | 写 | RPC `providers.delete_model` | `provider_id*`, `model_id*` |

### 5.5 推理账号池与 OAuth 登录引导（15 个：3 读 / 12 写）

| 工具名称 | 类别 | 底层目标 | 参数说明（`*` 为必填） |
|---|---|---|---|
| `accounts_list` | 读 | RPC `accounts.list` | `provider_id`, `status` |
| `accounts_get` | 读 | RPC `accounts.get` | `name*` (1..64), `snapshots_limit` (1..200, 默认 48) |
| `accounts_create` | 写 | RPC `accounts.create` | `name*`, `provider_id*`, `auth_method` (`"cli_oauth"` \| `"coding_plan_key"` \| `"api_key"`), `api_key`, `coding_plan_key`, `monitor_api_key`, `oauth_token` *(按认证方式选填，审计全部脱敏)*, `region` (`"cn"` \| `"global"`), `priority` (默认 100), `max_concurrent` (默认 2), `weekly_min`, `five_hour_min`, `daily_token_limit`, `weekly_token_limit`, `daily_budget_usd`, `weekly_budget_usd`, `daily_request_limit`, `overwrite` (默认 `false`) |
| `accounts_update` | 写 | RPC `accounts.update` | `name*`, `priority`, `max_concurrent`, `weekly_min`, `five_hour_min`, `daily_token_limit`, `weekly_token_limit`, `daily_budget_usd`, `weekly_budget_usd`, `daily_request_limit`, `region`, `api_key`, `coding_plan_key`, `monitor_api_key` *(密钥字段审计自动脱敏)* |
| `accounts_enable` | 写 | RPC `accounts.enable` | `name*` |
| `accounts_disable` | 写 | RPC `accounts.disable` | `name*`, `reason` (默认 `"manual disable"`) |
| `accounts_refresh` | 写 | RPC `accounts.refresh` | `name*` |
| `accounts_refresh_all` | 写 | RPC `accounts.refresh_all` | *(无)* |
| `accounts_import_ambient` | 写 | RPC `accounts.import_ambient` | `prefix` (默认 `"ambient"`), `overwrite` (默认 `true`) |
| `accounts_test_connection` | 写 | RPC `accounts.test_connection` | `name`, `provider_id`, `api_key`, `coding_plan_key`, `region` *(密钥字段审计自动脱敏)* |
| `accounts_remove` | 写 | RPC `accounts.remove` | `name*`, `force` (默认 `false`), `purge_sandbox` (默认 `false`) |
| `accounts_login_start` | 写 | RPC `accounts.login.start` | `name*`, `provider_id*`, `priority` (默认 100), `max_concurrent` (默认 2), `weekly_min`, `five_hour_min`, `daily_token_limit`, `weekly_token_limit`, `daily_request_limit`, `overwrite` (默认 `true`), `monitor_api_key` *(脱敏)*, `region`, `target` |
| `accounts_login_status` | 读 | RPC `accounts.login.status` | `session_id*` (8..64 位字符串) |
| `accounts_login_input` | 写 | RPC `accounts.login.input` | `session_id*` (8..64 位字符串), `text*` *(授权码输入，审计自动脱敏)* |
| `accounts_login_cancel` | 写 | RPC `accounts.login.cancel` | `session_id*` (8..64 位字符串) |

### 5.6 Agent Profile、角色路由与拓扑导入导出（9 个：4 读 / 5 写）

| 工具名称 | 类别 | 底层目标 | 参数说明（`*` 为必填） |
|---|---|---|---|
| `profiles_list` | 读 | RPC `profiles.list` | *(无)* |
| `profiles_create` | 写 | RPC `profiles.create` | `name*`, `coding_agent*`, `provider_id*`, `model_id*`, `thinking_effort`, `description`, `allowed_accounts` (账号名数组) |
| `profiles_update` | 写 | RPC `profiles.update` | `name*`, `new_name`, `coding_agent`, `provider_id`, `model_id`, `thinking_effort`, `description`, `allowed_accounts` |
| `profiles_delete` | 写 | RPC `profiles.delete` | `name*` |
| `roles_list` | 读 | RPC `roles.list` | *(无)* |
| `roles_update` | 写 | RPC `roles.update` | `role*` (`"triage"` \| `"prover"` \| `"reviewer"` \| `"rework"`), `enabled`, `follow_role`, `steps` (Profile 名数组), `selection_policy`, `weekly_min`, `five_hour_min`, `timeout_hours`, `extra_options` (对象) |
| `routing_revisions` | 读 | RPC `routing.revisions` | `limit` (1..200, 默认 50), `offset` (>=0, 默认 0) |
| `routing_export` | 读 | RPC `routing.export` | *(无)* — 对齐 `ControlServer` 的 `kind="read"`，始终返回不含任何密钥的脱敏拓扑 JSON |
| `routing_import` | 写 | RPC `routing.import` | `bundle*` (拓扑对象), `overwrite` (默认 `false`) |

### 5.7 独立 GitHub 凭证池（7 个：1 读 / 6 写）

| 工具名称 | 类别 | 底层目标 | 参数说明（`*` 为必填） |
|---|---|---|---|
| `github_list` | 读 | RPC `github.list` | *(无)* |
| `github_create` | 写 | RPC `github.create` | `name*`, `github_id*`, `token*` *(PAT，审计自动脱敏)*, `fork_repo`, `can_sync` (默认 `true`), `can_submit` (默认 `false`), `priority` (默认 100), `max_concurrent` (默认 8), `min_remaining_ratio` (默认 `0.05`), `overwrite` (默认 `false`) |
| `github_update` | 写 | RPC `github.update` | `name*`, `github_id`, `fork_repo`, `token` *(审计自动脱敏)*, `can_sync`, `can_submit`, `priority`, `max_concurrent`, `min_remaining_ratio` |
| `github_enable` | 写 | RPC `github.enable` | `name*` |
| `github_disable` | 写 | RPC `github.disable` | `name*`, `reason` (默认 `"manual disable"`) |
| `github_test` | 写 | RPC `github.test` | `name`, `token` *(审计自动脱敏)*, `github_id`, `fork_repo` |
| `github_remove` | 写 | RPC `github.remove` | `name*`, `force` (默认 `false`) |

### 5.8 静态系统配置（4 个：3 读 / 1 写）

| 工具名称 | 类别 | 底层目标 | 参数说明（`*` 为必填） |
|---|---|---|---|
| `config_get` | 读 | RPC `config.get` | *(无)* |
| `config_schema` | 读 | RPC `config.schema` | *(无)* |
| `config_revisions` | 读 | RPC `config.revisions` | `limit` (1..200, 默认 50) |
| `config_patch` | 写 | RPC `config.patch` | `patch*` (对象), `confirm` (默认 `false`), `reason` (默认 `""`) |

### 5.9 本地审计日志与会话治理（5 个：3 读 / 2 写）

| 工具名称 | 类别 | 底层目标 | 参数说明（`*` 为必填） |
|---|---|---|---|
| `audit_logs_list` | 读 | 本地 `AuditLog` 表 | `limit` (1..200, 默认 50), `offset` (>=0, 默认 0), `method` (如 `"MCP"`, `"POST"`), `status` (整数), `session_id` (整数), `q` (关键字) |
| `auth_me` | 读 | 本地 `McpAuthContext` | *(无)* — 返回 `{"ok": true, "auth_mode": "session" \| "access_key", "actor": ..., "session_id": int \| null, "expires_at": iso \| null}` |
| `auth_sessions_list` | 读 | 本地 `Session` 表 | *(无)* — 返回全部会话列表（静态 `access_key` 模式下各行 `is_current` 均为 `false`） |
| `auth_session_revoke` | 写 | 本地 `Session` 表 | `session_id*` (整数 >=1) — 吊销指定会话（不存在时返回 `404` 业务错误） |
| `auth_sessions_revoke_others` | 写 | 本地 `Session` 表 | *(无)* — `session` 模式下吊销除当前会话外的全部活跃会话；静态 `access_key` 模式下吊销全部未吊销的浏览器/TUI 会话 |

---

## 6. 只读 MCP 资源（Resources & URI Templates）

为便于在 MCP 客户端中使用 `@` 直接引用实时上下文，`/mcp` 同步暴露：

### 6.1 静态资源（`resources/list`）

| URI | 名称 | MIME 类型 | 底层动作 |
|---|---|---|---|
| `tlmc://status` | 流水线全局运行态势 | `application/json` | `status` |
| `tlmc://quota` | 托管推理配额与费用池 | `application/json` | `quota` |
| `tlmc://system/health` | 守护进程心跳与 Redis 水位线 | `application/json` | `system.health` |
| `tlmc://config` | 当前静态系统配置 | `application/json` | `config.get` |

### 6.2 参数化资源模板（`resources/templates/list`）

| URI 模板 | 名称 | MIME 类型 | 底层动作 |
|---|---|---|---|
| `tlmc://problems/{id}` | 猜想详情与历史记录 | `application/json` | `problems.get(id)` |
| `tlmc://tasks/{id}` | 任务状态、轮次与提交信息 | `application/json` | `tasks.get(id)` |
| `tlmc://prs/{id}` | PR 详情与拒稿反馈 | `application/json` | `prs.get(int(id))` |
| `tlmc://tasks/{task_id}/artifacts/{path}` | 任务文本产物（`Main.lean`、`report.tex` 等） | `text/plain` | `artifacts.read_text(task_id, path)` |
| `tlmc://tasks/{task_id}/report.pdf` | 任务编译后的数学报告（`report.pdf`） | `application/pdf` | 分块组装 `artifacts.read_pdf_chunk` 并以 base64 `blob` 返回 |

---

## 7. 审计脱敏与分层错误映射

### 7.1 敏感凭证脱敏与 `AuditLog` 零迁移兼容

全部 **40 个写入工具** 执行后（无论成功或返回业务错误）均写入 `dashboard.models.AuditLog`（复用现有 `method: CharField(8)` 与 `path: CharField(200)`，无需数据库迁移）：

- `session`：`auth.session`（静态 `access_key` 鉴权时为 `None`）
- `method`：`"MCP"`（可在 Web / TUI 审计页或 `audit_logs_list(method="MCP")` 直接筛选）
- `path`：`f"/mcp/{tool_name}"`（例如 `"/mcp/accounts_create"`）
- `status`：成功为 `200`，业务失败为对应状态码（`400` / `404` / `409` / `422` / `503` / `504`）
- `detail`：调用公共 `build_audit_detail(action, arguments)` 并附加 `{"auth": auth.mode}`：
  - `config.patch` 仅记录 `keys`、`confirm`、`reason[:300]` 与 `auth`；
  - 其余写操作对匹配 `_REDACTED_BODY_KEYS`（`api_key`、`zai_api_key`、`coding_plan_key`、`monitor_api_key`、`oauth_token`、`token`、`text`、`code`、`password`、`secret`，大小写不敏感）的键递归替换为 `"[REDACTED]"`。

### 7.2 分层错误处理规范

| 层级 | 错误触发条件 | 响应格式 |
|---|---|---|
| **HTTP 传输与鉴权** | 缺失或无效 Bearer 令牌 | HTTP `401` JSON `{"error": "unauthorized"}` |
| **HTTP 传输与鉴权** | Access Key 触发防爆破限流（单 IP 每分钟失败 >=5 次） | HTTP `429` JSON `{"error": "rate_limited", "detail": "too many failed attempts"}` + `Retry-After: 60` |
| **HTTP 传输** | `GET /mcp` 或 `DELETE /mcp` | HTTP `405` JSON `{"error": "method_not_allowed", "detail": "stateless MCP endpoint supports POST only"}` |
| **HTTP 传输** | 请求体超过 1 MiB | HTTP `413` JSON `{"error": "payload_too_large", "detail": "body exceeds 1 MiB"}` |
| **JSON-RPC 报文层** | 非法 JSON | HTTP `200` JSON-RPC error `code: -32700` (`Parse error`) |
| **JSON-RPC 报文层** | 缺少 `jsonrpc: "2.0"` / 空批量数组 / 非对象元素 | HTTP `200` JSON-RPC error `code: -32600` (`Invalid Request`) |
| **JSON-RPC 路由层** | 未知 JSON-RPC 方法 | HTTP `200` JSON-RPC error `code: -32601` (`Method not found`) |
| **JSON-RPC 参数层** | 未知工具名、非法资源 URI 或违反 `inputSchema` 校验 | HTTP `200` JSON-RPC error `code: -32602` (`Invalid params`)（附字段级错误说明） |
| **工具业务执行层** | `ControlCallError(status, code, detail)`、Redis 未配置（`503`）或本地 `Session` 不存在（`404`） | HTTP `200` JSON-RPC result `{"isError": true, "content": [{"type": "text", "text": "{\"error\": \"<code>\", \"status\": <status>, \"detail\": \"<detail>\"}"}]}`，确保外部 AI 模型可读懂报错并自我修正 |

---

## 8. 客户端接入配置与测试验证矩阵

### 8.1 客户端接入配置示例（Antigravity / Claude Code / Cursor）

```json
{
  "mcpServers": {
    "tlmc": {
      "type": "http",
      "url": "https://<YOUR_DASHBOARD_HOST>/mcp",
      "headers": {
        "Authorization": "Bearer <YOUR_ACCESS_KEY_OR_SESSION_TOKEN>"
      }
    }
  }
}
```

### 8.2 单元测试矩阵（`dashboard/tests/test_mcp.py`）

1. **握手与无状态报文：** `initialize` 版本协商（`2025-06-18` / `2025-03-26` / 回退）、`notifications/initialized` 返回 `202 Accepted`、`ping`、JSON-RPC 批量请求、`/mcp` 与 `/mcp/` 一致性、`GET`/`DELETE` 返回 `405`、>1 MiB 返回 `413` 以及 `-32700` / `-32600` / `-32601` / `-32602` 错误码。
2. **双模鉴权与防爆破缓存：** 有效 `Session` 令牌（`actor="mcp:session-<id>"` 与滑动续期）、有效静态 `Access Key`（`actor="mcp:access-key"`、SHA-256 摘要缓存命中免 `scrypt` 重算、轮换 `ACCESS_KEY_HASH` 立即失效）、缺失/过期/已吊销凭证返回 `401`、连续 5 次错误 Access Key 触发 `429`。
3. **76 工具目录与 Schema 完整性：** 断言工具精确数量（76 = 36 读 + 40 写）、名称正则合法性（`^[a-z0-9_]{1,64}$`）、`additionalProperties: false`、`annotations.readOnlyHint` 一致性、未知或越界参数拒绝（`-32602`）、以及各领域工具向 `ControlClient` 的参数透传。
4. **敏感凭证审计脱敏：** 验证 `accounts_create`（含 `api_key` / `coding_plan_key` / `oauth_token`）、`github_create`（含 `token`）、`accounts_login_input`（含 `text`）与 `config_patch` 写入 `AuditLog(method="MCP", path="/mcp/<tool>")` 时零明文泄露，且可通过 `audit_logs_list(method="MCP")` 检索。
5. **产物、PDF 组装与资源读取：** 验证 `artifacts_read_pdf` 的纯元数据模式（`include_base64=false`）与内嵌 PDF Blob 模式（`include_base64=true`）、20 MiB 上限保护，以及 `resources/list`、`resources/templates/list`、`resources/read` 全路径覆盖。

> **说明（2026-12-29）：** 工具目录此后已随只读工具 `stats` 扩展为 77 个（37 读 + 40 写），详见 [2026-12-29-statistics-page-design.zh-CN.md](./2026-12-29-statistics-page-design.zh-CN.md)。
