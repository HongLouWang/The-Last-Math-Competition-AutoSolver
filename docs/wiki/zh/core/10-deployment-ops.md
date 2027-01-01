---
title: "运维与 CLI 参考"
outline: deep
---

# 运维与 CLI 参考

<details>
<summary>关联源码文件</summary>

- [`src/tlmc/cli.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/cli.py)
- [`src/tlmc/doctor.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/doctor.py)
- [`src/tlmc/proc.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/proc.py)

</details>

本指南详细介绍了 TLMC AutoSolver 的运维体系与命令行界面（CLI）参考。该系统旨在为 [The Last Math Competition](https://github.com/RSI-Labs/The-Last-Math-Competition) 提供自动化的证明、校验与评审流水线。通过 `tlmc` 统一入口，运维人员可以管理从基础设施初始化、账号配置到任务监控的全生命周期。

## 1. 快速开始与环境初始化

TLMC 提供了多种部署方式，包括 Docker 一键部署和本地 Python 环境安装。

### 1.1 初始化流程
系统首次运行前需要通过 `tlmc init` 命令生成必要的配置文件和目录结构。

```bash
# 本地初始化
.venv/bin/tlmc init
# 执行数据库迁移
.venv/bin/tlmc db upgrade
# 环境体检
.venv/bin/tlmc doctor
```

Sources: [src/tlmc/cli.py:278-323](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/cli.py#L278-L323), [README.zh-CN.md:85-103](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L85-L103)

### 1.2 核心配置文件
- **config.json**: 存放静态系统参数，如 `dry_run` 模式、`submit.mode` 等。
- **SK/sk.json**: 存放敏感密钥（权限 `0600`），包括数据库连接串、主密钥等。
- **.env**: 支持通过环境变量注入配置，优先级高于 `SK/sk.json`。

Sources: [README.zh-CN.md:105-113](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L105-L113), [AGENTS.zh-CN.md:15-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L15-L25)

## 2. 进程布局与服务管理

TLMC 采用多进程架构，由 `supervisord` 进行统一管理。

### 2.1 核心服务组件

| 进程名称 | 命令 | 职责描述 |
| :--- | :--- | :--- |
| **account-manager** | `tlmc run account-manager` | `supervisord` 单实例：管理 OAuth 令牌刷新、额度快照预热及 429/1302 冷却隔离。 |
| **scheduler** | `tlmc run scheduler` | `supervisord` 单实例：任务调度核心，同步上游题库并为每个任务派生独立 Worker。 |
| **resumer** | `tlmc run resumer` | `supervisord` 守护进程：每 60 秒恢复崩溃或暂停的任务，重试待提交任务。 |
| **pr-tracker** | `tlmc run pr-tracker` | `supervisord` 守护进程：轮询已提交 PR 的状态，处理合并或关闭后的钩子逻辑。 |
| **pr-rework** | `tlmc run pr-rework` | `supervisord` 守护进程：检测被拒 PR、汇总反馈并派生返工任务。 |
| **control** | `tlmc run control` | `supervisord` 守护进程：处理来自 Dashboard/Terminal/内置 `/mcp` 的签名 Redis RPC 指令。 |
| **archiver** | `tlmc run archiver` | `supervisord` 守护进程：消费 `tlmc:archive:queue` 归档上下文并构建全文检索索引。 |
| **worker** | `tlmc worker <task_id>` | 按需派生的单任务子进程：执行 Prover -> Checker -> Reviewer -> Submit 流程。 |
| **triage** | `tlmc triage-batch` | 按需批处理子进程：评估题目并写入 `problems.triage_score`。 |

Sources: [AGENTS.zh-CN.md:33-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L33-L60)

### 2.2 任务状态机流转
任务在系统中经历从领取到提交的完整生命周期，关键节点包含确定性校验与人工审批。

```mermaid
graph TD
    A[Upstream Mirror] --> B[Scheduler]
    B --> C["Worker: Prover"]
    C --> D{Deterministic Checker}
    D -- 失败 --> C
    D -- 通过 --> E["Worker: Reviewer"]
    E -- 拒绝 --> C
    E -- 接受 --> F[READY_TO_SUBMIT]
    F --> G{Manual Approval}
    G -- tlmc submit --> H[Submitted PR]
```

Sources: [README.zh-CN.md:37-61](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L37-L61), [src/tlmc/checker.py:76-119](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/checker.py#L76-L119)

## 3. CLI 命令参考

`tlmc` 提供了丰富的子命令用于日常运维。

### 3.1 基础管理命令
- `tlmc status`: 查看当前系统运行状态、任务进度及 Worker 负载。
- `tlmc doctor`: 检查 Python 环境、PostgreSQL、Redis、Lean 4 及 LaTeX 工具链的健康状况。
- `tlmc db upgrade`: 执行 Alembic 数据库迁移，同步 schema 变更。
- `tlmc demo`: 运行零账号闭环演示，验证本地工具链。

Sources: [src/tlmc/cli.py:278-323](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/cli.py#L278-L323), [AGENTS.zh-CN.md:62-70](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L62-L70)

### 3.2 账号与路由管理
TLMC 采用 4 层 AI 路由架构（Provider / Account / Profile / Role），支持热更新。

- `tlmc provider add`: 添加 AI 供应商预设。
- `tlmc account login`: 录入推理账号凭据（加密存储）。
- `tlmc github add`: 注册用于同步与提交的 GitHub 账号及 PAT。
- `tlmc role list`: 查看当前角色路由配置。

Sources: [README.zh-CN.md:120-135](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L120-L135), [AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95)

### 3.3 任务控制命令
- `tlmc task show <id>`: 查看特定任务的详细日志、工作区路径及当前状态。
- `tlmc submit <id>`: 批准处于 `READY_TO_SUBMIT` 状态的任务向上游提交。
- `tlmc problem reset <id>`: 重置特定题目，清除关联任务并允许重新尝试。

Sources: [AGENTS.zh-CN.md:62-70](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L62-L70), [README.zh-CN.md:142-150](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L142-L150)

## 4. 数据目录结构

系统运行时数据统一存放于 `var/` 目录下，遵循严格的隔离原则。

| 路径 | 说明 |
| :--- | :--- |
| `var/mirror/` | 上游竞赛仓库与用户 Fork 仓库的本地镜像。 |
| `var/runs/<prob>/<task>/` | 任务工作区，包含 `submission/` 交付物。 |
| `var/reviews/<task>/round-<n>/` | 独立评审沙箱，物理剥离 Prover 记忆。 |
| `var/accounts/` | 账号沙箱，存放 CLI 登录态及 Home 目录。 |
| `var/logs/` | 各后台进程的运行日志。 |

Sources: [AGENTS.zh-CN.md:72-88](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L72-L88), [src/tlmc/workspace.py:75-124](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L75-L124)

## 5. 确定性校验 (Deterministic Checker)

在 AI 评审之前，系统会执行确定性校验以节省 Token 消耗。

### 5.1 校验项清单
1. **禁用词扫描**: 检查 Lean 代码中是否包含 `sorry`, `admit`, `axiom`, `unsafe` 等。
2. **编译检查**: 执行 `lake build` 确保证明可编译。
3. **公理检查**: 运行 `#print axioms`，仅允许 `propext`, `Classical.choice`, `Quot.sound`。
4. **报告编译 (`latex`)**: 确保 `report.tex` 可通过 `latexmk -pdf` 成功生成 `report.pdf`（作者署名与正文语义由后续 AI Reviewer 审核）。
5. **布局与体积校验 (`layout`)**: 校验必需文件齐全且单文件 `<= 20 MB`、总大小 `<= 60 MB`。
6. **辅助脚本校验 (`scripts`)**: 若 `submission/scripts/verify` 可执行则运行并校验返回码为 `0`。

Sources: [src/tlmc/checker.py:76-119](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/checker.py#L76-L119), [templates/AGENTS.review.md:1-28](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L1-L28)

### 5.2 校验逻辑流
```mermaid
sequenceDiagram
    participant W as Worker
    participant C as Checker
    participant L as Lean Toolchain
    participant T as LaTeX Toolchain

    W->>+C: run_checks(workspace)
    C->>C: scan_forbidden(lean_dir)
    C->>+L: lake build
    L-->>C: returncode
    deactivate C
    C->>+L: #print axioms
    L-->>C: axiom_list
    C->>+T: latexmk -pdf
    T-->>C: pdf_status
    C-->>W: CheckResult(pass/fail)
```

Sources: [src/tlmc/checker.py:76-119](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/checker.py#L76-L119), [src/tlmc/lean_template.py:1-64](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/lean_template.py#L1-L64)

## 6. 运维总结

TLMC 通过高度模块化的 CLI 和严格的沙箱机制，实现了 AI 证明流水线的可控运维。运维人员应重点关注 `tlmc doctor` 的输出，并确保 `var/autostart` 文件存在以启用后台守护进程。所有的凭据管理均应通过 `tlmc account` 系列命令完成，严禁手动修改数据库中的加密字段。

Sources: [README.zh-CN.md:152-155](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L152-L155), [AGENTS.zh-CN.md:15-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L15-L25)

---

## 相关章节

- [快速上手指南](./02-quick-start.md)
