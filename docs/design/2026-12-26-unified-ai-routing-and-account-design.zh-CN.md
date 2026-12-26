# TLMC AutoSolver — 统一 AI 路由、供应商/模型目录与账号治理架构设计规范

- **日期：** 2026-12-26
- **状态：** 已批准的设计规范（可进入分阶段实施计划）
- **演进 / 替代：**
  - `docs/design/2026-12-23-account-manager-design.md`
  - `docs/design/2026-12-26-decouple-coding-agent-and-account-design.md`
- **覆盖范围：** 跨四端全栈重构：
  1. `The-Last-Math-Competition-AutoSolver`（PostgreSQL 数据模型、路由/配额/计费引擎、`worker`、`pr-rework`、Control RPC、CLI）
  2. `The-Last-Math-Competition-AutoSolver-Dashboard-Server`（Django REST 转发层与脱敏审计）
  3. `The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend`（React SPA「模型与路由」四页签工作台、独立 `GitHub` 视图、瘦身版 `Config`）
  4. `The-Last-Math-Competition-AutoSolver-Terminal`（Textual 终端 TUI 与 Web 端保持一致的界面与交互重构）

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
5. **无损自动迁移与双模式导入导出：** 提供 Alembic `0008` 与启动期 `config.json` 自动迁移器（无需重新登录现有账号），并提供脱敏纯拓扑导出（可进 Git）与加密完整 Bundle 导出（跨机迁移）。

### 1.3 非目标与安全红线不变式

- **保持求解器零 HTTP 监听：** `tlmc` 核心进程不暴露任何 HTTP 端口，所有控制面读写继续通过 HMAC-SHA256 签名的 Redis Streams（`tlmc:ctl:*`）完成。
- **零明文密钥泄露：** 凭证始终使用 AES-256-GCM 加密存储，运行时仅物化到 `0700` 沙箱目录或 `finally:` 块立即销毁的 `0600` 临时 Overlay 文件，绝不通过命令行参数传递或通过读接口回传明文。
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
   | `minimax_sub` | MiniMax Coding Plan | `cli_oauth`（`mcode login`）**或** `coding_plan_key`（套餐专属 Key） | `cli_oauth` 仅 `mcode`；<br>`coding_plan_key` 解锁 `mcode` / `zcode` / `opencode` | 统一走订阅窗口/冷却 + Token/请求上限 |

2. **自定义与一键预设按量 API Provider（`kind = 'metered_api'`，`is_builtin = false`）：**
   - 用户可自由创建任意数量的命名 API Provider（如 `deepseek`、`openrouter`、`siliconflow`、`zai_api`、`minimax_api`、`openai`、`anthropic`、`gemini`）。
   - UI 与 CLI 内置常见厂商一键预设模板（自动填好 `protocol`、`base_url` 与常用模型），也支持完全自定义端点。
   - 支持 4 种标准协议：`openai_chat`、`openai_responses`、`anthropic_messages`、`gemini`，所有账号天然支持在 `zcode`、`opencode`、`mcode` 三种开放 CLI 间通过 `0600` 临时 Overlay 无竞态共享。
   - 统一按 `provider_models` 6 项美元单价计算 `cost_usd`，并受账号级 `daily_budget_usd` / `weekly_budget_usd` 预算上限保护。

---

## 3. PostgreSQL 数据库表结构规范（Schema `tlmc`）

### 3.1 `tlmc.providers`（供应商表）

