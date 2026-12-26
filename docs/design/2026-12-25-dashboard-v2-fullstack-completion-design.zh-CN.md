# TLMC AutoSolver Dashboard v2 — 全栈缺口补齐与控制面设计文档

[English](./2026-12-25-dashboard-v2-fullstack-completion-design.md)

> **注：** 本文描述的账号/配置管理视图随后在
> [2026-12-26-unified-ai-routing-and-account-design.md](./2026-12-26-unified-ai-routing-and-account-design.md)
> 中进一步演进为 4 标签页的 `AI & Routing` 工作台、独立 `GitHub` 视图及精简后的 `Config` 配置中心。

- **日期**：2026-12-25
- **状态**：已批准的设计规范（可进入分阶段实施）
- **范围**：跨三个仓库的能力补齐，涵盖 `The-Last-Math-Competition-AutoSolver`（`tlmc` 控制通道与服务）、
  `The-Last-Math-Competition-AutoSolver-Dashboard-Server`（Django 鉴权/会话/审计与 Redis RPC 门面）以及
  `The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend`（React SPA）
- **基于**：
  - `docs/design/2026-12-23-dashboard-control-and-pr-rework-design.md`
  - `docs/design/2026-12-23-account-manager-design.md`
  - `The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/docs/design/2026-12-25-frontend-redesign-design.md`

---

## 1. 背景、全栈缺口审计与目标

### 1.1 已落地的基线能力

`2026-12-25` 前端重构在 `Dashboard-Server-Frontend` 中奠定了扎实的精密控制台基础：
- 三态主题（`dark` / `light` / `system`）、自托管 `Geist` / `JetBrains Mono` / `KaTeX` 静态资源（零 CDN），以及 `en` / `zh-CN` 双语词典。
- 支持 `503`/`504` 快照保留的 stale-while-revalidate `useResource` 轮询、`AuthGate`、可折叠侧边栏 + `GlobalTelemetryBar`，以及 hash-query URL 路由。
- 已落地的结构化视图：`Overview`（漏斗、活跃任务、`single_account` / `managed` 配额矩阵）、`Problems` / `ProblemDetail`、
  `Tasks` / `TaskDetail`（6 项 `check_result` 矩阵与分级 `review_verdict`）、`PullRequests` / `PrDetailSheet`、`Config` 与 `Rework`。

### 1.2 跨三仓深度缺口审计

将已实现代码与 `2026-12-23` 控制面规范、`2026-12-23` 账号管理器规范、`2026-12-25` 前端规范及现有 `tlmc` CLI 能力逐一比对，梳理出三个明确层级的未完成工作：

