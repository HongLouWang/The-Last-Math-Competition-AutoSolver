---
title: "Quickstart & Installation"
outline: deep
---

# Quickstart & Installation

<details>
<summary>Relevant Source Files</summary>

- [`README.md`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md)
- [`compose.yaml`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/compose.yaml)
- [`requirements.txt`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/requirements.txt)

</details>

This guide provides instructions for setting up the `tlmc-core` environment, an automated pipeline designed to solve mathematical conjectures using AI agents. The system integrates Lean 4 for formal verification, LaTeX for reporting, and a multi-layer routing system for AI model providers. Users can choose between a containerized Docker deployment or a local Python-based installation.

## Installation Methods

The project supports two primary installation paths depending on the user's need for pre-configured toolchains (Lean 4 and LaTeX) or a lightweight local setup.

### Option A: Docker Deployment (Recommended)
This method is recommended as it includes the full Lean 4 and LaTeX toolchain pre-installed. It utilizes `docker compose` to manage the application and its dependencies (PostgreSQL and Redis).

```bash
# One-click initialization and demo run
./scripts/deploy.sh --demo

# Manual step-by-step deployment
docker compose up -d postgres redis
docker compose run --rm app tlmc db upgrade
docker compose run --rm app tlmc doctor --offline --require-toolchain
```
Sources: [README.md:54-65](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L54-L65), [README.zh-CN.md:78-88](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L78-L88)

### Option B: Local Python Installation
Requires Python 3.12+, a running PostgreSQL instance, and a Redis server. This "fast mode" is suitable for developers who already have the necessary infrastructure.

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e '.[dev]'

# Initialize configuration and secrets
.venv/bin/tlmc init

# Set database connection strings
export TLMC_PG_URL="postgresql://tlmc:tlmc@127.0.0.1:5432/tlmc"
export TLMC_REDIS_URL="redis://127.0.0.1:6379/0"

.venv/bin/tlmc db upgrade
.venv/bin/tlmc doctor --offline
```
Sources: [README.md:96-113](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L96-L113), [AGENTS.md:31-37](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L31-L37)

## System Initialization Logic

The `tlmc init` command is the entry point for setting up a new workspace. It creates the necessary directory structure and configuration files with safe defaults.

### Workspace Components
When `init_workspace` is executed, it generates the following:
- `config.json`: General application settings (defaults to `dry_run: true`).
- `SK/sk.json`: Sensitive credentials (stored with `0600` permissions).
- `var/`: Directory for runtime data, logs, and task workspaces.

Sources: [src/tlmc/doctor.py:61-85](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/doctor.py#L61-L85), [src/tlmc/cli.py:258-275](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/cli.py#L258-L275)

### Initialization Flow
The following diagram illustrates the bootstrap process performed by the CLI:

```mermaid
graph TD
    Start[tlmc init]
    CheckPaths{Check paths}
    TplRoot[Identify template root]
    GenConfig[Create config.json]
    GenSecrets["Create SK/sk.json"]
    GenVar["Create var/ dir"]
    End[Initialization Complete]

    Start --> CheckPaths
    CheckPaths --> TplRoot
    TplRoot --> GenConfig
    GenConfig --> GenSecrets
    GenSecrets --> GenVar
    GenVar --> End
```
Sources: [src/tlmc/doctor.py:61-85](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/doctor.py#L61-L85)

## Environment Verification

The `tlmc doctor` command performs a series of diagnostic checks to ensure the environment is ready for operation. It verifies database connectivity, toolchain availability, and filesystem sandbox capabilities.

| Check Category | Description | Status Indicators |
| :--- | :--- | :--- |
| **PostgreSQL** | Verifies connection and schema version. | OK / FAIL |
| **Redis** | Verifies connection and heartbeat. | OK / FAIL |
| **Toolchain** | Checks for `lake` (Lean) and `latexmk`. | OK / WARN / FAIL |
| **Sandbox** | Checks for available filesystem isolation. | OK / WARN |

Sources: [src/tlmc/doctor.py:35-50](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/doctor.py#L35-L50), [README.zh-CN.md:109-111](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L109-L111)

## Running the Demo

The system provides a `tlmc demo` command to verify the full worker pipeline without requiring paid AI accounts or large Mathlib downloads.

### Demo Execution Sequence
The demo simulates a two-round solving process:
1. **Round 1:** The prover produces a proof containing a `sorry` token, which is caught by the deterministic gate.
2. **Round 2:** The prover "fixes" the proof, which then passes verification and is approved by a simulated independent reviewer.

```mermaid
sequenceDiagram
    participant E as Engine
    participant W as Worker
    participant G as Deterministic Gate
    participant R as Reviewer

    E->>+W: Start Demo Task
    W->>W: Round 1: Generate proof with 'sorry'
    W->>+G: Submit for check
    G-->>W: Reject (Forbidden Token)
    deactivate W
    W->>W: Round 2: Generate valid proof
    W->>+G: Submit for check
    G-->>W: Pass (Valid)
    W->>+R: Request Independent Review
    R-->>W: Pass (Approved)
    W-->>E: Task READY_TO_SUBMIT
```
Sources: [src/tlmc/demo.py:167-217](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/demo.py#L167-L217), [README.md:49-52](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L49-L52)

## Configuration and Secrets

Configuration is split between non-sensitive settings and encrypted/protected secrets.

### Configuration Files
- **`config.json`**: Contains operational settings like `dry_run`, `isolation` levels, and `review` parameters.
- **`SK/sk.json`**: Contains lowercase JSON secret keys (`pg_url`, `redis_url`, `account_master_key` for AES-256-GCM credential encryption, and `control_hmac_key` for Redis control RPC signing; overridden by `TLMC_*` environment variables).

Sources: [src/tlmc/doctor.py:61-85](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/doctor.py#L61-L85), [README.zh-CN.md:119-122](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.zh-CN.md#L119-L122), [AGENTS.md:17-21](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L17-L21)

### Environment Variables
Environment variables always take precedence over values defined in `SK/sk.json`. Key variables include:
- `TLMC_PG_URL`: PostgreSQL connection string.
- `TLMC_REDIS_URL`: Redis connection string.
- `TLMC_ACCOUNT_MASTER_KEY`: Master key for credential encryption.

Sources: [README.md:120-123](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/README.md#L120-L123), [src/tlmc/cli.py:258-265](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/cli.py#L258-L265)

## Lean 4 Toolchain Setup

The system manages a prebuilt Mathlib template to ensure that individual task workspaces can be initialized quickly without network access.

```python
def ensure_template(cfg: LeanCfg, root: Path | None = None, runner: Runner = run_cmd) -> Path:
    # ... logic to check stamp and existence ...
    (root / "lean-toolchain").write_text(cfg.toolchain + "\n")
    (root / "lakefile.toml").write_text(render_lakefile(cfg.mathlib_tag))
    _step(runner, ["lake", "update"], root, 3600)
    _step(runner, ["lake", "exe", "cache", "get"], root, 3600)
    _step(runner, ["lake", "build"], root, 7200)
    return root
```
Sources: [src/tlmc/lean_template.py:40-58](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/lean_template.py#L40-L58)

## Summary

The `tlmc-core` installation process is designed to be robust yet flexible, offering a containerized environment for immediate use or a local setup for development. By utilizing `tlmc init`, `tlmc db upgrade`, and `tlmc doctor`, users can establish a verified environment with deterministic safeguards and crash-resilient state management before running real conjectures.

---

## Related Chapters

- [Deployment & Infrastructure](./11-deployment-infrastructure.md)
