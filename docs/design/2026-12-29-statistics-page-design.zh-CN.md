# TLMC AutoSolver — 统计页面设计规格

[English](./2026-12-29-statistics-page-design.md)

- **日期：** 2026-12-29
- **状态：** 已实现（现行规范）
- **基于：**
  - `docs/design/2026-12-22-tlmc-autosolver-design.md`
  - `docs/design/2026-12-25-dashboard-v2-fullstack-completion-design.md`
  - `docs/design/2026-12-26-unified-ai-routing-and-account-design.md`
  - `docs/design/2026-12-27-dashboard-mcp-server-design.md`
- **范围：**
  1. `The-Last-Math-Competition-AutoSolver`（统计查询模块、`stats` control action、`tlmc stats` 命令、Alembic 迁移 `0009`、archiver 的 LLM 调用 / 工具调用计数）
  2. `The-Last-Math-Competition-AutoSolver-Dashboard-Server`（`GET /api/v1/stats` facade 路由、`stats` MCP 工具）
  3. `The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend`（新增顶层"统计"页面）
  4. `The-Last-Math-Competition-AutoSolver-Terminal`（新增统计视图）

---

## 1. 目的与目标

目前没有一个地方能回答"求解器表现如何、花了多少"。Overview 页面展示的是实时状态（活跃任务、配额、生命周期漏斗），没有累计结果和用量。本规格新增一个只读统计视图，在 CLI、control RPC、Dashboard API/MCP、Web 前端和 Terminal 中内容一致。

### 1.1 目标

1. **命题结果（全量快照）：** 多少命题经过 triage、被证明、被证否、被声明无法证明证否（按类别）、未得出结论；评审通过率；PR 漏斗；按模型 / agent 的 prover 成功率。
2. **用量（按时间筛选）：** token 用量（全部 6 类）、已记录费用、运行次数、LLM 调用次数和工具调用次数，按 model、coding agent、role、provider、account、agent profile 拆分；每个 task 的平均值；按天趋势。
3. **准确的调用计数：** 在 `agent_runs` 上持久化 `llm_calls` 和 `tool_calls`，使聚合廉价且各 agent 口径一致。
4. **一份数据，五个入口：** 所有客户端共用同一个 `stats` action。

### 1.2 非目标

- 不新增预聚合 / 物化表；实时 SQL 聚合 + 短期 Redis 缓存。
- 不重新计价：页面显示 `agent_runs.cost_usd` 中已记录的费用（订阅类 provider 记为 0）。
- 除链接到现有 Problems / Tasks 页面外，不做单命题下钻。
- 不改变评审的通过逻辑，也不改变 `tasks.outcome` 的写入方式。
- 前端不引入新的图表依赖（见 §7.2）。

---

## 2. 架构

```mermaid
flowchart LR
    CLI["tlmc stats"] --> Q
    Ctl["control action 'stats' (read)"] --> Cache
    Cache{"Redis 缓存<br/>tlmc:cache:stats:*  TTL 60s"} -- 未命中 / fresh=true --> Q["tlmc.stats.compute_stats()"]
    Q --> PG[("PostgreSQL schema tlmc")]
    Dash["Dashboard GET /api/v1/stats"] --> Ctl
    MCP["MCP 工具 'stats'"] --> Ctl
    Web["前端 #/stats"] --> Dash
    TUI["Terminal 统计视图"] --> Dash
    Arch["archiver"] -- "写入 llm_calls / tool_calls" --> PG
```

- **`src/tlmc/stats.py`**（新增）：纯查询模块。`compute_stats(session, params) -> dict`，包含两个独立部分 `outcomes` 和 `usage`。除 DB session 外无 Redis、无 I/O，可在 SQLite 上单元测试。
- **`src/tlmc/control/queries.py`**：注册 `@register("stats", "read", StatsBody)`。handler 用规范化后的参数生成缓存 key，使用现有 `RedisState.cache_get` / `cache_set`（TTL 60 秒），`fresh=true` 时绕过缓存。
- **`tlmc stats`**（CLI）：直接对 PostgreSQL 调用 `compute_stats`（不走缓存），打印 Rich 表格，`--json` 输出原始数据。
- **Dashboard-Server**：一个 facade 路由 `_Route("GET", ^stats$, "stats", "read", {})`，查询参数转入 body；一个 MCP 工具 `stats`（工具数 76 → 77，control action 数 70 → 71）。
- **前端 / Terminal**：只负责渲染，不做聚合计算。

---

## 3. 请求参数（`StatsBody`）

