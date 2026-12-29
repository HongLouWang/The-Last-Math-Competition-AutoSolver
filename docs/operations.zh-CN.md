# 运维与部署指南

[English](./operations.md)

本指南介绍容器化部署拓扑、环境变量配置优先级、后台服务管理、统一 4 层 AI 路由与 6 项模型计费（`provider` / `account` / `profile` / `role` / `github` / `routing`），以及 PR 返工与 Redis 控制通道的配置方式。

---

## 1. 环境变量与配置优先级

所有运行时路径与密钥均可通过环境变量注入（优先级始终高于 `SK/sk.json`），支持无磁盘密钥文件的无状态容器与 CI 流水线。

PostgreSQL 与 Redis 连接解析顺序：
1. 完整 URL 环境变量：`TLMC_PG_URL`、`TLMC_REDIS_URL`
2. 分段主机环境变量（仅在 `*_HOST` 非空时生效）：`TLMC_PG_HOST` / `TLMC_PG_PORT` / `TLMC_PG_USER` / `TLMC_PG_PASSWORD` / `TLMC_PG_DB` 与 `TLMC_REDIS_HOST` / `TLMC_REDIS_PORT` / `TLMC_REDIS_USER` / `TLMC_REDIS_PASSWORD` / `TLMC_REDIS_DB`
3. `SK/sk.json`（`pg_url`、`redis_url`）
4. 内置容器回退值（`TLMC_DEFAULT_PG_*` / `TLMC_DEFAULT_REDIS_*`，仅在 `SK/sk.json` 不存在或仍为 `CHANGE_ME` 时使用）

| 变量名 | 用途 | 默认值 |
|---|---|---|
| `TLMC_ROOT` | 仓库 / 应用根目录 | 包父目录（Docker 中为 `/app`） |
| `TLMC_VAR_DIR` | 可变运行时数据目录（`mirror/`、`runs/`、`reviews/`、`archive/`、`accounts/`、`logs/`） | `$TLMC_ROOT/var` |
| `TLMC_CONFIG` | `config.json` 路径（纯系统/守护进程静态参数） | `$TLMC_ROOT/config.json` |
| `TLMC_SECRETS` | `SK/sk.json` 路径 | `$TLMC_ROOT/SK/sk.json` |
| `TLMC_PG_URL` | PostgreSQL 连接 URL（最高优先级） | `SK/sk.json:pg_url` |
| `TLMC_PG_HOST`（+ `PORT`、`USER`、`PASSWORD`、`DB`） | 分段 PostgreSQL 连接字段（当 `TLMC_PG_URL` 未设置且 `TLMC_PG_HOST` 非空时生效） | 未设置 |
| `TLMC_REDIS_URL` | Redis 连接 URL（最高优先级） | `SK/sk.json:redis_url` |
| `TLMC_REDIS_HOST`（+ `PORT`、`USER`、`PASSWORD`、`DB`） | 分段 Redis 连接字段（当 `TLMC_REDIS_URL` 未设置且 `TLMC_REDIS_HOST` 非空时生效） | 未设置 |
| `TLMC_GITHUB_TOKEN` | 当 `tlmc.github_accounts` 无 `sync` 账号时供 `sync` / `pr-tracker` / `doctor` 回退使用的 GitHub PAT（PR `submit` 必须在 `tlmc.github_accounts` 中配置 `can_submit=true` 账号） | `SK/sk.json:github_token`（或当前环境 `gh auth`） |
| `TLMC_ZAI_OAUTH_TOKEN` | 执行 `tlmc account import-ambient` 导入宿主登录态时读取的 Z.ai 额度监控 Key（别名：`ZAI_API_KEY`；Worker 运行时不直接读取） | `SK/sk.json:ZAI_API_KEY` / `zai_oauth_token` |
| `TLMC_ACCOUNT_MASTER_KEY` | 用于 AES-256-GCM 加密 `tlmc.accounts` 与 `tlmc.github_accounts` 的 256 位 URL-safe Base64 主密钥 | `SK/sk.json:account_master_key` |
| `TLMC_CONTROL_HMAC_KEY` | 用于 Redis 控制通道（`tlmc:ctl:*`）的 64 位十六进制共享 HMAC-SHA256 密钥 | `SK/sk.json:control_hmac_key` |
| `TLMC_AUTO_MIGRATE` | 容器启动时自动执行 `tlmc db upgrade`（`1` / `0`） | `1` |
| `TLMC_AUTOSTART` | 容器启动时自动拉起 supervisord 守护进程（`1` / `0`） | `0`（若 `$TLMC_VAR_DIR/autostart` 存在也会启用） |