| 层级 | 类别 | 具体缺失能力 |
|---|---|---|
| **Tier A** | **后端已就绪但当前前端忽略的接口/字段** | 1. `GET /api/v1/events`（`events.list`）已端到端实现，但缺少 Activity/Audit 页面与 Overview 活动流。<br>2. `config_store.py` 开放了 45+ 个配置键，覆盖 `triage.*`、`prover.*`、`reviewer.*`、`review.*`、`quota.*`、`submit.*`、`pr_tracker.*`、`resumer.*`、`rework.*`、`isolation.*`、`lean.*`、`accounts.*`、`control.*`、`github_id`、`fork_repo`、`upstream_repo`，而 `ConfigPage.tsx` 仅支持编辑 17 个字段，且缺少数组编辑器（`fallbacks`、`blocked_urls`、`extra_blocked_paths`）。<br>3. 缺失 `queries.py` 已支持的列表筛选参数：`problems?max_triage`、`tasks?problem_id`、`prs?problem_id`。<br>4. `ReworkPage.tsx` 硬编码 `prs?limit=50`（会截断超过 50 行的被驳回 PR），缺少单题上限编辑 / `PrDetailSheet` 自定义解锁上限，且未落实 `2026-12-25` §5.9 规定的脏字段 / `UnsavedChangesBar` 模式。<br>5. `ConfigPage.tsx`、`UnsavedChangesBar.tsx` 与 `ReworkPage.tsx` 在 `zh` 模式下仍残留硬编码英文字符串。<br>6. `PrDetailSheet` 与 `TaskDetail` 未根据 `config` + `prs/:id` 拼接指向 `submission/lean/Main.lean`、`submission/report.tex`、`submission/report.pdf` 或 commit diff 的 GitHub 直达链接。 |
| **Tier B** | **原 `2026-12-23` 规范 §3 中遗漏的动作** | `POST /api/v1/tasks/{id}/resume`（`tasks.resume`）已在 `2026-12-23` §3 中明确定义（用于人工唤醒 `PAUSED_QUOTA` / `PAUSED_MANUAL` / `CRASHED` 任务），但在 Plan B/C 实施期间被跳过。 |
| **Tier C** | **既有 `tlmc` CLI / 数据库 / Dashboard-Server 能力尚未暴露至 Web UI** | 1. **证明产物与 PDF 预览**：读取实时工作区与历史轮次 `.tar.zst` 快照文件（`.lean`、`report.tex`、`result.json`、`UNPROVABLE.md`），并流式传输编译后的 `report.pdf`，供人工在 `READY_TO_SUBMIT` -> 创建 PR 前审阅。<br>2. **Agent 轨迹与 GIN 全文检索（`tlmc ctx`）**：`AgentRun` 指标/Token、`AgentStep` 轨迹分页（`thinking`/`text`/`tool_call`/`tool_result`）以及 `ctx.search` 全文检索。<br>3. **多账号非机密治理**：完整 `Account` 详情（`subject`、`priority`、`status_reason`、`cooldown_until`、`consecutive_rate_limits`、`day_requests`/`daily_request_limit`、`token_expires_at`、`metadata_json`、`quota_snapshots` 时序数据）、Web 运维操作（`enable`、`disable`、`refresh`、`set_limits`、`remove`）及 `tasks.rebind_account`。<br>4. **系统健康、水位与同步历史**：全部 7 个 supervisord 守护进程的心跳、Redis 运行时水位（`sem:lake`、`archive:queue`、`pr:rate`、`concurrency:effective`）以及 `sync_runs` 历史记录。<br>5. **Dashboard-Server SQLite 治理**：无需 SSH 轮换密钥即可查看并吊销浏览器 `Session` 记录，以及查询 `AuditLog` 条目。 |

### 1.3 目标与非目标

#### 目标
1. **零缺口交付** Tier A、B、C 全部能力，并通过清晰的三阶段交付顺序落地（`Stage 1` 纯前端 -> `Stage 2` 控制通道与 Dashboard-Server -> `Stage 3` 全栈前端模块）。
2. **保持求解器零 HTTP 监听的安全模型**：所有求解器数据与操作继续仅通过 HMAC-SHA256 签名的 Redis Streams（`tlmc:ctl:*`）流转。
3. **绝不暴露机密与凭据**：`Account.encrypted_credentials`、`credentials_sha256`、`SK/sk.json`、OAuth 令牌与 GitHub PAT 严格留在 PostgreSQL/AES-256-GCM 与 `0700` 沙箱内。首次 OAuth/PAT 登录（`tlmc account login`）及加密凭据包导入/导出保持仅限 CLI 执行。
4. **防止任意文件系统访问或 URL 令牌泄漏**：产物读取采用严格相对路径白名单、符号链接拒绝、`.tar.zst` 归档前缀剥离，以及经鉴权的 `fetch()` -> `Blob` URL 用于 PDF 预览。

#### 非目标
- 不在 `tlmc` 内部引入任何 HTTP 服务器。
- 不在 `Dashboard-Server` 中直接执行 PostgreSQL 业务查询，也不挂载共享的 `var/` 宿主机卷。
- 不提供强制查杀运行中 worker 进程（`SIGKILL`）或任意篡改任务状态的能力。
- 不允许通过浏览器输入或传输原始 API Key、OAuth 令牌或 GitHub PAT。

---

## 2. 架构与安全不变量（方案 A）

### 2.1 端到端拓扑

```mermaid
flowchart LR
  Browser["React SPA (浏览器)\nAuthorization 头携带 Bearer 令牌\nBlob URL 预览 PDF"]
  Server["Dashboard Server (Django ASGI)\n本地 SQLite: Session, LoginAttempt, AuditLog\n/api/auth/* + /api/v1/* 门面"]
  Redis["Redis (tlmc:ctl:* ACL)\nHMAC-SHA256 Streams RPC\n单条响应 <= 1 MiB"]
  Control["AutoSolver: tlmc run control\n读线程池 + 串行写\n白名单访问 var/runs 与 var/archive"]
  PG[("PostgreSQL (tlmc schema)\nproblems, tasks, rounds, accounts,\nagent_runs, agent_steps, sync_runs, ...")]

  Browser -- "HTTPS/HTTP + Bearer" --> Server
  Server -- "签名 XADD / BLPOP\n(PDF 按 512 KiB 分块)" --> Redis
  Redis -- "XREADGROUP / RPUSH" --> Control
  Control --> PG
  Control --> Redis
```

