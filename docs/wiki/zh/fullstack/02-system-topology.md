---
title: "全栈系统拓扑架构"
outline: deep
---

# 全栈系统拓扑架构

<details>
<summary>关联源码文件</summary>

- [`core/src/tlmc/services/loop.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/services/loop.py)
- [`core/src/tlmc/wiring.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/wiring.py)
- [`dashboard-server/config/asgi.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/config/asgi.py)

</details>

TLMC AutoSolver 是一个复杂的全栈自动化系统，旨在为 [The Last Math Competition](https://github.com/RSI-Labs/The-Last-Math-Competition) 提供非官方的自动化证明、校验与评审流水线。其全栈架构由核心引擎（Core）、后端控制面（Dashboard Server）、Web 前端（Dashboard Frontend）以及终端客户端（Terminal TUI）四个主要部分组成，通过 PostgreSQL 存储持久化状态，并利用 Redis 进行异步通信与任务协调。

Sources: [README.md:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L1-L20), [core/README.zh-CN.md:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L1-L20)

## 1. 核心组件概览

系统采用多仓库协作模式，各组件职责明确：

| 组件名称 | 技术栈 | 主要职责 |
| :--- | :--- | :--- |
| **Core Engine (`tlmc`)** | Python 3.12, Lean 4, LaTeX | 负责证明生成、确定性校验（`lake build` 等）、AI 独立评审及任务状态机驱动。 |
| **Dashboard Server** | Django, Uvicorn (ASGI) | 提供 REST API 接口，通过签名 Redis Streams 与 Core 通信，内置 MCP 服务器。 |
| **Dashboard Frontend** | React, TypeScript, Vite | 提供 Web 监控视图、AI 路由配置、任务管理及 PDF 报告预览。 |
| **Terminal TUI** | Rich, Textual | 跨平台终端客户端，提供与 Web 端 100% 功能对齐的交互体验。 |

Sources: [README.md:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L1-L20), [core/AGENTS.zh-CN.md:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L1-L20), [dashboard-frontend/README.zh-CN.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L1-L15)

## 2. 系统拓扑结构

系统的整体拓扑结构以数据中心为核心，通过 Redis 消息总线连接计算节点（Worker）与控制节点（Dashboard）。

```mermaid
graph TD
    subgraph Client_Layer [客户端层]
        Web[Web Dashboard]
        TUI[Terminal TUI]
        MCP[MCP Clients]
    end

    subgraph Control_Plane [控制面]
        DS[Dashboard Server]
        RPC[Redis Streams RPC]
    end

    subgraph Data_Layer [数据层]
        PG[(PostgreSQL)]
        RD[(Redis)]
    end

    subgraph Execution_Layer [执行层 - Core]
        SCH[Scheduler]
        WK[Worker State Machine]
        AM[Account Manager]
        RES[Resumer]
        PR["PR Tracker / Rework"]
        CTL[Control RPC Server]
        ARC[Archiver]
    end

    Web --> DS
    TUI --> DS
    MCP --> DS
    DS -- HMAC-SHA256 Sign --> RPC
    RPC <--> RD
    RD <--> CTL
    CTL <--> PG
    SCH <--> RD
    WK <--> RD
    WK <--> PG
    SCH <--> PG
    AM <--> RD
    RES <--> PG
    ARC <--> RD
    ARC <--> PG
    PR <--> PG
```

Sources: [README.md:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L1-L20), [core/AGENTS.zh-CN.md:25-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L25-L45), [dashboard-server/README.zh-CN.md:70-85](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L70-L85)

## 3. 核心执行流与状态机

每个猜想任务由独立的 Worker 状态机驱动，经历了从上游镜像同步到最终提交的完整生命周期。

### 3.1 任务处理流水线

```mermaid
graph TD
    Start(Upstream Mirror) --> Triage[Triage 评估]
    Triage --> Prover["Prover: Lean 4 + LaTeX"]
    Prover --> Checker{确定性校验}
    Checker -- 失败 --> Prover
    Checker -- 通过 --> Reviewer[独立 AI Reviewer]
    Reviewer -- 驳回 --> Prover
    Reviewer -- 通过 --> Ready[READY_TO_SUBMIT]
    Ready --> Manual{手动审批}
    Manual -- 批准 --> Submit[GitHub PR 提交]
```

Sources: [core/README.zh-CN.md:37-113](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L37-L113), [core/AGENTS.zh-CN.md:85-95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L85-L95)

### 3.2 确定性门禁机制
在消耗高昂的 AI 评审额度前，系统会执行本地确定性校验，拦截包括 `sorry`、`admit`、构建失败或 LaTeX 编译错误在内的无效产物。

Sources: [core/README.zh-CN.md:115-125](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L115-L125)

## 4. 统一 AI 路由与账号管理

系统设计了 4 层 AI 路由架构，将 AI 供应商、账号、配置档与角色逻辑解耦，存储于 PostgreSQL 中并支持毫秒级热更新。

| 路由层级 | 描述 |
| :--- | :--- |
| **Providers** | 5 个内置订阅源（如 `zai_sub`）及自定义 API 供应商，支持 6 项计费单价。 |
| **Accounts** | 加密存储的推理账号池，支持配额保护线（5h/weekly）与美元预算上限。 |
| **Profiles** | 执行预设，绑定特定的 `coding_agent`、模型及推理强度（Thinking Effort）。 |
| **Role Routing** | 为 `triage`、`prover`、`reviewer` 等角色配置有序的主备 Profile 链。 |

Sources: [core/AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95), [dashboard-frontend/README.zh-CN.md:55-75](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L55-L75)

## 5. 通信与安全协议

### 5.1 Redis Streams RPC
Dashboard Server 与 Core 引擎之间不直接进行数据库写入，而是通过 `tlmc:ctl:*` 频道进行通信。所有请求均经过 HMAC-SHA256 签名，确保指令来源可靠。

Sources: [dashboard-server/README.zh-CN.md:70-80](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L70-L80), [core/AGENTS.zh-CN.md:25-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L25-L45)

### 5.2 凭据存储安全
- **数据库加密**：所有 API Key 和 Token 使用 AES-256-GCM 加密存储于 PostgreSQL。
- **本地存储**：Terminal 客户端利用系统原生凭据库（如 macOS Keychain, Windows Credential Manager）存储访问令牌。
- **沙箱隔离**：任务执行与评审均在物理隔离的目录（`var/runs/` 与 `var/reviews/`）中进行。

Sources: [core/AGENTS.zh-CN.md:55-75](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L55-L75), [terminal/README.zh-CN.md:10-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L10-L20)

## 6. 总结

TLMC AutoSolver 的全栈架构通过高度解耦的组件设计，实现了从数学证明生成到 GitHub 提交的全自动化。其核心优势在于基于 Redis 的异步控制流、严密的确定性校验门禁以及灵活的 4 层 AI 路由系统，确保了系统在处理复杂证明任务时的稳定性与安全性。

Sources: [README.md:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L1-L20), [core/README.zh-CN.md:115-130](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L115-L130)

---

## 相关章节

- [基于 Redis Streams 的签名 RPC 通信](./08-redis-rpc-streams.md)
