---
title: "Getting Started & Quickstart"
outline: deep
---

# Getting Started & Quickstart

<details>
<summary>Relevant Source Files</summary>

- [`core/README.md`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md)
- [`core/config.example.json`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/config.example.json)

</details>

The TLMC AutoSolver is an unofficial full-stack pipeline designed to solve mathematical conjectures for "The Last Math Competition." It automates the process of syncing problems, generating Lean 4 proofs, verifying them through an independent reviewer sandbox, and submitting them to GitHub. This guide provides the necessary steps to set up the core engine, the web-based dashboard, and the terminal-based TUI client.

Sources: [core/README.md:1-20](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L1-L20), [core/README.zh-CN.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L1-L15)

## System Requirements and Architecture

The project is structured as a distributed system with a core engine, a database for persistent state, and multiple client interfaces.

### Prerequisites
- **Python:** 3.12+
- **Database:** PostgreSQL (with Alembic for migrations)
- **Cache/Queue:** Redis (for heartbeats, locks, and control channels)
- **Tools:** Docker (recommended), Lean 4, LaTeX (for report generation)

Sources: [core/README.zh-CN.md:85-95](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L85-L95), [core/README.md:40-61](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L40-L61)

### High-Level Component Flow

The following diagram illustrates the lifecycle of a conjecture from synchronization to submission.

```mermaid
graph TD
    A[tlmc sync] -->|Fetch| B(PostgreSQL)
    B -->|Claim Task| C{Prover Agent}
    C -->|Generate| D[Lean Proof + LaTeX]
    D -->|Local Check| E{Deterministic Gate}
    E -->|Pass| F{Reviewer Agent}
    F -->|Approve| G[READY_TO_SUBMIT]
    G -->|Manual Gate| H[tlmc submit]
    H -->|PR| I[GitHub Upstream]
```
Sources: [core/README.md:40-61](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L40-L61), [core/README.zh-CN.md:105-140](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L105-L140)

## Quickstart: Zero Paid Accounts Mode

You can run a full 2-round worker pipeline locally without API keys or GitHub tokens to test the environment. This mode simulates a failure in Round 1 (e.g., a `sorry` in the code) and a fix in Round 2.

### Option A: Docker Deployment (Recommended)
Docker is the preferred method as it bundles Lean 4 and LaTeX dependencies.

1. **Deploy:**
   ```bash
   # Generates .env, config.json, and SK/sk.json
   docker compose up -d
   ```
2. **Initialize:**
   ```bash
   docker compose run --rm app tlmc db upgrade
   docker compose run --rm app tlmc demo
   ```

Sources: [core/README.md:165-175](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L165-L175), [core/README.zh-CN.md:75-84](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L75-L84)

### Option B: Local Python Installation
For developers preferring a native environment:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'

# Initialize configuration and directories
tlmc init

# Set database connections
export TLMC_PG_URL="postgresql://tlmc:tlmc@127.0.0.1:5432/tlmc"
export TLMC_REDIS_URL="redis://127.0.0.1:6379/0"

# Prepare database and run demo
tlmc db upgrade
tlmc demo
```

Sources: [core/README.zh-CN.md:85-100](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L85-L100)

## Core Engine Configuration

The core engine (`tlmc`) uses a 4-layer AI routing system and requires specific environment variables or a `SK/sk.json` file (permissions `0600`).

### Essential Environment Variables
| Variable | Description |
| :--- | :--- |
| `TLMC_PG_URL` | PostgreSQL connection string |
| `TLMC_REDIS_URL` | Redis connection string |
| `TLMC_ACCOUNT_MASTER_KEY` | Key for AES-256-GCM credential encryption |
| `TLMC_CONTROL_HMAC_KEY` | Key for signing Redis Streams control messages |

Sources: [core/README.zh-CN.md:105-115](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L105-L115), [core/README.md:155-165](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L155-L165)

### Workspace Structure
When a task is created, the system initializes a directory structure to isolate the prover and reviewer.

```mermaid
graph TD
    WS[Task Workspace]
    WS --> P["problem/"]
    P --> OM[ORIGINAL.md]
    WS --> S["submission/"]
    S --> L["lean/"]
    S --> RT[report.tex]
    WS --> AM[AGENTS.md]
    WS --> RM[RULES.md]
```
Sources: [core/src/tlmc/workspace.py:95-110](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/workspace.py#L95-L110), [core/templates/AGENTS.task.md:1-15](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.task.md#L1-L15)

## Client Setup

### Web Dashboard (React + Vite)
The dashboard provides a visual interface for monitoring tasks, AI usage, and PR status.

1. **Local Dev:**
   ```bash
   cd The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend
   npm install
   npm run dev
   ```
2. **Access:** Default at `http://127.0.0.1:5173`. It proxies API requests to the Django backend at port `8011`.

Sources: [dashboard-frontend/README.md:1-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/README.md#L1-L30)

### Terminal TUI (Rich + Textual)
A cross-platform terminal client with 100% functional parity with the web dashboard.

1. **Installation:**
   ```bash
   cd The-Last-Math-Competition-AutoSolver-Terminal
   pip install -e .
   tlmc-terminal
   ```
2. **Features:** Supports native OS credential storage (Keychain/Windows Vault) and bilingual UI (EN/ZH).

Sources: [terminal/README.md:1-30](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/README.md#L1-L30), [terminal/src/tlmc_terminal/i18n/en.py:462-480](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/i18n/en.py#L462-L480)

## Operational Workflow

Once the system is running, the standard workflow involves syncing problems and managing the submission gate.

### 1. Sync and Triage
```bash
tlmc sync
tlmc status
```
This fetches new conjectures from the upstream repository and populates the local database.

### 2. Background Services
Services will not autostart unless the safety lock is removed:
```bash
touch var/autostart
docker compose up -d
```

### 3. Manual Submission Gate
The system enforces a deterministic gate. Even if the AI "passes" a proof, a human must approve the final submission.
```bash
# Inspect the task
tlmc task show <task_id>

# Approve and submit PR to GitHub
tlmc submit <task_id>
```

Sources: [core/README.md:139-155](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L139-L155), [core/README.zh-CN.md:135-150](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L135-L150), [core/templates/AGENTS.review.md:1-25](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/templates/AGENTS.review.md#L1-L25)

## Summary
Setting up TLMC AutoSolver requires initializing the core Python engine, configuring PostgreSQL and Redis, and choosing a client interface (Web or Terminal). The system prioritizes safety through a "Zero Paid Accounts" demo mode and a mandatory manual submission gate (`tlmc submit`) to ensure quality control before opening upstream Pull Requests.

---

## Related Chapters

- [Infrastructure & Docker Deployment](./12-infrastructure-deployment.md)
