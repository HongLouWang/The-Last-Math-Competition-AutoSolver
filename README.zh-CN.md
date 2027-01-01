# TLMC AutoSolver (`tlmc`)

[English](./README.md) | [在线架构百科 Wiki (GitHub Pages)](https://honglouwang.github.io/The-Last-Math-Competition-AutoSolver/zh/) | [仓库内 Wiki (`docs/wiki/`)](./docs/wiki/zh/index.md)

面向 [The Last Math Competition](https://github.com/RSI-Labs/The-Last-Math-Competition) 的**非官方**自动化证明、确定性校验与独立评审流水线。

> **免责声明**：本项目与 RSI-Labs 无任何隶属、赞助或官方合作关系。
> 仓库默认启用安全保守模式（`dry_run: true`、`submit.mode: "manual"`），除非你显式关闭 `dry_run` 并手动批准，否则系统**绝不会**向上游推送分支或打开 Pull Request。请在提交前人工复核生成的证明与报告，遵守比赛规则及你所接入的各 AI 服务条款。

---

## 核心架构

每道猜想由独立的任务 Worker 状态机驱动：

```
Upstream Mirror ──▶ Scheduler ──▶ Worker (按任务隔离)
                                    │
                                    ▼
                        1. Prover (Lean 4 + LaTeX)
                                    │
                                    ▼
                        2. Deterministic Checker
                           (禁用词扫描、`lake build`、
                            `#print axioms`、`latexmk`、目录检查)
                                    │
                       ┌────────────┴────────────┐
                     fail                       pass
                       │                         │
                       ▼                         ▼
                   进入下一轮          3. Isolated Reviewer
                 (附带失败反馈)       (全新沙箱，无 Prover 记忆，
                       ▲               默认跨模型提供商)
                       │                         │
                       └──── reject ─────────────┤
                                               accept
                                                 │
                                                 ▼
                                      4. READY_TO_SUBMIT
                                    (手动 `tlmc submit` 审批门禁)
```

关键设计决策：
- **AI 评审前的确定性门禁**：本地直接拦截 `sorry`、`admit`、`native_decide`、自定义 `axiom`、`unsafe`、`implemented_by`、`extern`、`opaque`、构建失败、额外公理或 LaTeX 编译错误，不消耗评审模型额度。
- **独立评审沙箱**：`var/reviews/<task>/round-<n>/` 物理剥离 Prover 记忆、会话记录、`result.json` 与 `tlmc ctx`，且默认强制使用与 Prover 不同的模型提供商（`review.independence: "distinct_provider"`）。
- **崩溃可恢复状态机**：持久化状态存放在 PostgreSQL（通过 Alembic 管理 `tlmc` schema）；心跳、锁、构建信号量与账号租约存放在 Redis。

---

## 5 分钟零账号快速体验

无需任何付费 AI 账号、GitHub Token 或 Mathlib 大文件下载，即可完整体验两轮状态机闭环（第 1 轮因 `sorry` 被确定性校验拦截打回 → 第 2 轮修复、通过校验并经独立评审进入 `READY_TO_SUBMIT`）。

### 方式 A：一键 Docker 部署（推荐，内置真实 Lean 4 + LaTeX 工具链）

```bash
# 1. 一键初始化 .env / config.json / SK/sk.json、启动数据库、执行迁移并运行真实工具链演示
./scripts/deploy.sh --demo

# 或使用 Docker Compose 分步执行：
docker compose up -d postgres redis
docker compose run --rm app tlmc db upgrade
docker compose run --rm app tlmc doctor --offline --require-toolchain
docker compose run --rm app tlmc demo --real-toolchain
```

如需将 **PostgreSQL 与 Redis 拆分作为独立 Docker 服务部署**，或让 TLMC **接入外部/自定义 PostgreSQL 与 Redis 连接**：

```bash
# 仅独立部署 PostgreSQL + Redis 容器（docker/infra/compose.yaml）
./scripts/deploy.sh --infra-only

# 仅部署 app 容器，并连接到自定义 PostgreSQL 与 Redis
./scripts/deploy.sh --external-db \
  --pg-url "postgresql://tlmc:CHANGE_ME@127.0.0.1:5432/tlmc" \
  --redis-url "redis://:CHANGE_ME@127.0.0.1:6379/0"
```

你也可以通过 `.env`（参考 `.env.example`）、`TLMC_PG_URL` / `TLMC_REDIS_URL`、分段环境变量（`TLMC_PG_HOST` / `TLMC_REDIS_HOST` 等）或 `SK/sk.json`（`tlmc init --pg-url ... --redis-url ...`）自由配置连接。详见 [运维与多账号管理手册](docs/operations.zh-CN.md)。

### 方式 B：本地 Python 3.12+（快速模式）

需要 Python 3.12+、可访问的 PostgreSQL 实例以及 Redis：

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e '.[dev]'

# 生成安全默认配置 config.json、SK/sk.json (0600) 与 var/ 目录
.venv/bin/tlmc init

# 修改 SK/sk.json 或通过环境变量注入数据库连接（优先级高于 SK/sk.json）
export TLMC_PG_URL="postgresql://tlmc:tlmc@127.0.0.1:5432/tlmc"
export TLMC_REDIS_URL="redis://127.0.0.1:6379/0"

.venv/bin/tlmc db upgrade
.venv/bin/tlmc doctor --offline
.venv/bin/tlmc demo
```

---

## 接入真实猜想运行

1. 在 GitHub 上 Fork [RSI-Labs/The-Last-Math-Competition](https://github.com/RSI-Labs/The-Last-Math-Competition)。
2. 在 `SK/sk.json`（权限 `0600`，已被 git 忽略）或环境变量（`TLMC_PG_URL`、`TLMC_REDIS_URL`、`TLMC_ACCOUNT_MASTER_KEY`、`TLMC_CONTROL_HMAC_KEY`）中配置基础设施连接与主密钥。环境变量优先级始终高于 `SK/sk.json`。
3. 执行数据库迁移（同时幂等灌入 5 个内置订阅 Provider、默认模型目录、默认 Profile 与角色路由）：
   ```bash
   tlmc db upgrade
   ```
4. 安装需要使用的 Agent CLI（`zcode`、`opencode`、`mcode`、`agy`、`claudecode` 和/或 `codex`），并将推理账号与 GitHub 提交账号录入 PostgreSQL（凭据使用 AES-256-GCM 加密存储）：
   ```bash
   # 导入当前宿主环境已有的 CLI 登录态与 SK/sk.json 令牌，或直接登录/录入账号：
   tlmc account import-ambient
   tlmc account login zai_sub --name zai-1
   tlmc account login agy --name agy-1

   # 可选：添加按量计费 API 供应商（如 deepseek、openrouter、openai、anthropic、gemini）
   tlmc provider add --preset deepseek
   printf '%s\n' "$DEEPSEEK_API_KEY" | tlmc account add ds-1 --provider deepseek --api-key-stdin

   # 注册用于上游同步与 PR 提交的 GitHub 账号：
   printf '%s\n' "$GITHUB_PAT" | tlmc github add gh-main \
     --github-id <your-github-id> --fork <your-github-id>/The-Last-Math-Competition \
     --sync --submit --token-stdin

   # 查看角色路由并体检环境：
   tlmc role list
   tlmc doctor
   ```
5. 同步上游猜想并查看状态：
   ```bash
   tlmc sync
   tlmc status
   tlmc stats   # 问题结论与 AI 用量统计
   ```
6. 启动后台服务（安全锁机制：除非 `var/autostart` 文件存在，否则后台守护进程不会自动启动）：
   ```bash
   touch var/autostart
   docker compose up -d
   ```
7. 任务到达 `READY_TO_SUBMIT` 后，检查 `var/runs/<problem>/<task>/submission/` 中的 Lean 证明与 `report.pdf`，确认无误后手动批准提交：
   ```bash
   tlmc task show <task_id>
   tlmc submit <task_id>
   ```

---

## 伴生客户端（可选子模块）

使用 `git submodule update --init --recursive` 初始化可选的监控与控制客户端：

- **[Dashboard Server](The-Last-Math-Competition-AutoSolver-Dashboard-Server/README.zh-CN.md)** — 基于 Django + Uvicorn (ASGI) 的 API 服务端，通过签名 Redis Streams 控制通道（`tlmc:ctl:*`）与 AutoSolver 通信，并在 `/mcp` 内置无状态 Streamable HTTP MCP 服务器（77 个 1:1 工具 + `tlmc://*` 资源）。
- **[Dashboard Frontend](The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/README.zh-CN.md)** — 基于 React + TypeScript + Vite 的 Web 前端，内置中英双语（`en`/`zh`）、深浅主题与零外部 CDN 自托管静态资源。
- **[Terminal TUI](The-Last-Math-Competition-AutoSolver-Terminal/README.zh-CN.md)** — 跨平台 Python Rich + Textual 终端客户端，与 Web Dashboard 功能完全对齐，支持系统原生凭据库与独立可执行文件。

---

## 进阶文档

- **[项目全栈架构百科 Wiki (DeepWiki)](https://honglouwang.github.io/The-Last-Math-Competition-AutoSolver/zh/)**（[English](https://honglouwang.github.io/The-Last-Math-Competition-AutoSolver/) | [仓库内 Markdown 版](docs/wiki/zh/index.md)）— 含交互式 Mermaid 架构图与源码精准跳转，覆盖全栈统一视图、核心引擎（`tlmc`）、Dashboard 服务端（`/mcp`）、Web 前端与 Terminal TUI。
- [运维与统一 AI 路由手册](docs/operations.zh-CN.md)（[English](docs/operations.md)）— Docker 部署拓扑、supervisord 控制、环境变量、4 层 AI 路由（`provider`/`account`/`profile`/`role`）、6 项模型计费、GitHub 凭证池、PR 返工与 Redis 控制通道。
- [威胁模型与安全边界](docs/threat-model.zh-CN.md)（[English](docs/threat-model.md)）— 提示词注入防线、沙箱隔离与提交门禁。
- [架构设计文档索引](docs/design/README.zh-CN.md)（[English](docs/design/README.md)）— 核心流水线、统一 4 层 AI 路由与 6 项计费规范、PR 返工与 Dashboard v2 设计文档。
- [开发者与 Agent 指南](AGENTS.zh-CN.md)（[English](AGENTS.md)）— 仓库约定、进程布局、数据库表结构与测试命令。

---

## 本地开发与测试

```bash
.venv/bin/pytest                                                   # 单元测试（无需 Postgres / 网络）
TLMC_TEST_PG_URL=postgresql://... .venv/bin/pytest -m integration  # 集成测试
.venv/bin/ruff check src tests                                     # 代码检查
```

---

## 开源协议

本项目基于 [GNU General Public License v3.0 (GPL-3.0)](./LICENSE) 协议开源。
