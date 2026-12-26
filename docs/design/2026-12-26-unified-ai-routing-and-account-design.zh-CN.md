# TLMC AutoSolver — 统一 AI 路由、供应商/模型目录与账号治理架构设计规范

[English](./2026-12-26-unified-ai-routing-and-account-design.md)

- **日期：** 2026-12-26
- **状态：** 已实现（阶段 1–4 已在 AutoSolver、Dashboard-Server、Frontend 与 Terminal 全栈落地）
- **演进 / 替代：**
  - `docs/design/2026-12-23-account-manager-design.md`
  - `docs/design/2026-12-26-decouple-coding-agent-and-account-design.md`
- **覆盖范围：** 跨四端全栈重构：
  1. `The-Last-Math-Competition-AutoSolver`（PostgreSQL 数据模型、路由/配额/计费引擎、`worker`、`pr-rework`、Control RPC、CLI）
  2. `The-Last-Math-Competition-AutoSolver-Dashboard-Server`（Django REST 转发层与脱敏审计）
  3. `The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend`（React SPA「模型与路由」四页签工作台、独立 `GitHub` 视图、瘦身版 `Config`）
  4. `The-Last-Math-Competition-AutoSolver-Terminal`（Textual 终端 TUI 与 Web 端保持一致的 `AI & Routing`、`GitHub` 与瘦身版 `Config`）

---

## 1. 现状痛点根因诊断与重构目标

### 1.1 现有复杂度与混乱的七大根因

对 `src/tlmc/`、`Dashboard-Server-Frontend` 与 `Terminal` 现有代码的完整审计表明，当前配置与账号管理混乱源于以下七处结构性问题：

| # | 痛点现象 | 现有代码根因 | 重构解决策略 |
|---|---|---|---|
| 1 | **`provider` 概念职责纠缠** | `AccountProviderId` 同时混杂了底层协议（`openai_compat`、`anthropic_compat`、`gemini_api`）、官方订阅平台（`agy`、`zai`、`minimax`、`claude_sub`、`codex_sub`）以及代码托管（`github`）。当接入 DeepSeek 和 OpenRouter 两个不同厂商时，两者均被称为 `openai_compat`，既破坏了 `review.require_distinct_provider` 独立审稿判异，也导致 Profile 无法按真实供应商精确路由。 | 引入一等公民 `tlmc.providers` 表，明确分离 **5 个内置官方订阅 Provider** 与 **用户可任意命名/从预设创建的按量 API Provider**（各自拥有独立 `id`、协议、`base_url` 与模型目录）。 |
| 2 | **四处重复过滤互相打架** | “哪个账号能跑什么任务”同时受 `Account.roles`、`Account.metadata.models`（CSV）、`AgentProfile.account_provider` + `AgentProfile.accounts`（CSV）以及 `RoleCfg` 内联/Fallback 规则四重筛选，用户改一处往往要在多处同步勾选。 | 收敛为严格单向链路：`RoleRoute` -> `AgentProfile` -> `Provider` -> `Account` 账号池。彻底移除 `Account.roles` 与 `Account.models`（仅在 `AgentProfile` 高级选项中保留可选的指定账号子集 `profile_accounts`）。 |
| 3 | **存储与界面双脑割裂（`PostgreSQL` vs `config.json`）** | 账号、`base_url`、模型白名单与单价存在 PostgreSQL（`/accounts` 页修改），而 `agent_profiles`、`triage/prover/reviewer` 路由与 `quota.*` 却存在 `config.json`（`/config` 大表单修改），无法用数据库外键保证引用完整性，备份也必须两边分别导出。 | 将全部 AI 路由实体（`providers`、`provider_models`、`accounts`、`agent_profiles`、`role_routes`）与 `github_accounts` **统一收敛进 PostgreSQL** 作为唯一真相源；`config.json` 瘦身为纯系统运行静态参数。 |
| 4 | **沉重的历史兼容包袱与双轨模式** | `RoleCfg` 同时保留 `profile` 与 `cli/model/reasoning_level/effort/thinking_effort/disable_thinking_effort/accounts`；`FallbackEntry` 是三种类型的联合体；空账号表触发隐式 `single_account` 宿主机环境直读模式；`pr-rework` 的 `AgentSummarizer` 甚至绕过 `AccountPool` 直接在宿主机裸跑。 | 一次性自动迁移后彻底断舍离：移除所有 Role 内联旧字段，移除运行时从未被读取的 `disable_thinking_effort`，废除 `single_account` 双轨运行时（统一走托管账号池，提供 `import-ambient` 一键导入），并将 `rework` 纳入统一角色路由与 `AccountPool` 租约。 |
| 5 | **计费绑错层级且缺少 30m / 12h 缓存写入分档** | 单价绑在 `Account` 上而非 `(Provider, Model)` 上，导致单把多模型 API Key（如 OpenRouter / DeepSeek）无法按模型准确计费；且 `parse_usage_tokens` 把缓存写入混入 `cache_miss_tokens`，缺少 30 分钟与 12 小时两档缓存写入单价与统计。 | 单价上移至 `tlmc.provider_models`，扩展为 **6 项单价列**（新增 `cache_write_30m_per_1m_usd` 与 `cache_write_12h_per_1m_usd`，支持显式填 `0` 表示免费）；采集 30m / 12h 缓存写入 Token（无法分辨 TTL 时默认按 12h 缓存写入计算），并在每次 `AgentRun` 完成时直接计算落盘 `cost_usd`。 |
| 6 | **Task 锁死旧配置，被迫手动点 `Sync All Tasks`** | `worker.py` 在第 1 轮把 `account_id`、`profile`、`coding_agent`、`provider`、`model`、`thinking_effort` 共 6 个字段锁死在 `tlmc.tasks` 上，既阻碍了原账号耗尽配额时自动漂移到其他账号，也导致每次改配置都必须手动点 `Sync All Tasks` 清空会话。 | 改为 **实时策略解析 + 软会话亲和（Soft Session Affinity）**：每轮动态读取最新 `RoleRoute`；仅当 `(provider_id, coding_agent)` 未变且原亲和账号健康有额度时优先 `--resume` 续接对话，否则自动丢弃旧 CLI `session_id`，无缝漂移到池中其他健康账号或 Fallback Profile 基于工作区文件开新会话续跑，彻底淘汰 `Sync All Tasks`。 |
| 7 | **Z.ai / MiniMax Coding Plan 套餐 Key 跳过配额探测的 Bug** | `AccountRecord.is_api_key_account()` 将所有带 `api_key` 的账号一刀切视为按量计费并跳过 `5h/weekly` 配额检查，导致使用 Coding Plan 订阅套餐 API Key（`/api/coding/paas/v4`）跨 CLI 调用时漏掉了套餐配额保护。 | 将 `Provider.kind`（`subscription` 订阅配额制 vs `metered_api` 按量计费制）与 `Account.auth_method`（`cli_oauth` vs `coding_plan_key` vs `api_key`）正交解耦。`zai_sub` / `minimax_sub` 同时支持原生 CLI OAuth 与 Coding Plan 套餐 Key（解锁跨 CLI 调用），且统一执行 `5h/weekly` 订阅配额监控。 |

### 1.2 核心目标

1. **四层正交 AI 领域模型：** 清晰划分 `Provider`（接入源、计费体制与模型目录）→ `Account`（加密凭证、配额/预算、并发）→ `AgentProfile`（`coding_agent` + `provider_id` + `model_id` + `thinking_effort`）→ `RoleRoute`（`triage` / `prover` / `reviewer` / `rework` 主备 Profile 链、配额余量保护线与选号策略）。
2. **GitHub 凭证池彻底剥离：** 将 GitHub PAT 与 Fork 提交目标从大模型推理 `accounts` 表独立为 `tlmc.github_accounts`，拥有专属的 `sync` / `submit` 权限标记、限流监控、连通性测试、CLI 命令与 UI 视图。
3. **PostgreSQL 单一真相源与严格引用保护：** 活跃配置间通过 PostgreSQL 原生外键执行 `ON DELETE RESTRICT`（防止误删在用 Provider / Model / Profile / 绑定 Account）；历史执行记录表（`agent_runs`、`rounds`、`tasks`）采用 `ON DELETE SET NULL` + 冗余快照名称列保留完整审计与账单轨迹；配合 Redis 代数戳 `tlmc:routing:gen` 实现所有常驻进程毫秒级无重启热更新。
4. **6 项模型单价与 30 分钟 / 12 小时缓存写入精确计费：** 支持标准输入、输出、缓存命中读取、缓存未命中输入、**30 分钟缓存写入**、**12 小时缓存写入**共 6 项单价（显式填 `0` 代表免费，留空 `NULL` 按规则回退）；自动识别 CLI 返回的缓存写入 TTL 分档（无法分辨时默认归入 12 小时缓存写入），并在 `agent_runs.cost_usd` 固化单次运行金额。
5. **软会话亲和与零人工干预策略更新：** 修改 Profile 或角色路由后，所有未运行任务在下一轮立即生效，无需手工点击 `Sync All Tasks`，同时在亲和账号仍兼容且健康时保留 CLI 会话上下文连续性。
6. **无损自动迁移与双模式导入导出：** 提供 Alembic `0008` 与启动期 `config.json` 自动迁移器（无需重新登录现有账号）、新装默认种子数据、`import-ambient` 一键导入，以及双模式 `tlmc routing export/import`（脱敏纯拓扑 JSON 可进 Git，加密完整 Bundle 支持跨机迁移）。

