---
title: "状态管理与遥测"
outline: deep
---

# 状态管理与遥测

<details>
<summary>关联源码文件</summary>

- [`src/tlmc_terminal/state/telemetry.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/state/telemetry.py)
- [`src/tlmc_terminal/ui/views/activity.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/activity.py)

</details>

TLMC AutoSolver 终端控制台的状态管理与遥测系统是整个 TUI 客户端的核心，负责实时监控自动化证明流水线的运行状况。该系统通过对后端 79 个 HTTP 端点（包括 70 个 `/api/v1/*` Facade 路由和 9 个鉴权/审计/PDF/健康检查路由）的数据聚合，实现了从宏观 KPI 到微观 Agent 轨迹的全方位可视化。

遥测系统不仅涵盖了题目生命周期的分布，还深度集成了 AI 推理过程中的 Token 消耗、费用统计以及账号池的配额状态。通过与系统原生凭据库的交互，确保了状态监控过程中的安全性与持久性。

## 核心架构与数据流

遥测系统的架构遵循“探测-采集-展示”的闭环逻辑。系统首先通过 `/healthz` 接口进行无状态探测，确认后端及 Redis 状态后，再通过长连接或轮询方式获取详细的业务遥测数据。

```mermaid
graph TD
    A[TLMC Terminal] --> B{Health Check}
    B -- GET /healthz --> C[Backend Server]
    C -- Status 200 --> D["Redis/DB Status"]
    D -- Response --> B
    B -- OK --> E[Telemetry Engine]
    E --> F[Overview View]
    E --> G[Stats View]
    E --> H[Activity View]
    F --> I["KPIs & Funnel"]
    G --> J["Usage & Costs"]
    H --> K[Live Events]
```
Sources: [src/tlmc_terminal/i18n/zh.py:52-110](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L52-L110), [README.zh-CN.md:1-32](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L1-L32)

## 遥测监控指标

遥测系统将复杂的自动化证明过程抽象为多个维度的监控指标，主要包括性能指标 (KPI)、资源消耗和系统健康度。

### 关键性能指标 (KPI)
系统在概览界面实时展示以下核心指标，用于评估当前流水线的处理能力：
*   **已同步题目**: 统计从上游仓库拉取的题目总数。
*   **活跃任务**: 当前正在执行或排队的证明任务。
*   **待审批提交**: 已完成证明但需人工干预的 PR。
*   **已合并/已提交**: 最终成功的证明产物数量。

Sources: [src/tlmc_terminal/i18n/zh.py:92-153](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L92-L153)

### 资源与费用统计
统计模块 (`stats.py`) 提供了基于时间窗口的深度分析功能，支持 24h、7天、30天及自定义区间的查询。

| 指标类别 | 描述 | 关键字段 |
| :--- | :--- | :--- |
| **Token 用量** | 统计 LLM 调用的输入/输出规模 | `stats.usage`, `col.input`, `col.output` |
| **费用统计** | 基于模型单价计算的美元消耗 | `stats.usage.cost`, `routing.priceInput` |
| **缓存效率** | 评估 Prompt 缓存的命中情况 | `col.cacheHit`, `col.cacheMiss` |
| **成功率分析** | 按模型或 Agent 维度统计证明成功率 | `stats.successModel`, `stats.successAgent` |

Sources: [src/tlmc_terminal/ui/views/stats.py:89-126](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/stats.py#L89-L126), [src/tlmc_terminal/i18n/zh.py:590-631](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L590-L631)

## 任务状态机与生命周期

每个证明任务在遥测系统中都有明确的状态流转逻辑。任务详情视图 (`task_detail.py`) 负责展示任务的实时元数据，包括当前的证明器 (Prover)、存活状态及崩溃计数。

```mermaid
sequenceDiagram
    participant T as Task Engine
    participant S as State Manager
    participant U as UI View
    
    T->>+S: Update Task State (Running)
    S-->>U: Refresh TaskDetail (Live)
    
    alt Task Crash
        T->>+S: Increment Crash Count
        S-->>U: Show Backoff Warning
    else Task Success
        T->>+S: Set Outcome: Proved
        S-->>U: Enable Submission Button
    end
    
    Note over T,U: 状态同步通过 telemetry.autoPoll 实现
```
Sources: [src/tlmc_terminal/ui/views/task_detail.py:230-254](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/task_detail.py#L230-L254), [src/tlmc_terminal/i18n/zh.py:136-200](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L136-L200)

## 系统健康与连接管理

遥测系统不仅监控业务数据，还负责维护与后端的通信安全。系统支持 TOFU (Trust On First Use) 机制，对自签名证书的 SHA-256 指纹进行钉扎。

### 暂停级别控制
为了应对突发情况，遥测系统提供了全局暂停控制功能：
*   **NONE (恢复运行)**: 正常调度任务。
*   **DRAIN (排空)**: 停止领取新任务，等待当前任务完成。
*   **STOP (立即停止)**: 强行中断所有调度逻辑。

Sources: [src/tlmc_terminal/i18n/zh.py:495-560](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L495-L560), [src/tlmc_terminal/i18n/en.py:462-484](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L462-L484)

### 证书与安全状态
| 状态项 | 遥测表现 | 处理逻辑 |
| :--- | :--- | :--- |
| **TLS 指纹变更** | `tls.mismatchTitle` | 警告用户指纹不匹配，要求重新确认。 |
| **后端降级** | `auth.healthDegraded` | 后端存活但 Redis 或数据库连接异常。 |
| **自动轮询** | `telemetry.autoPollOn/Off` | 控制 TUI 界面是否定时刷新数据快照。 |

Sources: [src/tlmc_terminal/i18n/zh.py:52-110](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/zh.py#L52-L110), [README.zh-CN.md:27-54](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.zh-CN.md#L27-L54)

## 统计视图实现细节

在 `src/tlmc_terminal/ui/views/stats.py` 中，系统通过 `DataTable` 组件展示多维度的遥测数据。

```python
# 统计视图初始化与状态导出示例
def __init__(self, initial_state: dict[str, Any] | None = None) -> None:
    super().__init__(id="stats-view")
    st = initial_state or {}
    self._range: str = st.get("range") if st.get("range") in RANGES else "all"
    self._tz = local_tz_name()

def export_state(self) -> dict[str, Any]:
    return {"range": self._range, "since": self._since, "until": self._until}
```
Sources: [src/tlmc_terminal/ui/views/stats.py:89-126](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/ui/views/stats.py#L89-L126)

## 总结

状态管理与遥测系统为 TLMC AutoSolver 提供了透明的运行视图。通过对 Token 消耗、任务状态和系统健康度的深度集成，该模块确保了用户能够精准掌握自动化证明流水线的每一处细节，并能在异常发生时通过全局控制机制快速干预。

---

## 相关章节

- [视图组件详解](./07-view-components.md)