| 字段 | 类型 | 默认 | 含义 |
|---|---|---|---|
| `range` | `"all" \| "24h" \| "7d" \| "30d" \| "custom"` | `"all"` | 用量的时间窗口，基于 `agent_runs.started_at`。 |
| `since` | ISO-8601 时间，可空 | `null` | `range="custom"` 时必填；包含。 |
| `until` | ISO-8601 时间，可空 | `null` | `custom` 时可选；不包含；默认当前时间。 |
| `tz` | IANA 时区名 | `"UTC"` | 按天趋势的分桶时区。前端传浏览器时区，Terminal 传本地时区。非法时区 → `400 invalid_tz`。 |
| `fresh` | bool | `false` | 跳过 Redis 缓存重新计算（"刷新"按钮）。 |

校验：`custom` 缺少 `since`，或 `since >= until`，返回 `400 invalid_range`。时间窗口**只**作用于 `usage` 部分；`outcomes` 始终是全量快照。

缓存 key：`stats:` + 规范化后 `(range, since, until, tz)` 的 SHA-256。相对区间（`24h`/`7d`/`30d`）的终点是计算时刻的"现在"，60 秒缓存带来的漂移可以接受。返回数据带 `generated_at` 和 `cached: bool`，客户端可显示数据时间。

---

## 4. 结果部分（全量快照）

### 4.1 命题结果分类

按命题去重：对每个至少有一个 task 的命题，取其**最新 task**（`tasks.created_at DESC, id DESC`）。分类依据 `tasks.outcome`，即 prover **声称**的结论，不管评审是否通过。

| 类别 | 对最新 task 的规则 |
|---|---|
| `proved`（证明） | `outcome = 'proved'` |
| `disproved`（证否） | `outcome = 'disproved'` |
| `unprovable`（无法证明证否） | `outcome = 'unprovable'`；按 `problems.unprovable_category` 细分（`ill_defined`、`equivalent_to_open_problem`、`missing_mathlib_infra`、`beyond_budget`、`other`，为 NULL 时归入 `unknown`） |
| `no_conclusion`（未得出结论） | `outcome IS NULL` 且 `state IN ('FAILED_BUDGET','FAILED_CRASH','ABORTED')` |
| `in_progress`（进行中） | `outcome IS NULL` 且状态为运行中或暂停（`QUEUED`、`PROVING`、`CHECKING`、`REVIEWING`、`READY_TO_SUBMIT`、`PAUSED_*`、`CRASHED`） |

`in_progress` 不是四个主要类别之一，但单独报告，使各类之和等于 `problems_attempted`。另外报告 `problems_total`（`tlmc.problems` 全部行）和 `problems_never_attempted`（没有任何 task）。

同时以 `by_task` 返回 task 维度（全部 task，不去重）的同口径计数作参考。

### 4.2 Triage

| 指标 | 定义 |
|---|---|
| `scored`（已打分） | `triage_score IS NOT NULL` 且 `triage_notes->>'missing'` 不为 true |
| `missing`（打分缺失） | `triage_notes->>'missing' = 'true'`（该批次没返回这个命题，分数被置为 `0.0`） |
| `untriaged`（未 triage） | `triage_score IS NULL` |
| `batches` | `events` 中 `type = 'triage_batch'` 的数量；`failed_batches` 统计 `triage_failed` + `triage_unparseable` |
| `histogram` | `scored` 命题按 `[0, 1]` 等宽分 10 个桶（最后一桶闭区间） |

### 4.3 评审通过率与轮次

- **已评审轮次：** `rounds.review_verdict IS NOT NULL`。**通过轮次：** `rounds.status = 'accepted'`。
- `round_pass_rate` = 通过轮次 / 已评审轮次。
- `task_pass_rate` = 至少一轮通过的 task / 至少一轮被评审的 task。
- `avg_rounds_to_accept` = 有通过轮次的 task 的 `tasks.round` 平均值；`avg_rounds_all` = 已完成 task（`COMPLETED_STATES`）的 `tasks.round` 平均值。

### 4.4 PR 漏斗

来自 `tlmc.submissions` 和 `tlmc.rejections`：`submitted`（全部行）、`open`、`merged`（`pr_state = 'merged'`）、`closed`（未合并即关闭）、`rework_submissions`（`attempt_no > 1`）、`rejections`（`rejections` 行数）、`problems_merged`（有已合并 PR 的不同命题数）。

### 4.5 按模型和 agent 的 prover 成功率

task 维度，归属到 `tasks.last_prover_model` 和 `tasks.last_prover_coding_agent`（NULL → `unknown`）。分母：有 outcome 或处于终止失败状态（`FAILED_BUDGET`、`FAILED_CRASH`、`ABORTED`）的 task。分子：`outcome IN ('proved','disproved')`。每行返回 `tasks`、`proved`、`disproved`、`unprovable`、`no_conclusion`、`success_rate`。两张表：`by_model`、`by_agent`。