### 1.3 非目标与安全红线不变式

- **保持求解器零 HTTP 监听：** `tlmc` 核心进程不暴露任何 HTTP 端口，所有控制面读写继续通过 HMAC-SHA256 签名的 Redis Streams（`tlmc:ctl:*`）完成。
- **零明文密钥泄露：** 凭证始终使用 AES-256-GCM 加密存储（`account_master_key` / `TLMC_ACCOUNT_MASTER_KEY`），运行时仅物化到 `0700` 沙箱目录或 `finally:` 块立即销毁的 `0600` 临时 Overlay 文件，绝不通过命令行参数传递或通过读接口回传明文。
- **官方订阅 CLI 合规锁死不变：** `agy`、`claudecode`、`codex` 严格锁定各自的官方订阅 Provider（`agy`、`claude_sub`、`codex_sub`），并在子进程环境中剥离第三方 API 环境变量。
- **严禁调用 Z.ai 重置接口：** 绝不调用 `POST /api/v1/coding-plan/reset/status`。
- **保持安全默认值：** `config.example.json` 维持 `dry_run: true` 与 `submit.mode: "manual"`。

---

## 2. 核心领域架构

### 2.1 四层 AI 路由实体关系 + 独立 GitHub 池

```mermaid
erDiagram
    PROVIDERS ||--o{ PROVIDER_MODELS : "维护模型目录与 6 项单价"
    PROVIDERS ||--o{ ACCOUNTS : "池化推理凭证 (RESTRICT)"
    PROVIDERS ||--o{ AGENT_PROFILES : "提供接入源 (RESTRICT)"
    PROVIDER_MODELS ||--o{ AGENT_PROFILES : "校验模型存在性 (RESTRICT)"
    AGENT_PROFILES ||--o{ PROFILE_ACCOUNTS : "可选指定账号子集"
    ACCOUNTS ||--o{ PROFILE_ACCOUNTS : "子集绑定保护 (RESTRICT)"
    ROLE_ROUTES ||--|{ ROLE_ROUTE_STEPS : "有序主备 Profile 链"
    AGENT_PROFILES ||--o{ ROLE_ROUTE_STEPS : "被角色步骤引用 (RESTRICT)"
    ACCOUNTS |o--o{ AGENT_RUNS : "历史运行审计 (SET NULL + 快照)"
    GITHUB_ACCOUNTS |o--o{ SUBMISSIONS : "Fork 提交身份 (SET NULL)"
```

### 2.2 各层职责边界表

| 层级 | 数据实体（`tlmc.*`） | 负责管理的内容 | 明确不再包含的内容 |
|---|---|---|---|
| **第 1 层** | **Provider（供应商与模型目录）**<br>`providers` + `provider_models` | 唯一标识 `id`、展示名、`kind`（`subscription` \| `metered_api`）、`is_builtin`、协议 `protocol`、`base_url`、非机密静态请求头 `custom_headers`、已登记 `model_id` 列表及每模型 6 项 Token 美元单价。 | API Key / OAuth 凭证、并发数、流水线角色、CLI 思考强度。 |
| **第 2 层** | **Account（推理账号）**<br>`accounts` | `name`、`provider_id`、`auth_method`（`cli_oauth` \| `coding_plan_key` \| `api_key`）、`region`、加密凭证、状态与冷却、优先级 `priority`、最大并发 `max_concurrent`、订阅配额地板/Token 上限 **或** 按量日/周美元预算、日请求上限。 | `roles` 角色复选框、`models` 模型 CSV、Token 单价、`base_url`、`wire_api`、GitHub Token。 |
| **第 3 层** | **Profile（Agent 执行预设）**<br>`agent_profiles` + `profile_accounts` | `name`、`coding_agent`（6 种 CLI）、`provider_id`、`model_id`、`thinking_effort`（`NULL` 代表默认/不传参，已砍掉冗余 `disable_thinking_effort`）及可选高级账号子集 `profile_accounts`。 | 凭证、超时时间、配额水位线、主备顺序。 |
| **第 4 层** | **Role Route（流水线角色路由）**<br>`role_routes` + `role_route_steps` | `triage`、`prover`、`reviewer`、`rework` 四大角色槽位：开关 `enabled`、可选继承 `follow_role`（如 `rework` 默认跟随 `triage`）、有序 Profile 主备链 `[step 0, step 1..k]`、选号策略 `selection_policy`、订阅余量保护线 `weekly_min` / `five_hour_min`、超时 `timeout_hours`。 | 任何内联 `cli`、`model`、`reasoning_level`、`effort` 字段。 |
| **代码仓域** | **GitHub Account（代码仓凭证池）**<br>`github_accounts` | `name`、`github_id`、`fork_repo`、`can_sync`、`can_submit`、加密 PAT、优先级、并发数、API 剩余比例底线 `min_remaining_ratio` 与实时限流快照。 | 任何大模型推理相关的字段。 |

### 2.3 五大内置订阅 Provider 与自定义/预设按量 API Provider

1. **5 个内置订阅制 Provider（`kind = 'subscription'`，`is_builtin = true`，不可删除）：**

   | `provider_id` | 名称 | 允许的 `auth_method` | 兼容的 `coding_agent` | 配额与限额机制 |
   |---|---|---|---|---|
   | `agy` | Google Antigravity | `cli_oauth`（`agy login --no-browser`） | 仅 `agy` | `agy usage --json`（`5h`、`weekly`）+ Token/请求上限 |
   | `claude_sub` | Claude 官方订阅 | `cli_oauth`（`claude auth login` 或 `setup-token`） | 仅 `claudecode` | 订阅冷却/窗口 + Token/请求上限 |
   | `codex_sub` | ChatGPT / Codex 订阅 | `cli_oauth`（`codex login --device-auth`） | 仅 `codex` | `/backend-api/wham/usage`（`5h`、`weekly`）+ Token/请求上限 |
   | `zai_sub` | Z.ai / BigModel Coding Plan | `cli_oauth`（`zcode login`，可附带监控 Key）**或** `coding_plan_key`（套餐专属 Key，走 `/api/coding/paas/v4`） | `cli_oauth` 仅 `zcode`；<br>`coding_plan_key` 解锁 `zcode` / `opencode` / `mcode` | 统一走 `/api/monitor/usage/quota/limit` + ZCode 日志回退（`5h`、`weekly`）+ Token/请求上限 |
   | `minimax_sub` | MiniMax Coding Plan | `cli_oauth`（`mcode login`）**或** `coding_plan_key`（`api.minimax.io/anthropic` / `api.minimaxi.com/anthropic`） | `cli_oauth` 仅 `mcode`；<br>`coding_plan_key` 解锁 `mcode` / `zcode` / `opencode` | 统一走订阅窗口/冷却 + Token/请求上限 |