| 列名 | 类型 | 约束 / 默认值 | 说明 |
|---|---|---|---|
| `id` | `VARCHAR(64)` | `PRIMARY KEY` | 唯一标识（如 `agy`、`zai_sub`、`deepseek`、`openrouter`） |
| `display_name` | `VARCHAR(128)` | `NOT NULL` | 界面展示名称 |
| `kind` | `VARCHAR(24)` | `NOT NULL`（`'subscription'` \| `'metered_api'`） | 决定认证模式、配额/预算治理逻辑与表单形态 |
| `is_builtin` | `BOOLEAN` | `NOT NULL DEFAULT false` | 内置 5 个订阅源为 `true`，禁止删除或篡改协议 |
| `protocol` | `VARCHAR(32)` | `NOT NULL` | 内置适配器标识或开放协议（`openai_chat` \| `openai_responses` \| `anthropic_messages` \| `gemini`） |
| `base_url` | `TEXT` | `NULL` | `metered_api` 必填并自动规范化；内置订阅源按适配器与 `region` 解析 |
| `custom_headers` | `JSONB` | `NOT NULL DEFAULT '{}'::jsonb` | 非机密自定义请求头（如 OpenRouter `HTTP-Referer`、`X-Title`） |
| `enabled` | `BOOLEAN` | `NOT NULL DEFAULT true` | 供应商总开关 |
| `created_at` / `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | 创建与更新时间 |

### 3.2 `tlmc.provider_models`（供应商模型目录与 6 项单价表）

| 列名 | 类型 | 约束 / 默认值 | 说明 |
|---|---|---|---|
| `provider_id` | `VARCHAR(64)` | `PRIMARY KEY`, `FK -> providers(id) ON DELETE CASCADE ON UPDATE CASCADE` | 所属供应商 |
| `model_id` | `VARCHAR(128)` | `PRIMARY KEY` | 传给 CLI / API 的精确模型名（如 `GLM-5.4`、`deepseek-reasoner`） |
| `display_name` | `VARCHAR(128)` | `NULL` | 可选展示别名 |
| `input_per_1m_usd` | `DOUBLE PRECISION` | `NULL` (`>= 0`) | 标准输入单价（$/1M tokens）；显式 `0` = 免费 |
| `output_per_1m_usd` | `DOUBLE PRECISION` | `NULL` (`>= 0`) | 输出单价（$/1M tokens）；显式 `0` = 免费 |
| `cache_hit_per_1m_usd` | `DOUBLE PRECISION` | `NULL` (`>= 0`) | 缓存命中读取单价（$/1M tokens）；显式 `0` = 免费；`NULL` 回退至有效未命中输入价 |
| `cache_miss_per_1m_usd` | `DOUBLE PRECISION` | `NULL` (`>= 0`) | 缓存未命中纯新输入单价（$/1M tokens）；`NULL` 回退至 `input_per_1m_usd` |
| `cache_write_30m_per_1m_usd` | `DOUBLE PRECISION` | `NULL` (`>= 0`) | **30 分钟（短效 <= 30m）缓存写入单价**（$/1M tokens）；显式 `0` = 免费；`NULL` 回退至有效 12h 写入单价 |
| `cache_write_12h_per_1m_usd` | `DOUBLE PRECISION` | `NULL` (`>= 0`) | **12 小时（长效 > 30m / 默认档）缓存写入单价**（$/1M tokens）；显式 `0` = 免费；`NULL` 回退至有效未命中输入价 |
| `source` | `VARCHAR(24)` | `NOT NULL DEFAULT 'manual'` | `'seed'` \| `'discovered'` \| `'manual'` \| `'auto_profile'` |
| `created_at` / `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | 创建与更新时间 |

> **自动登记与删除保护不变式：** 创建或编辑 `AgentProfile` 时，若填入的 `(provider_id, model_id)` 尚未在 `provider_models` 中存在，同一事务内自动以 `source = 'auto_profile'`（单价全 `NULL`）插入该模型，再通过复合外键校验；任何正被 `AgentProfile` 引用的模型由 PostgreSQL `ON DELETE RESTRICT` 阻止误删。

### 3.3 `tlmc.accounts`（纯推理账号表）