---

## 5. 用量部分（按 `agent_runs.started_at` 时间筛选）

### 5.1 总计

| 字段 | 定义 |
|---|---|
| `runs` | 窗口内 `agent_runs` 数量 |
| `input_tokens`、`output_tokens` | `SUM`，NULL 视为 0 |
| `total_tokens` | `input_tokens + output_tokens`（**不**计入 cache token） |
| `cache_hit_tokens`、`cache_miss_tokens`、`cache_write_30m_tokens`、`cache_write_12h_tokens` | 单独列出 |
| `cost_usd` | 已记录的 `SUM(cost_usd)`（订阅类 provider 为 0） |
| `llm_calls`、`tool_calls` | 新列的 `SUM`（§6） |
| `runs_without_call_counts` | `llm_calls IS NULL` 的运行数（尚未归档或无法确定），作为脚注显示 |
| `runs_without_tokens` | `input_tokens` 和 `output_tokens` 都为 NULL 的运行数 |
| `duration_s` | 有 `ended_at` 的运行的 `SUM(ended_at - started_at)` |

### 5.2 拆分维度

同一组指标（运行数、6 类 token、总 token、费用、llm_calls、tool_calls、耗时）按以下维度分组，按 `total_tokens DESC` 排序：

| 维度 | 列 | NULL 标签 |
|---|---|---|
| `model` | `agent_runs.model` | `unknown` |
| `coding_agent` | `agent_runs.agent` | —（NOT NULL） |
| `role` | `agent_runs.role`（`triage`、`prover`、`reviewer`、`rework` 等） | — |
| `provider` | `agent_runs.provider_id` | `unknown` |
| `account` | `agent_runs.account_name_snapshot`（账号删除后仍保留） | `unknown` |
| `agent_profile` | `agent_runs.agent_profile` | `unknown` |

### 5.3 每个 task 的平均值

基于窗口内 `task_id IS NOT NULL` 的运行（triage 运行没有 task）：`tasks = COUNT(DISTINCT task_id)`；`avg_total_tokens`、`avg_cost_usd`、`avg_duration_s`、`avg_llm_calls`、`avg_tool_calls` = 各项合计 ÷ `tasks`。

### 5.4 按天趋势

用 `zoneinfo` 把每次运行的 `started_at` 转到 `tz` 后按日期分桶（在 Python 中完成，见 §9）；每个点包含 `runs`、`total_tokens`、`cache_hit_tokens`、`cost_usd`。窗口内没有数据的日期由服务端补 0。`range="all"` 时序列从第一次运行的那天开始。

### 5.5 索引

迁移 `0009` 新增 `ix_agent_runs_started_at`（`agent_runs(started_at)`）；现有索引是 `(account_id, started_at)`，无法支撑全局时间区间扫描。

---

## 6. LLM 调用与工具调用计数

### 6.1 Schema（迁移 `0009_agent_run_call_counts`）

```text
agent_runs.llm_calls  INTEGER NULL
agent_runs.tool_calls INTEGER NULL
ix_agent_runs_started_at ON agent_runs(started_at)
```

NULL 表示"未知"（从未归档，或解析器无法确定）；`0` 表示真实的零。

### 6.2 定义

- **1 次 LLM 调用 = 1 个助手回合**（一次模型响应）。
- **tool_calls** = 归档步骤中 `kind = 'tool_call'` 的数量。

### 6.3 Archiver 改动

每个步骤解析器改为返回 `StepList`——`list[Step]` 的子类，附带 `llm_calls: int | None`——现有把结果当列表用的调用方无需改动。`archive_run` 把一次运行的所有 transcript 的 `llm_calls` 相加（全部为 NULL 时为 NULL），从最终步骤列表计算 `tool_calls`，并在写入 `agent_steps` 的同一事务中写入 `agent_runs`。重新归档会覆盖这两个值。

| Agent / 解析器 | 计数的回合边界 |
|---|---|
| `zcode`（`zcode_steps`） | 每个 `step-finish` part |
| `opencode`（有 DB parts） | 委托 `zcode_steps` → `step-finish` |
| `opencode` JSONL 兜底 | 每个 `step_finish` 事件（**新增**） |
| `agy`（`agy_steps`） | 每个 `PLANNER_RESPONSE` 事件 |
| `claudecode` 会话 JSONL | `role = 'assistant'` 行中不同 `message.id` 的数量（Claude Code 会把一次 API 响应拆成共享同一 id 的多行）；没有 id 的行逐行计数（**新增**） |
| `claudecode` 单结果 CLI JSON | 有 `num_turns` 字段时取该值，否则 NULL（**新增**） |
| `codex`（`codex_steps`） | 每个 `turn.completed` 事件（**新增**） |
| `mcode`（`mcode_steps`） | 每个由助手侧事件（thinking / 助手文本 / 工具调用）组成的最大连续块，以工具结果或用户输入为界（**新增**） |

