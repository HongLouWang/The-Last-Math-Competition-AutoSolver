---
title: "Dashboard Server & MCP Endpoint"
outline: deep
---

# Dashboard Server & MCP Endpoint

> Django + Uvicorn ASGI control-plane API, scrypt/Bearer session auth, HMAC-SHA256 Redis Streams RPC facade, stateless Streamable HTTP /mcp server, and redacted audit logging.

A comprehensive technical guide for the Django-based dashboard and MCP server supporting the TLMC AutoSolver pipeline.

## Chapters & Architecture Map

### Project Overview

- [Introduction to TLMC Dashboard](./01-introduction.md)
- [Security & Authentication](./02-security-model.md)

### System Architecture

- [Backend System Design](./03-backend-design.md)
- [Streamable HTTP MCP Server](./04-mcp-server-architecture.md)

### Core Features

- [Facade RPC System](./05-facade-rpc-system.md)
- [MCP Tools & Resources](./06-mcp-tools-resources.md)
- [Audit Logging & Redaction](./07-audit-logging.md)

### Data Management & Flow

- [Redis Control Channel & Streams](./08-redis-control-channel.md)
- [Local Database & State](./09-database-schema.md)

### Deployment & Infrastructure

- [Docker & Compose Deployment](./10-docker-deployment.md)
- [Production Hardening](./11-production-configuration.md)