- 外键 `provider_id VARCHAR(64) NOT NULL REFERENCES tlmc.providers(id) ON DELETE RESTRICT ON UPDATE CASCADE`。
- 认证方式 `auth_method VARCHAR(24) NOT NULL`（`'cli_oauth'` \| `'coding_plan_key'` \| `'api_key'`）与可选 `region VARCHAR(16)`（`'global'` \| `'cn'`）。
- 保留调度与健康字段：`priority`、`status`、`status_reason`、`cooldown_until`、`consecutive_rate_limits`、`max_concurrent`、`daily_request_limit`。
- 订阅专属限额列：`weekly_min`、`five_hour_min`（为 `NULL` 时继承当前运行的 `RoleRoute` 默认水位）、`daily_token_limit`、`weekly_token_limit`。
- 按量 API 专属预算列：`daily_budget_usd`、`weekly_budget_usd`（直接提升为一等公民数值列，不再藏在 `metadata_json` 中）。
- 加密凭证列：`encrypted_credentials`、`credentials_sha256`、`credentials_version`、`token_expires_at`、`last_refreshed_at`、`last_quota_at`、`last_used_at`、`metadata_json`。
- **彻底删除原冗余列与杂项：** 移除 `roles` 列，清空 `metadata_json` 中的 `models`、`pricing`、`base_url`、`wire_api`、`github_id`、`fork_repo`。

### 3.4 `tlmc.agent_profiles` 与 `tlmc.profile_accounts`

- `tlmc.agent_profiles`：
  - `name VARCHAR(64) PRIMARY KEY`
  - `coding_agent VARCHAR(16) NOT NULL`
  - `provider_id VARCHAR(64) NOT NULL REFERENCES tlmc.providers(id) ON DELETE RESTRICT ON UPDATE CASCADE`
  - `model_id VARCHAR(128) NOT NULL`（与 `provider_id` 组成复合外键指向 `tlmc.provider_models(provider_id, model_id) ON DELETE RESTRICT ON UPDATE CASCADE`）
  - `thinking_effort VARCHAR(24) NULL`（各 CLI 原生档位或 `NULL`；`agy` 带 `-high` 等后缀的模型强制锁定为 `NULL`；彻底移除 `disable_thinking_effort`）
  - `description VARCHAR(256) NULL`
- `tlmc.profile_accounts`（可选高级专号限定表；无记录代表使用该 `provider_id` 下所有健康且兼容的账号）：
  - `(profile_name, account_id)` 复合主键；`profile_name -> agent_profiles(name) ON DELETE CASCADE ON UPDATE CASCADE`，`account_id -> accounts(id) ON DELETE RESTRICT`。

### 3.5 `tlmc.role_routes` 与 `tlmc.role_route_steps`

- `tlmc.role_routes`（固定 4 行：`'triage'`、`'prover'`、`'reviewer'`、`'rework'`）：
  - `role VARCHAR(16) PRIMARY KEY`
  - `enabled BOOLEAN NOT NULL DEFAULT true`
  - `follow_role VARCHAR(16) NULL REFERENCES tlmc.role_routes(role)`（`rework` 默认设为 `'triage'`，校验禁止环路）
  - `selection_policy VARCHAR(32) NOT NULL DEFAULT 'earliest_reset_balanced'`
  - `weekly_min DOUBLE PRECISION NOT NULL DEFAULT 0.05`、`five_hour_min DOUBLE PRECISION NOT NULL DEFAULT 0.10`
  - `timeout_hours DOUBLE PRECISION NOT NULL`
  - `extra_options JSONB NOT NULL DEFAULT '{}'::jsonb`（承载 `prover.session_db_per_task`、`reviewer.isolated_project` 等角色专有执行开关）
- `tlmc.role_route_steps`（统一主备有序链：`step_idx = 0` 为主 Profile，`step_idx >= 1` 为依次降级的 Fallback Profiles）：
  - `(role, step_idx)` 复合主键
  - `profile_name VARCHAR(64) NOT NULL REFERENCES tlmc.agent_profiles(name) ON DELETE RESTRICT ON UPDATE CASCADE`

### 3.6 `tlmc.github_accounts` 与 `tlmc.routing_revisions`

- `tlmc.github_accounts`：独立承载 `id`、`name`、`github_id`、`fork_repo`、`can_sync`、`can_submit`、`priority`、`max_concurrent`、`min_remaining_ratio`、`status`、`cooldown_until`、`rate_limit_remaining`、`rate_limit_limit`、`rate_limit_reset_at`、`encrypted_token`、`token_sha256`、`credentials_version`。
- `tlmc.routing_revisions`：记录每次 `providers` / `provider_models` / `agent_profiles` / `role_routes` 变更的操作者、动作、前后 Diff 与脱敏拓扑快照。