---

## 2. Docker Compose 部署拓扑

仓库提供三种 Compose 拓扑，既支持一键启动全栈，也支持将 PostgreSQL 与 Redis 同应用容器解耦：

### 2.1 模式 A：一键全栈部署（`compose.yaml` + `scripts/deploy.sh`）

`compose.yaml` 会启动仅绑定 `127.0.0.1` 的 PostgreSQL 16、Redis 7，以及启用了 `init: true` 的 `app` 容器（确保孤儿 Worker 子进程被干净回收）。

```bash
# 一键部署（生成 .env、config.json、SK/sk.json，执行数据库迁移、doctor 体检与真实工具链演示）
./scripts/deploy.sh --demo

# 或使用 Docker Compose 手动分步执行：
docker compose build --build-arg LEAN_TOOLCHAIN=leanprover/lean4:v4.37.1 --build-arg TLMC_CODING_AGENTS=all
docker compose up -d postgres redis
docker compose run --rm app tlmc db upgrade
docker compose run --rm app tlmc doctor --offline --require-toolchain
docker compose run --rm app tlmc demo --real-toolchain
```

默认情况下，`docker/Dockerfile` 会通过 `TLMC_CODING_AGENTS=all` 预装 Node.js 22 LTS 及全部 6 个支持的 CodingAgent CLI
（`zcode`、`opencode`、`mcode`、`agy`、`claudecode`、`codex`）。
如需仅安装子集或构建精简镜像，可在 `.env` 中设置 `TLMC_CODING_AGENTS`，或传入
`--build-arg TLMC_CODING_AGENTS=zcode,agy` / `--build-arg TLMC_CODING_AGENTS=none`。

如果已检出可选的 Dashboard 子模块（`git submodule update --init --recursive`），`./scripts/deploy.sh`
默认会自动检测并叠加 `docker/compose.dashboard.yaml`（传入 `--no-dashboard` 可跳过，传入 `--with-dashboard` 可强制启用），一并启动
Dashboard 后端（`127.0.0.1:8011`）与前端（`127.0.0.1:8012`）。首次通过 Dashboard 或 Terminal TUI 访问 `/api/v1/*` 前请完成以下三步联动配置：
1. 从 `SK/sk.json.example` 初始化 `The-Last-Math-Competition-AutoSolver-Dashboard-Server/SK/sk.json`；
2. 在 AutoSolver 的 `SK/sk.json` 与 `Dashboard-Server/SK/sk.json` 中填入相同的 64 位十六进制 `control_hmac_key`；
3. 运行 `manage.py set_access_key` 生成浏览器访问密钥（详见 [Dashboard Server README](../The-Last-Math-Competition-AutoSolver-Dashboard-Server/README.zh-CN.md) 与第 4.2 节）。

你也可以使用跨平台的 [Terminal TUI 客户端](../The-Last-Math-Competition-AutoSolver-Terminal/README.zh-CN.md) 连接到 Dashboard 后端。

### 2.2 模式 B：独立部署 PostgreSQL 与 Redis（`docker/infra/compose.yaml`）

将 PostgreSQL 与 Redis 作为独立基础设施容器部署，与应用生命周期解耦：

```bash
cp .env.example .env
# 在 .env 中修改 TLMC_PG_PASSWORD、TLMC_REDIS_PASSWORD、TLMC_PG_PORT、TLMC_REDIS_PORT
docker compose --env-file .env -f docker/infra/compose.yaml up -d
# 或通过辅助脚本启动：
./scripts/deploy.sh --infra-only
```

### 2.3 模式 C：仅部署应用容器并连接外部 PostgreSQL 与 Redis（`docker/compose.app.yaml`）

不启动内置数据库容器，直接连接外部 PostgreSQL 与 Redis（如上面的模式 B 或你自己的托管实例）：

```bash
./scripts/deploy.sh --external-db \
  --pg-url "postgresql://tlmc:CHANGE_ME@127.0.0.1:5432/tlmc" \
  --redis-url "redis://:CHANGE_ME@127.0.0.1:6379/0"
```