### 6.4 历史数据回填（在迁移 `0009` 中）

- `tool_calls`：精确值 —— 每个已归档运行的 `COUNT(*) FROM agent_steps WHERE kind = 'tool_call'`。
- `llm_calls`：在 Python 中逐个已归档运行处理，按 `step_idx` 顺序读取步骤 kind：
  1. 若有步骤携带 token 用量（`input_tokens` 或 `output_tokens` 非 NULL —— `zcode`、`agy`、`opencode`-DB 满足，这些解析器每个回合恰好把用量挂在一个步骤上），`llm_calls` = 这类步骤的数量。
  2. 否则，`llm_calls` = 助手侧步骤（`thinking`、`tool_call`、不以 `[user] ` 开头的 `text`）组成的最大连续块数，以 `tool_result` 或 `[user]` 步骤分隔。
- `archived = false` 的运行保持 NULL，由 archiver 处理时填入。
- 对没有逐步用量的 agent，回填的 `llm_calls` 是近似值；若原始 transcript 仍在，重新入队归档即可替换为解析器的精确计数。
- `downgrade()` 删除这两列和索引。

---

## 7. 客户端

### 7.1 CLI：`tlmc stats`

```text
tlmc stats [--range all|24h|7d|30d] [--since ISO] [--until ISO] [--tz Asia/Shanghai] [--json]
```

依次打印：结果汇总、triage、评审、PR 漏斗、按模型/agent 的成功率、用量总计，以及每个维度一张表。`--since` 隐含 `range=custom`。直接读 PostgreSQL，不走缓存。

### 7.2 Web 前端：顶层 `#/stats`

- 新导航项 `{ hash: "#/stats", pathname: "/stats", labelKey: "nav.stats", icon: BarChart3 }`，放在"Activity"之后；增加面包屑；`en.ts` / `zh.ts` 增加文案 key。
- `src/pages/Stats.tsx` + `src/features/stats/` 组件，数据通过现有 `useResource` hook 请求 `GET /api/v1/stats`。
- 页面自上而下：
  1. **顶栏：** 区间选择（全部 / 24h / 7d / 30d / 自定义，自定义有两个时间输入框），"刷新"按钮（发送 `fresh=true`），"生成于 …（缓存）"提示。区间写入 hash 查询参数（`?range=7d`），链接可分享。
  2. **结果卡片**（标注"全量快照，不受时间筛选影响"）：证明 / 证否 / 无法证明证否（弹出类别细分）/ 未得出结论 / 进行中；可切换命题维度和 task 维度。
  3. **Triage 卡片：** 已打分 / 打分缺失 / 未 triage / 批次数，以及 10 桶直方图。
  4. **评审与 PR 卡片：** 按轮次和按 task 的通过率、平均轮次、PR 漏斗条（沿用 `LifecycleFunnelBar` 的视觉风格）。
  5. **成功率表：** 按模型、按 agent。
  6. **用量总计：** 总 token、input、output、4 类 cache、费用、运行数、LLM 调用、工具调用、每 task 平均值，以及 `runs_without_call_counts` / `runs_without_tokens` 脚注。
  7. **按天趋势：** 三个小图（token、费用、运行次数）。
  8. **拆分表：** 六个维度用 Tab 切换（Radix Tabs，已是现有依赖）。
- 图表（直方图、趋势线、漏斗）用仓库内的轻量内联 SVG 组件实现，不引入新的图表库。
- 测试：Vitest 覆盖页面（加载、错误、切换区间会更新请求、刷新发送 `fresh=true`）以及图表组件的空状态处理。

### 7.3 Terminal：统计视图

- 新增 Textual 视图 `ui/views/stats.py`，注册到 shell 导航，带 `en` / `zh` 标签。
- 各部分用 Rich 表格渲染；直方图和趋势用 Unicode 块字符 sparkline。
- 导航键 `s`（数字键已被现有视图占用）。视图按键：`a` / `h` / `w` / `m` 切换 全部 / 24h / 7d / 30d，`c` 打开自定义区间弹窗，全局 `r` 以 `fresh=true` 刷新；拆分维度用标签页（`TabbedContent`）。
- 测试沿用现有 Terminal 视图测试方式，mock API client。