### 3.7 执行与审计表字段更新（`agent_runs` / `agent_steps` / `rounds` / `tasks` / `submissions`）

1. **`tlmc.agent_runs`**：
   - `account_id` 外键改为 `ON DELETE SET NULL`，新增快照列 `account_name_snapshot VARCHAR(64)`、`provider_id VARCHAR(64)`，确保删除旧账号后历史账单与审计轨迹零丢失。
   - 新增两列缓存写入分档 Token 与落盘金额列：
     - `cache_write_30m_tokens BIGINT NULL`
     - `cache_write_12h_tokens BIGINT NULL`
     - `cost_usd DOUBLE PRECISION NOT NULL DEFAULT 0.0`
2. **`tlmc.agent_steps`**：同步新增 `cache_write_30m_tokens BIGINT NULL` 与 `cache_write_12h_tokens BIGINT NULL`。
3. **`tlmc.rounds`**：`reviewer_account_id` 外键改为 `ON DELETE SET NULL`，新增 `reviewer_account_name_snapshot VARCHAR(64)`。
4. **`tlmc.tasks`**：移除原有的 7 个僵化绑定列，替换为：
   - **软会话亲和列：** `affinity_account_id`、`affinity_provider_id`、`affinity_coding_agent`、`affinity_session_id`；
   - **可选调试钉死列（默认 `NULL`）：** `pinned_profile_name`、`pinned_account_id`；
   - **最近一轮 Prover 归属列（供审稿独立性判断与 PR 模板渲染）：** `last_prover_provider_id`、`last_prover_coding_agent`、`last_prover_model`。
5. **`tlmc.submissions`**：`account_id` 迁移为指向 `tlmc.github_accounts(id) ON DELETE SET NULL` 的 `github_account_id` + `github_account_name_snapshot`。

---

## 4. Token 归一化、30m/12h 缓存写入识别与精确计费公式

### 4.1 6 维 `TokenUsage` 结构

`src/tlmc/agents/base.py` 中的 `TokenUsage` 扩展为 6 个正交维度：
- `input_tokens`：总输入 Token（`miss + hit + write_30m + write_12h`）
- `output_tokens`：输出（含推理输出）Token
- `cache_hit_tokens`：缓存读取 / 命中 Token
- `cache_miss_tokens`：**纯未命中且非缓存写入的普通新输入 Token**（修复旧版将 `cache_creation` 混入 `cache_miss` 的问题）
- `cache_write_30m_tokens`：TTL <= 30 分钟的缓存写入 Token
- `cache_write_12h_tokens`：TTL > 30 分钟（或未返回细分 TTL 档位）的缓存写入 Token

### 4.2 30 分钟 vs 12 小时缓存写入识别与默认归档规则

`parse_usage_tokens` 解析各 CLI（`zcode`、`opencode`、`mcode`、`claudecode`、`codex`、`agy`）上报的 `usage` 字典时按以下优先级归类：

1. **优先提取带显式 TTL 档位的缓存写入字段：**
   - **30 分钟短效档（`w_30m`，`TTL <= 1800s`）：** 匹配 `cache_write_30m_tokens`、`cacheWrite30mTokens`、`write_30m`、`ephemeral_30m_input_tokens`、`ephemeral_5m_input_tokens`（Anthropic 短效缓存档 `<= 30m`），或 `cache_creation` / `write_details` 中显式标记 `ttl <= 1800`（`"5m"`、`"15m"`、`"30m"`）的写入量。
   - **12 小时长效档（`w_12h`，`TTL > 1800s`）：** 匹配 `cache_write_12h_tokens`、`cacheWrite12hTokens`、`write_12h`、`ephemeral_12h_input_tokens`、`ephemeral_1h_input_tokens`（Anthropic 长效缓存档 `> 30m`），或显式标记 `ttl > 1800`（`"1h"`、`"12h"`、`"24h"`）的写入量。
