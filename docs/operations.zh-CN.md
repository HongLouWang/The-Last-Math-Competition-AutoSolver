# 运维与部署指南

[English](./operations.md)

本指南介绍容器化部署拓扑、环境变量配置优先级、后台服务管理、可选多账号池，以及 PR 返工与 Redis 控制通道的配置方式。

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
| `TLMC_CONFIG` | `config.json` 路径 | `$TLMC_ROOT/config.json` |
| `TLMC_SECRETS` | `SK/sk.json` 路径 | `$TLMC_ROOT/SK/sk.json` |
| `TLMC_PG_URL` | PostgreSQL 连接 URL（最高优先级） | `SK/sk.json:pg_url` |
| `TLMC_PG_HOST`（+ `PORT`、`USER`、`PASSWORD`、`DB`） | 分段 PostgreSQL 连接字段（当 `TLMC_PG_URL` 未设置且 `TLMC_PG_HOST` 非空时生效） | 未设置 |
| `TLMC_REDIS_URL` | Redis 连接 URL（最高优先级） | `SK/sk.json:redis_url` |
| `TLMC_REDIS_HOST`（+ `PORT`、`USER`、`PASSWORD`、`DB`） | 分段 Redis 连接字段（当 `TLMC_REDIS_URL` 未设置且 `TLMC_REDIS_HOST` 非空时生效） | 未设置 |
| `TLMC_GITHUB_TOKEN` | 用于 `gh` / 镜像推送的 GitHub PAT | `SK/sk.json:github_token`（或当前环境 `gh auth`） |
| `TLMC_ZAI_OAUTH_TOKEN` | Z.ai 额度查询 Token（别名：`ZAI_API_KEY`） | `SK/sk.json:zai_oauth_token` / `ZAI_API_KEY` |
| `TLMC_ACCOUNT_MASTER_KEY` | 用于加密 `tlmc.accounts` 的 256 位 URL-safe Base64 主密钥 | `SK/sk.json:account_master_key` |
| `TLMC_CONTROL_HMAC_KEY` | 用于 Redis 控制通道（`tlmc:ctl:*`）的 64 位十六进制共享 HMAC-SHA256 密钥 | `SK/sk.json:control_hmac_key` |
| `TLMC_AUTO_MIGRATE` | 容器启动时自动执行 `tlmc db upgrade`（`1` / `0`） | `1` |
| `TLMC_AUTOSTART` | 容器启动时自动拉起 supervisord 守护进程（`1` / `0`） | `0`（若 `$TLMC_VAR_DIR/autostart` 存在也会启用） |

---

## 2. Docker Compose 部署拓扑

仓库提供三种 Compose 拓扑，既支持一键启动全栈，也支持将 PostgreSQL 与 Redis 同应用容器解耦：

### 2.1 模式 A：一键全栈部署（`compose.yaml` + `scripts/deploy.sh`）

`compose.yaml` 会启动仅绑定 `127.0.0.1` 的 PostgreSQL 16、Redis 7，以及启用了 `init: true` 的 `app` 容器（确保孤儿 Worker 子进程被干净回收）。

```bash
# 一键部署（生成 .env、config.json、SK/sk.json，执行数据库迁移与 doctor 体检）
./scripts/deploy.sh --demo

# 或使用 Docker Compose 手动分步执行：
docker compose build --build-arg LEAN_TOOLCHAIN=leanprover/lean4:v4.37.1
docker compose up -d postgres redis
docker compose run --rm app tlmc db upgrade
docker compose run --rm app tlmc doctor --offline --require-toolchain
docker compose run --rm app tlmc demo --real-toolchain
```

如果已检出可选的 Dashboard 子模块（`git submodule update --init --recursive`），可追加
`-f docker/compose.dashboard.yaml`（或在 `./scripts/deploy.sh` 中传入 `--with-dashboard`）一并启动
Dashboard 后端（`127.0.0.1:8011`）与前端（`127.0.0.1:8012`）。你也可以使用跨平台的
[Terminal TUI 客户端](../The-Last-Math-Competition-AutoSolver-Terminal/README.zh-CN.md) 连接到 Dashboard 后端。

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

开源容器镜像不会预装第三方专有 Agent CLI（`zcode`、`agy`、`codex`、`opencode`、`mcode`、`claudecode`）。
运行真实任务时，请通过本地 `compose.override.yaml`（已被 git 忽略）挂载 `config.json`、`SK/sk.json`（权限 `0600`）以及所需的 CLI 可执行文件与认证目录。

### 后台服务控制（supervisord）

后台守护进程定义在 `docker/supervisord.conf`（`deploy/supervisord.conf` 作为兼容软链保留）：