也可以在 `.env`（`TLMC_PG_URL`/`TLMC_REDIS_URL` 或 `TLMC_PG_HOST`/`TLMC_REDIS_HOST`）或 `SK/sk.json` 中配置后运行：

```bash
docker compose --env-file .env -f docker/compose.app.yaml -f docker/compose.config.yaml up -d --build
```

> **Linux 宿主机回环地址说明**：在 Linux Docker 宿主机上，如果独立部署的 PostgreSQL/Redis 仅绑定 `127.0.0.1`，bridge 网络中的 `app` 容器通过 `host.docker.internal` 无法访问宿主机 `127.0.0.1`。此时可将两组容器接入同一个共享 Docker 网络、将数据库端口绑定到 `docker0` 网桥 IP，或在本地 `compose.override.yaml` 中使用 `network_mode: host`。

### 挂载 Agent CLI 与配置文件

开源容器镜像不会预装第三方专有 Agent CLI（`zcode`、`opencode`、`mcode`、`agy`、`claudecode`、`codex`）。
运行真实任务时，请通过本地 `compose.override.yaml`（已被 git 忽略）挂载 `config.json`、`SK/sk.json`（权限 `0600`）以及所需的 CLI 可执行文件与认证目录。

### 后台服务控制（supervisord）

后台守护进程定义在 `docker/supervisord.conf`（`deploy/supervisord.conf` 作为兼容软链保留）：

- `account-manager`：刷新即将过期的 OAuth Token、预热额度快照、解除到期冷却。
- `scheduler`：检查暂停标志与额度槽位、同步上游题库、领取猜想并拉起 Worker。
- `resumer`：重启崩溃任务、恢复 `PAUSED_QUOTA` / `PAUSED_MANUAL` 任务、重试待提交记录。
- `pr-tracker`：轮询已提交的 PR，并在合并或关闭时触发钩子。
- `pr-rework`：检测被拒绝的 PR、通过受管 `rework` 角色汇总反馈意见（附带启发式回退）并生成返工任务（见第 4.1 节）。
- `control`：处理来自 Dashboard / Terminal 客户端的签名 Redis Streams RPC 请求（见第 4.2 节）。
- `archiver`：消费 `tlmc:archive:queue` 并构建 `agent_steps` 全文索引。

```bash
# 显式启用后台守护进程
touch var/autostart
docker compose up -d

# 查看或重启服务（不会终止正在运行的 Worker）
docker compose exec app supervisorctl -c docker/supervisord.conf status
docker compose exec app supervisorctl -c docker/supervisord.conf restart tlmc:*
```

---

## 3. 统一 4 层 AI 路由、6 项模型计费与独立 GitHub 池

> **合规提示**：在对任何第三方服务（`agy`、`claude_sub`、`codex_sub`、`zai_sub`、`minimax_sub`、按量 API 供应商或 GitHub）池化账号前，请务必确认你的使用方式符合对应服务商的服务条款。

全部 AI 路由配置与加密凭据均统一存储在 **PostgreSQL**（`tlmc` schema，通过 Redis 代数戳 `tlmc:routing:gen` 实现全局常驻进程无重启热更新），而 `config.json` 仅保留静态系统参数。所有 Worker、Triage 与 PR Rework 均统一走受管 `AccountPool` 调度（已废除旧版单账号回退模式；可通过 `tlmc account import-ambient` 一键导入当前宿主机的已有 CLI 登录态）。

### 3.1 四层 AI 领域模型 + 独立 GitHub 池