2. **总缓存写入兜底（无法分辨时默认按 12 小时计算）：**
   - 读取总缓存写入字段 `w_total`（`cache_creation_input_tokens`、`cacheCreationInputTokens`、`cache_write_tokens`、`cache.{write,creation,write_tokens}`）。
   - 若 CLI / 供应商仅返回总 `w_total` 而未拆分 TTL，或 `w_total > w_30m + w_12h`，则所有未分辨余量 `w_total - (w_30m + w_12h)` **全部计入 `cache_write_12h_tokens`**，按 12 小时缓存写入单价计费。
3. **避免重复扣费：**
   - 对于 `input_tokens` 不含缓存的供应商报文（如 Anthropic / AI SDK，`input_includes_cache=False`），`cache_miss_tokens = raw_in`（不再把 `w_total` 叠加进 `cache_miss_tokens`），`input_tokens = raw_in + hit + w_30m + w_12h`。
   - 对于 `input_tokens` 已包含全部缓存的报文（`input_includes_cache=True`），`cache_miss_tokens = max(0, raw_in - hit - w_30m - w_12h)`。

### 4.3 单次运行金额公式（`agent_runs.cost_usd`）

给定模型在 `tlmc.provider_models` 上的 6 项可空单价 `(p_in, p_out, p_hit, p_miss, p_w30m, p_w12h)`：

1. **显式 `0`（免费）与留空 `NULL`（回退）语义：**
   - 任何单价字段只要显式填 `0`（`0.0`），即严格按 **`$0.00 / 1M tokens`（免费）** 计算；**仅当字段为 `NULL`（未填）时才触发回退链：**
     - `eff_in = p_in if p_in is not None else 0.0`
     - `eff_out = p_out if p_out is not None else 0.0`
     - `eff_miss = p_miss if p_miss is not None else eff_in`
     - `eff_hit = p_hit if p_hit is not None else eff_miss`
     - `eff_w12h = p_w12h if p_w12h is not None else eff_miss`
     - `eff_w30m = p_w30m if p_w30m is not None else eff_w12h`
2. **金额计算与固化：**
   - 当存在任何缓存分项统计时：
     $$
     \text{cost\_usd} = \frac{
       t_{\text{miss}} \cdot \text{eff\_miss}
       + t_{\text{hit}} \cdot \text{eff\_hit}
       + t_{\text{w30m}} \cdot \text{eff\_w30m}
       + t_{\text{w12h}} \cdot \text{eff\_w12h}
       + t_{\text{out}} \cdot \text{eff\_out}
     }{1\,000\,000}
     $$
   - 当 CLI 仅返回总输入/总输出且所有缓存列均为 `NULL` 时：
     $$
     \text{cost\_usd} = \frac{t_{\text{in}} \cdot \text{eff\_in} + t_{\text{out}} \cdot \text{eff\_out}}{1\,000\,000}
     $$
   - 每次 `AgentRun` 结束时立即按当前模型单价算出 `cost_usd` 写入 `tlmc.agent_runs.cost_usd`；账号日/周已用预算直接通过 SQL `SUM(cost_usd)` 聚合，天然支持单账号多模型混合计费，且不受事后调价或删改模型影响。

---

## 5. 动态路由引擎、Task 软会话亲和与毫秒级热更新

### 5.1 Redis 代数戳热更新缓存（`tlmc:routing:gen`）

- 任何对 `providers`、`provider_models`、`accounts`、`agent_profiles`、`role_routes`、`github_accounts` 的写事务提交后，立即在 Redis 执行 `INCR tlmc:routing:gen`。
- `scheduler`、`resumer`、`account-manager`、`pr-rework`、`control` 进程在内存缓存 `RoutingSnapshot` 并按代数戳比对刷新（附带 5 秒兜底 TTL），无需重启任何服务即可全局实时生效。

### 5.2 精简后的单向选号流水线

对任意角色 `role`（`triage` \| `prover` \| `reviewer` \| `rework`）：