### 2.2 凭据零暴露不变量

- `accounts.list` 与 `accounts.get` **绝不**序列化 `encrypted_credentials`、`credentials_sha256`、`credentials_version`，也不盲目透传原始 `metadata_json`。
- `metadata_json` 必须经过严格的安全键白名单投影：`{"github_id", "fork_repo", "auth_mode", "has_zai_api_key"}`。
- 账号接入操作（`login`、`import-ambient`、`export-bundle`、`import-bundle`）严格保留在 CLI 中，确保明文机密绝不流经浏览器内存、Django 日志或 Redis Streams。

### 2.3 安全产物与 `.tar.zst` 快照读取不变量

每个任务存在两类产物来源：
1. **实时工作区（`source = "workspace"`）**：根目录为 `Path(task.workspace_path).resolve()`（校验非空且位于 `runs_dir().resolve()` 之内）。
2. **已归档轮次快照（`source = "round-<n>"`）**：通过 `AgentRun`（`task_id = tid, round_n = n, role = "prover"`）-> `Artifact(kind="workspace_snapshot", agent_run_id=run.id)` 定位，或回退至规范路径 `archive_dir() / task.problem_id / str(task.id) / f"round-{n}" / "workspace" / f"run-{run.id}.tar.zst"`。

**严格相对路径白名单**（规范化 POSIX 分隔符，并拒绝 `..`、前导 `/`、空字节与反斜杠后）：
- `submission/**`，排除路径中包含 `.lake` 目录段的文件及 LaTeX 编译产物（`*.aux`、`*.log`、`*.fls`、`*.fdb_latexmk`、`*.synctex.gz`）
- `result.json`
- `UNPROVABLE.md`
- `problem/ORIGINAL.md`、`problem/HISTORY.md`、`problem/REWORK.md`
- `.tlmc/reviews/round-*.json`

**明确禁止访问**：`.zcode/**`、`.gemini/**`、`.codex/**`、`.tlmc/zcode-db*`、`.tlmc/logs/**`，以及 `workspace_path` 或 `archive_dir` 之外的任何文件。

**实时文件系统保护**：
- 校验 `root` 下每一级父目录及目标文件均满足 `not p.is_symlink()` 且 `target.resolve().is_relative_to(root)`。

**`.tar.zst` 归档路径规范化**：
- `snapshot_workspace(ws, dst)`（`src/tlmc/archiver/sources.py`）写入归档成员时使用 `arcname=ws.name`（如 `<task_id>/submission/lean/Main.lean`）。
- 快照读取器通过 `zstandard.ZstdDecompressor().stream_reader(...)` + `tarfile.open(fileobj=..., mode="r|")` 流式读取，检查 `ti.isfile()`（跳过符号链接/硬链接/设备文件），剥离可能存在的前导 `<task_id>/` 路径段，再将剩余相对路径与白名单匹配。
- **体积上限**：文本读取上限为 `524_288` 字节（`512 KiB`），超出时标记 `truncated: true`；PDF 分块读取限制总 PDF 体积不超过 `20 MiB`（`20 * 1024 * 1024`），每次读取 `524_288` 字节（`512 KiB`）分块（`offset`、`chunk_bytes`）并进行 base64 编码（JSON 体积约 `699 KB`，安全低于 `ControlCfg.max_reply_bytes = 1_048_576`）。

### 2.4 经鉴权的二进制 PDF 传输（URL 中不携带令牌）

浏览器 `<iframe>` / `<a>` 标签无法附加 `Authorization: Bearer <token>` 请求头，而将会话令牌放入查询字符串会导致凭据泄漏至 Apache/Nginx 访问日志及浏览器历史记录。因此采用如下方案：
1. 前端调用 `apiFetchBlob("tasks/<uuid>/artifacts/pdf?source=...", abortSignal)`，通过 `fetch()` 携带 `Authorization: Bearer <token>` 请求。
2. Django `facade.py` 顺序调用 `artifacts.read_pdf_chunk`（`offset = 0, next_offset, ...`，最多 40 次迭代 / `20 MiB`），逐块校验 HMAC 响应签名、解码 base64 分块，并返回带 `Cache-Control: no-store` 的 `HttpResponse(pdf_bytes, content_type="application/pdf")`。
3. 前端生成 `URL.createObjectURL(blob)` 供 `<iframe title="Report PDF">` 与 `<a download="report-<problem_id>.pdf">` 使用，并在组件卸载或切换来源时释放该对象 URL。