1. **第 1 层 — 供应商与模型目录（`tlmc.providers`、`tlmc.provider_models`）**：
   - **5 个内置订阅制供应商（`kind = "subscription"`，不可删除）**：
     - `agy` → 仅限 `agy` CLI（`cli_oauth`）
     - `claude_sub` → 仅限 `claudecode` CLI（`cli_oauth` / `setup-token`）
     - `codex_sub` → 仅限 `codex` CLI（`cli_oauth`）
     - `zai_sub` → 支持 `cli_oauth`（仅 `zcode`）或 `coding_plan_key`（跨 `zcode`、`opencode`、`mcode` 共享，且统一执行 `5h`/`weekly` 配额监控）
     - `minimax_sub` → 支持 `cli_oauth`（仅 `mcode`）或 `coding_plan_key`（跨 `mcode`、`zcode`、`opencode` 共享）
   - **自定义与一键预设按量 API 供应商（`kind = "metered_api"`）**：
     - 可自由创建任意数量的命名供应商（协议支持 `openai_chat`、`openai_responses`、`anthropic_messages`、`gemini`），或直接从 9 个内置预设创建：`deepseek`、`openrouter`、`zai_api_global`、`zai_api_cn`、`minimax_api_global`、`minimax_api_cn`、`openai`、`anthropic`、`gemini`。
     - 通过单次运行 `0600` 临时 Overlay 在 `zcode`、`opencode`、`mcode` 三个开放 CLI 之间无缝共享。
     - 每个 `(provider_id, model_id)` 维护 **6 项美元单价**（美元 / 1M tokens）：`input`、`output`、`cache_hit`、`cache_miss`、`cache_write_30m`、`cache_write_12h`。显式填写 `0.0` 代表免费（`$0.00`）；留空（`NULL`）则按规则回退（`miss -> input -> 0`、`hit -> miss`、`write_12h -> miss`、`write_30m -> write_12h`）。无法分辨 TTL 的缓存写入 Token 默认归入 `12h` 档计费。
2. **第 2 层 — 推理账号池（`tlmc.accounts`）**：
   - 凭据使用 AES-256-GCM 加密存储（主密钥位于 `TLMC_ACCOUNT_MASTER_KEY` 或 `SK/sk.json:account_master_key`）。
   - `cli_oauth` 账号物化持久 `0700` 沙箱目录 `$TLMC_VAR_DIR/accounts/<provider>/<account_id>[/<coding_agent>]/home/`；`api_key` / `coding_plan_key` 账号使用单次运行临时 `0600` Overlay。
   - 订阅制账号执行 `5h`/`weekly` 配额余量保护线与可选日/周 Token 上限；按量 API 账号通过 `SUM(agent_runs.cost_usd)` 执行可选 `daily_budget_usd` / `weekly_budget_usd` 预算上限。
3. **第 3 层 — Agent 预设（`tlmc.agent_profiles`、`tlmc.profile_accounts`）**：
   - 可复用的 `(coding_agent, provider_id, model_id, thinking_effort)` 预设，支持可选账号子集限定（`--accounts`）。保存 Profile 时会自动将 `(provider_id, model_id)` 登记至 `tlmc.provider_models`。
4. **第 4 层 — 角色路由（`tlmc.role_routes`、`tlmc.role_route_steps`）**：
   - 为 `triage`、`prover`、`reviewer` 与 `rework`（默认 `follow_role = "triage"`）配置有序主备 Profile 链、选号策略、`weekly_min` / `five_hour_min` 地板与超时 `timeout_hours`。
5. **独立 GitHub 池（`tlmc.github_accounts`）**：
   - 独立管理加密 GitHub PAT、`can_sync` / `can_submit` 权限标记、`github_id`、`fork_repo` 及每小时 API 限流状态。

### 3.2 供应商、模型自动发现与 6 项计费（`tlmc provider`）

```bash
# 查看所有内置订阅与自定义按量 API 供应商
tlmc provider list
tlmc provider show deepseek

# 从内置预设或自定义端点创建按量 API 供应商
tlmc provider add --preset deepseek
tlmc provider add my-gw --protocol openai_chat --base-url https://gw.example.com/v1 --header X-Title=TLMC

# 探测上游 /models 接口并自动写入 provider_models 目录
tlmc provider models deepseek --discover --account ds-1

# 设置单模型 6 项美元单价（美元 / 1M tokens；显式 0.0 表示免费，留空按规则回退）
tlmc provider set-model deepseek deepseek-reasoner \
  --input-price 0.55 --output-price 2.19 \
  --cache-hit-price 0.14 --cache-miss-price 0.55 \
  --cache-write-30m-price 0.0 --cache-write-12h-price 0.0

tlmc provider edit my-gw --disabled
tlmc provider remove-model my-gw old-model
tlmc provider remove my-gw
```

### 3.3 录入与管理推理账号（`tlmc account`）