### 7.4 Dashboard-Server

- Facade：`_Route("GET", re.compile(r"^stats$"), "stats", "read", {})`；查询参数 `range`、`since`、`until`、`tz`、`fresh` 转入 body。
- MCP：工具 `stats`（`readOnlyHint: true`），严格 JSON schema 与 `StatsBody` 对应；更新文档和工具数量（77 个工具，71 个 control action）。
- 测试：在现有测试套件中覆盖 facade 路由映射和 MCP schema / 分发。

---

## 8. 返回结构（节选）

结构与英文版 §8 完全一致（字段名为英文）：顶层 `generated_at`、`cached`、`window`；`outcomes` 下为 `problems_total`、`problems_attempted`、`problems_never_attempted`、`by_problem`（含 `unprovable_by_category`）、`by_task`、`triage`（含 `histogram`）、`review`、`prs`、`success.by_model` / `success.by_agent`；`usage` 下为 `totals`、`per_task`、`breakdowns`（6 个维度）、`daily`。

分母为 0 时，比率和平均值为 `null`。所有计数为整数；`cost_usd` 为浮点数，保留 6 位小数。

---

## 9. 错误处理与性能

- 校验错误通过 `ControlError` 返回 `400`（`invalid_range`、`invalid_tz`）；数据库错误按标准 `500 internal` control 回复返回。
- `tlmc.stats` 用 SQLAlchemy 取窄列投影，在 Python 中聚合（结果分类、直方图、各维度用量、耗时、按时区分天）。这样同一份代码在 PostgreSQL 和 SQLite（单元测试）上行为一致，也避免了方言相关的 `date_trunc` / interval 运算；用量扫描受时间窗口限制，并由 `ix_agent_runs_started_at` 支撑。
- 按天分桶需要运行镜像中有 IANA 时区数据，因此新增 Python 依赖 `tzdata`。
- 预期规模（数千个命题、数万次运行）下冷计算远低于 facade 的 10 秒读超时；60 秒缓存吸收重复加载和多用户访问。
- 缓存只存序列化后的数据（无密钥；账号名在现有视图中本就不是机密）。

---

## 10. 测试

| 层 | 测试 |
|---|---|
| `tlmc.stats` | SQLite fixture 覆盖每个结果类别、最新 task 去重、`unknown` 类别、triage 缺失 / 已打分 / 未 triage、直方图边界、分母为 0 的评审比率、PR 漏斗、成功率、每个用量维度、NULL token 处理、`total_tokens` 不含 cache、每 task 平均值排除 triage 运行、按天补 0 与 `tz` 分桶、`range` 校验 |
| control action | 用 fake Redis 测缓存命中 / 未命中 / `fresh=true` 绕过；错误码 |
| archiver | 6 个 agent 各自的 `llm_calls` fixture（含 claudecode 共享 `message.id`、codex `turn.completed`、opencode JSONL `step_finish`、mcode 连续块）；`tool_calls` 写入；重新归档覆盖 |
| 迁移 `0009` | 在预置 SQLite 库上测回填：带 token 步骤路径、连续块启发式路径、未归档运行保持 NULL；upgrade/downgrade 往返 |
| CLI | 用 Typer `CliRunner` 对 `tlmc stats --json` 做冒烟测试 |
| Dashboard / 前端 / Terminal | 见 §7 |

---

## 11. 上线顺序

1. AutoSolver：迁移 `0009`、archiver 改动、`tlmc.stats`、control action、CLI、文档（`docs/operations.md`、README 命令列表、`AGENTS.md` 命令列表）。
2. Dashboard-Server：facade 路由、MCP 工具、文档 / 工具数。
3. 前端：统计页面。
4. Terminal：统计视图。
5. 在父仓库中更新子模块指针。

按上述顺序部署：control action 必须先于 Dashboard 路由存在；旧版 Dashboard 不会调用它。

---

## 12. 已知局限

- **Codex 的 LLM 调用计数较粗：** `codex exec --json` 只按外层回合给出 `turn.completed`，而不是每次模型请求，因此 codex 的 `llm_calls` 相对其他 agent 偏少。
- **mcode 以及无逐步用量 agent 的回填为启发式：** 当 transcript 格式没有显式回合边界时，用连续块计数近似回合数。
- **结果是声称：** `proved` / `disproved` 反映 prover 的声称，而非评审通过或上游合并；评审和 PR 部分展示有多少声称最终站得住。
- **相对时间窗口最多漂移一个缓存 TTL（60 秒）。**