- `account-manager`：刷新即将过期的 OAuth Token、预热额度快照、解除到期冷却。
- `scheduler`：检查暂停标志与额度槽位、同步上游题库、领取猜想并拉起 Worker。
- `resumer`：重启崩溃任务、恢复 `PAUSED_QUOTA` / `PAUSED_MANUAL` 任务、重试待提交记录。
- `pr-tracker`：轮询已提交的 PR，并在合并或关闭时触发钩子。
- `pr-rework`：检测被拒绝的 PR、汇总反馈意见并生成返工任务（见第 4.1 节）。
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

## 3. 进阶：多账号池管理

> **合规提示**：在对任何第三方服务（`agy`、`claude_sub`、`codex_sub`、`zai`、`minimax`、`openai_compat`、`anthropic_compat`、`gemini_api`、`github`）启用多账号池之前，请务必确认你的使用方式符合对应服务商的服务条款。
> 该功能完全可选：当 `tlmc.accounts` 表为空时，`tlmc` 会自动以单账号模式运行。

`tlmc` 将 **Coding Agent 执行器**（`zcode`、`opencode`、`mcode`、`agy`、`claudecode`、`codex`）与 **账号服务商**（9 类）彻底解耦：

- **专有官方订阅服务商（严格 1:1 绑定各自 CLI，禁止 API Key / 第三方网关）**：
  - `agy` → 仅限 `agy` CLI（Google OAuth）
  - `claude_sub` → 仅限 `claudecode` CLI（官方 OAuth / setup-token）
  - `codex_sub` → 仅限 `codex` CLI（ChatGPT OAuth）
- **开放 / 共享服务商（含 API Key 时可跨 `zcode`、`opencode`、`mcode` 复用）**：
  - `zai`、`minimax`（纯 OAuth 仅限原 CLI；API Key 账号可跨开放 CLI 共享）
  - `openai_compat`、`anthropic_compat`、`gemini_api`（通过单次运行 `0600` 临时配置注入，跨 `zcode`/`opencode`/`mcode` 共享）
- **仓库服务商**：`github`（`sync` / `submit`）。

所有池化账号的凭据均使用 AES-256-GCM 加密存储于 PostgreSQL（主密钥位于 `TLMC_ACCOUNT_MASTER_KEY` 或 `SK/sk.json:account_master_key`），并在运行时物化到各自独立的 `0700` 沙箱目录 `$TLMC_VAR_DIR/accounts/<provider>/<account_id>/home/`。

### 3.1 录入账号

从当前 `$HOME` 和 `SK/sk.json` 导入已有登录态：

```bash
tlmc account import-ambient
```

或在隔离的 `0700` 沙箱中登录新账号（支持无头 SSH 环境）：

```bash
# Z.ai（OAuth 供 zcode 使用，或 API Key 供 zcode/opencode/mcode 共享）
tlmc account login zai --name zai-1 --roles triage,prover --priority 20
printf '%s\n' "$ZAI_API_KEY" | tlmc account login zai --name zai-api-1 --api-key-stdin --models glm-5,glm-4.5

# MiniMax（OAuth 供 mcode 使用，或 API Key 供 zcode/opencode/mcode 共享）
tlmc account login minimax --name minimax-1 --roles triage,prover,reviewer --priority 20
printf '%s\n' "$MINIMAX_API_KEY" | tlmc account login minimax --name minimax-api-1 --api-key-stdin

# 专有官方订阅（仅限官方 OAuth / setup-token，拒绝 API Key）
tlmc account login agy --name agy-1 --roles reviewer --priority 20
tlmc account login codex_sub --name codex-1 --roles triage,prover,reviewer --priority 10
tlmc account login claude_sub --name claude-1 --roles triage,prover,reviewer --priority 20

# 开放第三方 API 服务商（跨 zcode、opencode、mcode 共享）
printf '%s\n' "$OPENAI_API_KEY" | tlmc account login openai_compat --name oai-1 --base-url https://api.openai.com/v1 --models gpt-5.4,o3 --api-key-stdin
printf '%s\n' "$ANTHROPIC_API_KEY" | tlmc account login anthropic_compat --name anth-1 --base-url https://api.anthropic.com --models claude-opus-4-6 --api-key-stdin
printf '%s\n' "$GEMINI_API_KEY" | tlmc account login gemini_api --name gem-1 --models gemini-2.5-pro --api-key-stdin

# GitHub（未提供 --fork-repo 时默认仅授予 sync 角色）
tlmc account login github --name gh-sync --github-id <your-id> --roles sync
tlmc account login github --name gh-submit --github-id <your-id> --fork-repo <owner/repo> --roles sync,submit
```

