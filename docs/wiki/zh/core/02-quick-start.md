---
title: "快速上手指南"
outline: deep
---

# 快速上手指南

<details>
<summary>关联源码文件</summary>

- [`config.example.json`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/config.example.json)
- [`src/tlmc/demo.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py)

</details>

本指南旨在帮助开发者和运维人员快速部署并运行 TLMC AutoSolver (`tlmc`)。TLMC 是一个面向 [The Last Math Competition](https://github.com/RSI-Labs/The-Last-Math-Competition) 的非官方自动化证明流水线，集成了 Prover（证明者）、确定性校验器和独立评审机制。

TLMC 核心架构由任务 Worker 状态机驱动，支持从上游同步猜想、自动化生成 Lean 4 证明与 LaTeX 报告，并通过多层路由管理 AI 账号额度。

Sources: [README.zh-CN.md:1-27](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L1-L27), [AGENTS.zh-CN.md:1-10](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L1-L10)

## 环境准备

在开始之前，请确保您的系统满足以下基础要求：
*   **Python**: 3.12+
*   **数据库**: PostgreSQL (需安装 Alembic 插件支持)
*   **缓存**: Redis
*   **工具链** (可选，用于真实校验): Lean 4, LaTeX (latexmk)

Sources: [README.zh-CN.md:86-90](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L86-L90), [AGENTS.zh-CN.md:32-38](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L32-L38)

## 快速体验 (5 分钟演示模式)

TLMC 提供了一个“零账号”演示模式，无需配置任何 AI 密钥或 GitHub Token 即可体验完整的证明流水线闭环。

### 方式 A：Docker 部署（推荐）
Docker 镜像内置了完整的 Lean 4 和 LaTeX 环境。

```bash
# 一键初始化配置、启动数据库并运行演示
./scripts/deploy.sh --demo
```

Sources: [README.zh-CN.md:118-125](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L118-L125)

### 方式 B：本地 Python 环境
如果您希望在本地直接运行：

```bash
# 1. 安装依赖
python3.12 -m venv .venv
.venv/bin/pip install -e '.[dev]'

# 2. 初始化配置 (生成 config.json, SK/sk.json)
.venv/bin/tlmc init

# 3. 注入数据库连接环境变量
export TLMC_PG_URL="postgresql://tlmc:tlmc@127.0.0.1:5432/tlmc"
export TLMC_REDIS_URL="redis://127.0.0.1:6379/0"

# 4. 执行迁移与演示
.venv/bin/tlmc db upgrade
.venv/bin/tlmc doctor --offline
.venv/bin/tlmc demo
```

Sources: [README.zh-CN.md:149-163](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L149-L163), [src/tlmc/cli.py:311-323](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/cli.py#L311-L323)

## 核心工作流架构

TLMC 的核心逻辑是一个隔离的状态机，每个猜想任务都会经历从证明到评审的严格流程。

```mermaid
graph TD
    A[Upstream Sync] --> B[Scheduler]
    B --> C[Worker Task]
    C --> D[1. Prover]
    D --> E[2. Deterministic Checker]
    E --> F{"Check Passed?"}
    F -- No --> D
    F -- Yes --> G[3. Independent Reviewer]
    G --> H{"Review Approved?"}
    H -- No --> D
    H -- Yes --> I[4. READY_TO_SUBMIT]
    I --> J[Manual tlmc submit]
```

Sources: [README.zh-CN.md:37-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L37-L60), [AGENTS.zh-CN.md:45-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L45-L60)

## 接入真实猜想运行步骤

要运行真实的比赛猜想，请遵循以下步骤：

### 1. 基础设施配置
在 `SK/sk.json`（JSON 键名为 `pg_url`、`redis_url`、`account_master_key`、`control_hmac_key`）或同名 `TLMC_*` 环境变量中配置主密钥和数据库连接；环境变量优先级高于 `SK/sk.json`：
*   `TLMC_PG_URL` (`pg_url`): PostgreSQL 连接字符串
*   `TLMC_REDIS_URL` (`redis_url`): Redis 连接字符串
*   `TLMC_ACCOUNT_MASTER_KEY` (`account_master_key`): 用于 AES-256-GCM 加密凭据的主密钥

Sources: [README.zh-CN.md:168-175](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L168-L175), [AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95)

### 2. 账号与供应商录入
TLMC 使用统一的 4 层 AI 路由系统。您需要导入推理账号和 GitHub 提交账号。

| 命令 | 说明 |
| :--- | :--- |
| `tlmc account import-ambient` | 导入当前环境已有的 CLI 登录态 |
| `tlmc provider add --preset deepseek` | 添加按量计费供应商 |
| `tlmc github add gh-main ...` | 注册用于同步与提交的 GitHub 账号 |

Sources: [README.zh-CN.md:181-182](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L181-L182), [AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95)

### 3. 启动后台服务
TLMC 包含多个后台进程，通常由 `supervisord` 管理。

```mermaid
sequenceDiagram
    participant S as Scheduler
    participant W as Worker
    participant R as Resumer
    participant DB as PostgreSQL
    participant RD as Redis

    S->>RD: 检查任务槽位与额度
    S->>DB: 领取待处理猜想
    S->>W: 启动独立 Worker 进程
    W->>DB: 初始化工作区并更新状态 (QUEUED -> PROVING)
    loop 状态机循环
        W->>W: 执行 Prover/Checker/Reviewer
    end
    R->>DB: 轮询崩溃的任务
    R->>W: 重启任务 (如果需要)
```

Sources: [AGENTS.zh-CN.md:45-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L45-L60), [README.md:139-150](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L139-L150)

## 开发者常用命令参考

在开发或运维过程中，以下 CLI 命令最为常用：

| 命令分类 | 常用命令 |
| :--- | :--- |
| **系统检查** | `tlmc doctor`, `tlmc status`, `tlmc quota` |
| **任务控制** | `tlmc task show <id>`, `tlmc task start <id>`, `tlmc submit <id>` |
| **数据管理** | `tlmc sync`, `tlmc db upgrade`, `tlmc problem reset <id>` |
| **统计分析** | `tlmc stats --range 24h`, `tlmc ctx search "keyword"` |

Sources: [AGENTS.zh-CN.md:62-75](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L62-L75), [src/tlmc/cli.py:289-310](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/cli.py#L289-L310)

## 数据目录结构

TLMC 在运行过程中会生成特定的目录结构来隔离不同阶段的数据。

| 路径 | 用途 |
| :--- | :--- |
| `var/mirror/` | 竞赛仓库与 Fork 仓库的本地镜像 |
| `var/runs/<prob>/<task>/` | **任务工作区**：包含 Prover 的代码、日志和 `result.json` |
| `var/reviews/<task>/round-<n>/` | **评审沙箱**：物理隔离 Prover 记忆，仅包含待审文件 |
| `var/archive/` | 归档的 Agent 上下文与全文索引 |

Sources: [AGENTS.zh-CN.md:80-95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L80-L95), [src/tlmc/workspace.py:95-110](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L95-L110)

## 总结

TLMC AutoSolver 通过严格的确定性校验（如禁止使用 `sorry`、`axiom` 等关键字）和独立评审机制，确保生成的证明符合比赛规则。开发者应优先使用 `tlmc demo` 熟悉流程，并在生产环境部署时通过 `tlmc doctor` 确保工具链完整性。

Sources: [README.zh-CN.md:65-75](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L65-L75), [templates/AGENTS.task.md:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.task.md#L1-L20)

---

## 相关章节

- [运维与 CLI 参考](./10-deployment-ops.md)
