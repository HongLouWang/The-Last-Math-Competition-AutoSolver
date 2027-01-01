---
title: "Full-Stack System Architecture"
outline: deep
---

# Full-Stack System Architecture

> End-to-end topology connecting the AutoSolver daemon suite, PostgreSQL/Redis planes, signed control RPC, Dashboard Server & 77-tool MCP endpoint, Web UI, and Terminal TUI.

A comprehensive technical guide for the TLMC AutoSolver ecosystem, covering autonomous Lean 4 proving, multi-agent orchestration, and the unified dashboard control plane.

## Chapters & Architecture Map

### Project Overview

- [Introduction to TLMC AutoSolver](./01-introduction.md)
- [Getting Started & Quickstart](./02-getting-started.md)

### System Architecture

- [Full-Stack Topology & Data Flow](./03-full-stack-topology.md)
- [Core Engine & Worker State Machine](./04-core-engine-state-machine.md)
- [Unified 4-Layer AI Routing & Pricing](./05-unified-ai-routing.md)

### Core Proving Logic

- [Agent Orchestration (zcode, agy, claudecode)](./06-agent-orchestration.md)
- [Deterministic Verification & Checker](./07-verification-pipeline.md)
- [PR Rework & Feedback Loop](./08-rework-policy-engine.md)

### Control Interfaces

- [Dashboard Server & MCP Integration](./09-dashboard-server-mcp.md)
- [Web Frontend: React & Vite](./10-web-frontend-architecture.md)
- [Terminal TUI: Rich & Textual](./11-terminal-tui-client.md)

### Deployment & Operations

- [Infrastructure & Docker Deployment](./12-infrastructure-deployment.md)
- [Security Boundaries & Threat Model](./13-security-threat-model.md)