1. **解析角色路由：** 读取 `role_routes[role]`；若设置了 `follow_role`（如 `rework -> triage`），继承目标角色的 Profile 主备链、配额地板与 `selection_policy`。
2. **检查显式调试钉死（仅当管理员手动 `tlmc task pin` 时非空）：** 若 `task.pinned_profile_name` 非空，仅尝试该 Profile（及可选 `pinned_account_id`）。
3. **按序遍历 `[step 0 (主), step 1 (备 1), ...]`：**
   - 跳过 `provider.enabled == false` 的步骤。
   - **审稿独立性过滤（`role == 'reviewer'`）：** 按 `config.json -> review.independence` 执行三档判断：
     - `'distinct_provider'`（默认）：跳过 `profile.provider_id == task.last_prover_provider_id` 的步骤（因自定义供应商已拥有独立 `provider_id`，`deepseek` 与 `openrouter` 天然视为不同供应商）；
     - `'distinct_model'`：允许同一聚合供应商（如 OpenRouter），但要求 `profile.model_id != task.last_prover_model`；
     - `'none'`：不限制（便于单号联调测试）。
   - **筛选该 `profile.provider_id` 下的候选账号：**
     1. 状态健康（非 `disabled` / `needs_reauth`）且未处于 `cooldown_until` 冷却期内；
     2. 若该 Profile 配置了 `profile_accounts` 子集，则账号必须属于该子集；
     3. 账号 `(provider, auth_method)` 兼容 `profile.coding_agent`；
     4. 通过限额门控：日请求上限 +（订阅制校验 `5h/weekly` 远端余量线与本地日/周 Token 上限；按量 API 制校验 `day_cost_usd < daily_budget_usd` 与 `week_cost_usd < weekly_budget_usd`）；
     5. 当前活跃租约数 `< account.max_concurrent`。
   - **Prover 软会话亲和加权（Soft Session Affinity）：**
     - 当 `role == 'prover'` 时，若当前步骤的 `(provider_id, coding_agent)` 与 `task.affinity_provider_id / affinity_coding_agent` 一致，且 `task.affinity_account_id` 位于上述合格候选集内，则优先锁定该亲和账号并携带 `--resume <affinity_session_id>`（同时应用最新 Profile 的 `model_id` 与 `thinking_effort`）。
     - 若配置已切换至新 Provider / 新 CLI，或原亲和账号正在冷却 / 配额耗尽 / 满并发，则**自动放弃旧 `session_id`**，按 `role.selection_policy` 从当前步骤或后续 Fallback Profile 中选出最优健康账号，以 `resume_session = None` 基于工作区现有证明文件、`report.tex`、`problem/HISTORY.md` 与 `last_feedback` 开启新会话无缝续跑。

### 5.3 `pr-rework` AI Summarizer 租约化修复

- `ReworkService` 移除启动期静态 `runner_for_role` 裸调逻辑，改为每次处理被拒 PR 时通过 `AccountPool.acquire_agent("rework")` 申请受管租约与沙箱/`0600` Overlay，完整记录 `AgentRun` Token 与 `cost_usd`；若 `rework` 被禁用或当前无可用账号，平滑降级至确定性规则 `HeuristicSummarizer`。

---

## 6. 瘦身版 `config.json`、Control RPC 契约与 CLI 命令体系

### 6.1 瘦身后的 `config.example.json`

从 `config.json` 中彻底移除 `agent_profiles`、`triage/prover/reviewer` 下的所有模型/CLI/Fallback/选号字段、`quota.*`（含 `glm_*`）、`github_id`、`fork_repo` 及 `accounts.selection_policy` / `accounts.github_min_remaining`，仅保留纯系统运行参数（详见英文主规范 §6.1 JSON 示例）。

### 6.2 Control RPC 与 Dashboard Server REST 接口矩阵

