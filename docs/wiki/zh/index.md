---
layout: home
title: TLMC AutoSolver 架构与源码 Wiki

hero:
  name: "TLMC AutoSolver"
  text: "DeepWiki 全栈架构与代码导览"
  tagline: "覆盖 Lean 4 / LaTeX 自动证明与确定性校验引擎、四层统一 AI 路由与 6 费率计费、签名 Redis 控制通道、77 工具 MCP 服务、Web 控制台及跨平台 Terminal TUI 的中英双语技术百科。"
  actions:
    - theme: brand
      text: "浏览全栈统一架构 →"
      link: /zh/fullstack/
    - theme: alt
      text: "核心引擎 (tlmc)"
      link: /zh/core/
    - theme: alt
      text: "English Version"
      link: /

features:
  - title: "全栈系统统一视图"
    details: "跨 4 个公开仓库的端到端拓扑：PostgreSQL tlmc 数据模型、Redis 协调原语与 HMAC-SHA256 签名控制通道（tlmc:ctl:*）、/api/v1/* 门面及 /mcp 集成。"
    link: /zh/fullstack/
    linkText: "进入全栈架构 Wiki"
  - title: "AutoSolver 核心引擎"
    details: "单任务 Worker 状态机（Prover 证明 → Lean 4 / LaTeX 确定性校验 → 独立沙箱审核 → PR 提交与返工）、四层 AI 路由、6 项费率核算与上下文归档检索。"
    link: /zh/core/
    linkText: "进入核心引擎 Wiki"
  - title: "Dashboard 服务端与 MCP"
    details: "Django + Uvicorn ASGI 控制面后端、scrypt 访问密钥与 30 天滑动 Bearer 会话、70+ 签名 Redis RPC 门面路由、77 工具无状态 /mcp 服务及脱敏审计。"
    link: /zh/dashboard-server/
    linkText: "进入服务端 Wiki"
  - title: "Dashboard Web 前端"
    details: "React + TypeScript + Vite 监控与路由治理前端，涵盖统计分析、四层 AI 路由工作台、GitHub PAT 池、PDF 证明预览、中英双语与零 CDN Nginx 容器化。"
    link: /zh/dashboard-frontend/
    linkText: "进入前端 Wiki"
  - title: "Terminal 终端客户端 (TUI)"
    details: "跨平台 Python Rich + Textual 终端客户端，与 Web 前端 100% 功能对齐，内置智能 IP:Port 与 TOFU 证书指纹锁定、系统原生钥匙串存储及三端单文件可执行程序。"
    link: /zh/terminal/
    linkText: "进入终端 TUI Wiki"
---

## 仓库与板块导航索引

| 板块 | 公开 GitHub 仓库 | 简体中文 Wiki | English Wiki |
|---|---|---|---|
| **全栈系统统一视图** | 聚合主仓与 3 个子模块 | [全栈系统统一架构](./fullstack/index.md) | [Full-Stack Architecture](../fullstack/index.md) |
| **核心引擎 (`tlmc`)** | [`HongLouWang/The-Last-Math-Competition-AutoSolver`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver) | [AutoSolver 核心引擎](./core/index.md) | [Core AutoSolver Engine](../core/index.md) |
| **Dashboard 服务端** | [`HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server) | [Dashboard 服务端与 MCP](./dashboard-server/index.md) | [Dashboard Server & MCP](../dashboard-server/index.md) |
| **Dashboard Web 前端** | [`HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend) | [Dashboard Web 前端](./dashboard-frontend/index.md) | [Dashboard Web Frontend](../dashboard-frontend/index.md) |
| **Terminal 终端客户端** | [`HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal) | [Terminal 终端客户端](./terminal/index.md) | [Terminal TUI Client](../terminal/index.md) |