2. **自定义与一键预设按量 API Provider（`kind = 'metered_api'`，`is_builtin = false`）：**
   - 运维人员可创建任意数量的命名供应商，唯一标识 `id` 需满足正则 `^[a-z][a-z0-9_-]{1,63}$`（如 `deepseek`、`openrouter`、`siliconflow`、`zai_api`、`minimax_api`、`openai`、`anthropic`、`gemini`）。
   - UI 与 CLI 内置一键预设模板（自动预填 `protocol`、`base_url` 与常见模型/参考单价）：**DeepSeek**、**OpenRouter**、**Z.ai 开放平台（`/api/paas/v4`，Global 与 CN）**、**MiniMax 开放平台（Global 与 CN）**、**OpenAI**、**Anthropic API**、**Google Gemini AI Studio** 以及 **自定义 OpenAI / Anthropic / Gemini 端点**。
   - 支持 4 种标准协议：`openai_chat`、`openai_responses`、`anthropic_messages`、`gemini`。
   - 所有账号天然支持在 `zcode`、`opencode`、`mcode` 三种开放 CLI 间通过单次运行 `0600` 临时 Overlay 无竞态共享。
   - 统一按 `provider_models` 6 项美元单价计算 `cost_usd`，并受账号级 `daily_budget_usd` / `weekly_budget_usd` 与 `daily_request_limit` 预算上限保护。

---

## 3. PostgreSQL 数据库表结构规范（Schema `tlmc`，Alembic `0008`）

### 3.1 `tlmc.providers`（供应商表）

| 列名 | 类型 | 约束 / 默认值 | 说明 |
|---|---|---|---|
| `id` | `VARCHAR(64)` | `PRIMARY KEY` | 唯一标识（如 `agy`、`zai_sub`、`deepseek`、`openrouter`） |
| `display_name` | `VARCHAR(128)` | `NOT NULL` | 界面展示名称 |
| `kind` | `VARCHAR(24)` | `NOT NULL`（`'subscription'` \| `'metered_api'`） | 决定认证模式、配额/预算治理逻辑与表单形态 |
| `is_builtin` | `BOOLEAN` | `NOT NULL DEFAULT false` | 内置 5 个订阅源为 `true`，禁止删除或篡改协议 |
| `protocol` | `VARCHAR(32)` | `NOT NULL` | 内置适配器标识（`agy`、`claude_sub`、`codex_sub`、`zai_sub`、`minimax_sub`）或开放协议（`openai_chat`、`openai_responses`、`anthropic_messages`、`gemini`） |
| `base_url` | `TEXT` | `NULL` | `metered_api` 必填并自动规范化；内置订阅源为 `NULL`（按适配器与 `region` 解析） |
| `custom_headers` | `JSONB` | `NOT NULL DEFAULT '{}'::jsonb` | 非机密自定义静态 HTTP 请求头（如 OpenRouter `HTTP-Referer`、`X-Title`） |
| `enabled` | `BOOLEAN` | `NOT NULL DEFAULT true` | 供应商总开关（关闭后暂停该供应商下所有调度） |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | 创建时间 |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | 最后更新时间 |

### 3.2 `tlmc.provider_models`（供应商模型目录与 6 项单价表）

| 列名 | 类型 | 约束 / 默认值 | 说明 |
|---|---|---|---|
| `provider_id` | `VARCHAR(64)` | `PRIMARY KEY`, `FK -> providers(id) ON DELETE CASCADE ON UPDATE CASCADE` | 所属供应商 |
| `model_id` | `VARCHAR(128)` | `PRIMARY KEY` | 传给 CLI / API 的精确模型名（如 `GLM-5.4`、`deepseek-reasoner`） |
| `display_name` | `VARCHAR(128)` | `NULL` | 可选展示别名 |
| `input_per_1m_usd` | `DOUBLE PRECISION` | `NULL` (`>= 0`) | 标准输入单价（美元 / 1M tokens）；显式 `0` = 免费 |
| `output_per_1m_usd` | `DOUBLE PRECISION` | `NULL` (`>= 0`) | 输出单价（美元 / 1M tokens）；显式 `0` = 免费 |
| `cache_hit_per_1m_usd` | `DOUBLE PRECISION` | `NULL` (`>= 0`) | 缓存命中读取单价（美元 / 1M tokens）；显式 `0` = 免费；`NULL` 回退至有效未命中输入价 |
| `cache_miss_per_1m_usd` | `DOUBLE PRECISION` | `NULL` (`>= 0`) | 缓存未命中纯新输入单价（美元 / 1M tokens）；`NULL` 回退至 `input_per_1m_usd` |
| `cache_write_30m_per_1m_usd` | `DOUBLE PRECISION` | `NULL` (`>= 0`) | **30 分钟（短效 <= 30m）缓存写入单价**（美元 / 1M tokens）；显式 `0` = 免费；`NULL` 回退至有效 12h 写入单价 |
| `cache_write_12h_per_1m_usd` | `DOUBLE PRECISION` | `NULL` (`>= 0`) | **12 小时（长效 > 30m / 默认档）缓存写入单价**（美元 / 1M tokens）；显式 `0` = 免费；`NULL` 回退至有效未命中输入价 |
| `source` | `VARCHAR(24)` | `NOT NULL DEFAULT 'manual'` | `'seed'` \| `'discovered'` \| `'manual'` \| `'auto_profile'` |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | 创建时间 |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | 最后更新时间 |

> **自动登记与删除保护不变式：** 创建或编辑 `AgentProfile` 时，若填入的 `(provider_id, model_id)` 尚未在 `provider_models` 中存在，同一事务内自动以 `source = 'auto_profile'`（单价全 `NULL`）插入该模型，再通过复合外键校验；任何正被 `AgentProfile` 引用的模型由 PostgreSQL `ON DELETE RESTRICT` 阻止误删。

### 3.3 `tlmc.accounts`（纯推理凭据与配额单元表）

| 列名 | 类型 | 约束 / 默认值 | 说明 |
|---|---|---|---|
| `id` | `UUID` | `PRIMARY KEY` | 稳定账号 UUID（用于沙箱目录与 AES-GCM AAD） |
| `name` | `VARCHAR(64)` | `UNIQUE NOT NULL` | 运维人员命名的唯一标识（`^[A-Za-z0-9._-]{1,64}$`） |
| `provider_id` | `VARCHAR(64)` | `NOT NULL`, `FK -> providers(id) ON DELETE RESTRICT ON UPDATE CASCADE` | 所属大模型供应商 |
| `auth_method` | `VARCHAR(24)` | `NOT NULL` | `'cli_oauth'` \| `'coding_plan_key'` \| `'api_key'` |
| `region` | `VARCHAR(16)` | `NULL` | `'global'` \| `'cn'`（供 `zai_sub` 与 `minimax_sub` 路由区域端点/监控接口） |
| `subject` | `VARCHAR(128)` | `NULL` | 自动推断的账号邮箱 / 用户 ID / 脱敏 Key 标识 |
| `priority` | `INTEGER` | `NOT NULL DEFAULT 100` | 数值越小优先级越高（用于 `priority_drain` 与平局排序） |
| `status` | `VARCHAR(24)` | `NOT NULL DEFAULT 'active'` | `'active'` \| `'cooldown'` \| `'needs_reauth'` \| `'disabled'` |
| `status_reason` | `TEXT` | `NULL` | 最近一次错误 / 冷却 / 禁用原因说明 |
| `cooldown_until` | `TIMESTAMPTZ` | `NULL` | 遇到 `429` / 配额耗尽后的自动恢复时间戳 |
| `consecutive_rate_limits` | `INTEGER` | `NOT NULL DEFAULT 0` | 连续限流计数（用于指数退避冷却） |
| `max_concurrent` | `INTEGER` | `NOT NULL DEFAULT 2` (`>= 1`) | 最大同时持有的 Redis 租约并发数 |
| `weekly_min` | `DOUBLE PRECISION` | `NULL` (`0..1`) | 可选单账号覆盖的周订阅配额保护线（`NULL` 继承角色默认） |
| `five_hour_min` | `DOUBLE PRECISION` | `NULL` (`0..1`) | 可选单账号覆盖的 5 小时订阅配额保护线（`NULL` 继承角色默认） |
| `daily_token_limit` | `BIGINT` | `NULL` (`> 0`) | 可选本地每日 Token 上限（订阅账号） |
| `weekly_token_limit` | `BIGINT` | `NULL` (`> 0`) | 可选本地每周 Token 上限（订阅账号） |
| `daily_budget_usd` | `DOUBLE PRECISION` | `NULL` (`> 0`) | 可选每日美元预算上限（按量 API 账号，通过 `SUM(agent_runs.cost_usd)` 评估） |
| `weekly_budget_usd` | `DOUBLE PRECISION` | `NULL` (`> 0`) | 可选每周美元预算上限（按量 API 账号，通过 `SUM(agent_runs.cost_usd)` 评估） |
| `daily_request_limit` | `INTEGER` | `NULL` (`> 0`) | 可选每日调用次数上限（所有账号通用） |
| `encrypted_credentials` | `TEXT` | `NOT NULL` | AES-256-GCM 加密凭据信封 |
| `credentials_sha256` | `VARCHAR(64)` | `NOT NULL` | 明文凭据 SHA-256 摘要（用于沙箱变更检测） |
| `credentials_version` | `INTEGER` | `NOT NULL DEFAULT 1` | 单调递增的凭据轮换版本号 |
| `token_expires_at` | `TIMESTAMPTZ` | `NULL` | 推断的 OAuth Access Token 过期时间 |
| `last_refreshed_at` | `TIMESTAMPTZ` | `NULL` | 最近一次主动刷新检查时间 |
| `last_quota_at` | `TIMESTAMPTZ` | `NULL` | 最近一次远端配额探测时间 |
| `last_used_at` | `TIMESTAMPTZ` | `NULL` | 最近一次租约获取时间 |
| `metadata_json` | `JSONB` | `NOT NULL DEFAULT '{}'::jsonb` | 仅存非路由诊断元数据（如 `has_monitor_api_key`、`base_url_override`） |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | 创建时间 |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | 最后更新时间 |