新增/重构六组结构化接口（所有写接口在 `AuditLog` 落库前自动脱敏密钥字段）：
- **`routing.capabilities` / `routing.export` / `routing.import` / `routing.revisions`**：获取 CLI/协议能力矩阵与供应商预设模板、脱敏拓扑 JSON 导入导出、路由变更审计历史。
- **`providers.list|create|update|delete|discover_models|upsert_model|delete_model`**：管理供应商、一键探测上游 `/models`、编辑每模型 **6 项单价（含 30m / 12h 缓存写入价）**。
- **`accounts.list|get|create|update|login.*|test_connection|enable|disable|refresh|refresh_all|remove|import_ambient`**：管理纯大模型推理账号。
- **`profiles.list|create|update|delete`**：管理 Agent 预设（保存时自动将新模型登记至 `provider_models`，删除时校验 `role_route_steps` 引用保护）。
- **`roles.list|update`**：原子更新 `triage` / `prover` / `reviewer` / `rework` 四大角色的主备 Profile 链、跟随关系、选号策略、超时与配额余量保护线。
- **`github.list|create|update|enable|disable|test|remove`**：独立管理 GitHub PAT 池、Fork 仓库校验与每小时 API 限流状态。
- **`tasks.pin|unpin`**：替代原有的 `tasks.rebind_account` 与已废弃的 `tasks.sync_policy`，供排障时按需将单任务临时钉死到指定 Profile/Account。

### 6.3 扁平化 `tlmc` CLI 子命令体系

与领域模型一一对应平铺为顶层子命令组：
- `tlmc provider ...`（含 `models --discover` 与 `set-model` 6 项单价参数）
- `tlmc account ...`（纯推理账号登录、添加、测试、刷新、限额与 `import-ambient`）
- `tlmc profile ...`（Agent 预设增删改查与重命名）
- `tlmc role ...`（四大流水线角色路由配置）
- `tlmc github ...`（独立 GitHub PAT 与 Fork 池管理）
- `tlmc routing export|import`（默认导出脱敏纯拓扑 JSON；`--with-encrypted-secrets` 导出含密完整跨机迁移包）
- `tlmc task pin|unpin`

---

## 7. Web Dashboard 与 Terminal TUI 界面信息架构

`Dashboard-Server-Frontend` 与 `Terminal` 保持完全一致的导航与交互心智：

1. **原 `Accounts` 升级为 `AI & Routing（模型与路由）`（路由 `#/routing`，旧 `#/accounts` 自动跳转；TUI 快捷键 `7`），内设 4 个联动页签：**
   - **Tab 1 — `Providers & Models（供应商与模型目录）`：** 顶部展示 5 个内置订阅卡片与自定义按量 API 供应商卡片（支持从 DeepSeek / OpenRouter / Z.ai API / MiniMax API / OpenAI / Anthropic / Gemini 预设一键创建）；展开供应商即可一键拉取 `/models` 并内联编辑 **6 列模型单价（普通输入、输出、缓存命中、缓存未命中、30 分钟缓存写入、12 小时缓存写入；显式 `0` 显示为免费，留空显示回退）**。
   - **Tab 2 — `Accounts（推理账号池）`：** 按供应商分组筛选；新建/编辑弹窗严格按所选供应商的 `kind` 自动呈现「订阅制表单（无头 OAuth 终端 / Coding Plan 套餐 Key + 5h/周余量线 + Token 上限）」或「按量 API 表单（API Key + 连通性测试 + 日/周美元预算）」，彻底去除角色复选框、模型 CSV 与账号级单价框。
   - **Tab 3 — `Profiles（Agent 预设）`：** 卡片式联动编辑 `Name + Coding Agent + Provider（官方订阅 CLI 自动锁死）+ Model（下拉已有模型 + 支持自由输入自动登记）+ Thinking Effort（单一档位下拉，agy 后缀模型自动锁默认）+ 高级指定账号子集`，实时显示被哪些 Role 引用。
   - **Tab 4 — `Role Routing（流水线角色路由）`：** 并排展示 `Triage`、`Prover`、`Reviewer`、`Rework`（带“跟随 Triage”开关）四张路由卡，可视化排序主备 Profile 链、实时显示每步可用并发槽位数、配置选号策略、超时、订阅配额地板及审稿独立性档位。
