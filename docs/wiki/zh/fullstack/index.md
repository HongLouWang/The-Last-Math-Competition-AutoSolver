---
title: "全栈系统统一架构"
outline: deep
---

# 全栈系统统一架构

> 端到端串联 AutoSolver 核心守护进程群、PostgreSQL/Redis 数据与协调平面、HMAC 签名控制通道、Dashboard 服务端与 77 工具 MCP 端点、Web 前端及 Terminal 终端客户端。

面向 The Last Math Competition 的非官方自动化证明、校验与评审流水线，包含核心引擎、Dashboard 后端、Web 前端及终端 TUI 客户端。

## 章节目录与架构导览

### 项目概览与系统架构

- [项目简介与核心理念](./01-project-intro.md)
- [全栈系统拓扑架构](./02-system-topology.md)
- [任务 Worker 状态机](./03-state-machine-worker.md)

### 核心引擎 (Core Engine)

- [统一 4 层 AI 路由与 6 项计费模型](./04-ai-routing-pricing.md)
- [确定性校验机制](./05-deterministic-checker.md)
- [PR 拒稿检测与自动返工流水线](./06-rework-system.md)

### 数据管理与通信

- [数据库 Schema 与持久化模型](./07-db-schema-models.md)
- [基于 Redis Streams 的签名 RPC 通信](./08-redis-rpc-streams.md)

### 客户端与交互界面

- [React Web 控制台前端](./09-dashboard-web-frontend.md)
- [Terminal TUI 终端客户端](./10-terminal-tui-client.md)
- [内置 MCP 服务器与工具集成](./11-mcp-server-integration.md)

### 运维部署与安全

- [多环境部署与运维指南](./12-deployment-guide.md)
- [威胁模型与安全边界](./13-security-threat-model.md)