### 3.4 `tlmc.agent_profiles` 与 `tlmc.profile_accounts`

`tlmc.agent_profiles`：

| 列名 | 类型 | 约束 / 默认值 | 说明 |
|---|---|---|---|
| `name` | `VARCHAR(64)` | `PRIMARY KEY` | 可复用预设唯一标识（如 `zcode-glm-max`、`opencode-deepseek-r1`、`agy-carbon-high`） |
| `coding_agent` | `VARCHAR(16)` | `NOT NULL` | `'zcode'` \| `'opencode'` \| `'mcode'` \| `'agy'` \| `'claudecode'` \| `'codex'` |
| `provider_id` | `VARCHAR(64)` | `NOT NULL`, `FK -> providers(id) ON DELETE RESTRICT ON UPDATE CASCADE` | 目标供应商 |
| `model_id` | `VARCHAR(128)` | `NOT NULL` | 目标模型；复合外键 `(provider_id, model_id) -> provider_models(provider_id, model_id) ON DELETE RESTRICT ON UPDATE CASCADE` |
| `thinking_effort` | `VARCHAR(24)` | `NULL` | `coding_agent` 原生思考强度枚举或 `NULL`（不传参 / CLI 默认；当 `coding_agent == 'agy'` 且 `model_id` 已自带 `-high` 等后缀时强制锁定为 `NULL`） |
| `description` | `VARCHAR(256)` | `NULL` | 可选运维备注 |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | 创建时间 |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | 最后更新时间 |

`tlmc.profile_accounts`（可选高级专号子集表；0 条记录表示使用 `provider_id` 下所有健康且兼容的账号）：

| 列名 | 类型 | 约束 |
|---|---|---|
| `profile_name` | `VARCHAR(64)` | `PRIMARY KEY`, `FK -> agent_profiles(name) ON DELETE CASCADE ON UPDATE CASCADE` |
| `account_id` | `UUID` | `PRIMARY KEY`, `FK -> accounts(id) ON DELETE RESTRICT` |

### 3.5 `tlmc.role_routes` 与 `tlmc.role_route_steps`

`tlmc.role_routes`（固定预置 4 行：`'triage'`、`'prover'`、`'reviewer'`、`'rework'`）：

| 列名 | 类型 | 约束 / 默认值 | 说明 |
|---|---|---|---|
| `role` | `VARCHAR(16)` | `PRIMARY KEY` | `'triage'` \| `'prover'` \| `'reviewer'` \| `'rework'` |
| `enabled` | `BOOLEAN` | `NOT NULL DEFAULT true` | 控制 `triage` 或 `rework` AI 摘要开关（`prover`/`reviewer` 始终为 `true`） |
| `follow_role` | `VARCHAR(16)` | `NULL`, `FK -> role_routes(role)` | 可选继承目标（`rework` 默认为 `'triage'`，其余为 `NULL`；校验禁止环路） |
| `selection_policy` | `VARCHAR(32)` | `NOT NULL DEFAULT 'earliest_reset_balanced'` | `'earliest_reset_balanced'` \| `'most_headroom'` \| `'priority_drain'` |
| `weekly_min` | `DOUBLE PRECISION` | `NOT NULL DEFAULT 0.05` (`0..1`) | 角色默认周订阅配额保护线 |
| `five_hour_min` | `DOUBLE PRECISION` | `NOT NULL DEFAULT 0.10` (`0..1`) | 角色默认 5 小时订阅配额保护线 |
| `timeout_hours` | `DOUBLE PRECISION` | `NOT NULL` | 单次调用超时小时数（`0.25` triage/rework、`48.0` prover、`6.0` reviewer） |
| `extra_options` | `JSONB` | `NOT NULL DEFAULT '{}'::jsonb` | 角色专有执行标志（如 `prover` 的 `{"session_db_per_task": false}`、`reviewer` 的 `{"isolated_project": true}`） |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | 最后更新时间 |

`tlmc.role_route_steps`（`step_idx = 0` 为主 Profile，`step_idx >= 1` 为有序降级 Fallback Profiles；当 `follow_role IS NULL` 时必须非空）：

| 列名 | 类型 | 约束 |
|---|---|---|
| `role` | `VARCHAR(16)` | `PRIMARY KEY`, `FK -> role_routes(role) ON DELETE CASCADE` |
| `step_idx` | `INTEGER` | `PRIMARY KEY`（`>= 0`，从 `0..n-1` 连续编号） |
| `profile_name` | `VARCHAR(64)` | `NOT NULL`, `FK -> agent_profiles(name) ON DELETE RESTRICT ON UPDATE CASCADE` |

### 3.6 `tlmc.github_accounts` 与 `tlmc.routing_revisions`

`tlmc.github_accounts`：

| 列名 | 类型 | 约束 / 默认值 | 说明 |
|---|---|---|---|
| `id` | `UUID` | `PRIMARY KEY` | 稳定 GitHub 凭据 UUID |
| `name` | `VARCHAR(64)` | `UNIQUE NOT NULL` | 运维人员命名的唯一标识（如 `gh-main`、`gh-sync-2`） |
| `github_id` | `VARCHAR(128)` | `NOT NULL` | GitHub 用户名 / Login |
| `fork_repo` | `VARCHAR(200)` | `NULL` | `owner/The-Last-Math-Competition`（当 `can_submit = true` 时必填） |
| `can_sync` | `BOOLEAN` | `NOT NULL DEFAULT true` | 是否允许用于上游题库同步与 PR 状态轮询 |
| `can_submit` | `BOOLEAN` | `NOT NULL DEFAULT false` | 是否允许用于推送分支与向上游发起 PR |
| `priority` | `INTEGER` | `NOT NULL DEFAULT 100` | 选号平局排序优先级 |
| `max_concurrent` | `INTEGER` | `NOT NULL DEFAULT 8` | 最大同时 GitHub 操作并发数 |
| `min_remaining_ratio` | `DOUBLE PRECISION` | `NOT NULL DEFAULT 0.05` (`0..1`) | GitHub REST/GraphQL 每小时剩余额度最低比例 |
| `status` | `VARCHAR(24)` | `NOT NULL DEFAULT 'active'` | `'active'` \| `'cooldown'` \| `'needs_reauth'` \| `'disabled'` |
| `status_reason` | `TEXT` | `NULL` | 诊断原因说明 |
| `cooldown_until` | `TIMESTAMPTZ` | `NULL` | 限流重置恢复时间 |
| `rate_limit_remaining` | `INTEGER` | `NULL` | 最近一次观测到的剩余请求数 |
| `rate_limit_limit` | `INTEGER` | `NULL` | 最近一次观测到的每小时上限 |
| `rate_limit_reset_at` | `TIMESTAMPTZ` | `NULL` | 最近一次观测到的限流重置时间 |
| `encrypted_token` | `TEXT` | `NOT NULL` | AES-256-GCM 加密的 PAT / OAuth Token（AAD 绑定 `(id, "github")`） |
| `token_sha256` | `VARCHAR(64)` | `NOT NULL` | SHA-256 摘要 |
| `credentials_version` | `INTEGER` | `NOT NULL DEFAULT 1` | 凭据轮换计数 |
| `last_checked_at` | `TIMESTAMPTZ` | `NULL` | 最近一次连通性/限流探测时间 |
| `last_used_at` | `TIMESTAMPTZ` | `NULL` | 最近一次 sync/submit 租用时间 |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | 创建时间 |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | 最后更新时间 |