### 2.5 守护进程心跳（`run_loop` + Supervisor 探针）

- `RedisState` 新增 `service_heartbeat(name: str, ttl: int = 180)`，向 `tlmc:svc:hb:<name>` 写入 JSON `{"pid": os.getpid(), "ts": time.time(), "host": socket.gethostname()}`；新增 `read_service_heartbeats(names)` 返回 `{name: {alive, ts, pid, age_seconds}}`。
- `run_loop(...)`（`src/tlmc/services/loop.py`）、`run_account_manager(...)` 与 `ControlServer.run(...)` 每次迭代均上报心跳（`control` 同时在锁续期时刷新心跳）。
- `system.health` 聚合以下信息：
  1. 全部 7 个守护进程（`account-manager`、`scheduler`、`resumer`、`pr-tracker`、`pr-rework`、`control`、`archiver`），综合 Redis `tlmc:svc:hb:<name>`、Redis 单实例锁状态（`tlmc:lock:<name>`）及可选的 `/tmp/tlmc-supervisor.sock` `supervisor.getAllProcessInfo()`（在测试环境或拆分容器中缺失时优雅返回 `supervisor_available: false`）。
  2. Redis 运行时水位：`sem:lake` 当前活跃数与 `settings.lean.build_semaphore`、`archive:queue` 队列长度（`LLEN`）、`pr:rate` 当前小时计数（`ZCOUNT`）与 `settings.submit.max_prs_per_hour`、`effective_concurrency` 与 `settings.max_parallel`，以及 `pause` 标志。
  3. 最近一次 `sync_runs` 摘要。

---

## 3. 完整前端信息架构（10 个视图）

### 3.1 分组可折叠侧边栏

| 分组 | 路由 Hash | 导航标签（`en` / `zh`） | 职责 |
|---|---|---|---|
| **Monitor** | `#/` | `Overview` / `系统总览` | 3 层指挥中心 + 第 4 层近期关键活动（最新 8 条事件） |
| **Monitor** | `#/problems` | `Problems` / `题目与分诊` | 题目列表（`local_status`、`upstream_status`、`min_triage`、`max_triage`、防抖 `q`）+ `ProblemDetail`（含 `UNPROVABLE.md` 与分诊轨迹链接） |
| **Monitor** | `#/tasks` | `Tasks` / `任务与轮次` | 任务列表（`state`、`problem_id`）+ `TaskDetail`（4 标签工作区 + `Resume` / `Rebind`） |
| **Monitor** | `#/prs` | `Pull Requests` / `拉取请求` | PR 列表（`state`、`problem_id`）+ 跨页面 `PrDetailSheet`（含 GitHub 证明链接与自定义解锁上限） |
| **Monitor** | `#/context` | `Context` / `推理检索` | 跨 `AgentStep`（`thinking`、`text`、`tool_call`、`tool_result`）的全文检索（`tlmc ctx search`） |
| **Monitor** | `#/activity` | `Activity` / `事件与审计` | 双标签流：`Solver Events`（游标实时追踪）+ `HTTP Audit Log`（`Dashboard-Server`） |
| **Control** | `#/accounts` | `Accounts` / `账号池管理` | 多账号池表格 + `AccountDetailSheet`（`quota_snapshots` 图表、限额、启用/禁用/刷新/移除） |
| **Control** | `#/rework` | `Rework` / `重做与驳回` | 带脏状态栏对齐的策略表单、服务端分页的被驳回 PR 列表（`has_rejection=true`）、行内上限编辑 |
| **Control** | `#/system` | `System` / `系统健康` | 7 守护进程心跳矩阵、Redis 水位、`sync_runs` 历史、浏览器会话治理 |
| **Control** | `#/config` | `Config` / `系统配置` | 常用/高级分组编辑器，100% 覆盖 `EDITABLE` 与 `PROTECTED` 键及数组编辑器 |

### 3.2 关键页面增强

