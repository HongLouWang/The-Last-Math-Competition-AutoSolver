---
title: "统一 4 层 AI 路由与 6 项计费模型"
outline: deep
---

# 统一 4 层 AI 路由与 6 项计费模型

<details>
<summary>关联源码文件</summary>

- [`core/src/tlmc/routing/repo.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/routing/repo.py)
- [`core/src/tlmc/accounts/selector.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/accounts/selector.py)
- [`core/src/tlmc/stats.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/stats.py)

</details>

TLMC AutoSolver 实现了一套高度解耦的统一 AI 路由架构，旨在解决多供应商、多账号、多模型以及复杂计费场景下的推理资源调度问题。该系统将 AI 基础设施与具体的 Agent 逻辑剥离，通过 PostgreSQL 持久化配置并利用 Redis 实现毫秒级的热更新。

该架构的核心目标是提供透明的成本监控、自动化的账号负载均衡与故障转移（Failover），以及针对不同任务角色（如证明、评审、分诊）的差异化路由策略。

## 1. 4 层 AI 路由架构

系统将 AI 推理资源的访问抽象为四个逻辑层级，每一层都承担特定的配置与调度职责。这种设计允许开发者在不修改代码的情况下，动态调整推理资源的分配。

### 1.1 路由层级定义

| 层级 | 组件名称 | 核心职责 |
| :--- | :--- | :--- |
| **L1** | **供应商 (Providers)** | 定义 API 协议（OpenAI, Anthropic, Gemini 等）、基地址、自定义请求头及模型目录。 |
| **L2** | **推理账号 (Accounts)** | 存储加密凭据（API Key, OAuth Token）、设置配额保护线、美元预算上限及连通性监控。 |
| **L3** | **Agent 配置档 (Profiles)** | 将 CodingAgent 执行器、供应商、模型及推理参数（如 Thinking Effort）封装为可复用的预设。 |
| **L4** | **角色路由 (Role Routes)** | 为特定任务角色（Prover, Reviewer, Triage）定义有序的主备 Profile 链。 |

Sources: [core/AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95), [dashboard-frontend/README.zh-CN.md:58-61](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L58-L61)

### 1.2 路由选择流程

当 Worker 启动任务时，会根据任务角色请求 `AccountPool` 进行调度。系统会沿着角色路由链向下探测，直到找到满足配额且健康的账号。

```mermaid
graph TD
    Start[任务启动] --> Role["确定角色: Prover/Reviewer/Triage"]
    Role --> RouteChain[查询角色路由链]
    RouteChain --> Profile[选择当前优先级最高的 Profile]
    Profile --> AccountPool[进入账号池负载均衡]
    AccountPool --> CheckQuota{检查配额与健康度}
    CheckQuota -- 耗尽/故障 --> NextProfile[切换至备用 Profile]
    NextProfile --> Profile
    CheckQuota -- 正常 --> Bind[执行软会话亲和绑定]
    Bind --> Execute[调用 AI 接口执行]
```
Sources: [core/AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95), [dashboard-frontend/src/i18n/messages/zh.ts:951-958](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L951-L958)

## 2. 6 项精细化计费模型

为了精确统计 AI 成本，TLMC 引入了 6 项计费维度。这不仅涵盖了基础的输入输出，还专门针对现代大模型（如 DeepSeek, Claude, Gemini）的缓存机制进行了适配。

### 2.1 计费维度说明

系统支持为每个模型独立配置以下 6 项费率（单位：美元 / 1M Tokens）：

| 计费项 | 描述 | 适用场景 |
| :--- | :--- | :--- |
| **Input** | 标准输入 Token 费率 | 基础 Prompt 消耗 |
| **Output** | 标准输出 Token 费率 | 模型生成内容消耗 |
| **Cache Hit** | 缓存命中费率 | 重复上下文的低成本读取 |
| **Cache Miss** | 缓存未命中费率 | 首次加载上下文的成本 |
| **Cache Write 30m** | 30 分钟生命周期缓存写入 | 短期任务上下文持久化 |
| **Cache Write 12h** | 12 小时生命周期缓存写入 | 跨任务/长会话上下文持久化 |

Sources: [core/AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95), [dashboard-frontend/src/i18n/messages/zh.ts:963-966](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L963-L966), [terminal/src/tlmc_terminal/i18n/zh.py:220-225](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L220-L225)

### 2.2 成本统计与监控

系统通过 `tlmc stats` 命令和 Dashboard 实时展示费用明细。统计数据包括：
- 每个任务（Task）的估算美元花费 (`cost_usd`)。
- 账号维度的日/周预算消耗进度。
- 缓存写入与命中的比例，用于评估 Prompt 优化效果。

Sources: [core/AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95), [dashboard-frontend/src/i18n/messages/zh.ts:967-968](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L967-L968), [terminal/src/tlmc_terminal/i18n/zh.py:608-610](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L608-L610)

## 3. 账号管理与安全

推理账号的凭据安全与配额保护是系统的核心关注点。

### 3.1 凭据加密与存储
- **加密算法**：所有 API Key 和 Token 均采用 AES-256-GCM 加密存储。
- **主密钥**：加密密钥存储在 `SK/sk.json` 或环境变量 `TLMC_ACCOUNT_MASTER_KEY` 中，环境变量优先级更高。
- **导入机制**：支持通过 `tlmc account import-ambient` 一键导入宿主环境已有的 CLI 登录态。

Sources: [core/README.zh-CN.md:102-108](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L102-L108), [core/AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95)

### 3.2 配额与预算控制
系统实现了多维度的熔断机制：
- **订阅制保护**：针对官方订阅账号（如 `zai_sub`, `claude_sub`），设置 5 小时和每周配额保护线。
- **按量计费预算**：针对 API 供应商，执行基于 `SUM(agent_runs.cost_usd)` 的美元预算上限。
- **冷却机制**：当账号触发 429 或 1302 限流时，按指数退避在 PostgreSQL `tlmc.accounts` 中标记 `status = 'cooldown'` 与 `cooldown_until`，到期后由 `account-manager` 自动恢复为 `active`。

Sources: [core/AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95), [core/AGENTS.md:33-35](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L33-L35), [dashboard-frontend/src/i18n/messages/zh.ts:935-937](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L935-L937)

## 4. 角色路由与独立性策略

为了保证证明质量，系统在路由层强制执行“独立评审”逻辑。

### 4.1 角色定义
- **Triage**：低成本批量评估猜想。
- **Prover**：执行 Lean 4 证明编写与 LaTeX 报告生成。
- **Reviewer**：对 Prover 的产物进行独立审计。
- **Rework**：针对被拒 PR 的修复任务。

Sources: [core/AGENTS.zh-CN.md:90-95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L90-L95), [core/AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95)

### 4.2 评审独立性 (Review Independence)
系统支持通过配置强制 Reviewer 使用与 Prover 不同的资源，以避免模型偏见：
- `distinct_provider`：强制使用不同的 AI 供应商。
- `distinct_model`：强制使用不同的模型。
- `none`：不限制。

Sources: [core/README.zh-CN.md:43-45](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L43-L45), [dashboard-frontend/src/i18n/messages/zh.ts:928-930](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L928-L930)

## 5. 总结

TLMC 的统一 AI 路由与计费系统通过 4 层抽象和 6 维计费，实现了推理资源的高度可控性。它不仅能有效降低大规模自动化证明的成本，还通过严格的账号调度与独立性过滤，确保了自动化流水线的健壮性与证明结果的可靠性。开发者可以通过 Dashboard 或 Terminal TUI 实时调整路由拓扑，实现毫秒级的策略下发。

Sources: [core/README.zh-CN.md:149-155](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L149-L155), [dashboard-frontend/README.zh-CN.md:66-70](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L66-L70)

---

## 相关章节

- [数据库 Schema 与持久化模型](./07-db-schema-models.md)
