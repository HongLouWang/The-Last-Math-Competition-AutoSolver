---
title: "Core AutoSolver Engine (tlmc)"
outline: deep
---

# Core AutoSolver Engine (tlmc)

> Prover → deterministic Lean 4 / LaTeX checker → isolated reviewer → PR submitter/rework pipeline, 4-layer PostgreSQL AI routing, 6-rate costing, and full-text context archiver.

An unofficial autonomous proving, deterministic verification, and independent review pipeline for The Last Math Competition.

## Chapters & Architecture Map

### Project Overview

- [Introduction to TLMC AutoSolver](./01-introduction.md)
- [Quickstart & Installation](./02-quickstart-guide.md)

### System Architecture

- [Worker State Machine](./03-worker-state-machine.md)
- [Background Services & Process Layout](./04-process-layout-services.md)

### Core Proving & Verification

- [Deterministic Verification Gate](./05-deterministic-checker.md)
- [Isolated AI Reviewer](./06-independent-reviewer.md)
- [AI Agent Adapters](./07-agent-implementations.md)

### Data & AI Routing

- [Unified 4-Layer AI Routing](./08-unified-ai-routing.md)
- [Database Schema & Persistence](./09-database-schema-persistence.md)
- [Workspace & Artifact Management](./10-workspace-management.md)

### Operations & Deployment

- [Deployment & Infrastructure](./11-deployment-infrastructure.md)
- [Security Boundaries & Isolation](./12-security-isolation.md)