`tlmc.routing_revisions`：
- 与 `tlmc.config_revisions` 对称：`(id SERIAL PK, ts TIMESTAMPTZ, actor VARCHAR(64), action VARCHAR(64), reason TEXT, diff JSONB, snapshot JSONB)`，在每次写变更时记录 `providers`、`provider_models`、`agent_profiles` 与 `role_routes` 的脱敏快照与差异。

### 3.7 执行与审计表字段更新（`agent_runs` / `agent_steps` / `rounds` / `tasks` / `submissions`）

1. **`tlmc.agent_runs`**：
   - `account_id` 外键改为 `ON DELETE SET NULL`；
   - 不可变快照列（即便原账号/预设/供应商后续改名或删除，历史审计与账单轨迹依然完整）：`account_name_snapshot VARCHAR(64)`、`provider_id VARCHAR(64)`、`agent_profile VARCHAR(64)`、`agent VARCHAR(16)`、`model VARCHAR(128)`、`thinking_effort VARCHAR(24)`；
   - 6 维 Token 与固化费用列：`input_tokens`、`output_tokens`、`cache_hit_tokens`、`cache_miss_tokens`（纯未命中非写入输入）、`cache_write_30m_tokens`（短效 <= 30m 缓存写入）、`cache_write_12h_tokens`（长效 > 30m 或未分档缓存写入）、`cost_usd DOUBLE PRECISION NOT NULL DEFAULT 0.0`。
2. **`tlmc.agent_steps`**：同步新增 `cache_write_30m_tokens BIGINT` 与 `cache_write_12h_tokens BIGINT`。
3. **`tlmc.rounds`**：`reviewer_account_id` 外键改为 `ON DELETE SET NULL`，新增 `reviewer_account_name_snapshot VARCHAR(64)`。
4. **`tlmc.tasks`**：迁移数据后移除原有的僵化绑定列（`zcode_session_id`、`prover_account_id`、`prover_agent_profile`、`prover_coding_agent`、`prover_provider`、`prover_model`、`prover_thinking_effort`、`prover_session_id`），替换为：
   - **软会话亲和列：** `affinity_account_id`（`FK -> accounts(id) ON DELETE SET NULL`）、`affinity_provider_id`、`affinity_coding_agent`、`affinity_session_id`；
   - **可选管理员调试钉死列（默认 `NULL`）：** `pinned_profile_name`（`FK -> agent_profiles(name) ON DELETE SET NULL`）、`pinned_account_id`（`FK -> accounts(id) ON DELETE SET NULL`）；
   - **最近一轮 Prover 归属列（供审稿独立性判断与 PR 模板渲染）：** `last_prover_provider_id`、`last_prover_coding_agent`、`last_prover_model`。
5. **`tlmc.submissions`**：`account_id` 迁移为 `github_account_id UUID NULL FK -> github_accounts(id) ON DELETE SET NULL` + `github_account_name_snapshot VARCHAR(64)`。

---

## 4. Token 归一化、30m/12h 缓存写入识别与精确计费公式

### 4.1 6 维 `TokenUsage` 结构

`src/tlmc/agents/base.py` 中的 `TokenUsage` 扩展为 6 个正交维度：

```python
@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int | None = None          # 处理的总提示词 Token（miss + hit + write_30m + write_12h）
    output_tokens: int | None = None         # 补全 / 推理输出 Token
    cache_hit_tokens: int | None = None      # 缓存读取 / 命中 Token
    cache_miss_tokens: int | None = None     # 纯未命中且非缓存写入的普通新输入 Token
    cache_write_30m_tokens: int | None = None  # TTL <= 30 分钟的缓存写入 Token
    cache_write_12h_tokens: int | None = None  # TTL > 30 分钟（或未指明 TTL）的缓存写入 Token
```

### 4.2 30 分钟 vs 12 小时缓存写入识别与默认归档规则

`parse_usage_tokens(usage)` 解析各 CLI（`zcode`、`opencode`、`mcode`、`claudecode`、`codex`、`agy`）上报的 `usage` 字典时按以下优先级归类：

1. **优先提取带显式 TTL 档位的缓存写入字段：**
   - **30 分钟短效档（`w_30m`，`TTL <= 1800s`）：**
     - 匹配 `usage`、`usage.cache`、`usage.cache_creation` 或 `usage.*_details` 中的 `cache_write_30m_tokens`、`cacheWrite30mTokens`、`write_30m`、`write30m`、`ephemeral_30m_input_tokens`、`ephemeral_5m_input_tokens`、`ephemeral5mInputTokens`；
     - 或数组/字典项中显式携带 `ttl` / `cache_ttl <= 1800` 秒（如 `"5m"`、`"15m"`、`"30m"`）的条目。
   - **12 小时长效档（`w_12h`，`TTL > 1800s`）：**
     - 匹配 `cache_write_12h_tokens`、`cacheWrite12hTokens`、`write_12h`、`write12h`、`ephemeral_12h_input_tokens`、`ephemeral_1h_input_tokens`、`ephemeral1hInputTokens`；
     - 或数组/字典项中显式携带 `ttl` / `cache_ttl > 1800` 秒（如 `"1h"`、`"12h"`、`"24h"`）的条目。
2. **总缓存写入兜底（无法分辨时默认按 12 小时计算）：**
   - 读取总缓存写入字段 `w_total`（`cache_creation_input_tokens`、`cacheCreationInputTokens`、`cache_write_tokens`、`cacheWriteTokens` 或 `usage.cache.{write,creation,write_tokens,writeTokens}`）。
   - 若 `w_total` 存在且 `w_total > (w_30m + w_12h)`，则未分辨余量 `w_total - (w_30m + w_12h)` **全部计入 `cache_write_12h_tokens`**。
   - 若仅上报了 `w_30m` / `w_12h` 而无 `w_total`，则 `w_total = w_30m + w_12h`。
3. **避免重复扣费：**
   - 对于 Anthropic / AI SDK 风格报文（原始 `input_tokens` 不含缓存命中与写入，`input_includes_cache=False`）：`cache_miss_tokens = raw_in`（不再将 `w_total` 混入 `cache_miss_tokens`），`cache_hit_tokens = hit`，`input_tokens = raw_in + hit + w_30m + w_12h`。
   - 对于包含式报文（`raw_in` 已包含 `hit + w_total`，`input_includes_cache=True`）：`cache_miss_tokens = max(0, raw_in - hit - w_30m - w_12h)`，`input_tokens = raw_in`。

### 4.3 单次运行金额公式（`agent_runs.cost_usd`）

给定模型在 `tlmc.provider_models` 上的 6 项可空单价 `(p_in, p_out, p_hit, p_miss, p_w30m, p_w12h)`：

1. **显式 `0.0`（免费）与留空 `NULL`（回退）语义：**
   - 任何单价列显式设为 `0.0` 时严格按 `$0.00 / 1M tokens`（免费）计算；**仅当该列为 `NULL` 时才触发回退链：**
     - `eff_in = p_in if p_in is not None else 0.0`
     - `eff_out = p_out if p_out is not None else 0.0`
     - `eff_miss = p_miss if p_miss is not None else eff_in`
     - `eff_hit = p_hit if p_hit is not None else eff_miss`
     - `eff_w12h = p_w12h if p_w12h is not None else eff_miss`
     - `eff_w30m = p_w30m if p_w30m is not None else eff_w12h`
   - 若全部 6 列均为 `NULL` 或有效单价全为 `0.0`，则 `cost_usd = 0.0`。
2. **精确计算公式：**
   - 当存在任意缓存分项指标（`cache_hit_tokens`、`cache_miss_tokens`、`cache_write_30m_tokens` 或 `cache_write_12h_tokens` 非空）时：
     $$
     \text{cost\_usd} = \frac{
       t_{\text{miss}} \cdot \text{eff\_miss}
       + t_{\text{hit}} \cdot \text{eff\_hit}
       + t_{\text{w30m}} \cdot \text{eff\_w30m}
       + t_{\text{w12h}} \cdot \text{eff\_w12h}
       + t_{\text{out}} \cdot \text{eff\_out}
     }{1\,000\,000}
     $$
   - 当 Runner 仅上报总 `(input_tokens, output_tokens)` 且所有缓存列均为 `NULL` 时：
     $$
     \text{cost\_usd} = \frac{t_{\text{in}} \cdot \text{eff\_in} + t_{\text{out}} \cdot \text{eff\_out}}{1\,000\,000}
     $$
