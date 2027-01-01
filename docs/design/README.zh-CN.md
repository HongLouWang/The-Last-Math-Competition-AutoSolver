# 架构设计文档索引

[English](./README.md)

本目录收录 **TLMC AutoSolver (`tlmc`)** 及其伴生控制平面的架构设计规范。

## 当前生效 / 基础核心规范

| 文档 | 覆盖范围 | 当前状态 |
|---|---|---|
| [2027-01-01-deepwiki-static-wiki-design.zh-CN.md](./2027-01-01-deepwiki-static-wiki-design.zh-CN.md)（[English](./2027-01-01-deepwiki-static-wiki-design.md)） | **基于 DeepWiki-Open 的双语静态 Wiki 与 GitHub Pages**：临时回环 DeepWiki-Open 原生 RAG 批量生成（`text-embedding-3-small` + `gemini-3-flash-preview` 覆盖 `fullstack` + 4 仓库中英双语共 10 套）、`docs/wiki/` 源码核验级 Markdown + Mermaid 章节集、封闭式 VitePress + Mermaid GitHub Pages 静态站（`wiki-pages.yml`）、`validate_wiki.py` / `test_wiki_docs.py` 质量门禁及四仓双语 README 导航联动。 | **已实现（现行规范）** |
| [2026-12-29-statistics-page-design.zh-CN.md](./2026-12-29-statistics-page-design.zh-CN.md)（[English](./2026-12-29-statistics-page-design.md)） | **统计页面**：全量快照的命题结果（证明 / 证否 / 无法证明证否 / 未得出结论）、triage、评审通过率、PR 漏斗、按模型成功率；按时间筛选的 token / 费用 / LLM 调用 / 工具调用用量，按 model、agent、role、provider、account、profile 拆分；`agent_runs.llm_calls` / `tool_calls`（迁移 `0009`）；`tlmc stats`、`stats` control action、Dashboard API 与 MCP 工具、Web 和 Terminal 页面。 | **已实现（现行规范）** |
| [2026-12-27-dashboard-mcp-server-design.zh-CN.md](./2026-12-27-dashboard-mcp-server-design.zh-CN.md)（[English](./2026-12-27-dashboard-mcp-server-design.md)） | **Dashboard Streamable HTTP MCP 服务器（`/mcp`）**：无状态 JSON-RPC 2.0 Streamable HTTP 端点、Session/AccessKey 双模鉴权与摘要缓存、77 个 1:1 扁平 MCP 工具（规范定稿时为 76 个，2026-12-29 统计页规范新增 `stats`）、只读 `tlmc://*` 资源及敏感字段脱敏审计。 | **已实现（现行规范）** |
| [2026-12-26-unified-ai-routing-and-account-design.zh-CN.md](./2026-12-26-unified-ai-routing-and-account-design.zh-CN.md)（[English](./2026-12-26-unified-ai-routing-and-account-design.md)） | **现行统一 AI 路由与账号治理规范**：PostgreSQL 四层路由（`providers`、`provider_models`、`accounts`、`agent_profiles`、`role_routes`）、6 项模型单价（含 `30m`/`12h` 缓存写入）、软会话亲和、瘦身版 `config.json`、独立 `tlmc.github_accounts` 及四端 UI/TUI/CLI 对齐。 | **已实现（现行主规范）** |
| [2026-12-23-dashboard-control-and-pr-rework-design.zh-CN.md](./2026-12-23-dashboard-control-and-pr-rework-design.zh-CN.md)（[English](./2026-12-23-dashboard-control-and-pr-rework-design.md)） | HMAC-SHA256 签名 Redis Streams 控制通道（`tlmc:ctl:*`）、Django 认证与审计代理，以及 `pr-rework` 返工服务。 | 基础规范（12-25 与 12-26 进一步扩展） |
| [2026-12-25-dashboard-v2-fullstack-completion-design.zh-CN.md](./2026-12-25-dashboard-v2-fullstack-completion-design.zh-CN.md)（[English](./2026-12-25-dashboard-v2-fullstack-completion-design.md)） | 证明产物与 PDF 流式预览、Agent Trace 与全文检索（`tlmc ctx`）、系统健康/水位线及 Dashboard 会话/审计治理。 | 已实现（路由与配置视图在 12-26 演进） |
| [2026-12-22-tlmc-autosolver-design.zh-CN.md](./2026-12-22-tlmc-autosolver-design.zh-CN.md)（[English](./2026-12-22-tlmc-autosolver-design.md)） | 核心 Prover → 确定性校验 → 独立 Reviewer → Submitter 状态机、Lean 4 / LaTeX 校验与上下文归档。 | 基础规范（路由与账号部分在 12-26 演进） |

## 已被替代的历史规范

| 文档 | 替代规范 |
|---|---|
| [2026-12-23-account-manager-design.zh-CN.md](./2026-12-23-account-manager-design.zh-CN.md)（[English](./2026-12-23-account-manager-design.md)） | [2026-12-26-unified-ai-routing-and-account-design.zh-CN.md](./2026-12-26-unified-ai-routing-and-account-design.zh-CN.md) |
| [2026-12-26-decouple-coding-agent-and-account-design.zh-CN.md](./2026-12-26-decouple-coding-agent-and-account-design.zh-CN.md)（[English](./2026-12-26-decouple-coding-agent-and-account-design.md)） | [2026-12-26-unified-ai-routing-and-account-design.zh-CN.md](./2026-12-26-unified-ai-routing-and-account-design.zh-CN.md) |

## 伴生子模块架构设计文档

- Web 前端重构设计：`The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/docs/design/2026-12-25-frontend-redesign-design.zh-CN.md`（英文：`*.md`）
- Terminal TUI 设计：`The-Last-Math-Competition-AutoSolver-Terminal/docs/design/2026-12-25-terminal-tui-design.zh-CN.md`（英文：`*.md`）
