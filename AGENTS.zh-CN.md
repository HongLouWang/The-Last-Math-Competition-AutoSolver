# TLMC AutoSolver — 开发者与 Coding Agent 指南

[English](./AGENTS.md)

本仓库包含 `tlmc`，一个面向 [The Last Math Competition](https://github.com/RSI-Labs/The-Last-Math-Competition) 的非官方自动化流水线：
由 Prover 编写 Lean 4 证明与 LaTeX 报告，经过确定性校验与独立 AI Reviewer 审核，仅在显式启用并批准后才向上游发起 Pull Request。

架构设计文档：`docs/design/`（见 [docs/design/README.zh-CN.md](docs/design/README.zh-CN.md)）。运维与统一 AI 路由手册：[docs/operations.zh-CN.md](docs/operations.zh-CN.md)。
威胁模型与安全边界：[docs/threat-model.zh-CN.md](docs/threat-model.zh-CN.md)。

## 仓库约定

- 仓库主体内容（代码、注释、文档字符串、提交信息、PR、Issue、主文档）使用**英文**编写。面向用户的简体中文翻译（`*.zh-CN.md`）可与英文主文档并行维护。
- **绝不提交密钥或机器专属信息**：令牌、密码、私有主机名或 IP、本机绝对家目录路径等严禁入库。密钥仅存放在 `SK/sk.json`（已被 git 忽略）或环境变量中；初次使用请从 `SK/sk.json.example` 和 `config.example.json` 复制。
- 机器专属运维笔记（服务器地址、SSH 端口、容器密码等）应写入 `AGENTS.local.md`（已被 git 忽略）或私有仓库，勿提交至此。
- 运行时数据仅写入 `var/`。切勿手工修改 PostgreSQL 的 `tlmc` schema，请通过 `tlmc` CLI（例如 `tlmc problem reset`）和 Alembic 迁移操作。
- 严禁调用 z.ai 的 `POST /api/v1/coding-plan/reset/status` 接口（会消耗有限的重置次数）。
- 安全默认值必须保持保守：`config.example.json` 中保持 `dry_run: true` 与 `submit.mode: "manual"`。

## 本地开发

```bash
python3.12 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/tlmc init
.venv/bin/tlmc db upgrade
.venv/bin/tlmc doctor --offline
.venv/bin/pytest                               # 单元测试（无需 PostgreSQL 与网络）
TLMC_TEST_PG_URL=postgresql://... .venv/bin/pytest -m integration
```

## 进程布局

后台服务由 supervisord 管理（`docker/supervisord.conf`，并在 `deploy/supervisord.conf` 保留兼容软链，日志位于 `var/logs/`）：

| 进程 | 入口命令 | 职责 |
|---|---|---|
| account-manager | `tlmc run account-manager` | 单实例（Redis 锁）。刷新即将过期的 OAuth 令牌、预热额度快照、解除 429/1302 到期冷却、隔离失效凭据（`needs_reauth`） |
| scheduler | `tlmc run scheduler` | 单实例（Redis 锁）。检查暂停标志与额度/健康槽位、同步上游题库、领取猜想、为每个任务启动独立 Worker |
| resumer | `tlmc run resumer` | 每 60 秒轮询：重启崩溃任务、恢复 `PAUSED_QUOTA` / `PAUSED_MANUAL` 任务、重试待提交记录 |
| pr-tracker | `tlmc run pr-tracker` | 轮询已提交 PR；合并或关闭时调用 `src/tlmc/hooks.py` |
| pr-rework | `tlmc run pr-rework` | 检测被拒 PR、汇总可执行反馈并发起返工任务 |
| control | `tlmc run control` | 处理面向 Dashboard / Terminal 客户端以及 Dashboard Server 内置无状态 Streamable HTTP MCP 服务器（`/mcp`，77 个 1:1 工具 + `tlmc://*` 资源）的签名 Redis Streams RPC（`tlmc:ctl:*`） |
| archiver | `tlmc run archiver` | 消费 `tlmc:archive:queue`，归档 Agent 上下文并构建全文索引 |
| worker | `tlmc worker <task_id>` | 单任务状态机：Prover → 确定性校验 → Reviewer → Submit |
| triage | `tlmc triage-batch` | 低成本批量评估猜想并写入 `problems.triage_score` |

常用命令：`tlmc status`、`tlmc quota`、`tlmc stats [--range all|24h|7d|30d] [--since ISO] [--json]`、`tlmc pause drain|stop|none`、`tlmc task show|start|pin|unpin <id>`、
`tlmc problem show|reset <id>`、`tlmc submit <task>`（当 `submit.mode = "manual"` 时批准提交）、
`tlmc rework status|unlock`、`tlmc control call`、`tlmc init`、`tlmc db upgrade`、`tlmc doctor`、`tlmc demo`、
`tlmc provider|account|profile|role|github|routing`、
`supervisorctl -c docker/supervisord.conf status|restart tlmc:*`（重启服务不会终止正在运行的 Worker）。

## 数据目录与存储位置

| 数据 | 位置 |
|---|---|
| 持久化状态 | PostgreSQL `tlmc` schema：`providers`、`provider_models`、`accounts`、`agent_profiles`、`profile_accounts`、`role_routes`、`role_route_steps`、`github_accounts`、`routing_revisions`、`problems`、`tasks`、`rounds`、`agent_runs`、`agent_steps`（全文索引）、`artifacts`、`submissions`、`rejections`、`quota_snapshots`、`sync_runs`、`config_revisions`、`events` |
| 临时协调状态 | Redis（前缀 `tlmc:`）：暂停标志、心跳、锁、账号租约、用量计数、构建信号量、自适应并发、归档队列、PR 限流、控制通道（`tlmc:ctl:*`）、路由热更新代数戳（`tlmc:routing:gen`） |
| 配置与密钥 | `config.json`（已被 git 忽略，来自 `config.example.json` 的纯系统静态参数） / `SK/sk.json`（已被 git 忽略） |
| 账号沙箱 | `var/accounts/<provider>/<account_id>[/<coding_agent>]/home/`（权限 `0700`，仅用于 `cli_oauth` 账号） |
| 上游镜像 | `var/mirror/`（`upstream` = 竞赛仓库，`origin` = 你的 Fork） |
| 任务工作区 | `var/runs/<problem>/<task>/` |
| 评审沙箱 | `var/reviews/<task>/round-<n>/` |
| 上下文归档 | `var/archive/<problem>/<task>/round-<n>/...` |

## 历史上下文查询

只读 `tlmc ctx` 命令：`tlmc ctx history <problem_id>`、`tlmc ctx search "<keywords>"`、
`tlmc ctx show <agent_run_id>`、`tlmc ctx files <task_id>`。也可直接执行 SQL，例如：
`SELECT agent_run_id, step_idx, kind FROM tlmc.agent_steps WHERE tsv @@ plainto_tsquery('simple', '...');`

## 评审模式（`config.json` → `review.mode`）

| 模式 | 确定性校验 | 评审会话 | 提供上轮评审意见 |
|---|---|---|---|
| `layered_with_prior`（默认） | 是 | 每轮全新会话 | 是（`PRIOR_REVIEW.json`） |
| `layered_fresh` | 是 | 每轮全新会话 | 否 |
| `gemini_only` | 否 | 每轮全新会话 | 否 |

评审沙箱不包含 Prover 记忆、会话记录、`result.json` 或 `tlmc ctx`，确保评审保持独立。

## 统一 4 层 AI 路由、6 项计费与独立 GitHub 池

`tlmc` 将全部 AI 路由拓扑与加密凭据统一存放在 PostgreSQL 中（通过 Redis `tlmc:routing:gen` 实现毫秒级无重启热更新），而 `config.json` 仅保留静态系统/守护进程运行参数：

1. **供应商与模型目录（`tlmc.providers`、`tlmc.provider_models`）**：5 个内置订阅制 Provider（`agy`、`claude_sub`、`codex_sub`、`zai_sub`、`minimax_sub`）以及任意自定义/预设按量 API Provider（`openai_chat`、`openai_responses`、`anthropic_messages`、`gemini`），支持每模型 6 项美元单价（`input`、`output`、`cache_hit`、`cache_miss`、`cache_write_30m`、`cache_write_12h`；显式 `0` 表示免费，`NULL` 按规则回退）。
2. **推理账号池（`tlmc.accounts`）**：采用 AES-256-GCM 加密（主密钥位于 `SK/sk.json` → `account_master_key` 或 `TLMC_ACCOUNT_MASTER_KEY`）。订阅制供应商执行 `5h`/`weekly` 配额保护线与 Token 上限（`zai_sub`/`minimax_sub` 同时支持 `cli_oauth` 与跨开放 CLI 共享的 `coding_plan_key`）；按量 API 供应商通过 `SUM(agent_runs.cost_usd)` 执行日/周美元预算上限。
3. **Agent 预设（`tlmc.agent_profiles`、`tlmc.profile_accounts`）**：可复用的 `(coding_agent, provider_id, model_id, thinking_effort)` 执行预设。`agy`、`claudecode`、`codex` 严格锁定各自的官方订阅 Provider（`agy`、`claude_sub`、`codex_sub`）并剥离第三方 API 环境变量；开放 CLI（`zcode`、`opencode`、`mcode`）通过单次运行 `0600` 临时 Overlay 共享 `metered_api` 与 `coding_plan_key` 账号。
4. **角色路由（`tlmc.role_routes`、`tlmc.role_route_steps`）**：为 `triage`、`prover`、`reviewer` 与 `rework`（默认 `follow_role = "triage"`）配置有序主备 Profile 链。Prover 采用**软会话亲和（Soft Session Affinity）**（`tasks.affinity_*`），在账号进入冷却/耗尽额度或路由变更时自动无缝切换；Reviewer 按 `review.independence`（`distinct_provider` \| `distinct_model` \| `none`）执行独立性过滤。
5. **独立 GitHub 凭据池（`tlmc.github_accounts`）**：独立管理用于 `sync` 与 `submit`（`github_id` + `fork_repo`）的加密 PAT。

所有 Worker / Triage / Rework 运行均统一经由受管 `AccountPool` 调度（已废除旧版单账号回退模式；可通过 `tlmc account import-ambient` 一键导入本机已有登录态）。扁平化 CLI 命令组：
`tlmc provider`、`tlmc account`、`tlmc profile`、`tlmc role`、`tlmc github`、`tlmc routing export|import` 以及 `tlmc task pin|unpin`。详见 [docs/operations.zh-CN.md](docs/operations.zh-CN.md) 与 [docs/design/2026-12-26-unified-ai-routing-and-account-design.zh-CN.md](docs/design/2026-12-26-unified-ai-routing-and-account-design.zh-CN.md)。

> 请确保你对任何池化第三方账号的使用方式均符合对应服务商的服务条款。