一键导入当前 `$HOME` 下的本地 CLI 登录态（`~/.zcode`、`~/.gemini`、`~/.codex`、`~/.claude`、`~/.minimax`）与 `SK/sk.json` 令牌：

```bash
tlmc account import-ambient
```

在隔离的 `0700` 沙箱中交互式登录订阅制 CLI 账号（支持无头 SSH 环境）：

```bash
tlmc account login zai_sub --name zai-1 --region global --priority 20
tlmc account login minimax_sub --name mm-1 --region global --priority 20
tlmc account login agy --name agy-1 --priority 20
tlmc account login codex_sub --name codex-1 --priority 10
tlmc account login claude_sub --name claude-1 --priority 20
```

非交互式录入按量 API Key、Coding Plan 套餐 Key 或 Claude `setup-token`：

```bash
# 按量 API Key（需先用 tlmc provider add 创建对应供应商）
printf '%s\n' "$DEEPSEEK_API_KEY" | tlmc account add ds-1 --provider deepseek --api-key-stdin --daily-budget-usd 10.0

# Z.ai / MiniMax Coding Plan 套餐 Key（跨 zcode、opencode、mcode 共享，保留 5h/weekly 配额检查）
printf '%s\n' "$ZAI_CODING_KEY" | tlmc account add zai-plan-1 --provider zai_sub --coding-plan-key-stdin --region global

# Claude 官方订阅 setup-token
tlmc account add claude-2 --provider claude_sub --oauth-token "$CLAUDE_SETUP_TOKEN"
```

日常推理账号管理命令：

```bash
tlmc account list
tlmc account list --provider codex_sub --status active
tlmc account show codex-1
tlmc account test ds-1
tlmc quota
tlmc account refresh --all
tlmc account edit codex-1 --priority 10 --max-concurrent 3 --daily-tokens 20000000
tlmc account edit ds-1 --daily-budget-usd 25.0 --weekly-budget-usd 100.0
tlmc account edit codex-1 --daily-tokens -1   # 传入 -1 清除对应的数值上限或预算
tlmc account disable codex-1 --reason "maintenance"
tlmc account enable codex-1
tlmc account remove codex-1 --purge-sandbox
```

#### 统计（`tlmc stats`）

`tlmc stats` 输出问题结论（全量快照：已证明 / 已证伪 / 按类别统计的不可证 / 无结论 / 进行中、分诊（triage）、评审通过率、PR 漏斗、按模型与 Agent 统计的 Prover 成功率）以及指定时间窗口内的 AI 用量（`--range all|24h|7d|30d`，或使用 `--since/--until` 指定自定义窗口；`--tz` 设置按天分桶所用的时区）。`--json` 输出与 `stats` 控制动作、`GET /api/v1/stats` 及 `stats` MCP 工具完全相同的载荷。Dashboard/Terminal 的响应在 Redis 中缓存 60 秒；“刷新”按钮会绕过缓存。

`llm_calls` 统计的是助手轮次：codex 只计外层 `turn.completed` 轮次，mcode 以及缺少逐步用量的 Agent 在 0009 之前的历史数据均为近似值。尚未归档的运行会计入“无调用计数的运行”。

### 3.4 Agent 预设与角色路由（`tlmc profile`、`tlmc role`）

支持的 `selection_policy` 选号策略：
- `earliest_reset_balanced`（默认）：在平衡利用率的前提下，优先使用额度窗口更早重置的账号。
- `most_headroom`：优先选择剩余额度余量最大的账号。
- `priority_drain`：优先消耗 `priority` 数值更小（优先级更高）的账号。

```bash
# 创建、编辑与重命名可复用 Profile
tlmc profile list
tlmc profile add zcode-ds-r1 --agent zcode --provider deepseek --model deepseek-reasoner --effort high
tlmc profile add codex-gpt54 --agent codex --provider codex_sub --model gpt-5.4 --effort high
tlmc profile edit zcode-ds-r1 --accounts ds-1,ds-2
tlmc profile rename zcode-ds-r1 zcode-deepseek-r1
tlmc profile remove old-profile

# 配置四大角色（triage、prover、reviewer、rework）的有序主备 Profile 链
tlmc role list
tlmc role set prover --primary zcode-glm-max --fallbacks zcode-deepseek-r1,codex-gpt54 \
  --policy earliest_reset_balanced --weekly-min 0.05 --five-hour-min 0.10 --timeout-hours 48
tlmc role set reviewer --primary agy-carbon-high --fallbacks codex-gpt54 --policy most_headroom
tlmc role set rework --follow triage
```