1. **`TaskDetailPage`（`#/tasks/:id?tab=pipeline|artifacts|trace|events&round=<n>&run=<id>&step=<idx>`）**：
   - **顶部操作栏**：
     - `READY_TO_SUBMIT`：保留既有翠绿色审批横幅 + `Approve Submission`。
     - `PAUSED_QUOTA` / `PAUSED_MANUAL` / `CRASHED`（且 `!alive`）：`Resume Task` 按钮（`POST /api/v1/tasks/:id/resume`），弹窗使用 Radix `AlertDialog` 提示配额/暂停检查事项。
     - 未结束任务（当 `!alive` 且处于 `managed` 模式或已设置 `prover_account_id`）：`Rebind Account` 按钮（`POST /api/v1/tasks/:id/rebind-account`），打开对话框提供单选 `Auto (unpin)` 或指定活跃 prover 账号下拉框。
   - **4 个工作区标签页**：
     - `Pipeline & Review`：既有 `RoundPipelineInspector`（`ChecksMatrix` + `ReviewVerdictPane`）。
     - `Proof Artifacts`：来源选择器（`Live Workspace` 与已归档 `Round <n>` 快照），左侧按 `Lean 4`、`LaTeX / Report`、`Metadata / Reviews` 分组的文件树，右侧预览器（带离线 Lean/LaTeX 语法高亮与行号的 `CodeViewer`、用于 `.md` 的 `MarkdownMath`、用于 `result.json`/评审记录的格式化 JSON，以及用于 `submission/report.pdf` 的 `PdfBlobViewer`）。
     - `Agent Trace`：`AgentRun` 卡片列表（`#id`、`role/agent`、`account_name`、`exit_code`、耗时、`input_tokens`/`output_tokens`、`archived` 徽标）+ 步骤检视器，支持 `kind` 筛选标签（`all`、`thinking`、`text`、`tool_call`、`tool_result`）、分页（`offset`/`limit`），以及携带 `?run=<id>&step=<idx>` 时的深链接高亮。
     - `Events`：既有结构化任务事件时间线。

2. **`ProblemDetailPage`（`#/problems/:id`）**：
   - 当存在 `unprovable_report_path` / `local_status === "unprovable"` 时，通过 `GET /api/v1/problems/:id/unprovable-report` 拉取并嵌入渲染 `Unprovable Report (UNPROVABLE.md)` `MarkdownMath` 卡片（文件缺失时优雅展示空态/已归档提示）。
   - 在 `TriageDiagnosticsCard` 中，`triage_notes.agent_run_id` 变为可点击按钮，打开侧滑 `AgentRunTraceSheet`（`GET /api/v1/ctx/runs/:id/steps`），便于运维审计猜想为何获得高/低分或被标记为 `likely_false`。

3. **`ConfigPage`（`#/config`）完整 Schema 覆盖**：
   - 将全部 `config_store.EDITABLE` 与 `config_store.PROTECTED` 键按语义分组为卡片，默认展示**常用（Common）**字段，每张卡片提供可展开的**高级（Advanced）**折叠区：
     - **Concurrency & Pause**：常用（`max_parallel`、`adaptive_concurrency`、`pause`）
     - **Triage**：常用（`triage.enabled`、`triage.batch_size`、`triage.cli`、`triage.model`、`triage.reasoning_level`），高级（`triage.effort`、`triage.selection_policy`、通过 `FallbackChainEditor` 编辑 `triage.fallbacks`）
     - **Prover**：常用（`prover.cli`、`prover.model`、`prover.reasoning_level`、`prover.timeout_hours`），高级（`prover.effort`、`prover.session_db_per_task`、`prover.selection_policy`、`prover.fallbacks`）
     - **Reviewer & Review Policy**：常用（`reviewer.cli`、`reviewer.model`、`review.mode`、`review.max_rounds`），高级（`reviewer.reasoning_level`、`reviewer.effort`、`reviewer.timeout_hours`、`reviewer.isolated_project`、`reviewer.selection_policy`、`review.require_distinct_provider`、`reviewer.fallbacks`）
     - **Quota Thresholds**：常用（`quota.weekly_min`、`quota.five_hour_min`），高级（`quota.cache_seconds`、`quota.triage.weekly_min`、`quota.triage.five_hour_min`、`quota.prover.weekly_min`、`quota.prover.five_hour_min`、`quota.reviewer.weekly_min`、`quota.reviewer.five_hour_min`）
     - **Submission, PR Tracker & Resumer**：常用（`submit.mode`、`submit.max_prs_per_hour`、`pr_tracker.poll_minutes`、`resumer.interval_seconds`），高级（`submit.recheck_upstream`、`resumer.max_crash_retries`、`resumer.unknown_reset_probe_minutes`）
     - **Protected Safety & Infrastructure**（位于锁定的 `Edit Protected…` 卡片内，保存需提交 `confirm: true` + 非空 `reason`）：
       - 常用受保护项：`dry_run`、`isolation.enabled`
       - 高级受保护项：`isolation.triage`、`isolation.resolve`、`isolation.filesystem`、`isolation.network`、`isolation.block_configured_repos`、`isolation.blocked_urls`（`StringListEditor`）、`isolation.extra_blocked_paths`（`StringListEditor`）、`github_id`、`fork_repo`、`upstream_repo`、`lean.toolchain`、`lean.mathlib_tag`、`lean.build_semaphore`、`quota.glm_token_source`、`quota.glm_auth_header`、`quota.glm_base_url`、`accounts.selection_policy`、`accounts.refresh_interval_seconds`、`accounts.refresh_lead_seconds`、`accounts.rate_limit_cooldown_seconds`、`accounts.rate_limit_max_cooldown_seconds`、`accounts.github_min_remaining`、`control.read_workers`、`control.max_reply_bytes`、`control.stream_maxlen`、`control.clock_skew_seconds`。

