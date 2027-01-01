---
title: "基于 Redis Streams 的签名 RPC 通信"
outline: deep
---

# 基于 Redis Streams 的签名 RPC 通信

<details>
<summary>关联源码文件</summary>

- [`core/src/tlmc/control/server.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/control/server.py)
- [`dashboard-server/dashboard/control_client.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/control_client.py)
- [`core/src/tlmc/control/protocol.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/control/protocol.py)

</details>

TLMC 项目采用了一种基于 Redis Streams 请求流与每请求专属 Redis List 响应通道的同步签名 RPC（远程过程调用）架构，用于在 Dashboard Server（Django 后端，承载 Web 前端、Terminal TUI 与内置 `/mcp`）及 CLI 与核心求解引擎（AutoSolver `tlmc run control`）之间进行安全通信。这种设计允许处于不同网络环境或容器中的组件通过统一的 Redis 实例交换控制指令和状态信息，而无需让核心引擎暴露任何 HTTP 端口或让 Dashboard 直连写入业务数据库。

该通信机制的核心在于“签名 RPC”，即所有通过 Redis 传输的指令都必须经过 HMAC-SHA256 签名校验，确保指令来源的合法性与完整性。

## 架构概述

RPC 系统主要由三个角色组成：请求发起方（如 Dashboard Server）、传输介质（Redis Streams）和指令处理方（AutoSolver 的 `control` 进程）。

### 核心组件

| 组件名称 | 职责描述 | 源代码引用 |
| :--- | :--- | :--- |
| **Control Client** | 运行在 Dashboard Server 中，负责将 API 请求封装为 RPC 调用并写入 Redis。 | [dashboard-server/dashboard/control_client.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/control_client.py) |
| **Control Server** | 运行在 AutoSolver 侧（`tlmc run control`），监听 Redis 流并执行具体逻辑。 | [core/src/tlmc/control/server.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/control/server.py) |
| **Redis Streams** | 作为消息队列，提供 `tlmc:ctl:*` 前缀的通道用于请求和响应。 | [core/AGENTS.zh-CN.md:45-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L45-L60) |
| **HMAC Signer** | 使用共享密钥 `TLMC_CONTROL_HMAC_KEY` 对消息进行签名和验签。 | [dashboard-server/README.zh-CN.md:70-80](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L70-L80) |

### 通信流程图

以下图表展示了一个典型的 RPC 调用从前端发起到底层执行的生命周期：

```mermaid
graph TD
    A["Dashboard/TUI"] -->|HTTP/MCP| B(Dashboard Server)
    B -->|签名封装| C{Redis Streams}
    C -->|tlmc:ctl:req| D[AutoSolver Control]
    D -->|逻辑处理| E[("PostgreSQL/System")]
    E -->|结果返回| D
    D -->|"RPUSH tlmc:ctl:rep:<id>"| C
    C -->|BLPOP 响应验签解包| B
    B -->|JSON返回| A
```
Sources: [core/AGENTS.zh-CN.md:45-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L45-L60), [dashboard-server/README.zh-CN.md:70-85](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L70-L85)

## 协议规范与安全机制

RPC 协议在 `protocol.py` 中定义，确保了请求和响应的结构化。

### 签名与校验
为了防止重放攻击和非法指令注入，系统要求：
1. **共享密钥**：所有参与方必须配置相同的 `TLMC_CONTROL_HMAC_KEY`。
2. **消息摘要**：请求负载包含 `timestamp`、`nonce` 和 `payload`，并计算 HMAC 签名。
3. **时钟容差**：`control.clock_skew_seconds` 配置项允许一定的服务器时钟偏差（默认通常为 30-60 秒）。

Sources: [dashboard-server/README.zh-CN.md:70-80](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L70-L80), [core/src/tlmc/control/protocol.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/control/protocol.py)

### 消息结构
请求 Stream（`tlmc:ctl:req`）消息包含以下 8 个字符串字段：
- `v`: 协议版本号（固定为 `"1"`）。
- `id`: 唯一请求标识符（UUID4），用于绑定响应列表 `tlmc:ctl:rep:<id>`。
- `action`: 点号分隔的注册动作名（如 `tasks.resume`、`submissions.approve`、`stats`）。
- `ts`: 毫秒级 Unix 时间戳（校验 `control.clock_skew_seconds`）。
- `nonce`: 16 字节随机十六进制串（通过 `SET tlmc:ctl:nonce:<nonce> 1 NX EX 120` 防止重放）。
- `actor`: 调用方审计标识（如 `dashboard:session-12`、`mcp:access-key`、`cli`）。
- `body`: 按键排序的规范化 JSON 参数字符串。
- `sig`: 对 `"\n".join([v, id, action, ts, nonce, actor, body])` 计算的 HMAC-SHA256 十六进制签名。

响应消息作为单条 JSON 推入 `tlmc:ctl:rep:<id>`（`TTL = 60s`），包含 `id`、`status`（`"ok"` 或 `"error"`）、`ts`、`sig` 以及 `data` 或 `error`。

## Control Server (服务端实现)

服务端通过 `tlmc run control` 启动（持有 `tlmc:lock:ctl:lock` 单实例锁），通过消费者组 `control` 监听 `tlmc:ctl:req`。

### 核心处理逻辑
```mermaid
sequenceDiagram
    participant R as Redis (Stream & Reply List)
    participant S as ControlServer (tlmc run control)
    participant H as Action Registry (71 Actions)
    
    autonumber
    S->>+R: XREADGROUP GROUP control (读取 tlmc:ctl:req)
    R-->>-S: 请求条目
    S->>S: 校验协议版本 + HMAC-SHA256 + 时钟偏差 (60s)
    S->>R: SET tlmc:ctl:nonce:<nonce> 1 NX EX 120
    alt 校验失败或重放请求
        S->>R: RPUSH tlmc:ctl:rep:<id> (签名错误响应, EXPIRE 60)
    else 校验通过
        S->>H: 分发动作 (33 读并发线程池 / 38 写主循环串行)
        H-->>S: 执行结果 (Data / ControlError)
        S->>R: RPUSH tlmc:ctl:rep:<id> (HMAC 签名响应, EXPIRE 60)
    end
    S->>R: XACK tlmc:ctl:req
```
Sources: [core/src/tlmc/control/server.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/control/server.py), [dashboard-server/dashboard/control_client.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/control_client.py)

### 注册动作与 Dashboard Facade 映射
`AutoSolver ControlServer` 在 `tlmc.control.registry.ACTIONS` 中注册了 **71 个点号命名动作**（33 个只读动作 + 38 个写动作），由 `Dashboard-Server` 的 `dashboard/facade.py` 映射为 **70 条 `/api/v1/*` 白名单 HTTP 路由**（另加独立的 PDF 分块流式组装接口 `/api/v1/tasks/<id>/artifacts/pdf` 与本地审计接口 `/api/v1/audit-logs`），核心动作包括：
- **任务与提交管理**：`tasks.list`、`tasks.get`、`tasks.resume`、`tasks.pin`、`tasks.unpin`、`submissions.approve`。
- **配置管理**：`config.get`、`config.patch`、`config.revisions`、`config.schema`。
- **状态与统计监控**：`status`、`quota`、`stats`、`system.health`、`events.list`。
- **四层 AI 路由与凭据操作**：`providers.*`、`accounts.*`、`profiles.*`、`roles.*`、`github.*`、`routing.*`。

Sources: [dashboard-server/README.zh-CN.md:80-90](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L80-L90), [core/AGENTS.zh-CN.md:45-55](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L45-L55)

## Control Client (客户端实现)

客户端主要实现在 `control_client.py` 中，它为 Django 视图提供了一个简单的调用接口。

### RPC 调用过程
1. **生成 Call ID**：创建一个随机的唯一标识。
2. **签名**：使用 `control_hmac_key` 对请求进行签名。
3. **写入 Redis**：使用 `XADD` 将请求推送到 `tlmc:ctl:req`。
4. **阻塞等待与响应验签**：使用 `BLPOP tlmc:ctl:rep:<id>` 阻塞等待该请求的专属 Redis List 响应（读默认超时 `10s`，写默认超时 `30s`），收到后校验响应的 HMAC-SHA256 签名。

Sources: [dashboard-server/dashboard/control_client.py](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/control_client.py), [dashboard-server/README.zh-CN.md:80-90](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L80-L90)

## 性能与运维配置

在 `config.json` 中，可以通过以下参数优化 RPC 通信性能：

| 配置项 | 说明 | 默认值/建议 |
| :--- | :--- | :--- |
| `control.read_workers` | 处理控制通道请求的工作线程数。 | 4 |
| `control.max_reply_bytes` | 单个响应允许的最大字节数，防止大对象撑爆 Redis。 | 1MB |
| `control.stream_maxlen` | Redis Stream 的最大近似长度，超过后自动修剪旧消息。 | `10000` |
| `control.clock_skew_seconds` | 允许的签名时钟偏差。 | 60 |

Sources: [core/AGENTS.zh-CN.md:60-68](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.zh-CN.md#L60-L68), [dashboard-server/README.zh-CN.md:70-80](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.zh-CN.md#L70-L80)

## 总结

基于 Redis Streams 的签名 RPC 机制为 TLMC 提供了强大的解耦能力。它不仅解决了跨进程通信的安全问题，还通过无状态的请求/响应模型支持了 Dashboard Server 的水平扩展。配合内置的 MCP 服务器，开发者可以使用标准化的工具链远程运维整个自动求解流水线。

---

## 相关章节

- [全栈系统拓扑架构](./02-system-topology.md)