3. **落盘固化与 $O(1)$ 预算聚合：**
   - `worker.py`、`triage.py` 与 `rework/summarizer.py` 在每次 `AgentRun` 结束时立即计算并写入 `tlmc.agent_runs.cost_usd`。
   - 账号日/周美元花费通过带索引 `(account_id, started_at)` 的 `SELECT COALESCE(SUM(cost_usd), 0) FROM tlmc.agent_runs WHERE account_id = :aid AND started_at >= :window_start` 精确聚合，单账号混跑多模型或事后调价均不影响历史账单准确性。

---

## 5. 动态路由引擎、Task 软会话亲和与毫秒级热更新

### 5.1 Redis 代数戳热更新缓存（`tlmc:routing:gen`）

- 任何对 `providers`、`provider_models`、`accounts`、`agent_profiles`、`profile_accounts`、`role_routes`、`role_route_steps`、`github_accounts` 的写事务提交后，立即在 Redis 执行 `INCR tlmc:routing:gen`。
- 常驻服务（`scheduler`、`resumer`、`account-manager`、`pr-rework`、`control`）在内存缓存以 `(gen, loaded_at)` 为键的 `RoutingSnapshot`（附带 5 秒兜底 TTL），无需重启任何服务即可全局毫秒级生效。

### 5.2 精简后的单向选号流水线

对任意角色 `role`（`triage` \| `prover` \| `reviewer` \| `rework`），`AccountPool.acquire_agent(role, ...)` 执行以下流程：

1. **解析角色路由：** 读取 `role_routes[role]`；若设置了 `follow_role`（如 `rework -> triage`），继承目标角色的 Profile 步骤链与 `(weekly_min, five_hour_min, selection_policy)`，同时保留自身 `enabled` 与 `timeout_hours`。
2. **检查显式任务调试钉死（若 `Task` 上非空）：**
   - 若 `task.pinned_profile_name` 非空，则步骤链限定为 `[pinned_profile]`；
   - 若同时设置了 `task.pinned_account_id`，则候选账号限定为 `{pinned_account_id}`。
3. **按序遍历 `[step_0, step_1, ...]`：**
   - 跳过 `provider.enabled == false` 的步骤。
   - **审稿独立性过滤（`role == 'reviewer'`）：** 读取 `settings.review.independence`：
     - `'distinct_provider'`（默认）：跳过 `profile.provider_id == task.last_prover_provider_id` 的步骤；
     - `'distinct_model'`：允许同聚合供应商（如 OpenRouter），但跳过 `(profile.provider_id, profile.model_id)` 或 `profile.model_id` 与最近一轮 Prover 相同的步骤；
     - `'none'`：允许所有步骤。
   - **筛选 `profile.provider_id` 下的候选账号：**
     1. `account.status` 不在 `('disabled', 'needs_reauth')` 且 `cooldown_until IS NULL OR cooldown_until <= now`；
     2. 若该 Profile 配置了 `profile_accounts` 子集（且未指定 `pinned_account_id`），则 `account.id` 必须在子集内；
     3. `profile.coding_agent` 必须兼容 `(provider, account.auth_method)`；
     4. **限额与配额门控：** 校验 `daily_request_limit` +（`subscription` 校验 `daily_token_limit`、`weekly_token_limit` 与远端 `5h`/`weekly` 配额余量线；`metered_api` 校验 `day_cost_usd < daily_budget_usd` 与 `week_cost_usd < weekly_budget_usd`）；
     5. **并发预检：** `active_leases < account.max_concurrent`。
   - **Prover 软会话亲和加权（`role == 'prover'`）：**
     - 在 `step_0`（或首个 `(provider_id, coding_agent)` 与 `(task.affinity_provider_id, task.affinity_coding_agent)` 一致的合格步骤）中，若 `task.affinity_account_id` 在合格候选集内，则优先选中它并携带 `resume_session = task.affinity_session_id`。
     - 否则按 `role.selection_policy`（`earliest_reset_balanced` \| `most_headroom` \| `priority_drain`）排序并获取原子 Redis Lua 租约，设置 `resume_session = None`（基于工作区现有文件开启全新 CLI 会话）。

### 5.3 `worker.py` 中的软会话亲和生命周期

```mermaid
flowchart TD
    A["Worker 进入 PROVING（第 n 轮）"] --> B["从 RoutingSnapshot 读取最新 RoleRoute('prover')"]
    B --> C{"亲和账号匹配当前 Profile 的\n(provider_id, coding_agent)\n且通过配额/冷却/并发校验？"}
    C -- "是" --> D["租用 affinity_account_id\n携带 --resume affinity_session_id\n应用最新 Profile 的 model_id 与 thinking_effort"]
    C -- "否（配置变更或账号\n冷却/耗尽配额/满并发）" --> E["在主/备 Profile 链中租用最优健康账号\nresume_session = None（全新 CLI 会话）"]
    D --> F["在现有任务工作区执行 Prover\n(Main.lean, report.tex, HISTORY.md, feedback)"]
    E --> F
    F --> G["更新 task.affinity_{account_id,provider_id,coding_agent,session_id}\n更新 task.last_prover_{provider_id,coding_agent,model}\n落盘 AgentRun（6 维 Token 与 cost_usd）"]
```

- **效果：** 修改 Profile 的 `model_id` 或 `thinking_effort`、切换 `prover` 主 Profile，或某账号撞到 5 小时配额上限时，均无需手工点击 `Sync All Tasks`。任务在下一轮自动平滑迁移或应用新策略，同时完整保留工作区中的 Lean 证明、`report.tex`、`problem/HISTORY.md` 与 `last_feedback`。
- **统一托管运行时：** 移除 `Worker._managed()` 与 `single_account_quota_provider()`。若所需角色在 `tlmc.accounts` 中没有任何可用账号，任务干净地转入 `PAUSED_QUOTA` 并附带可操作提示（`"no configured accounts for provider '<id>'; run 'tlmc account login' or 'tlmc account import-ambient'"`），在 Overview、CLI `tlmc doctor` 与 TUI 中显著提示。

### 5.4 `pr-rework` `AgentSummarizer` 租约化集成

- `ReworkService` 不再在启动期实例化静态裸调 `AgentRunner`。
- 每次检测到新的被拒 PR 需要摘要时，`ManagedAgentSummarizer` 调用 `pool.acquire_agent("rework")`（默认跟随 `triage`），在租用账号的沙箱 / `0600` 临时 Overlay 内执行并记录完整 `AgentRun` Token 与 `cost_usd`，在 `finally:` 中释放租约；若当前无可用 `rework` 账号或 `role_routes['rework'].enabled == false`，平滑降级至确定性规则 `HeuristicSummarizer`。

---

## 6. 瘦身版 `config.json`、Control RPC 契约与 CLI 命令体系

### 6.1 瘦身后的 `config.example.json`

从 `config.json` 中彻底移除 `agent_profiles`、角色内联字段（`profile`/`cli`/`model`/`effort`/`reasoning_level`/`accounts`/`fallbacks`/`selection_policy`）、`quota.*`、`github_id`、`fork_repo` 及 `accounts.selection_policy` / `accounts.github_min_remaining`：

```json
{
  "max_parallel": 4,
  "adaptive_concurrency": true,
  "pause": "none",
  "dry_run": true,
  "upstream_repo": "RSI-Labs/The-Last-Math-Competition",
  "triage": { "batch_size": 10 },
  "review": {
    "mode": "layered_with_prior",
    "max_rounds": 30,
    "independence": "distinct_provider"
  },
  "lean": {
    "toolchain": "leanprover/lean4:v4.37.1",
    "mathlib_tag": "v4.37.1",
    "build_semaphore": 3
  },
  "submit": {
    "mode": "manual",
    "recheck_upstream": true,
    "max_prs_per_hour": 6
  },
  "pr_tracker": { "poll_minutes": 10 },
  "rework": {
    "mode": "manual",
    "detect": "closed",
    "resubmit_strategy": "new_pr",
    "max_submissions_per_problem": 10,
    "poll_minutes": 10
  },
  "accounts": {
    "quota_cache_seconds": 60,
    "refresh_interval_seconds": 300,
    "refresh_lead_seconds": 900,
    "rate_limit_cooldown_seconds": 300,
    "rate_limit_max_cooldown_seconds": 3600
  },
  "control": {
    "read_workers": 4,
    "max_reply_bytes": 1048576,
    "stream_maxlen": 10000,
    "clock_skew_seconds": 60
  },
  "resumer": {
    "interval_seconds": 60,
    "max_crash_retries": 3,
    "unknown_reset_probe_minutes": 15
  },
  "isolation": {
    "enabled": true,
    "triage": true,
    "resolve": true,
    "filesystem": true,
    "network": true,
    "block_configured_repos": true,
    "blocked_urls": [
      "github.com/RSI-Labs/The-Last-Math-Competition",
      "github.com/HongLouWang/The-Last-Math-Competition-AutoSolver"
    ],
    "extra_blocked_paths": []
  }
}
```

