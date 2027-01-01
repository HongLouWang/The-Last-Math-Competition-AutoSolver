# Design Specifications Index

[中文版](./README.zh-CN.md)

This directory contains the architectural design specifications for **TLMC AutoSolver (`tlmc`)** and its companion control plane.

## Current / Active Specifications

| Document | Scope | Status |
|---|---|---|
| [2027-01-01-deepwiki-static-wiki-design.md](./2027-01-01-deepwiki-static-wiki-design.md) ([中文](./2027-01-01-deepwiki-static-wiki-design.zh-CN.md)) | **DeepWiki-Open Static Bilingual Wiki & GitHub Pages:** ephemeral loopback DeepWiki-Open RAG generation (`text-embedding-3-small` + `gemini-3-flash-preview` across `fullstack` + 4 repositories in `en` & `zh`), source-audited Markdown + Mermaid chapters under `docs/wiki/`, isolated VitePress + Mermaid GitHub Pages site (`wiki-pages.yml`), `validate_wiki.py` / `test_wiki_docs.py` quality gates, and 4-repo bilingual README navigation. | **Approved (In Implementation)** |
| [2026-12-29-statistics-page-design.md](./2026-12-29-statistics-page-design.md) ([中文](./2026-12-29-statistics-page-design.zh-CN.md)) | **Statistics Page:** full-snapshot problem outcomes (proved / disproved / unprovable / no conclusion), triage, review pass rates, PR funnel, per-model success rate; time-filtered token / cost / LLM-call / tool-call usage by model, agent, role, provider, account, and profile; `agent_runs.llm_calls` / `tool_calls` (migration `0009`); `tlmc stats`, `stats` control action, Dashboard API & MCP tool, Web and Terminal pages. | **Implemented (Current)** |
| [2026-12-27-dashboard-mcp-server-design.md](./2026-12-27-dashboard-mcp-server-design.md) ([中文](./2026-12-27-dashboard-mcp-server-design.zh-CN.md)) | **Dashboard Streamable HTTP MCP Server (`/mcp`):** Stateless JSON-RPC 2.0 Streamable HTTP endpoint, dual Session/AccessKey Bearer auth with scrypt digest caching, 77 1:1 flat MCP tools (76 at spec time, plus `stats` from the 2026-12-29 statistics spec), read-only `tlmc://*` resources, and redacted `AuditLog` integration. | **Implemented (Current)** |
| [2026-12-26-unified-ai-routing-and-account-design.md](./2026-12-26-unified-ai-routing-and-account-design.md) ([中文](./2026-12-26-unified-ai-routing-and-account-design.zh-CN.md)) | **Canonical AI Routing & Account Governance:** 4-layer PostgreSQL routing (`providers`, `provider_models`, `accounts`, `agent_profiles`, `role_routes`), 6-rate model pricing (`30m`/`12h` cache-write), soft session affinity, slimmed `config.json`, dedicated `tlmc.github_accounts`, and full-stack UI/TUI/CLI alignment. | **Implemented (Current)** |
| [2026-12-23-dashboard-control-and-pr-rework-design.md](./2026-12-23-dashboard-control-and-pr-rework-design.md) ([中文](./2026-12-23-dashboard-control-and-pr-rework-design.zh-CN.md)) | HMAC-SHA256 signed Redis Streams control channel (`tlmc:ctl:*`), Django auth/audit proxy, and `pr-rework` service. | Foundational (expanded by 12-25 & 12-26) |
| [2026-12-25-dashboard-v2-fullstack-completion-design.md](./2026-12-25-dashboard-v2-fullstack-completion-design.md) ([中文](./2026-12-25-dashboard-v2-fullstack-completion-design.zh-CN.md)) | Proof artifact / PDF streaming, agent trace & full-text search (`tlmc ctx`), system health/watermarks, and Dashboard session/audit governance. | Implemented (routing/config views evolved in 12-26) |
| [2026-12-22-tlmc-autosolver-design.md](./2026-12-22-tlmc-autosolver-design.md) ([中文](./2026-12-22-tlmc-autosolver-design.zh-CN.md)) | Core prover → deterministic checker → isolated reviewer → submitter state machine, Lean 4 / LaTeX verification, and context archiving. | Foundational (routing/accounts evolved in 12-26) |

## Superseded / Historical Specifications

| Document | Superseded By |
|---|---|
| [2026-12-23-account-manager-design.md](./2026-12-23-account-manager-design.md) ([中文](./2026-12-23-account-manager-design.zh-CN.md)) | [2026-12-26-unified-ai-routing-and-account-design.md](./2026-12-26-unified-ai-routing-and-account-design.md) |
| [2026-12-26-decouple-coding-agent-and-account-design.md](./2026-12-26-decouple-coding-agent-and-account-design.md) ([中文](./2026-12-26-decouple-coding-agent-and-account-design.zh-CN.md)) | [2026-12-26-unified-ai-routing-and-account-design.md](./2026-12-26-unified-ai-routing-and-account-design.md) |

## Companion Submodule Design Specifications

- Frontend Redesign: `The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/docs/design/2026-12-25-frontend-redesign-design.md` (`*.zh-CN.md`)
- Terminal TUI: `The-Last-Math-Competition-AutoSolver-Terminal/docs/design/2026-12-25-terminal-tui-design.md` (`*.zh-CN.md`)