### 3.5 独立 GitHub 账号池（`tlmc github`）

```bash
# 仅用于同步的只读令牌
printf '%s\n' "$GH_SYNC_PAT" | tlmc github add gh-sync --github-id <your-id> --sync --no-submit --token-stdin

# 同步 + PR 提交令牌（必须提供 --fork）
printf '%s\n' "$GH_SUBMIT_PAT" | tlmc github add gh-main \
  --github-id <your-id> --fork <your-id>/The-Last-Math-Competition \
  --sync --submit --token-stdin

tlmc github list
tlmc github test gh-main
tlmc github edit gh-main --priority 10
tlmc github disable gh-main --reason "rotating PAT"
tlmc github enable gh-main
tlmc github remove gh-sync
```

### 3.6 软会话亲和与可选任务调试钉死

- **软会话亲和（Soft Session Affinity）**：Worker 在每轮证明开始时动态读取最新的 `RoleRoute("prover")`。若任务的 `affinity_account_id` 仍与当前步骤的 `(provider_id, coding_agent)` 一致且健康有额度，则优先 `--resume` 续接既有 CLI 会话；若原账号冷却、耗尽额度或管理员切换了路由/Profile，Worker 会自动丢弃旧 `session_id`，无缝漂移至其他健康账号或 Fallback Profile 基于工作区文件续跑，无需手工重置任务。
- **审稿独立性**：由 `config.json` → `review.independence` 控制：
  - `"distinct_provider"`（默认）：排除 Prover 使用的 `provider_id`。
  - `"distinct_model"`：允许同聚合供应商（如 `openrouter`），仅要求 `model_id` 不同。
  - `"none"`：关闭独立性过滤（用于单供应商测试）。
- **排障用任务钉死**（将未完成且未在运行中的任务临时锁定到指定 Profile 及可选账号）：
  ```bash
  tlmc task pin <task_id> --profile codex-gpt54 --account codex-1
  tlmc task unpin <task_id>
  ```

### 3.7 可移植路由拓扑包与跨机迁移（`tlmc routing`）

导出与导入统一路由拓扑（v2 JSON 格式）。默认脱敏（不含密钥，可安全提交至 Git）；在 CLI 中传入 `--with-encrypted-secrets` 可附带 AES-256-GCM 加密的 `accounts` 与 `github_accounts` 用于跨机迁移（以 `0600` 权限落盘，目标机器需使用相同的 `account_master_key`）：

```bash
# 脱敏纯拓扑导出/导入（供应商、模型及 6 项单价、Profile、角色路由）
tlmc routing export -o routing-topology.json
tlmc routing import -i routing-topology.json --overwrite

# 含加密账号与 GitHub PAT 的完整跨机迁移包（仅限 CLI）
tlmc routing export -o /tmp/full-routing.json --with-encrypted-secrets
tlmc routing import -i /tmp/full-routing.json --overwrite
```

### 3.8 瘦身版 `config.json` 与自动旧版迁移

`config.json` 现仅保留纯静态系统/守护进程运行参数（`max_parallel`、`adaptive_concurrency`、`pause`、`dry_run`、`upstream_repo`、`triage.batch_size`、`review.*`、`lean.*`、`submit.*`、`pr_tracker.*`、`rework.*`、`accounts.*` 刷新冷却周期、`control.*`、`resumer.*`、`isolation.*`，详见 `config.example.json`）。执行 `tlmc db upgrade` 时会自动将旧版 `config.json` 中的路由与 Profile 配置迁移入库，备份原文件为 `config.json.pre-v2.bak` 并重写瘦身版 `config.json`。

### 3.9 故障排查

- **`needs_reauth` 状态**：OAuth 账号重新运行 `tlmc account login <provider_id> --name <existing-name>`，API Key 账号运行 `tlmc account edit <name> --api-key ...` 并执行 `tlmc account enable <name>` 即可恢复 `active` 状态。
- **新装环境任务立即进入 `PAUSED_QUOTA`**：请运行 `tlmc quota` 与 `tlmc role list`，确认 `prover`/`reviewer` 当前路由对应的 Provider 下至少已录入一个 `active` 推理账号。
- **Z.ai 重置接口警告**：切勿手动调用 `POST /api/v1/coding-plan/reset/status`，该接口会消耗有限的重置次数。