### 6.2 Control RPC（`tlmc:ctl:*`）与 Dashboard Server REST 接口矩阵

所有端点均强制执行 HMAC-SHA256 签名、Django 会话鉴权及 `AuditLog` 审计落库（在落库前自动脱敏 `api_key`、`coding_plan_key`、`oauth_token`、`monitor_api_key`、`token` 等密钥字段）：

| 领域 | Control RPC Action | Dashboard REST 路由 | 说明 |
|---|---|---|---|
| **能力矩阵与预设** | `routing.capabilities` | `GET /api/v1/routing/capabilities` | 返回 Coding Agent 能力矩阵、原生 `thinking_effort` 枚举、内置订阅 Provider 与按量 API 预设模板 |
| **供应商与模型目录** | `providers.list` | `GET /api/v1/providers` | 列出所有供应商及其内嵌模型目录、关联账号数与引用 Profile 数 |
| | `providers.create` | `POST /api/v1/providers` | 创建自定义/预设 `metered_api` 供应商（可选附带初始模型） |
| | `providers.update` | `PUT /api/v1/providers/{id}` | 更新 `display_name`、`protocol`、`base_url`、`custom_headers`、`enabled`（内置供应商受保护） |
| | `providers.delete` | `DELETE /api/v1/providers/{id}` | 删除自定义供应商（若被账号或 Profile 引用返回 `409 in_use`） |
| | `providers.discover_models` | `POST /api/v1/providers/{id}/discover-models` | 使用指定账号或临时 `api_key` 探测上游 `/models` 并可选写入 `provider_models` |
| | `providers.upsert_model` | `PUT /api/v1/providers/{id}/models` | 新增/更新 `(provider_id, model_id)` 及其 6 项单价（`input`、`output`、`cache_hit`、`cache_miss`、`cache_write_30m`、`cache_write_12h`） |
| | `providers.delete_model` | `DELETE /api/v1/providers/{id}/models/{model_id}` | 删除模型（若被 `AgentProfile` 引用返回 `409 in_use`） |
| **推理账号池** | `accounts.list` / `accounts.get` | `GET /api/v1/accounts`, `GET /api/v1/accounts/{name}` | 查询推理账号（含 `provider_id`、`provider_kind`、`auth_method`、`compatible_agents`、租约、配额窗口或美元预算花费） |
| | `accounts.create` | `POST /api/v1/accounts` | 非交互式新增账号（`api_key`、`coding_plan_key` 或 `claude_sub` `oauth_token`） |
| | `accounts.login.*` | `POST /api/v1/accounts/login/start`, `GET/POST .../{sid}` | 无头沙箱交互式 CLI OAuth 登录（`agy`、`claude_sub`、`codex_sub`、`zai_sub`、`minimax_sub`） |
| | `accounts.update` | `PUT /api/v1/accounts/{name}` | 更新优先级、并发上限、配额地板/Token 上限或美元预算、区域，或轮换 API Key |
| | `accounts.test_connection` | `POST /api/v1/accounts/test-connection` | 针对 `provider.base_url` 探测已存或草稿 API / Coding Plan Key 连通性 |
| | `accounts.enable` / `disable` / `refresh` / `refresh_all` / `remove` / `import_ambient` | `POST/DELETE /api/v1/accounts/...` | 生命周期管理（若账号被 `profile_accounts` 绑定，`remove` 默认返回 `409 in_use`，除非传 `force=true`） |
| **Agent 预设** | `profiles.list` | `GET /api/v1/profiles` | 列出所有 Profile 及其兼容状态与引用它的 Role 列表 |
| | `profiles.create` / `update` | `POST /api/v1/profiles`, `PUT /api/v1/profiles/{name}` | 创建/编辑/重命名 Profile（自动将 `(provider_id, model_id)` 登记至 `provider_models`） |
| | `profiles.delete` | `DELETE /api/v1/profiles/{name}` | 删除 Profile（若被任何 Role 引用，返回 `409 in_use` 及具体引用列表） |
| **角色路由** | `roles.list` | `GET /api/v1/roles` | 返回全部 4 个 `role_routes`（`triage`、`prover`、`reviewer`、`rework`）、有序 `steps` 及实时可用槽位数 |
| | `roles.update` | `PUT /api/v1/roles/{role}` | 原子更新 `enabled`、`follow_role`、有序 `steps`、`selection_policy`、`weekly_min`、`five_hour_min`、`timeout_hours`、`extra_options` |
| **GitHub 凭据池** | `github.list` / `create` / `update` / `enable` / `disable` / `test` / `remove` | `GET/POST/PUT/DELETE /api/v1/github-accounts...` | 独立 GitHub 账号 CRUD、PAT 轮换、REST 限流探测与 Fork 可达性校验 |
| **拓扑包与审计** | `routing.export` / `routing.import` | `POST /api/v1/routing/export`, `POST /api/v1/routing/import` | 脱敏纯拓扑 JSON 导入导出（Web/RPC 侧严格 `include_secrets=false`；含密迁移包仅限 CLI） |
| | `routing.revisions` | `GET /api/v1/routing/revisions` | 查询供应商/模型/Profile/角色路由变更审计历史 |
| **任务调试钉死** | `tasks.pin` / `tasks.unpin` | `POST /api/v1/tasks/{id}/pin`, `POST /api/v1/tasks/{id}/unpin` | 排障时按需将单任务临时钉死到指定 `profile_name`（及可选 `account_name`）；废弃 `tasks.sync_policy` |

### 6.3 扁平化 `tlmc` CLI 命令树

```text
tlmc provider list | show <id> | add <id> [--preset ...] | edit <id> | remove <id>
tlmc provider models <id> [--discover]
tlmc provider set-model <id> <model_id> [--input-price ...] [--output-price ...] \
    [--cache-hit-price ...] [--cache-miss-price ...] \
    [--cache-write-30m-price ...] [--cache-write-12h-price ...]
tlmc provider remove-model <id> <model_id>

tlmc account list [--provider <id>] | show <name> | login <provider_id> --name <name>
tlmc account add <name> --provider <id> [--api-key ... | --coding-plan-key ...]
tlmc account edit <name> [...] | test <name> | refresh [<name>|--all]
tlmc account enable <name> | disable <name> | remove <name> | import-ambient

tlmc profile list | show <name> | add <name> --agent <cli> --provider <id> --model <m> [--effort <e>]
tlmc profile edit <name> [...] | rename <old> <new> | remove <name>

tlmc role list | show <role>
tlmc role set <role> --primary <profile> [--fallbacks p2,p3] [--follow <role>] \
    [--policy ...] [--weekly-min ...] [--five-hour-min ...] [--timeout-hours ...]

tlmc github list | add <name> --github-id <user> [--fork <owner/repo>] [--sync/--no-sync] [--submit/--no-submit]
tlmc github edit <name> [...] | test [<name>] | enable <name> | disable <name> | remove <name>

tlmc routing export [-o routing.json] [--with-encrypted-secrets]
tlmc routing import -i routing.json [--overwrite] [--allow-secrets/--no-allow-secrets]

tlmc task pin <task_id> --profile <name> [--account <name>]
tlmc task unpin <task_id>
```

---

## 7. Web Dashboard 与 Terminal TUI 界面信息架构

### 7.1 Web SPA 与 Textual TUI 统一导航布局

`Dashboard-Server-Frontend`（`AppShell.tsx`）与 `Terminal`（`shell.py`）采用完全一致的控制区布局：