---

## 4. 跨仓库完整 API 与 RPC 契约规范

### 4.1 Stage 1 — 前端新接入的既有接口（零后端改动）

| 前端特性 | 既有接口 | 消费的参数 / 字段 |
|---|---|---|
| `ActivityPage` 与 `RecentActivityCard` | `GET /api/v1/events` | `after_id`（整数 `>= 0`）、`limit`（`1..200`）；返回 `{ items: EventItem[], next_after_id: number }` |
| `ProblemsPage` 分诊上限筛选 | `GET /api/v1/problems` | `max_triage`（浮点数 `0..1`） |
| `TasksPage` 题目筛选 | `GET /api/v1/tasks` | `problem_id`（字符串） |
| `PullRequestsPage` 与 `ReworkPage` | `GET /api/v1/prs` | `problem_id`（字符串）、`offset` 分页（Stage 1 多页遍历；Stage 3 切换为 `has_rejection=true`） |
| `ConfigPage` 全量覆盖 | `GET /api/v1/config`、`PUT /api/v1/config` | `tlmc/config_store.py` 中定义的全部 `EDITABLE` 与 `PROTECTED` 点分路径 |
| `PrDetailSheet` 与 `TaskDetail` GitHub 链接 | 客户端推导 | `config.fork_repo`、`config.upstream_repo`、`submission.branch`、`submission.commit_sha`、`submission.submission_dir` |

### 4.2 Stage 2 — 新增 AutoSolver 控制动作（`src/tlmc/control/`）与 Dashboard-Server 路由

所有控制动作均通过 `ControlClient` HMAC-SHA256 Redis Streams RPC 调用（读超时 `10s`，写超时 `30s`）。每次 `write` 动作均同时在 AutoSolver PostgreSQL 中写入 `events` 记录（`ctl_<action_underscored>`），并在 Dashboard-Server SQLite 中写入 `AuditLog` 记录。

#### A. 新增 AutoSolver 控制动作与 `facade.py` 路由