---

## 4. PR 返工服务与 Redis 控制通道

### 4.1 PR 返工服务（`tlmc run pr-rework`）

`pr-rework` 与 `pr-tracker` 一同运行在 supervisord 下。它会检测被拒绝的 PR（通过 `rework.detect` 配置为 `closed`、`changes_requested` 或 `both`），收集 PR 评论、评审意见、行内批注与失败 CI 日志，通过 `tlmc.role_routes` 中的受管 `rework` 角色（默认跟随 `triage`）提取可执行修改原因（无可用账号时平滑降级为确定性规则 `HeuristicSummarizer`；无法归因时标记为 `reason_unknown` 等待人工复核），随后沿标准 Prover → 确定性校验 → 独立评审流水线发起新的返工任务。

- **提交次数上限**：全局默认 `rework.max_submissions_per_problem`（默认 `10`，含首次提交），支持单题覆盖（`problems.rework_max_submissions`）。达到上限后题目进入 `resubmit_exhausted` 状态，直到通过 `tlmc rework unlock <problem_id> [--limit N]` 或 Dashboard 解锁。
- **重提策略（`rework.resubmit_strategy`）**：`new_pr`（默认，新建分支与 PR 替代旧 PR）、`update_or_new` 或 `reopen`。

### 4.2 Redis 控制通道（`tlmc run control`）

AutoSolver 本身**不暴露任何 HTTP 服务**。Dashboard Server 通过签名 Redis Streams RPC（`tlmc:ctl:*`）与 AutoSolver 通信：

1. 生成 64 位十六进制共享 HMAC 密钥，并将相同值写入 AutoSolver 与 Dashboard Server 两侧的 `SK/sk.json`（`control_hmac_key`）或环境变量 `TLMC_CONTROL_HMAC_KEY`：
   ```bash
   python3 -c "import secrets; print(secrets.token_hex(32))"
   ```
2. 使用 Redis ACL 将 Dashboard 的专用账号限制在控制通道前缀内：
   ```
   user tlmc_dashboard on >STRONG_PASSWORD ~tlmc:ctl:* -@all +xadd +blpop +ping
   ```
3. 本地验证连通性：`tlmc control call status '{}'`。

### 4.3 Dashboard Streamable HTTP MCP 服务器（`/mcp`）

`Dashboard-Server` 原生内置了无状态 **Streamable HTTP MCP 服务器**，挂载于 `/mcp`（及 `/mcp/`），复用同一条签名 Redis Streams 控制通道暴露 **77 个 1:1 扁平工具**（37 个只读 + 40 个写操作）及只读 `tlmc://*` 资源，无需客户端本地桥接或额外防火墙端口，且在多 Worker Uvicorn 与 Apache `mod_proxy_http` 反代下稳定运行。

- **客户端接入配置（Antigravity / Claude Code / Cursor）**：
  ```json
  {
    "mcpServers": {
      "tlmc": {
        "type": "http",
        "url": "https://<YOUR_SERVER_HOST>/mcp",
        "headers": {
          "Authorization": "Bearer <YOUR_ACCESS_KEY_OR_SESSION_TOKEN>"
        }
      }
    }
  }
  ```
- **双模 Bearer 鉴权**：同时支持 30 天滑动 `Session` 令牌（审计操作者记为 `mcp:session-<id>`）与静态 `Access Key`（审计操作者记为 `mcp:access-key`，受 `LoginAttempt` 每分钟每 IP 5 次失败限流及 5 分钟进程内 SHA-256 摘要校验缓存保护）。
- **审计检索**：全部 40 个 MCP 写工具均在递归脱敏凭证后写入 `AuditLog`（`method="MCP"`、`path="/mcp/<tool_name>"`）。可通过 `GET /api/v1/audit-logs?method=MCP` 或 `audit_logs_list` 工具按 `method=MCP` 过滤查看。完整工具与资源清单见 [2026-12-27-dashboard-mcp-server-design.zh-CN.md](./design/2026-12-27-dashboard-mcp-server-design.zh-CN.md)。
