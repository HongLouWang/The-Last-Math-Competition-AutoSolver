---
title: "Dashboard 服务端与 MCP 服务"
outline: deep
---

# Dashboard 服务端与 MCP 服务

> Django + Uvicorn ASGI 控制面后端、scrypt 访问密钥与滑动会话鉴权、HMAC-SHA256 Redis Streams 控制门面、无状态 Streamable HTTP /mcp 服务及敏感字段脱敏审计。

TLMC AutoSolver Dashboard Server 是一个基于 Django 和 Uvicorn 的控制台后端服务，为 TLMC AutoSolver 提供状态监控、数据管理及 MCP (Model Context Protocol) 接口支持。

## 章节目录与架构导览

### 项目概览与架构

- [项目简介](./01-project-intro.md)
- [系统架构综述](./02-system-architecture.md)

### 核心业务逻辑

- [Facade RPC 映射系统](./03-facade-rpc-system.md)
- [MCP 服务器实现](./04-mcp-server-integration.md)
- [审计日志与安全机制](./05-audit-and-security.md)

### 数据流与后端集成

- [后端连接与健康检查](./06-backend-connectivity.md)
- [数据模型与本地存储](./07-data-models-storage.md)

### 部署与运维

- [部署指南](./08-deployment-guide.md)
- [配置与密钥管理](./09-configuration-secrets.md)