2. **独立 `GitHub` 集成视图（`#/github`）：** 集中管理 `upstream_repo` 与多把 GitHub PAT / Fork 提交池、连通性校验与剩余 API 额度。
3. **瘦身版 `Config`（`#/config`，快捷键 `0`）：** 移除 `Sync All Tasks` 按钮与 20+ 个历史兼容字段，仅保留清爽的全局并发、审稿轮次、提交/返工策略、账号刷新冷却周期及安全隔离受保护配置。
4. **运行详情与 Trace 账单明细（`TaskDetail` / `AgentRunTraceSheet`）：** 完整展示 6 项 Token 指标（含 `30m 缓存写入` 与 `12h 缓存写入`）及当次固化的美元花费 `cost_usd`。

---

## 8. 零停机无损迁移、冷启动初始化与四阶段实施路线

### 8.1 存量环境全自动无损迁移（Alembic `0008` + 启动迁移器）

1. **数据库迁移（`0008_unified_ai_routing.py`）：**
   - 创建新表并幂等灌入 5 个内置订阅 Provider 与预置常用模型。
   - **存量 `tlmc.accounts` 自动分流（零重新登录）：**
     - `provider = 'github'` 的记录无损迁入 `tlmc.github_accounts` 并更新 `submissions.github_account_id`；
     - `agy` / `claude_sub` / `codex_sub` 直接映射为 `cli_oauth`；
     - `zai` / `minimax` 自动识别纯 OAuth（`cli_oauth`）、Coding Plan 套餐 Key（归入 `zai_sub` / `minimax_sub` 的 `coding_plan_key`，恢复 `5h/weekly` 配额监控）或已配非零单价/开放平台 URL 的按量 Key（自动挂入 `zai_api` / `minimax_api` 按量 Provider）；
     - `openai_compat` / `anthropic_compat` / `gemini_api` 按规范化 `(protocol, base_url)` 自动聚类生成自定义 `metered_api` Provider，将原账号上的 `models` 与 `pricing` 迁入 `tlmc.provider_models`；
     - `MasterKeyRing.decrypt_json` 保留旧 Provider 名称的 AES-GCM AAD 兼容回退，所有历史加密凭证无缝解密。
   - **存量 `tlmc.tasks` 平滑转换：** 将既有 `prover_account_id` / `prover_session_id` / `prover_provider` / `prover_model` 映射至 `affinity_*` 与 `last_prover_*` 列后移除旧列。
2. **`config.json` 自动入库与瘦身备份：**
   - 升级/启动时若检测到 `config.json` 仍含 `agent_profiles` 或旧版角色内联字段，自动将其转换为规范化的 `tlmc.agent_profiles` 与 `tlmc.role_routes` / `role_route_steps` 写入 PostgreSQL，自动备份 `config.json.pre-v2.bak` 并原子重写瘦身后的 `config.json`。

### 8.2 四阶段全栈落地顺序

1. **阶段 1 — 核心引擎与数据层（`AutoSolver`）：** Alembic `0008` 迁移与 `config.json` 自动转换器、6 维 `TokenUsage`（`30m`/`12h` 缓存写入识别 + `cost_usd` 落库）、`RoutingEngine` 与 Redis 代数戳热更新、`worker.py` 软会话亲和、`rework` 租约化与 `github_accounts` 独立池。
2. **阶段 2 — 控制面 RPC 与 CLI（`AutoSolver`）：** 实现 `providers.*`、`accounts.*`、`profiles.*`、`roles.*`、`github.*`、`routing.*`、`tasks.pin/unpin` RPC 处理器及扁平化 `tlmc` CLI 命令组。
3. **阶段 3 — Dashboard 服务端与 Web 前端（`Dashboard-Server` + `Dashboard-Server-Frontend`）：** Django REST 路由与脱敏审计、React 四页签 `AI & Routing` 工作台（含 6 列单价表）、独立 `GitHub` 页、瘦身 `ConfigPage` 与 Trace 缓存/费用明细。
4. **阶段 4 — Terminal TUI 同步升级（`Terminal`）：** 对齐 Textual 端 `AI & Routing`、`GitHub`、瘦身 `Config` 视图与 6 维缓存/费用展示。
