---
layout: home
title: TLMC AutoSolver Architecture Wiki

hero:
  name: "TLMC AutoSolver"
  text: "DeepWiki Architecture & Codebase Guide"
  tagline: "Comprehensive bilingual Wiki for the autonomous Lean 4 / LaTeX proving engine, 4-layer AI routing plane, signed Redis control channel, 77-tool MCP server, Web Dashboard, and Terminal TUI."
  actions:
    - theme: brand
      text: "Explore Full-Stack Architecture →"
      link: /fullstack/
    - theme: alt
      text: "Core Engine (tlmc)"
      link: /core/
    - theme: alt
      text: "简体中文版"
      link: /zh/

features:
  - title: "Full-Stack System View"
    details: "End-to-end architecture across all 4 repositories: PostgreSQL tlmc schema, Redis coordination & HMAC-SHA256 control RPC (tlmc:ctl:*), /api/v1/* facade, and /mcp."
    link: /fullstack/
    linkText: "Open Full-Stack Wiki"
  - title: "Core AutoSolver Engine"
    details: "Per-task worker state machine (prover → deterministic Lean 4 & LaTeX verification → isolated reviewer → submitter/rework), 4-layer AI routing, 6-rate costing, and context archiver."
    link: /core/
    linkText: "Open Core Wiki"
  - title: "Dashboard Server & MCP"
    details: "Django + Uvicorn ASGI backend, scrypt access-key & 30-day sliding Bearer sessions, 70+ signed Redis RPC facade routes, 77-tool Streamable HTTP /mcp server, and redacted audit trail."
    link: /dashboard-server/
    linkText: "Open Dashboard Server Wiki"
  - title: "Dashboard Web Frontend"
    details: "React + TypeScript + Vite web control center with Statistics, AI & Routing workbench, GitHub PAT pool, Task/Artifact PDF inspector, bilingual i18n, and zero-CDN Nginx container."
    link: /dashboard-frontend/
    linkText: "Open Frontend Wiki"
  - title: "Terminal TUI Client"
    details: "Cross-platform Python Rich + Textual client with 100% Web Dashboard parity, smart IP:Port & TOFU TLS pinning, native OS keyring integration, and single-file binaries."
    link: /terminal/
    linkText: "Open Terminal Wiki"
---

## Repository Index

| Scope | Public GitHub Repository | English Wiki | 简体中文 Wiki |
|---|---|---|---|
| **Full-Stack Unified View** | All 4 repositories combined | [Full-Stack Architecture](./fullstack/index.md) | [全栈系统统一架构](./zh/fullstack/index.md) |
| **Core Engine (`tlmc`)** | [`HongLouWang/The-Last-Math-Competition-AutoSolver`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver) | [Core AutoSolver Engine](./core/index.md) | [AutoSolver 核心引擎](./zh/core/index.md) |
| **Dashboard Server** | [`HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server) | [Dashboard Server & MCP](./dashboard-server/index.md) | [Dashboard 服务端与 MCP](./zh/dashboard-server/index.md) |
| **Dashboard Frontend** | [`HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend) | [Dashboard Web Frontend](./dashboard-frontend/index.md) | [Dashboard Web 前端](./zh/dashboard-frontend/index.md) |
| **Terminal TUI** | [`HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal) | [Terminal TUI Client](./terminal/index.md) | [Terminal 终端客户端](./zh/terminal/index.md) |
