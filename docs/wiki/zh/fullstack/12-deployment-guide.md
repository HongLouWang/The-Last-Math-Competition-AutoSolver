---
title: "多环境部署与运维指南"
outline: deep
---

# 多环境部署与运维指南

<details>
<summary>关联源码文件</summary>

- [`core/compose.yaml`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/compose.yaml)
- [`dashboard-server/deploy/docker/compose.host.yaml`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/deploy/docker/compose.host.yaml)
- [`core/src/tlmc/doctor.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/doctor.py)

</details>

本指南详细介绍了 TLMC AutoSolver 全栈系统的多环境部署方案、运维管理流程以及核心组件的配置规范。系统支持从轻量化本地开发环境到生产级容器化集群的无缝切换，涵盖了核心引擎（Core）、Dashboard 服务端、Web 前端及终端 TUI 客户端的协同工作模式。

## 部署架构概览

TLMC AutoSolver 采用解耦的分层架构，支持多种部署拓扑。核心逻辑由 Python 编写，依赖 PostgreSQL 存储持久化状态，并利用 Redis 进行任务调度、锁管理及控制信号传输。

```mermaid
graph TD
    A["外部 AI 服务商/CLI"] <--> B(TLMC Core Engine)
    B <--> C[(PostgreSQL)]
    B <--> D[(Redis)]
    D <--> E[Dashboard Server]
    E <--> F[Web Frontend]
    E <--> G[Terminal TUI]
    B <--> H["GitHub Fork/Upstream"]
```

Sources: [core/AGENTS.zh-CN.md:41-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L41-L55), [dashboard-server/README.zh-CN.md:70-80](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L70-L80)

## 部署模式

### 1. 本地开发模式 (Python 3.12+)
适用于开发者进行功能调试或轻量化运行。要求本地已安装 Python 3.12 环境、PostgreSQL 实例及 Redis 服务。

```bash
# 初始化环境
python3.12 -m venv .venv
.venv/bin/pip install -e '.[dev]'

# 初始化配置与数据库
.venv/bin/tlmc init
export TLMC_PG_URL="postgresql://tlmc:tlmc@127.0.0.1:5432/tlmc"
export TLMC_REDIS_URL="redis://127.0.0.1:6379/0"
.venv/bin/tlmc db upgrade
```
Sources: [core/README.zh-CN.md:88-103](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L88-L103), [core/AGENTS.zh-CN.md:21-28](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L21-L28)

### 2. Docker 容器化部署
推荐的生产部署方式，通过 Docker Compose 管理全栈组件，内置完整的 Lean 4 与 LaTeX 工具链。

| 组件 | 镜像/基础环境 | 默认端口 | 职责 |
| :--- | :--- | :--- | :--- |
| **Core App** | 自定义镜像 | - | 运行 Worker、Scheduler、Account Manager 等后台进程 |
| **Postgres** | `postgres:16-alpine` | 5432 | 存储四层 AI 路由、加密凭据、题目、任务、轮次、配置/路由修订与系统事件 |
| **Redis** | `redis:7-alpine` | 6379 | 任务队列、分布式锁、控制通道 (RPC) |
| **Frontend** | `nginx:1.27-alpine` | 8012 | 托管 React 静态资源，处理 API 反向代理 |
| **Server** | `django/uvicorn` | 8011 | 提供 REST API 与 MCP 服务 |

Sources: [core/README.zh-CN.md:115-135](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L115-L135), [dashboard-frontend/README.zh-CN.md:15-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L15-L30)

## 运维管理流程

### 进程布局与监控
系统后台进程由 `supervisord` 统一管理（共 7 个常驻守护进程，另加按需派生的任务子进程）：

- **account-manager**: 负责 OAuth 令牌刷新、额度预热、429/1302 冷却恢复及失效凭据隔离。
- **scheduler**: 负责同步上游题库、检查槽位与暂停标志、领取题目并派生独立 Worker。
- **resumer**: 每 60 秒重启崩溃任务、恢复 `PAUSED_QUOTA` / `PAUSED_MANUAL` 任务并重试待提交任务。
- **pr-tracker**: 轮询已提交 PR 状态并在合并或关闭时触发 `hooks.py`。
- **pr-rework**: 检测被拒 PR、汇总可操作反馈并派生返工任务。
- **control**: 处理来自 Dashboard/Terminal/内置 `/mcp` 的 HMAC 签名 Redis 控制通道 RPC 请求。
- **archiver**: 消费 `tlmc:archive:queue` 归档上下文并构建 `agent_steps` 全文检索索引。
- **worker / triage-batch**: 在独立会话中按需派生的单任务状态机（`tlmc worker <task_id>`）与批量评估子进程（`tlmc triage-batch`）。

Sources: [core/AGENTS.zh-CN.md:31-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L31-L55)

### 任务生命周期管理
运维人员可通过 CLI 或 Dashboard 监控任务状态。关键操作流程如下：

```mermaid
sequenceDiagram
    participant Op as 运维人员
    participant CLI as tlmc CLI
    participant Sch as Scheduler
    participant Wk as Worker
    participant DB as PostgreSQL

    Op->>CLI: tlmc sync
    CLI->>DB: 写入新题目
    Op->>CLI: touch var/autostart
    Op->>Sch: 启动调度
    Sch->>Wk: 派发任务 (Task ID)
    Wk->>DB: 更新状态为 READY_TO_SUBMIT
    Op->>CLI: tlmc submit <task_id>
    CLI->>DB: 标记 submit_approved 并调用 Submitter 推送分支/创建 PR (状态 -> SUBMITTED)
```

Sources: [core/README.zh-CN.md:140-160](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L140-L160), [core/AGENTS.zh-CN.md:52-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L52-L60)

## 配置与安全规范

### 环境变量与密钥管理
系统严格区分静态配置（`config.json`）与敏感密钥（`SK/sk.json`）。环境变量的优先级始终高于配置文件。

- **关键变量**:
  - `TLMC_PG_URL`: 数据库连接字符串。
  - `TLMC_REDIS_URL`: Redis 连接字符串。
  - `TLMC_CONTROL_HMAC_KEY`: 控制通道签名密钥。
  - `TLMC_ACCOUNT_MASTER_KEY`: 凭据加密主密钥。

Sources: [core/README.zh-CN.md:105-113](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L105-L113), [dashboard-server/README.zh-CN.md:70-75](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L70-L75)

### 隔离与沙箱
为了确保运行安全，系统提供了多层隔离机制：
- **文件系统隔离**: 任务工作区位于 `var/runs/`，评审沙箱位于 `var/reviews/`。
- **网络隔离**: 可选配置禁止 Agent 访问特定 URL 或本地仓库。
- **确定性门禁**: 在 AI 评审前自动拦截 `sorry`、`admit` 等不合规证明，节省模型额度。

Sources: [core/src/tlmc/workspace.py:100-115](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L100-L115), [core/README.zh-CN.md:37-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L37-L50)

## 客户端接入

### Web Dashboard 与 MCP
Dashboard Server 内置了 **Streamable HTTP MCP 服务器** (`/mcp`)，支持 77 个工具，允许外部 AI 客户端（如 Cursor、Claude Code）直接运维系统。

### Terminal TUI
跨平台终端客户端支持 macOS Keychain、Windows Credential Manager 等原生凭据库，提供与 Web 端 100% 对齐的功能。

Sources: [dashboard-server/README.zh-CN.md:85-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L85-L100), [terminal/README.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L15)

## 总结
TLMC AutoSolver 的运维体系围绕“状态持久化、控制流异步化、安全沙箱化”构建。通过 `tlmc` CLI 与全栈 Dashboard 的配合，运维人员可以高效管理复杂的 AI 证明流水线，并确保凭据安全与成本可控。

---

## 相关章节

- [威胁模型与安全边界](./13-security-threat-model.md)
