---
title: "账号池与配额管理"
outline: deep
---

# 账号池与配额管理

<details>
<summary>关联源码文件</summary>

- [`src/tlmc/accounts/pool.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/accounts/pool.py)
- [`src/tlmc/services/account_manager.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/services/account_manager.py)
- [`src/tlmc/quota/gate.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/quota/gate.py)

</details>

TLMC AutoSolver 实现了一套复杂的统一 4 层 AI 路由与账号管理系统。该系统旨在解决多供应商（Provider）、多账号（Account）环境下的配额限制、自动故障转移以及计费统计问题。通过将凭据加密存储于 PostgreSQL 并利用 Redis 进行毫秒级的状态协调，系统能够确保在账号达到速率限制（429）或配额耗尽时，任务能够无缝切换至备用资源。

Sources: [AGENTS.zh-CN.md:89-94](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L89-L94), [src/tlmc/accounts/pool.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/accounts/pool.py)

## 核心架构与路由层次

系统采用四层逻辑结构来管理 AI 资源的访问，这种设计剥离了硬编码的 API 密钥，实现了动态热更新。

### 4 层路由模型
1.  **供应商 (Provider)**：定义 API 类型（如 OpenAI, Anthropic, Gemini）和模型目录。
2.  **推理账号 (Account)**：具体的凭据实体，支持订阅制（Subscription）和按量计费（Metered）两种模式。
3.  **Agent 预设 (Profile)**：绑定特定供应商、模型和推理参数（如 thinking_effort）的执行配置。
4.  **角色路由 (Role Route)**：为不同任务角色（如 `prover`, `reviewer`）配置有序的主备 Profile 链。

```mermaid
graph TD
    A["Task Role: Prover/Reviewer"] --> B["Role Route: Ordered Profiles"]
    B --> C["Agent Profile: Model + Params"]
    C --> D["Account Pool: Managed Accounts"]
    D --> E["Provider: API Endpoint"]
```

Sources: [AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95), [docs/operations.zh-CN.md](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/docs/operations.zh-CN.md)

## 账号池管理 (AccountPool)

`AccountPool` 是系统的核心组件，负责账号的生命周期管理、租约分配以及健康检查。

### 账号类型与凭据安全
*   **加密存储**：所有账号凭据使用 AES-256-GCM 加密存储在数据库中，主密钥由环境变量或 `SK/sk.json` 提供。
*   **订阅制账号**：如 `zai_sub`, `claude_sub`，受限于 5 小时或每周的配额线。
*   **按量计费账号**：通过 `SUM(agent_runs.cost_usd)` 监控日/周美元预算上限。

Sources: [AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95), [src/tlmc/accounts/models.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/accounts/models.py)

### 账号租约与并发控制
系统通过 Redis 实现账号租约（Lease）机制，确保账号在并发任务中被合理调度。

```mermaid
sequenceDiagram
    participant W as Worker
    participant P as AccountPool
    participant R as Redis
    participant DB as PostgreSQL

    autonumber
    W->>+P: acquire_agent(role, affinity_*, pinned_*)
    P->>DB: 读取/热重载 RoutingCache 候选账号
    P->>R: 检查并发租约与用量 (tlmc:acct:leases:* / tlmc:acct:usage:*)
    alt 存在健康可用账号
        R-->>P: 原子授予租约 (Lua ZSET)
        P-->>W: 返回 (AccountLease, None, None)
    else 全部繁忙/冷却/额度不足
        P-->>W: 返回 (None, block_reason, resume_at) -> 任务转入 PAUSED_QUOTA
    end
    deactivate P
```

Sources: [src/tlmc/accounts/pool.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/accounts/pool.py), [AGENTS.zh-CN.md:58-65](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L58-L65)

## 配额与计费管理

系统对模型使用情况进行精细化计费统计，支持 6 项不同的计费维度。

### 计费维度表
| 维度 | 说明 |
|---|---|
| `input` | 输入 Token 单价 |
| `output` | 输出 Token 单价 |
| `cache_hit` | 缓存命中单价 |
| `cache_miss` | 缓存未命中单价 |
| `cache_write_30m` | 30 分钟缓存写入单价 |
| `cache_write_12h` | 12 小时缓存写入单价 |

Sources: [AGENTS.zh-CN.md:95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L95), [src/tlmc/accounts/models.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/accounts/models.py)

### 状态监控与自动恢复
`account-manager` 进程负责后台维护工作：
*   **OAuth 刷新**：自动刷新即将过期的令牌。
*   **冷却解除**：监控 429 (Too Many Requests) 状态，并在到期后自动解除隔离。
*   **配额快照**：预热并同步账号的当前可用额度。

Sources: [AGENTS.zh-CN.md:37-39](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L37-L39), [src/tlmc/accounts/pool.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/accounts/pool.py)

## 关键数据结构

### 账号记录 (AccountRecord)
在代码实现中，`AccountRecord` 封装了账号的静态信息与动态状态。

```python
@dataclass(frozen=True)
class AccountRecord:
    id: uuid.UUID
    name: str
    provider_id: str
    auth_method: AuthMethod          # "cli_oauth" | "coding_plan_key" | "api_key"
    status: AccountStatus            # "active" | "cooldown" | "needs_reauth" | "disabled"
    priority: int
    max_concurrent: int
    weekly_min: float | None
    five_hour_min: float | None
    daily_budget_usd: float | None
    weekly_budget_usd: float | None
    encrypted_credentials: str
    # ...
```
Sources: [src/tlmc/accounts/models.py:20-35](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/accounts/models.py#L20-L35)

## 运维命令

开发者可以通过 `tlmc` CLI 工具直接管理账号池和路由。

| 命令 | 描述 |
|---|---|
| `tlmc account list` | 查看所有账号状态及租约情况 |
| `tlmc quota` | 显示当前各供应商的配额消耗进度 |
| `tlmc account login <provider>` | 交互式登录并录入新账号 |
| `tlmc routing export/import` | 导出或导入完整的路由拓扑配置 |

Sources: [AGENTS.zh-CN.md:45-53](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L45-L53), [docs/operations.zh-CN.md](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/docs/operations.zh-CN.md)

## 总结

TLMC 的账号池与配额管理系统通过高度抽象的路由层和基于 Redis 的实时状态机，解决了自动化证明任务中高频调用 AI 接口带来的资源竞争与配额限制问题。其核心价值在于实现了“任务与账号解耦”，使得系统在面对大规模并发猜想证明时，具备极强的鲁棒性和成本控制能力。

---

## 相关章节

- [统一 AI 路由与计费系统](./06-unified-ai-routing.md)