| HTTP 路由（`Dashboard-Server`） | 控制动作 | 类型 | 请求体 / 查询参数 | 响应 `data` 结构与错误码 |
|---|---|---|---|---|
| `GET /api/v1/system/health` | `system.health` | read | `{}` | `{ daemons: DaemonStatus[], redis: RedisWatermarks, supervisor_available: boolean }` |
| `GET /api/v1/sync-runs` | `sync_runs.list` | read | `limit`（`1..200`，默认 `50`）、`offset`（`>= 0`） | `{ items: SyncRunItem[], total: number, limit: number, offset: number }` |
| `GET /api/v1/accounts` | `accounts.list` | read | `provider?`、`role?`、`status?` | `{ mode: "single_account" \| "managed", accounts: AccountSummary[] }` |
| `GET /api/v1/accounts/<name>` | `accounts.get` | read | `name`（`[A-Za-z0-9._-]{1,64}`）、`snapshots_limit`（`1..200`，默认 `48`） | `{ account: AccountDetail, snapshots: QuotaSnapshotItem[], pinned_tasks: number, recent_events: EventItem[] }`（`404 not_found`） |
| `POST /api/v1/accounts/<name>/enable` | `accounts.enable` | write | `name` | `{ name, status: "active" }`（`404 not_found`） |
| `POST /api/v1/accounts/<name>/disable` | `accounts.disable` | write | `name`、`{ reason?: string }` | `{ name, status: "disabled", reason }`（`404 not_found`） |
| `POST /api/v1/accounts/<name>/refresh` | `accounts.refresh` | write | `name` | `{ name, refreshed: boolean, token_expires_at: string \| null, readings: QuotaReading[] }`（`404 not_found`、`409 disabled_or_no_keyring`） |
| `PUT /api/v1/accounts/<name>/limits` | `accounts.set_limits` | write | `{ roles?, priority?, max_concurrent?, weekly_min?, five_hour_min?, daily_token_limit?, weekly_token_limit?, daily_request_limit? }`（传入 `null` 清除可空上限） | `{ account: AccountDetail }`（`404 not_found`、`422 invalid_body`） |
| `DELETE /api/v1/accounts/<name>` | `accounts.remove` | write | `name`、`{ force?: boolean, purge_sandbox?: boolean }` | `{ name, removed: true }`（`404 not_found`；存在绑定未完成任务且 `force=false` 时返回 `409 pinned_tasks`） |
| `POST /api/v1/tasks/<uuid>/resume` | `tasks.resume` | write | `task_id`（UUID） | `{ task_id, state, result: "already_running" \| "started" }`（`404 not_found`、`409 illegal_state`） |
| `POST /api/v1/tasks/<uuid>/rebind-account` | `tasks.rebind_account` | write | `task_id`（UUID）、`{ account?: string \| null, auto?: boolean }` | `{ task_id, account: string, prover_provider: string \| null }`（`404 not_found`、`409 task_running_or_completed`、`422 invalid_body`） |
| `GET /api/v1/prs`（扩展） | `prs.list` | read | 既有参数 + `has_rejection?: boolean` | 关联/存在性筛选 `Submission` 与 `Rejection`（`has_rejection=true` / `false`） |
| `GET /api/v1/problems/<11 digits>/unprovable-report` | `problems.unprovable_report` | read | `id`（11 位数字） | `{ problem_id, path: string \| null, content: string, truncated: boolean }`（`404 not_found`） |
| `GET /api/v1/tasks/<uuid>/artifacts` | `artifacts.list` | read | `task_id`（UUID）、`source?`（`"workspace"` 或 `"round-<n>"`，默认 `"workspace"`） | `{ task_id, source, available_sources: string[], items: ArtifactEntry[] }`（`404 not_found`） |
| `GET /api/v1/tasks/<uuid>/artifacts/text` | `artifacts.read_text` | read | `task_id`（UUID）、`source?`、`path`（白名单内的相对路径） | `{ task_id, source, path, size_bytes, truncated, content: string }`（`403 forbidden_path`、`404 not_found`、`415 binary_file`） |
| *（供 `/artifacts/pdf` 使用的内部 RPC）* | `artifacts.read_pdf_chunk` | read | `task_id`（UUID）、`source?`、`offset`（`>= 0`）、`chunk_bytes`（`1..524288`，默认 `524288`） | `{ task_id, source, path, total_bytes, sha256, offset, next_offset: number \| null, eof: boolean, b64: string }` |
| `GET /api/v1/tasks/<uuid>/artifacts/pdf` | *（门面流式拼装辅助接口）* | read | `source?`（`"workspace"` 或 `"round-<n>"`） | 由 `artifacts.read_pdf_chunk` 拼装而成的原始 `application/pdf` HTTP 响应（`Content-Disposition: inline; filename="report-<problem_id>.pdf"`，缺失时返回 `404`） |
| `GET /api/v1/ctx/runs` | `ctx.runs` | read | `task_id?`（UUID）、`problem_id?`、`role?`、`agent?`、`limit`（`1..200`）、`offset`（`>= 0`） | `{ items: AgentRunSummary[], total: number, limit: number, offset: number }` |
| `GET /api/v1/ctx/runs/<id>/steps` | `ctx.steps` | read | `run_id`（`int >= 1`）、`kind?`（`thinking\|text\|tool_call\|tool_result`）、`limit`（`1..200`，默认 `100`）、`offset`（`>= 0`） | `{ run: AgentRunSummary, items: AgentStepItem[], total: number, limit: number, offset: number }`（`404 not_found`） |
| `GET /api/v1/ctx/search` | `ctx.search` | read | `q`（非空字符串）、`problem_id?`、`task_id?`、`agent?`、`kind?`、`limit`（`1..100`，默认 `30`） | `{ items: CtxSearchHit[] }` |

