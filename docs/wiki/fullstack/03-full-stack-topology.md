---
title: "Full-Stack Topology & Data Flow"
outline: deep
---

# Full-Stack Topology & Data Flow

<details>
<summary>Relevant Source Files</summary>

- [`core/src/tlmc/control/protocol.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/control/protocol.py)
- [`dashboard-server/dashboard/control_client.py`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/control_client.py)

</details>

TLMC AutoSolver is a multi-repository, full-stack system designed for autonomous formal verification of mathematical conjectures. The architecture is composed of four primary layers: a core execution engine, a Django-based control plane, a React web dashboard, and a cross-platform terminal client. These components interact through a combination of PostgreSQL for persistent state, Redis Streams for real-time control, and a signed RPC protocol for secure command execution.

Sources: [README.md:1-16](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L1-L16), [core/README.md:139-179](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L139-L179)

## System Architecture Overview

The project follows a distributed service-oriented architecture where the "Core" handles the heavy lifting of AI reasoning and formal verification, while the "Dashboard" and "Terminal" provide monitoring and management interfaces.

```mermaid
graph TD
    subgraph "Clients"
        WEB["Web Dashboard<br/>React + Vite"]
        TUI["Terminal TUI<br/>Rich + Textual"]
    end
    subgraph "Control Plane"
        DS["Dashboard Server<br/>Django + Uvicorn"]
        REDIS[("Redis Streams<br/>tlmc:ctl:*")]
    end
    subgraph "Core Engine"
        CE["Core Engine<br/>Python 3.12"]
        WORKER["Task Workers<br/>Lean 4 + LaTeX"]
        DB[(PostgreSQL)]
    end

    WEB -- HTTPS/REST --> DS
    TUI -- HTTPS/REST --> DS
    DS -- Signed RPC --> REDIS
    REDIS -- Listen/Execute --> CE
    CE -- State/Routing --> DB
    CE -- Spawn --> WORKER
```

Sources: [README.md:1-16](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L1-L16), [dashboard-server/README.md:95-103](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L95-L103)

## Component Roles and Responsibilities

The system is partitioned into four distinct repositories, each serving a specific layer of the stack.

| Component | Repository Path | Technology Stack | Primary Responsibility |
| :--- | :--- | :--- | :--- |
| **Core Engine** | `./` (root repository) | Python, Lean 4, LaTeX | Autonomous proving, deterministic verification, AI routing, and task scheduling. |
| **Dashboard Server** | `The-Last-Math-Competition-AutoSolver-Dashboard-Server/` | Django, Uvicorn, MCP | Control-plane API, Redis Stream RPC client, and built-in MCP server hosting. |
| **Dashboard Frontend** | `The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/` | React, TS, Vite, Nginx | Web-based monitoring, PDF report viewing, and AI routing configuration. |
| **Terminal TUI** | `The-Last-Math-Competition-AutoSolver-Terminal/` | Python, Textual, Rich | Cross-platform terminal client with full parity to the web dashboard. |

Sources: [README.md:1-16](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L1-L16), [dashboard-frontend/README.md:1-60](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L1-L60), [terminal/README.md:1-19](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L19)

## Data Flow and Communication

### Control Channel (Redis Streams)
The Dashboard Server does not communicate with the Core Engine via direct function calls or database writes for active control. Instead, it uses an HMAC-SHA256 signed Redis Streams channel (`tlmc:ctl:*`). This ensures that commands like "Pause AutoSolver" or "Submit Task" are authenticated and traceable.

```mermaid
sequenceDiagram
    autonumber
    participant U as User (Web/TUI)
    participant DS as Dashboard Server
    participant R as Redis (tlmc:ctl:*)
    participant CE as Core Control (tlmc run control)

    U->>+DS: POST /api/v1/submissions/{task_id}/approve
    Note over DS: HMAC-SHA256 sign (v, id, action, ts, nonce, actor, body)
    DS->>R: XADD tlmc:ctl:req
    DS->>+R: BLPOP tlmc:ctl:rep:<id> (wait for signed reply)
    CE->>R: XREADGROUP GROUP control
    CE->>CE: Verify HMAC + clock skew (60s) + nonce (NX EX 120) & execute
    CE->>R: RPUSH tlmc:ctl:rep:<id> (HMAC-signed reply, EXPIRE 60)
    R-->>-DS: Signed reply JSON
    DS->>DS: Verify reply HMAC & write redacted AuditLog
    DS-->>-U: 200 OK (JSON result)
```

Sources: [README.md:1-16](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L1-L16), [dashboard-server/README.md:95-103](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/README.md#L95-L103), [core/README.zh-CN.md:142-182](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L142-L182)

### AI Routing and Quota Management
The Core Engine implements a 4-layer AI routing system stored in PostgreSQL. This system manages how different "Roles" (e.g., `prover`, `reviewer`, `triage`) are assigned to specific AI "Profiles" and "Accounts."

- **Providers:** Upstream AI services (OpenAI, Anthropic, DeepSeek, etc.).
- **Accounts:** Specific credentials with quota floors and USD budgets.
- **Profiles:** Reusable configurations (e.g., `coding_agent` + `model` + `thinking_effort`).
- **Role Routes:** Ordered chains of profiles assigned to specific pipeline stages.

Sources: [README.md:1-16](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L1-L16), [dashboard-frontend/README.md:51-77](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L51-L77), [core/README.zh-CN.md:75-163](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L75-L163)

## Security and Isolation

The system enforces strict security boundaries to protect against prompt injection and unauthorized access:
1.  **Filesystem Isolation:** Task workers operate in isolated workspaces (`var/runs/<problem>/<task>/`).
2.  **Access Key Gate:** The Dashboard Frontend requires a Scrypt-based access key exchange to establish a 30-day session.
3.  **Credential Storage:**
    *   **Core:** Credentials are encrypted with AES-256-GCM in PostgreSQL.
    *   **Terminal:** Uses native OS Keyrings (macOS Keychain, Windows Credential Manager).
4.  **Submission Safeguards:** Tasks reaching `READY_TO_SUBMIT` require manual operator approval via the `tlmc submit` command or the dashboard.

Sources: [core/README.md:168-186](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L168-L186), [dashboard-frontend/README.md:51-77](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L51-L77), [terminal/README.md:1-19](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L19), [core/README.zh-CN.md:75-163](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L75-L163)

## Deployment Topology

The system supports multiple deployment modes, from local development to distributed Docker environments.

### Local Python Mode
Uses a virtual environment and local PostgreSQL/Redis instances.
```bash
python3.12 -m venv .venv
.venv/bin/tlmc init
.venv/bin/tlmc db upgrade
.venv/bin/tlmc demo
```
Sources: [core/README.zh-CN.md:75-163](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L75-L163)

### Docker Compose Mode
The standard production-like setup uses Docker Compose to orchestrate the Core services, Dashboard, and Nginx frontend.
- **Frontend:** Nginx container (unprivileged UID 1000) serving static assets and proxying `/api/`.
- **Backend:** Django container running Uvicorn.
- **Core:** Multiple supervisord-managed services (scheduler, worker, pr-tracker).

Sources: [dashboard-frontend/README.zh-CN.md:1-79](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.zh-CN.md#L1-L79), [core/README.md:139-179](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L139-L179)

## Summary

The TLMC AutoSolver full-stack topology is built for reliability and auditability. By decoupling the execution engine from the control plane via Redis Streams and enforcing a strict 4-layer AI routing schema, the system provides a robust framework for managing complex, long-running formal verification tasks across multiple AI providers and accounts.

---

## Related Chapters

- [Dashboard Server & MCP Integration](./09-dashboard-server-mcp.md)
- [Core Engine & Worker State Machine](./04-core-engine-state-machine.md)