### 3.2 日常管理命令

```bash
tlmc account list
tlmc account list --provider codex --role prover
tlmc account show codex-1
tlmc quota
tlmc account refresh --all
tlmc account set-limits codex-1 --priority 10 --max-concurrent 3 --daily-tokens 20000000
tlmc account set-limits codex-1 --daily-tokens -1   # 传入 -1 清除对应限制
tlmc account disable codex-1 --reason "maintenance"
tlmc account enable codex-1
tlmc account remove codex-1 --purge-sandbox
```

### 3.3 Prover 粘性绑定与手动改绑

- **Prover 粘性**：任务一旦绑定某个 Prover 账号（`tasks.prover_account_id`），后续轮次和 `PAUSED_QUOTA` 恢复都会继续复用该账号，以保留 CLI 会话上下文。
- **跨提供商评审**：默认启用 `review.require_distinct_provider: true` 时，Reviewer 会自动排除 Prover 所在提供商，并在遇到 429 或额度耗尽时立即故障切换。
- **手动改绑**（会清除 CLI 会话 ID，但完整保留 `var/runs/` 下的所有文件）：
  ```bash
  tlmc task rebind-account <task_id> --account codex-1
  tlmc task rebind-account <task_id> --auto
  ```

### 3.4 跨机器加密迁移包

可在带浏览器的工作站导出账号并在无头服务器导入，采用 PBKDF2-SHA256 + AES-256-GCM 加密（文件权限 `0600`）：

```bash
tlmc account export-bundle /tmp/accounts.tlmc-bundle
tlmc account import-bundle /tmp/accounts.tlmc-bundle --overwrite
```

### 3.5 账号选择策略与配置示例

支持的 `selection_policy` 取值（定义于 `src/tlmc/config.py`）：

- `earliest_reset_balanced`（默认）：在平衡利用率的前提下，优先使用额度窗口更早重置的账号。
- `most_headroom`：优先选择剩余额度余量最大的账号。
- `priority_drain`：优先消耗 `priority` 数值更小（优先级更高）的账号。

使用解耦 `agent_profiles` 的 `config.json` 配置示例片段：

```json
{
  "agent_profiles": {
    "prover_zai": {
      "coding_agent": "zcode",
      "account_provider": "zai",
      "model": "glm-5",
      "thinking_effort": "max"
    },
    "prover_codex": {
      "coding_agent": "codex",
      "account_provider": "codex_sub",
      "model": "gpt-5.4",
      "thinking_effort": "high"
    },
    "reviewer_agy": {
      "coding_agent": "agy",
      "account_provider": "agy",
      "model": "gemini-3.1-pro-high",
      "disable_thinking_effort": true
    }
  },
  "prover": {
    "profile": "prover_zai",
    "selection_policy": "earliest_reset_balanced",
    "fallbacks": [
      { "cli": "codex", "model": "gpt-5.4", "effort": "high" }
    ]
  },
  "reviewer": {
    "cli": "agy",
    "model": "gemini-4-carbon-high",
    "selection_policy": "most_headroom",
    "fallbacks": [
      { "cli": "codex", "model": "gpt-5.4", "effort": "high" }
    ]
  },
  "review": {
    "mode": "layered_with_prior",
    "max_rounds": 30,
    "require_distinct_provider": true
  },
  "accounts": {
    "selection_policy": "earliest_reset_balanced",
    "refresh_interval_seconds": 300,
    "refresh_lead_seconds": 900,
    "rate_limit_cooldown_seconds": 300,
    "rate_limit_max_cooldown_seconds": 3600,
    "github_min_remaining": 0.05
  }
}
```

### 3.6 故障排查

- **`needs_reauth` 状态**：重新运行 `tlmc account login <provider> --name <existing-name>` 覆盖旧凭据即可恢复为 `active` 状态。
- **Z.ai 重置接口警告**：切勿手动调用 `POST /api/v1/coding-plan/reset/status`，该接口会消耗有限的重置次数。

---

## 4. PR 返工服务与 Redis 控制通道

### 4.1 PR 返工服务（`tlmc run pr-rework`）

`pr-rework` 与 `pr-tracker` 一同运行在 supervisord 下。它会检测被拒绝的 PR（通过 `rework.detect` 配置为 `closed`、`changes_requested` 或 `both`），收集 PR 评论、评审意见、行内批注与失败 CI 日志，提取可执行修改原因（优先 AI 摘要并附带启发式回退；无法归因时标记为 `reason_unknown` 等待人工复核），随后沿标准 Prover → 确定性校验 → 独立评审流水线发起新的返工任务。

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