#### B. 新增 Dashboard-Server 本地 SQLite 接口（不走 Redis RPC）

直接在 `Dashboard-Server` 内部处理（受 `TokenAuthMiddleware` Bearer 鉴权保护，绝不触碰 PostgreSQL 或 Redis）：

| HTTP 路由 | 处理器 | 行为 |
|---|---|---|
| `GET /api/auth/sessions` | `views_auth.sessions_list` | 返回活跃及近期未过期/已吊销的 `Session` 记录（`id`、`created_at`、`last_seen_at`、`expires_at`、`ip`、`revoked`、`is_current: s.pk == request.dashboard_session.pk`）。绝不返回 `token_digest`。 |
| `POST /api/auth/sessions/<int:session_id>/revoke` | `views_auth.session_revoke` | 将目标 `Session` 标记为 `revoked=True`，写入 `AuditLog` 记录，返回 `200 {"id": session_id, "revoked": true}`（不存在时返回 `404`）。 |
| `POST /api/auth/sessions/revoke-others` | `views_auth.sessions_revoke_others` | 将所有满足 `pk != request.dashboard_session.pk` 且 `revoked=False` 的 `Session` 记录标记为 `revoked=True`，写入 `AuditLog` 记录，返回 `200 {"revoked_count": n}`。 |
| `GET /api/v1/audit-logs` | `views_audit.audit_logs_list` | 分页查询 `AuditLog`（`limit` `1..200`、`offset`，可选 `method`、`status`、`session_id`、针对 `path`/`detail` 的子串筛选 `q`），返回 `{ items, total, limit, offset }`。在 `dashboard/urls.py` 中注册于 `api/v1/<path:path>` **之前**，以便本地直接响应而不转发至 `facade.py`。 |

---

## 5. 错误处理、优雅降级与验证策略

### 5.1 渐进兼容与降级

- **Stage 1 可独立运行**：无需重启后端即可直接对接当前已部署的 `Dashboard-Server` 与 `tlmc run control`。
- **Stage 3 优雅处理局部/回退状态**：
  - 当 `accounts.list` 返回 `mode === "single_account"` 时，`AccountsPage` 展示 `Single-Account Fallback` 引导横幅及角色健康卡片，而非空白表格。
  - 当 `AgentRun` 仍在运行中（`archived === false`）时，`AgentTracePane` 展示实时运行元数据（`started_at`、`agent`、`role`、`account_name`），并说明步骤将在运行结束、由 `archiver` 完成归档后建立索引。
  - 当 `/tmp/tlmc-supervisor.sock` 不可达（容器拆分或单元测试）时，`system.health` 仍能准确汇报 Redis 心跳与单实例锁状态，不会导致接口失败。
  - 当 `tasks.resume` 或 `tasks.rebind_account` 命中正在运行的 worker（`redis_state.is_alive(task_id)`）时，后端拒绝并返回 `409 illegal_state` / `409 task_running`，前端展示可操作的错误提示 toast。

### 5.2 多仓库验证矩阵

| 仓库 | 自动化检查 | 覆盖范围 |
|---|---|---|
| `The-Last-Math-Competition-AutoSolver` | `ruff check src tests`、`pytest`、`TLMC_TEST_PG_URL=... pytest -m integration`、`gitleaks detect --config .gitleaks.toml` | `system_ops`、`accounts_ops`、`task_ops`、`artifacts_ops`（路径穿越、符号链接、`.tar.zst`、分块 PDF）、`ctx_ops`、`prs.list(has_rejection)` |
| `The-Last-Math-Competition-AutoSolver-Dashboard-Server` | `ruff check .`、`.venv/bin/python manage.py check`、`makemigrations --check --dry-run`、`manage.py test`、`gitleaks detect --config .gitleaks.toml` | `sessions` 治理、`audit-logs` 查询、扩展后的 `facade.py` 白名单、PDF 分块拼装、签名校验 |
| `The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend` | `npm test`（Vitest + Testing Library）、`npm run build`（`tsc -b && vite build`）、`gitleaks detect --config .gitleaks.toml` | Stage 1（`Activity`、完整 `Config`、筛选器、`Rework` 分页/脏状态栏、GitHub 链接、`en`/`zh` 对齐）与 Stage 3（`Accounts`、`Artifacts` + `PdfBlobViewer`、`AgentTrace`、`Context`、`System`、`AuditLog`） |
