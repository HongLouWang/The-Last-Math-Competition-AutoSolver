# TLMC AutoSolver — 设计规范

[English](./2026-12-22-tlmc-autosolver-design.md)

> **历史说明：** 本文为 v1 核心流水线规范。多账号治理、AI 路由、`config.json` 布局以及 GitHub 凭证池此后已在
> [2026-12-26-unified-ai-routing-and-account-design.zh-CN.md](./2026-12-26-unified-ai-routing-and-account-design.zh-CN.md) 中演进。

- **日期：** 2026-12-22
- **状态：** 设计评审已通过（第 1–4 节），待书面规范评审
- **范围：** 一套自动化流水线，从
  [The Last Math Competition](https://github.com/RSI-Labs/The-Last-Math-Competition)
  中选取未解决的猜想，由编程智能体（coding agent）生成 Lean 4 + LaTeX 证明或证伪，经独立智能体审查后，向上游发起 Pull Request。

## 1. 目标与非目标

### 目标

1. 最多并发运行 `max_parallel`（默认 8）个解题任务。
2. 证明器（Prover）：ZCode CLI 配合最高推理等级的 GLM-5.4。审查器（Reviewer）：Antigravity CLI（`agy`）配合最高推理等级的 Gemini Carbon（`gemini-4-carbon-high`，`--effort max`）。
3. 在每个任务开始前同步题库；在 PostgreSQL 中持久化每道题目的状态；绝不处理上游已解决的题目；按配额门控任务启动。
4. 跟踪任务状态（至少包含*已完成*和*已暂停*）；自动恢复因配额耗尽而暂停或崩溃的任务。
5. 尽可能完整地保留智能体上下文（对话记录、CoT、记忆、中间结果），在 PostgreSQL 中建立索引，并为智能体提供有文档说明的查询命令。
6. 记录“不可证明（unprovable）”结论，附带详细理由及报告路径；绝不自动重新选取此类题目。
7. ZCode 编写 Lean 4 + LaTeX；Gemini 进行审查；任何编译、格式或语义问题均将任务退回给 ZCode。
8. 所有代码、注释、提交信息与 PR 均使用英文。
9. 审查通过后，推送到 Fork 仓库 `<your-github-id>/The-Last-Math-Competition`，并向 `RSI-Labs/The-Last-Math-Competition` 开启 PR。
10. 由独立服务跟踪每个 PR；预留合并/关闭钩子（当前为空实现）。

### 非目标（v1）

- 不提供 Web 仪表盘，也不提供推送通知（仅 CLI）。
- 不对上下文做语义/向量检索（仅使用 PostgreSQL 全文检索）。
- 不修改上游的猜想、README、排行榜或元数据（竞赛规则禁止）。
- 不包含合并/关闭后的后续动作（钩子仅为占位桩）。

## 2. 运行环境与决策记录

| 主题 | 决策 |
|---|---|
| 运行宿主机 | `your-server.example` 上的专用 Linux 容器。 |
| PostgreSQL | PostgreSQL 16 实例（默认端口 `5432`），schema 为 `tlmc`。 |
| Redis | 位于 `127.0.0.1:6379` 的 Redis 7 实例；所有键均以 `tlmc:` 为前缀。 |
| 密钥 | `SK/sk.json`（已加入 git-ignore）。保存 `pg_url`、`redis_url`、`github_token`、`zai_oauth_token`。`config.json`、`AGENTS.md` 或本规范中不包含任何密钥。 |
| 配置项 | `config.json`（纳入版本控制）。 |
| 开发语言 | Python 3.12 包 `tlmc`；SQLAlchemy + Alembic；Typer CLI。 |
| 进程管理器 | 容器内的 `supervisord`，由 `entrypoint.sh` 启动。 |
| 智能体集成 | 在 `AgentRunner` 接口之后封装无头 CLI 子进程（方案 A），以便后续可替换为 `zcode app-server` / `agy acp`。 |
| GitHub 身份 | `<your-github-id>`；使用来自 `SK/sk.json` 的细粒度令牌；镜像内预装 `gh`。 |
| Lean / TeX | 镜像中预装 `elan` + TeX Live（scheme-medium + latexmk + 常用数学宏包）；共享固定版本的 Mathlib 模板。 |

## 3. 架构

```mermaid
flowchart LR
  subgraph Container["容器 (supervisord)"]
    S[scheduler] -->|独立派生，最多 max_parallel 个| W[worker 进程]
    R[resumer]
    P[pr-tracker]
    A[archiver]
  end
  W -->|zcode -p / --resume| Z[ZCode GLM-5.4 max]
  W -->|agy -p carbon-high，干净目录| G[Gemini Carbon]
  W -->|lake build / latexmk，信号量控制| L[Lean+Mathlib 模板 / TeX]
  S & W & R & P & A --> PG[(PostgreSQL schema tlmc)]
  S & W & R --> RD[(Redis tlmc:*)]
  S -->|git fetch, gh pr list| UP[RSI-Labs 上游仓库]
  W -->|推送分支, gh pr create| FK["Fork -> 向 RSI-Labs 提交 PR"]
```

各进程**仅**通过 PostgreSQL（持久化状态）和 Redis（暂停标志、锁、心跳、信号量、归档队列）进行通信。

| 进程 | 职责 |
|---|---|
| `scheduler` | 单实例（`tlmc:lock:scheduler`）。循环流程：同步上游 → 检查暂停状态 → 检查配额 → 选择题目 → 认领（`SELECT … FOR UPDATE SKIP LOCKED`）→ 为每个认领的任务派生独立的 worker 进程（拥有独立进程组）。重启 scheduler 不会终止正在运行的 worker。 |
| `worker` | 一任务一题。端到端驱动单任务状态机（§5）。每 30 秒写入一次心跳。 |
| `resumer` | 每 60 秒运行：重启崩溃的任务、在配额重置后恢复因配额暂停的任务、在取消暂停后恢复手动暂停的任务。恢复的任务优先于新题目，并计入 `max_parallel`。 |
| `pr-tracker` | 每隔 `pr_tracker.poll_minutes`（默认 10 分钟）：轮询处于开启状态的 PR，持久化状态与审查评论，触发 `on_pr_merged` / `on_pr_closed` 钩子（v1 为空实现）。 |
| `archiver` | 消费归档队列：将智能体上下文复制到归档目录树，记录文件索引与 sha256，并将步骤解析写入全文检索索引。 |

### 3.1 并发控制

- `max_parallel`（默认 8）限制运行中的 worker 上限。
- **自适应并发**（`adaptive_concurrency: true`）：当遇到 z.ai 错误码 `1302` / `1313`（限流 / Fair Usage 违规）时，将有效并发上限 `tlmc:concurrency:effective` 减半（最小为 1）并执行指数退避；在无此类错误的情况下每 30 分钟恢复 +1。原因：z.ai 官方对 Coding Plan 并发数的建议远低于 8。
- `lean.build_semaphore`（默认 3）通过 `tlmc:sem:lake` 限制并发执行的 `lake build` / `latexmk` 数量，以避免 OOM。

### 3.2 全局暂停

- 来源：`config.json` 中的 `pause` 与 Redis 键 `tlmc:pause`。取值：`none`、`drain`、`stop`。两者取更严格者生效。
- `drain`：scheduler 停止派发新题目；已在运行的任务正常完成。
- `stop`：在此基础上，worker 向其正在运行的智能体发送 SIGINT，持久化会话 ID，并转换到 `PAUSED_MANUAL`（记录被中断的阶段）。当暂停状态恢复为 `none` 时，由 resumer 恢复执行。

## 4. 数据模型（PostgreSQL schema `tlmc`，Alembic 迁移）

| 表名 | 用途 | 关键列 |
|---|---|---|
| `problems` | 每条猜想一行 | `id`（11 位数字文本主键）、`statement_md`、`statement_sha256`、`upstream_status`（`open`/`proven`/`disproven`）、`first_solver`、`foreign_open_prs`（jsonb）、`local_status`（`available`/`in_progress`/`ready_to_submit`/`submitted`/`merged`/`pr_closed`/`unprovable`/`solved_upstream`）、`unprovable_category`、`unprovable_report_path`、`triage_score`、`triage_notes`（jsonb）、`last_synced_at` |
| `sync_runs` | 每次同步的审计记录 | 上游提交 sha、新增题目数 / 新近解决数 / 外部开启 PR 数、耗时 |
| `tasks` | 对单道题目的一次尝试 | `id`（uuid）、`problem_id`、`state`、`resume_stage`、`outcome`（`proved`/`disproved`/`unprovable`/null）、`round`、`zcode_session_id`、`workspace_path`、`pid`、`crash_count`、`pause_reason`、`resume_after`、时间戳 |
| `rounds` | 一轮 证明 → 检查 → 审查 周期 | `task_id`、`n`、`check_result`（jsonb）、`gemini_conversation_id`、`review_verdict`（jsonb）、`review_report_path`、`status` |
| `agent_runs` | 单次 CLI 调用 | `agent`（`zcode`/`agy`）、`role`（`triage`/`prover`/`reviewer`）、会话/对话 ID、完整命令行、退出码、token 用量、`failure_code`（如 `1308`、`1310`）、`archive_path` |
| `artifacts` | 归档文件索引 | `agent_run_id` / `task_id`、`kind`（`transcript`/`rollout`/`memory`/`lean`/`tex`/`pdf`/`review`/`unprovable_report`/`workspace_snapshot`/`check_log`）、`path`、`sha256`、`bytes` |
| `agent_steps` | 供检索的解析后上下文 | `agent_run_id`、`step_idx`、`kind`（`thinking`/`text`/`tool_call`/`tool_result`）、`content`、`ts`、`tsv`（生成的 `tsvector`，GIN 索引） |
| `quota_snapshots` | 配额历史记录 | `provider`（`glm`/`gemini`）、`window`（`5h`/`weekly`）、`remaining_fraction`、`reset_at`、`taken_at` |
| `submissions` | 分支与 PR | `task_id`、`problem_id`、`branch`、`submission_dir`、`commit_sha`、`pr_number`、`pr_url`、`pr_state`（`open`/`merged`/`closed`）、`pr_comments`（jsonb）、`last_polled_at`、`merged_at`、`closed_at` |
| `events` | 只追加审计日志 | `task_id`、`type`、`payload`（jsonb）、`ts`；每次状态转换写入一行 |

**选题谓词：** `upstream_status = 'open' AND local_status = 'available' AND foreign_open_prs = '[]'`。排序方式：启用分诊（triage）时按 `triage_score DESC`，否则按 `id ASC`。

### 4.1 Redis 键

| 键 | 含义 |
|---|---|
| `tlmc:pause` | `none` / `drain` / `stop` |
| `tlmc:hb:<task_id>` | Worker 心跳，TTL 90 秒 |
| `tlmc:lock:scheduler` | Scheduler 单例锁 |
| `tlmc:sem:lake` | 构建信号量 |
| `tlmc:concurrency:effective` | 当前自适应并发上限 |
| `tlmc:quota:<provider>` | 缓存的配额探测结果，TTL 60 秒 |
| `tlmc:archive:queue` | 归档作业队列 |
| `tlmc:pr:rate` | `submit.max_prs_per_hour` 的滑动窗口 |

## 5. 任务状态机

```mermaid
stateDiagram-v2
  [*] --> QUEUED
  QUEUED --> PROVING
  PROVING --> CHECKING: ZCode 声称已证明/已证伪
  PROVING --> UNPROVABLE: ZCode 声称不可证明
  CHECKING --> PROVING: 确定性检查失败（退回）
  CHECKING --> REVIEWING
  REVIEWING --> PROVING: Gemini 驳回（退回，round+1）
  REVIEWING --> READY_TO_SUBMIT: Gemini 通过
  READY_TO_SUBMIT --> SUBMITTED: 重新检查上游、推送并开启 PR
  READY_TO_SUBMIT --> ABORTED: 上游已解决或出现外部 PR
  PROVING --> FAILED_BUDGET: round > max_rounds 或超时
  PROVING --> PAUSED_QUOTA
  REVIEWING --> PAUSED_QUOTA
  PROVING --> PAUSED_MANUAL
  REVIEWING --> PAUSED_MANUAL
  PROVING --> CRASHED
  REVIEWING --> CRASHED
  PAUSED_QUOTA --> PROVING: resumer
  PAUSED_QUOTA --> REVIEWING: resumer
  PAUSED_MANUAL --> PROVING: 取消暂停
  PAUSED_MANUAL --> REVIEWING: 取消暂停
  CRASHED --> PROVING: resumer
  CRASHED --> REVIEWING: resumer
  CRASHED --> FAILED_CRASH: crash_count > 3
  SUBMITTED --> [*]
  UNPROVABLE --> [*]
```

- **已完成（Completed）**状态：`SUBMITTED`、`UNPROVABLE`、`FAILED_BUDGET`、`ABORTED`、`FAILED_CRASH`。
- **已暂停（Paused）**状态：`PAUSED_QUOTA`（自动恢复）、`PAUSED_MANUAL`（取消暂停后恢复）。`CRASHED` 会自动恢复。三者均会保存 `resume_stage`。
- `FAILED_BUDGET` 会将题目设为 `local_status = 'unprovable'`、`unprovable_category = 'beyond_budget'`。
- `ABORTED` 会将题目设为 `solved_upstream`（如果仅是出现了外部 PR，且该 PR 随后被关闭，则在下次同步时重新评估并保持为 `available`）。
- 若 `submit.mode = "manual"`，任务在 `READY_TO_SUBMIT` 处等待 `tlmc submit <task>`。
- 每次状态转换都会写入一条 `events` 记录。

## 6. 单题处理流水线

### 6.1 同步（每个任务开始前；若 `submit.recheck_upstream` 为 true，则在开启 PR 前再次同步）

1. 在 `var/mirror` 维护专用克隆（远程分支：`origin` = Fork，`upstream` = RSI-Labs），独立于任何本地上游仓库检出。执行 `git fetch upstream`。
2. 解析 `metadata.csv` → 更新 `upstream_status`、`first_solver`。
3. 解析 `conjectures/*.md` → 更新 `statement_md`、`statement_sha256`；新 ID 将被插入；若哈希发生变化，则发出 `statement_changed` 事件。
4. 执行 `gh pr list --repo RSI-Labs/The-Last-Math-Competition --state open --json number,title,files,author` → 通过 `solutions/<id>/` 路径将 PR 映射到题目 ID（标题正则作为兜底）→ 更新 `foreign_open_prs`（排除我们自己的 PR）。
5. 所有 upsert 在单个事务内完成；写入一条 `sync_runs` 记录。
6. 执行 `gh repo sync <your-github-id>/The-Last-Math-Competition`，保持 Fork 的 `main` 分支为最新。
7. 若本地任务运行期间题目在上游变为已解决，该任务将在下一个检查点被中止。

### 6.2 分诊（可选，`triage.enabled`，默认 true）

- 批量运行 `zcode -p`（较低推理等级，每批 `triage.batch_size` 道题），为每道题输出结构化 JSON：`well_defined`、`likely_false`、`small_counterexample_hint`、`est_difficulty`、`score` ∈ [0, 1]。
- 结果存入 `problems.triage_score` / `triage_notes`。分诊运行与其他智能体运行一样会被归档。禁用时按 ID 升序选题。

### 6.3 任务工作区 `var/runs/<problem>/<task>/`

```
problem/ORIGINAL.md        # conjecture text (EN + ZH) copied from upstream
RULES.md                   # competition rules excerpt (solver + reviewer rules)
AGENTS.md                  # from templates/AGENTS.task.md: task brief, output contract, tlmc ctx usage
.zcode/config.json         # pins GLM-5.4 at maximum reasoning
submission/
  report.tex               # LaTeX template
  lean/                    # generated from the shared Mathlib template (lakefile, lean-toolchain, Main.lean)
  README.md                # how to build and verify
  scripts/                 # optional auxiliary code (Python etc.)
result.json                # written by ZCode (output contract)
UNPROVABLE.md              # written by ZCode when verdict = unprovable
```

**输出契约**（`result.json`）：

```json
{
  "verdict": "proved | disproved | unprovable",
  "main_theorem": "TLMC.Problem00000000001.main",
  "formalization_notes": "How the Lean statement encodes the conjecture (or its negation).",
  "unprovable_category": "ill_defined | equivalent_to_open_problem | missing_mathlib_infra | beyond_budget | other"
}
```

- ZCode 自行决定证明或证伪方向；证明与证伪均视为已解决。
- 仅当两个方向均无法成功时才允许输出 `unprovable`；此时 `UNPROVABLE.md` 必须详细说明尝试过的路线、每条路线的失败位置，以及判定不可证明的理由（例如引用题面原文说明定义歧义，或给出归约至已知公开问题的文献引用）。

### 6.4 证明器阶段（ZCode）

- 第 1 轮：`zcode -p <prompt> --cwd <workspace> --mode yolo --json`。
- 后续轮次：`zcode -p <feedback> --resume <zcode_session_id> --cwd <workspace> --mode yolo --json`，其中 feedback 为失败的 `check_result.json` 或原样传递的 Gemini 驳回 JSON。
- 单次调用硬超时为 `prover.timeout_hours`（默认 48 小时）。
- 退出后的结果分类（结合退出码与 `~/.zcode/cli/log/zcode-<date>.jsonl` 中该会话的 `turn.failed` 事件）：
  - `1308` / `1310` → `PAUSED_QUOTA`；从 `"Your limit will reset at YYYY-MM-DD HH:MM:SS"`（UTC+8）解析 `resume_after`。
  - `1302` / `1313` → 触发自适应并发退避，随后短延迟进入 `PAUSED_QUOTA`。
  - 其他失败 → 立即重试一次，若仍失败则进入 `CRASHED`。
- 正常退出但缺少或包含无效 `result.json` 时，计为一轮失败，并附带反馈 `"output contract violated"`。

### 6.5 确定性检查（不消耗模型配额）

由 worker 在 `tlmc:sem:lake` 信号量保护下运行；输出 `check_result.json`。

1. `lake build` 成功。
2. 生成包含 `#print axioms <main_theorem>` 的 `CheckAxioms.lean`；仅允许 `propext`、`Classical.choice`、`Quot.sound`。
3. 对 Lean 源码执行禁用词扫描：`sorry`、`admit`、`native_decide`、`axiom`、`unsafe`、`implemented_by`、`extern`、`opaque`。
4. `latexmk -pdf report.tex` 成功并生成 `report.pdf`。
5. 必需文件齐全（`report.tex`、`report.pdf`、包含 `lean-toolchain` 和 lakefile 的 `lean/` 项目），不含 `.lake/`，符合体积限制；若存在 `scripts/verify` 入口，则运行辅助脚本。

任何检查失败都会附带日志摘录将任务退回 `PROVING`（round + 1）。

### 6.6 独立 Gemini 审查

- 每轮创建全新沙箱：`var/reviews/<task>/<round>/`，其中**仅**包含猜想原文、`RULES.md`、`submission/` 副本、审查专用 `AGENTS.md`（`templates/AGENTS.review.md`），以及（在 `layered_with_prior` 模式下）审查器自己在上一轮产出的报告。不包含 ZCode 记忆、对话记录、`result.json` 或 `tlmc ctx` 访问权限。审查器 `AGENTS.md` 禁止读取沙箱之外的内容。
- 调用命令：`agy -p <prompt> --model gemini-4-carbon-high --effort max --output-format json --json-schema templates/review.schema.json --print-timeout 6h --dangerously-skip-permissions`，工作目录为沙箱目录。始终使用新对话。
- 审查器独立重新编译，并核验 Lean 定理是否确实证明了该猜想或其否定、LaTeX 报告是否一致、格式是否符合竞赛规则。
- 结论 schema：`{pass, compiled, semantic_match, format_ok, issues: [{severity, location, description, fix_hint}]}`。即便确定性检查已经通过，Gemini 仍可基于任何理由（包括证明方向错误）驳回；驳回结果将原样传给 ZCode。
- 审查期间配额耗尽 → `PAUSED_QUOTA`；恢复时该审查轮次会在全新沙箱中重新开始。
- 审查模式（`review.mode`）：

| 模式 | 确定性检查 | Gemini 对话 | 是否提供上一轮审查报告 |
|---|---|---|---|
| `layered_with_prior`（默认） | 是，在 Gemini 之前运行 | 每轮新建 | 是（自身上一轮报告） |
| `layered_fresh` | 是，在 Gemini 之前运行 | 每轮新建 | 否 |
| `gemini_only` | 否 | 每轮新建 | 否 |

### 6.7 提交

1. 若 `submit.recheck_upstream`（默认 true）：再次同步；若题目已解决或存在外部开启的 PR 则中止。
2. 执行 `submit.max_prs_per_hour`（默认 6）限速；超出则等待。
3. 在 `var/mirror` 中：从 `upstream/main` 切出分支 `submission-<id>`。
4. 将 `submission/`（排除 `.lake/`、`result.json`）复制到 `solutions/<id>/<your-github-id>_submission_<UTC yyyymmddHHMMSS>/`。
5. 提交（英文）：`Add submission for conjecture <id> (<proof|disproof>)`。
6. 推送至 `origin`（Fork）；执行 `gh pr create --repo RSI-Labs/The-Last-Math-Competition --head <your-github-id>:submission-<id> --base main`，使用来自 `templates/pr_body.md` 的英文正文（包含结论、主定理、构建说明、公理输出，以及由 GLM-5.4 经 ZCode 编写并经 Gemini Carbon 审查的披露声明）。
7. 插入 `submissions` 记录；题目状态 → `submitted`；任务状态 → `SUBMITTED`。

该镜像仓库是流水线唯一会触及的上游检出；本仓库中不跟踪任何上游仓库文件。

### 6.8 不可证明

归档 `UNPROVABLE.md`；将 `problems.local_status` 设为 `'unprovable'`，`unprovable_category` 取自 `result.json`，`unprovable_report_path` 指向归档文件路径。scheduler 永不自动重新选取该题目；可通过 `tlmc problem reset <id>` 手动重新开放。

## 7. 配额门控

| 提供方 | 数据来源 | 5 小时窗口 | 周窗口 |
|---|---|---|---|
| GLM（ZCode） | 使用 OAuth 令牌请求 `GET https://api.z.ai/api/monitor/usage/quota/limit`（`quota.glm_token_source`：`sk_json` 或 `zcode_cli`）；同时读取 `GET /api/biz/subscription/list` 和 `GET /api/v1/coding-plan/reset/status` 用于诊断 | `TOKENS_LIMIT` 且 `unit=3, number=5`；剩余 = 100 − `percentage` | `TOKENS_LIMIT` 且 `unit=6` |
| Gemini（agy） | `agy usage --json` → 分组 "Gemini Models" | 桶 `window = "5h"` 的 `remaining_fraction` | 桶 `window = "weekly"` |

- 每个提供方的门控条件：`weekly_remaining ≥ quota.weekly_min`（0.05）**且** `five_hour_remaining ≥ quota.five_hour_min`（0.10）。
- 启动或恢复证明器阶段（以及分诊）前检查 GLM 门控；启动或恢复审查阶段前检查 Gemini 门控。scheduler 启动新任务时要求通过 GLM 门控。
- GLM 兜底逻辑：若 API 不可用，ZCode 日志中未过期的 `1308`/`1310` 重置时间即表示在该时间前剩余配额为 0。
- **绝不**调用 `POST /api/v1/coding-plan/reset/status`（会消耗有限的重置次数）。
- 探测结果在 Redis 中缓存 60 秒；每次探测均写入 `quota_snapshots`。

## 8. 恢复器（Resumer）

每 60 秒执行一次：

1. **崩溃检测：** 处于活跃阶段但心跳已过期且 PID 已不存在的任务 → `CRASHED` → 在 `resume_stage` 重新派生 worker；当 `crash_count > 3` 时 → `FAILED_CRASH`。
2. **配额恢复：** 满足 `resume_after ≤ now` 的 `PAUSED_QUOTA` 任务 → 重新探测配额 → 若门控通过则重新派生；没有已知重置时间的任务每 15 分钟探测一次。
3. **手动恢复：** 当有效暂停状态为 `none` 时，恢复 `PAUSED_MANUAL` 任务。

恢复语义：证明器阶段 → 使用 `zcode --resume <session>` 并附带简短续跑提示与状态摘要；审查阶段 → 在全新沙箱中重跑该轮审查。恢复任务优先于新题目派发。

## 9. 上下文归档与智能体记忆

### 9.1 归档目录布局

每次智能体运行结束后，worker 将归档任务入队；archiver 写入 `var/archive/<problem>/<task>/round-<n>/`：

| 子目录 | 内容 |
|---|---|
| `zcode/` | 从 `~/.zcode/cli/db/db.sqlite` 只读导出的会话 `message` + `part` JSONL；`~/.zcode/cli/rollout/model-io-sess_<id>.jsonl`；`~/.zcode/cli/memories/projects/<workspace>-<hash>/`；`~/.zcode/cli/agents/sess_<id>/`；`~/.zcode/cli/artifacts/sess_<id>/` |
| `agy/` | `~/.gemini/antigravity/brain/<conv>/`（含 `.system_generated/logs/transcript_full.jsonl`）；`~/.gemini/antigravity/conversations/<conv>.db` |
| `workspace/` | 任务工作区的 `tar.zst` 快照（submission、`result.json`、`UNPROVABLE.md`） |
| `checks/` | `check_result.json`、构建与 latexmk 日志、审查结论 JSON |

每个文件都会在 `artifacts` 中生成一条带 sha256 的记录。对话记录会被解析写入 `agent_steps`（thinking、text、tool calls、tool results），并建立 GIN 全文索引。

### 9.2 `tlmc ctx`（只读）

| 命令 | 用途 |
|---|---|
| `tlmc ctx search "<query>" [--problem ID] [--task ID] [--agent zcode\|agy] [--kind thinking\|text\|tool_call\|tool_result]` | 在 `agent_steps` 上执行全文搜索 |
| `tlmc ctx show <agent_run_id> [--steps a..b]` | 打印单次运行的步骤 |
| `tlmc ctx history <problem_id>` | 查看所有历史尝试：结论、驳回理由、不可证明报告 |
| `tlmc ctx files <task_id>` | 列出已归档文件及其路径 |

### 9.3 面向智能体的记忆说明

- `templates/AGENTS.task.md`（注入每个证明器工作区）记录了 `tlmc ctx` 用法，要求每轮开始时运行 `tlmc ctx history <id>`，并阐明输出契约。
- `templates/AGENTS.review.md` 刻意**不包含**任何 ctx 访问说明（以保持审查器独立性）。
- 仓库根目录 `AGENTS.md` 新增面向本代码库编程智能体的系统说明章节：进程布局、数据存放位置、查询方式，以及三种审查模式的区别。

## 10. PR 跟踪器（PR tracker）

- 通过 `gh pr view <n> --repo RSI-Labs/The-Last-Math-Competition --json state,mergedAt,closedAt,comments,reviews` 轮询每条 `pr_state = 'open'` 的 `submissions` 记录。
- 持久化状态、时间戳及评论/审查意见（`pr_comments`）。
- 状态变化时调用 `tlmc.hooks.on_pr_merged(submission)` / `on_pr_closed(submission)` —— v1 中为空实现。题目 `local_status` → `merged` / `pr_closed`；除非钩子另有定义，否则 `pr_closed` 题目不会被重新选取。

## 11. 配置

`config.json`（纳入版本控制，不含密钥）：

```json
{
  "max_parallel": 8,
  "adaptive_concurrency": true,
  "pause": "none",
  "github_id": "your-github-id",
  "fork_repo": "your-github-id/The-Last-Math-Competition",
  "upstream_repo": "RSI-Labs/The-Last-Math-Competition",
  "triage": { "enabled": true, "batch_size": 50 },
  "prover": { "cli": "zcode", "model": "GLM-5.4", "reasoning": "max", "timeout_hours": 48 },
  "reviewer": { "cli": "agy", "model": "gemini-4-carbon-high", "effort": "max", "timeout_hours": 6 },
  "review": { "mode": "layered_with_prior", "max_rounds": 30 },
  "quota": { "weekly_min": 0.05, "five_hour_min": 0.10, "glm_token_source": "sk_json" },
  "lean": { "toolchain": "<pinned at implementation>", "mathlib_tag": "<pinned at implementation>", "build_semaphore": 3 },
  "submit": { "mode": "auto", "recheck_upstream": true, "max_prs_per_hour": 6 },
  "pr_tracker": { "poll_minutes": 10 },
  "resumer": { "interval_seconds": 60, "max_crash_retries": 3 }
}
```

`SK/sk.json`（已加入 git-ignore）：`pg_url`、`redis_url`、`github_token`、`zai_oauth_token`。

每个 scheduler 循环都会重新读取配置，因此 `pause`、`max_parallel`、`review.mode` 和 `submit.*` 均无需重启即可生效。

## 12. 仓库目录结构

```
config.json
SK/sk.json                      # git-ignored
src/tlmc/
  config.py  db/ (models, alembic)  sync.py  triage.py  quota/ (glm.py, gemini.py)
  agents/ (base.py AgentRunner, zcode.py, agy.py, fake.py)
  pipeline/ (prover.py, checker.py, reviewer.py, submitter.py)
  services/ (scheduler.py, worker.py, resumer.py, pr_tracker.py, archiver.py)
  ctx.py  hooks.py  cli.py
templates/ (AGENTS.task.md, AGENTS.review.md, review.schema.json, report.tex, pr_body.md, lean-template/)
deploy/ (supervisord.conf, Dockerfile.patch, entrypoint.patch)
tests/
var/                            # git-ignored runtime: mirror/, runs/, reviews/, archive/, lean-template-build/
```

## 13. CLI 命令接口（Typer）

`tlmc status`、`tlmc task show <id>`、`tlmc problem show <id>`、`tlmc problem reset <id>`、`tlmc pause drain|stop|none`（设置 Redis 键）、`tlmc submit <task>`、`tlmc sync`、`tlmc quota`、`tlmc ctx …`、`tlmc run <service>`（supervisord 入口）。

## 14. 错误处理汇总

| 故障场景 | 处理方式 |
|---|---|
| GLM 配额耗尽（1308/1310） | 附带解析出的重置时间进入 `PAUSED_QUOTA`；由 resumer 恢复 |
| GLM 限流 / Fair Usage（1302/1313） | 自适应并发减半 + 延迟恢复 |
| Gemini 配额耗尽 | 使用 `agy usage` 中的重置时间进入 `PAUSED_QUOTA` |
| Worker/智能体崩溃、容器重启 | 心跳丢失 → `CRASHED` → 自动恢复（≤ 3 次）→ `FAILED_CRASH` |
| 违反输出契约 | 计为一轮失败并给出明确反馈 |
| 任务中途上游已解决 | 在下一个检查点中止 → `ABORTED` |
| `gh` / git push 失败 | 退避重试（3 次）；保持在 `READY_TO_SUBMIT` 并记录事件 |
| PostgreSQL / Redis 不可用 | 各服务退避重试；worker 让运行中的智能体继续执行，并对状态写入进行指数退避重试（未持久化前不视为状态转换完成） |

## 15. 测试策略

- **状态机与服务：** 使用 `FakeAgentRunner` 回放脚本化结果（通过、驳回 ×N、配额暂停、崩溃、30 轮耗尽、中途上游已解决、手动停止）。
- **解析器：** 基于真实样本的回归测试 —— ZCode 日志 `turn.failed` 1310 行、`agy usage --json`、`transcript_full.jsonl`、ZCode `db.sqlite` 导出、z.ai 配额 JSON、`metadata.csv`、`gh pr list` JSON。
- **数据库：** 针对专用 `tlmc_test` schema 的集成测试。
- **检查器：** 包含 `sorry`、额外公理、`native_decide` 以及完全合规的 Lean 项目测试夹具。
- **端到端：** `--dry-run` 在 `READY_TO_SUBMIT` 处停止（不推送、不建 PR）；在启用 `submit.mode = auto` 前先对单道题目执行冒烟测试。

## 16. 实现前技术探针（优先解决）

1. ZCode 中配置 GLM-5.4 最高推理等级的键名（`zcode --help` 0.18.4 中无对应 CLI 参数）。
2. 配额 API 所需的 GLM OAuth 令牌获取与过期机制（`sk_json` 对比 `zcode_cli`）。
3. 8 个并发 `zcode` 进程共享同一 `db.sqlite` 时的 WAL 争用情况；兜底方案：按任务隔离 `ZCODE_SESSION_DB_PATH`，由 archiver 从单任务数据库读取。
4. `--effort max` 与 `gemini-4-carbon-high` 搭配是否生效；`agy` 是否会加载可能影响审查器独立性的全局知识/记忆（缓解措施：为审查使用专用 `--project`）。
5. 需锁定的当前稳定 Lean 工具链 + Mathlib 标签；从模板硬链接复用 `.lake/packages`。

## 17. 需求可追溯矩阵

| 编号 | 需求 | 对应章节 |
|---|---|---|
| 1 | 并发任务，默认上限 8，可配置 | §3、§3.1、§11 `max_parallel` |
| 2 | ZCode GLM-5.4 最高推理用于证明，Gemini Carbon 最高推理用于审查 | §2、§6.4、§6.6、§11、探针 1 与 4 |
| 3 | 每任务前同步、PG 状态持久化、跳过已解题、配额门控 5 % / 10 % | §6.1、§4、§7 |
| 4 | 已完成/已暂停状态，配额耗尽后自动恢复 | §5、§8 |
| 5 | 保留上下文/记忆/CoT、PG 索引、面向智能体的查询说明 | §9 |
| 6 | 不可证明结论附详细理由、持久化记录、永不自动重选 | §6.3、§6.8、§4 |
| 7 | ZCode 编写 Lean + LaTeX，Gemini 审查，任何问题退回 | §6.4–§6.6、§5 |
| 8 | 代码、注释、提交信息、PR 全英文 | §1、§6.7 |
| 9 | 通过后推送至 Fork 并向 RSI-Labs 开启 PR | §6.7 |
| 10 | 独立 PR 跟踪器及空的合并/关闭钩子 | §10 |