- **监控区（不变）：** `Overview`（`1`）、`Problems`（`2`）、`Tasks`（`3`）、`PRs`（`4`）、`Context`（`5`）、`Activity`（`6`）。
- **控制区：**
  1. **`AI & Routing（模型与路由）`（`#/routing`，旧 `#/accounts` 自动跳转；快捷键 `7`）：** 四页签联动工作台：
     - **Tab 1 — `Providers & Models（供应商与模型目录）`：** 顶部网格展示 5 个内置订阅卡片 + 自定义按量 API 供应商卡片 + `+ 新增 API 供应商` 弹窗（支持 DeepSeek、OpenRouter、Z.ai API、MiniMax API、OpenAI、Anthropic、Gemini、自定义端点一键预设）；展开或侧拉抽屉即可查看 **6 列模型单价表**（`Model ID`、`Input`、`Output`、`Cache Hit`、`Cache Miss`、`30m 缓存写入`、`12h 缓存写入`；显式 `0` 显示 `$0.00 (免费)`，留空显示 `回退`）并支持一键 `探测 /models`。
     - **Tab 2 — `Accounts（推理账号池）`：** 按供应商与状态筛选的纯推理账号表；新建/编辑弹窗严格按 `Provider.kind` 自适应切换「订阅制表单（无头 CLI OAuth 终端或 `zai_sub`/`minimax_sub` Coding Plan Key + `5h`/`weekly` 余量覆盖 + Token 上限）」或「按量 API 表单（API Key + 连通性测试 + 日/周美元预算 + 日请求上限）」，零角色复选框、零模型 CSV、零账号级单价输入框。
     - **Tab 3 — `Profiles（Agent 预设）`：** 结构化预设卡片：`Name`、`Coding Agent` 下拉、`Provider` 下拉（`agy`/`claudecode`/`codex` 自动锁定）、`Model` 组合框（下拉已有目录模型 + 自由输入自动登记）、`Thinking Effort` 下拉（`默认(省略)` + CLI 原生枚举；`agy` 后缀模型自动锁定默认）及可折叠高级项 `限定指定账号子集`。实时展示被哪些 Role 引用，被引用时禁用删除并给出提示。
     - **Tab 4 — `Role Routing（流水线角色路由）`：** 并排/堆叠展示 **`Triage`**、**`Prover`**、**`Reviewer`** 与 **`Rework`**（带 `跟随 Triage` 开关）四张路由卡；支持可视化主备 Profile 链排序、每步实时健康槽位数徽章、选号策略、超时小时数、订阅配额地板及审稿独立性档位（`distinct_provider` \| `distinct_model` \| `none`）。
  2. **`GitHub`（`#/github`，快捷键 `g`）：** 展示 `upstream_repo` 及 `github_accounts` 表（名称、`GitHub ID`、`Fork 仓库`、`同步/提交权限`、`每小时限流`、`状态`与 `测试 PAT`）。
  3. **`Rework`（`#/rework`，快捷键 `8`）：** 被拒 PR 队列与解锁治理。
  4. **`System`（`#/system`，快捷键 `9`）：** Supervisord 进程心跳、Redis 水位线、同步历史、会话管理与审计日志。
  5. **`Config`（`#/config`，快捷键 `0`）：** 瘦身为纯静态系统参数（并发、评审模式/最大轮次、提交/轮询/返工策略、账号刷新冷却周期及受保护隔离/Lean 配置），彻底移除 `Sync All Tasks` 按钮与 20+ 个历史兼容字段。
- **运行详情与 Trace 账单明细（`TaskDetail` / `AgentRunTraceSheet`）：** 完整展示 6 项 Token 指标（`Input`、`Output`、`Cache Hit`、`Cache Miss`、`30m 缓存写入`、`12h 缓存写入`）以及 `AgentRun` 固化金额 `cost_usd`。

---

## 8. 零停机无损迁移、冷启动初始化与四阶段实施路线

### 8.1 存量环境全自动无损迁移（Alembic `0008` + 启动迁移器）

1. **数据库迁移（`migrations/versions/0008_unified_ai_routing.py`）：**
   - 创建 `providers`、`provider_models`、`agent_profiles`、`profile_accounts`、`role_routes`、`role_route_steps`、`github_accounts`、`routing_revisions` 并扩展执行表新列；幂等灌入 5 个内置订阅 Provider 与默认模型。
   - **存量 `tlmc.accounts` 自动分流（零重新登录）：**
     - `provider = 'github'` 的记录迁入 `tlmc.github_accounts`（`can_sync = 'sync' in roles`、`can_submit = 'submit' in roles`）并回填 `submissions.github_account_id`；
     - `agy` / `claude_sub` / `codex_sub` 1:1 映射为 `cli_oauth`；
     - `zai` / `minimax` 自动区分纯 OAuth（`cli_oauth`）、Coding Plan 套餐 Key（归入 `zai_sub` / `minimax_sub` 的 `coding_plan_key`，恢复 `5h`/`weekly` 配额监控）以及指向 `/api/paas/v4` 或配了非零单价的按量 Key（自动创建/挂入 `zai_api` / `minimax_api` 按量 Provider）；
     - `openai_compat` / `anthropic_compat` / `gemini_api` 按规范化 `(protocol, base_url)` 自动聚类生成命名 `metered_api` Provider，将原账号的 `models` 与 `pricing` 迁入 `tlmc.provider_models`；
     - `MasterKeyRing.decrypt_json` 保留旧 Provider 名称的 AES-GCM AAD 回退，所有历史加密密文零报错解密。
   - **存量 `tlmc.tasks` 平滑转换：** 将既有 `prover_*` / `zcode_session_id` 映射至 `affinity_*` 与 `last_prover_*` 列后移除旧列。
2. **幂等 `config.json` -> PostgreSQL 导入器（`tlmc.routing.legacy_migrator`）：**
   - 在 `tlmc db upgrade` 时若检测到 `config.json` 仍含旧版路由键（`agent_profiles`、`prover.model`、`quota.weekly_min`、`github_id` 等），自动将其转换为 `tlmc.agent_profiles` + `tlmc.provider_models` + `tlmc.role_routes` + `tlmc.role_route_steps`（并为 `rework` 设置 `follow_role = 'triage'`），将旧文件备份为 `config.json.pre-v2.bak` 并原子重写瘦身版 `config.json`。

### 8.2 全新安装初始化与双模式导入导出

- **全新安装：** `tlmc db upgrade` 幂等灌入 5 个内置订阅 Provider、默认模型目录、默认 Profile（`zcode-glm-low`、`zcode-glm-max`、`agy-carbon-high`）与默认 4 条 `role_routes`。运行 `tlmc account import-ambient` 可将本机 CLI 登录态（`~/.zcode`、`~/.gemini`、`~/.codex`、`~/.minimax`、`~/.claude`）与 `SK/sk.json` 令牌一键导入 `tlmc.accounts` 与 `tlmc.github_accounts`。
- **双模式导入导出（`tlmc routing export` / `import`）：**
  - 默认模式（脱敏 / Web UI 导出）：导出包含 `providers`、`provider_models`（含全部 6 项单价）、`agent_profiles` 与 `role_routes` 的可移植 v2 JSON，不含任何密钥，可安全提交至 Git 或跨环境复用。
  - `--with-encrypted-secrets`（仅限 CLI）：额外包含 AES-256-GCM 加密的 `accounts` 与 `github_accounts` 信封（以 `0600` 权限落盘），用于跨机器灾备与迁移。

### 8.3 四阶段全栈实施顺序

1. **阶段 1 — 核心 Schema、迁移、6 项计费与路由引擎（`AutoSolver`）：** Alembic `0008`、`config.json` 自动迁移器、6 维 `TokenUsage`（`30m`/`12h` 缓存写入识别 + `cost_usd` 落库）、`AccountPool` + Redis 代数戳热更新、`worker.py` 软会话亲和、`rework` 租约化与 `github_accounts` 独立池。
2. **阶段 2 — Control RPC、瘦身 `config_store` 与扁平化 CLI（`AutoSolver`）：** `providers.*`、`accounts.*`、`profiles.*`、`roles.*`、`github.*`、`routing.*`、`tasks.pin/unpin` RPC 处理器与扁平化 `tlmc provider|account|profile|role|github|routing` CLI 子命令。
3. **阶段 3 — Dashboard 服务端与 Web 前端（`Dashboard-Server` + `Dashboard-Server-Frontend`）：** Django REST 路由与脱敏审计；React `AI & Routing` 四页签工作台（含 6 列单价表）、独立 `GitHub` 视图、瘦身 `ConfigPage` 与 6 维缓存/费用 Trace 展示。
4. **阶段 4 — Terminal TUI 同步对齐（`Terminal`）：** 更新 Textual 端 `AI & Routing` 四页签视图、`GitHub` 视图、瘦身 `Config` 视图与运行/Trace 6 维缓存/费用展示。
