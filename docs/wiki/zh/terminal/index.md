---
title: "Terminal 终端客户端 (TUI)"
outline: deep
---

# Terminal 终端客户端 (TUI)

> 跨平台 Python Rich + Textual 终端交互客户端，与 Web Dashboard 100% 功能对齐，支持智能 IP:Port 与 TOFU 证书指纹锁定、系统原生钥匙串存储及三端单文件打包。

这是一个基于 Python Rich 和 Textual 构建的跨平台 TUI 客户端，旨在为 TLMC AutoSolver 提供与 Web 端 100% 功能对齐的终端交互体验。

## 章节目录与架构导览

### 项目概览与架构

- [项目简介](./01-project-intro.md)
- [系统架构设计](./02-system-architecture.md)

### 核心功能与逻辑

- [身份验证与凭据存储](./03-auth-credential-management.md)
- [API 发现与 TLS 策略](./04-api-discovery-tls.md)
- [状态管理与遥测](./05-state-telemetry.md)

### 前端组件与交互

- [终端 Shell 与导航控制](./06-tui-shell-navigation.md)
- [视图组件详解](./07-view-components.md)
- [多语言与主题系统](./08-i18n-theming.md)

### 开发与部署

- [CLI 用法与环境变量](./09-cli-usage-env.md)
- [CI/CD 与构建流程](./10-ci-cd-pipeline.md)
