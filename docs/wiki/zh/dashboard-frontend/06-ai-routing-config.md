---
title: "AI 模型路由与配置"
outline: deep
---

# AI 模型路由与配置

<details>
<summary>关联源码文件</summary>

- [`src/features/routing/RoutingPage.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/routing/RoutingPage.tsx)
- [`src/features/config/ConfigPage.tsx`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/config/ConfigPage.tsx)
- [`src/features/config/configFields.ts`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/config/configFields.ts)

</details>

AI 模型路由与配置系统是 TLMC AutoSolver Dashboard 的核心控制平面，负责管理从底层推理服务商（Providers）到高层流水线角色（Roles）的完整映射逻辑。该系统允许用户通过解耦的配置档（Profiles）灵活调度不同的 AI 模型，并针对分诊（Triage）、证明（Prover）、审阅（Reviewer）及重做（Rework）四个阶段实施精细化的路由策略。

Sources: [README.zh-CN.md:46-59](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L46-L59), [src/i18n/messages/zh.ts:793-797](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L793-L797)

## 系统架构与数据流

系统采用多层抽象架构，将硬件/服务商资源与业务逻辑分离。数据流从服务商凭据开始，经过配置档包装，最终绑定到具体的流水线角色中。

### 路由抽象层级

1.  **服务商与模型 (Providers & Models)**：定义 API 终端、协议（如 OpenAI 格式）及各模型的 6 维计费单价。
2.  **推理账号 (Accounts)**：托管具体的认证凭据（如 API Key、OAuth Token），支持配额保护线和美元预算控制。
3.  **配置档 (Profiles)**：将特定的 CodingAgent 执行器、服务商、模型及思考强度（Thinking Effort）组合成可复用的模板。
4.  **角色路由 (Role Routing)**：为流水线各阶段配置有序的主备配置档链。

Sources: [README.zh-CN.md:46-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L46-L55), [src/i18n/messages/zh.ts:793-797](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L793-L797)

### 路由逻辑流程图

以下图表展示了任务在执行时如何根据配置确定最终使用的模型与账号：

```mermaid
graph TD
    Task[求解任务] --> Role{确定角色}
    Role -- 分诊 --> R1[Triage Role]
    Role -- 证明 --> R2[Prover Role]
    Role -- 审阅 --> R3[Reviewer Role]
    
    R2 --> Chain[有序配置档链]
    Chain --> P1[主配置档 Profile]
    P1 -- 失败/限流 --> P2[备选配置档 Fallback]
    
    P1 --> Match{匹配账号}
    Match --> Acc1[账号 A]
    Match --> Acc2[账号 B]
    
    Acc1 --> API[调用服务商 API]
```

Sources: [src/i18n/messages/zh.ts:868-885](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L868-L885), [README.zh-CN.md:52-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L52-L55)

## 核心组件详解

### 1. 服务商与模型管理
系统支持内置订阅源（如 Claude 官方订阅）和自定义按量计费 API 服务商。每个模型可以独立配置详细的美元单价，包括输入、输出、缓存命中、缓存未命中以及 30 分钟/12 小时缓存写入费用。

| 配置项 | 说明 | 来源 |
| :--- | :--- | :--- |
| 通信协议 | 支持标准 OpenAI 协议等 | [zh.ts:818](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L818) |
| /models 探测 | 自动从服务商端拉取可用模型列表 | [zh.ts:825](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L825) |
| 6 维单价 | 涵盖输入/输出及多级缓存计费 | [zh.ts:831-836](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L831-L836) |

Sources: [src/i18n/messages/zh.ts:808-836](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L808-L836), [README.zh-CN.md:48-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L48-L50)

### 2. 配置档 (Agent Profiles)
配置档是模型与执行器的解耦层。它定义了 `CodingAgent` CLI 如何与特定模型交互，并允许设置原生思考强度（Thinking Effort）。

```mermaid
sequenceDiagram
    participant U as 用户界面
    participant P as Profile 管理器
    participant C as 路由控制器
    
    U->>+P: 创建 Profile (指定 Agent + 模型)
    P->>P: 校验模型兼容性
    Note over P: 若为 Antigravity 模型<br/>自动锁定 Thinking Effort
    P-->>U: 保存成功
    
    C->>+P: 获取角色对应 Profile
    P-->>C: 返回配置参数 (含单价与账号池)
```

Sources: [src/i18n/messages/zh.ts:856-866](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L856-L866), [src/i18n/messages/zh.ts:534-541](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L534-L541)

### 3. 角色路由策略
流水线中的四个核心角色（Triage, Prover, Reviewer, Rework）均支持独立路由。用户可以配置“有序配置档链”，当主配置档不可用时，系统会自动降级到备选配置。

*   **分诊 (Triage)**：评估题目难度与定义是否明确。
*   **证明 (Prover)**：执行核心逻辑推理与代码生成。
*   **审阅 (Reviewer)**：进行独立 AI 评审，支持“异构服务商”或“不同模型”的独立性约束。
*   **重做 (Rework)**：针对被驳回的任务进行修复。

Sources: [src/i18n/messages/zh.ts:868-885](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L868-L885), [README.zh-CN.md:46-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L46-L55)

## 系统配置与安全隔离

除了动态路由外，系统还包含一系列静态与受保护的全局配置，用于控制并发、沙箱隔离及安全审计。

### 安全配置审计流
修改高风险受保护配置（如 `isolation.*` 网络与文件系统隔离、`upstream_repo` 上游仓库、`lean.*` 工具链参数等；`dry_run` 属于普通可编辑项）需要经过特定的审计流程：

```mermaid
graph TD
    Start[修改受保护项] --> Unlock[点击解锁按钮]
    Unlock --> Input[填写变更原因]
    Input --> Confirm[勾选二次确认]
    Confirm --> Save[保存并生成审计记录]
    Save --> Audit[进入配置变更审计日志]

```

Sources: [src/i18n/messages/zh.ts:413-424](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L413-L424), [src/features/config/ConfigFullCoverage.test.tsx:180-192](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/features/config/ConfigFullCoverage.test.tsx#L180-L192)

### 关键全局参数

| 参数组 | 关键字段 | 功能描述 |
| :--- | :--- | :--- |
| 并发与批次 | `max_parallel`, `triage.batch_size` | 最大并发 Worker 进程数与分诊批次大小 |
| 隔离沙箱 | `isolation.enabled`, `isolation.blocked_urls` | 启用网络与文件系统隔离（受保护项） |
| 额度缓存与冷却 | `accounts.quota_cache_seconds` | 额度快照缓存秒数（订阅保留水位与预算在 `#/routing` 管理） |
| 恢复策略 | `resumer.max_crash_retries` | 任务心跳丢失崩溃后的最大自动重启次数 |

Sources: [src/i18n/messages/zh.ts:394-412](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L394-L412), [src/i18n/messages/zh.ts:481-510](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L481-L510)

## 总结
AI 模型路由与配置系统通过多层抽象实现了极高的灵活性。它不仅支持复杂的成本控制（通过 6 维单价模型），还通过有序配置档链确保了求解流水线的高可用性。配合受保护的审计机制，系统在提供强大控制力的同时，也保障了生产环境的安全性。

Sources: [README.zh-CN.md:46-59](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L46-L59), [src/i18n/messages/zh.ts:887-890](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/src/i18n/messages/zh.ts#L887-L890)

---

## 相关章节

- [题目与任务监控](./05-problem-task-management.md)
