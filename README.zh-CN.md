# TLMC AutoResolver (`tlmc`)

[English](./README.md)

面向 [The Last Math Competition](https://github.com/RSI-Labs/The-Last-Math-Competition) 的**非官方**自动化证明、确定性校验与独立评审流水线。

> **免责声明**：本项目与 RSI-Labs 无任何隶属、赞助或官方合作关系。
> 仓库默认启用安全保守模式（`dry_run: true`、`submit.mode: "manual"`），除非你显式关闭 `dry_run` 并手动批准，否则系统**绝不会**向上游推送分支或打开 Pull Request。请在提交前人工复核生成的证明与报告，遵守比赛规则及你所接入的各 AI 服务条款。

---

## 核心流水线

每道猜想由独立的任务 Worker 状态机驱动：

1. **Prover（证明者）**：在独立工作区中编写 Lean 4 证明与 LaTeX 报告。
2. **Deterministic Checker（确定性校验，零模型额度消耗）**：扫描禁用关键字（`sorry`、`admit`、`native_decide`、自定义 `axiom`、`unsafe`、`implemented_by`、`extern`、`opaque`）、执行 `lake build`、`#print axioms` 审计、`latexmk -pdf` 编译以及目录与体积检查；任何失败直接打回 Prover 进入下一轮。
3. **Isolated Reviewer（独立评审）**：在全新的评审沙箱中运行，物理剥离 Prover 的会话记忆、`result.json` 与 `tlmc ctx`，且默认强制使用与 Prover 不同的模型提供商（`review.require_distinct_provider: true`）。
4. **READY_TO_SUBMIT（人工审批门禁）**：评审通过后停在待提交状态，等待人工检查后通过 `tlmc submit <task_id>` 放行。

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

你也可以通过 `.env`（参考 `.env.example`）、`TLMC_PG_URL` / `TLMC_REDIS_URL`、分段环境变量（`TLMC_PG_HOST` / `TLMC_REDIS_HOST` 等）或 `SK/sk.json`（`tlmc init --pg-url ... --redis-url ...`）自由配置连接。详见 [运维与多账号管理手册](docs/operations.md)。

### 方式 B：本地 Python 3.12+（快速模式）

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e '.[dev]'

# 生成安全默认配置 config.json、SK/sk.json (0600) 与 var/ 目录
.venv/bin/tlmc init --github-id your-github-id

# 通过环境变量注入数据库连接（优先级高于 SK/sk.json）
export TLMC_PG_URL="postgresql://tlmc:tlmc@127.0.0.1:5432/tlmc"
export TLMC_REDIS_URL="redis://127.0.0.1:6379/0"

.venv/bin/tlmc db upgrade
.venv/bin/tlmc doctor --offline
.venv/bin/tlmc demo
```

---

## 接入真实猜想运行

1. Fork [RSI-Labs/The-Last-Math-Competition](https://github.com/RSI-Labs/The-Last-Math-Competition)，在 `config.json` 中填写 `github_id` 与 `fork_repo`。
2. 在 `SK/sk.json`（权限 `0600`，已被 git 忽略）或环境变量（`TLMC_PG_URL`、`TLMC_REDIS_URL`、`TLMC_GITHUB_TOKEN`、`TLMC_ZAI_OAUTH_TOKEN`、`TLMC_ACCOUNT_MASTER_KEY`）中配置凭据。
3. 安装并登录 `config.json` 中配置的 Agent CLI（`zcode` / `agy` / `codex`），运行 `tlmc doctor` 确认就绪。
4. 同步题库并启动后台服务（容器默认不自动消费额度，需手动创建 `var/autostart` 开启）：
   ```bash
   tlmc sync
   touch var/autostart && docker compose up -d
   ```
5. 任务到达 `READY_TO_SUBMIT` 后，检查 `var/runs/<problem>/<task>/submission/` 中的证明与 `report.pdf`，确认无误后手动批准提交：
   ```bash
   tlmc task show <task_id>
   tlmc submit <task_id>
   ```

---

## 进阶文档

- [运维与多账号管理手册 (English)](docs/operations.md)
- [威胁模型与安全边界 (English)](docs/threat-model.md)
- [架构设计文档 (English)](docs/design/)
- [开发者与 Agent 指南 (English)](AGENTS.md)
