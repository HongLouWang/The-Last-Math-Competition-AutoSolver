# TLMC AutoSolver (`tlmc`)

[中文版](./README.zh-CN.md) | [Architecture Wiki (GitHub Pages)](https://honglouwang.github.io/The-Last-Math-Competition-AutoSolver/) | [In-Repo Wiki (`docs/wiki/`)](./docs/wiki/index.md)

An **unofficial** autonomous proving, deterministic verification, and independent review pipeline for
[The Last Math Competition](https://github.com/RSI-Labs/The-Last-Math-Competition).

> **Disclaimer:** This project is not affiliated with, endorsed by, or maintained by RSI-Labs.
> Safe defaults are enforced out of the box (`dry_run: true`, `submit.mode: "manual"`): the pipeline
> will **never** push branches or open pull requests upstream unless you explicitly disable dry-run
> and approve submissions. Please review every generated proof before submitting and respect the
> competition rules and the terms of service of any AI provider you connect.

---

## Architecture

Each conjecture is processed by an isolated per-task worker state machine:

```
Upstream Mirror ──▶ Scheduler ──▶ Worker (per task)
                                    │
                                    ▼
                        1. Prover (Lean 4 + LaTeX)
                                    │
                                    ▼
                        2. Deterministic Checker
                           (forbidden tokens, `lake build`,
                            `#print axioms`, `latexmk`, layout)
                                    │
                       ┌────────────┴────────────┐
                     fail                       pass
                       │                         │
                       ▼                         ▼
                  next round          3. Isolated Reviewer
                 (with feedback)      (fresh sandbox, no prover
                       ▲               memory, distinct provider)
                       │                         │
                       └──── reject ─────────────┤
                                               accept
                                                 │
                                                 ▼
                                      4. READY_TO_SUBMIT
                                    (manual `tlmc submit` gate)
```

Key design choices:
- **Deterministic gate before AI review:** `sorry`, `admit`, `native_decide`, custom `axiom`, `unsafe`, `implemented_by`, `extern`, `opaque`, build failures, extra axioms, or LaTeX errors are rejected locally without spending reviewer quota.
- **Independent reviewer sandbox:** `var/reviews/<task>/round-<n>/` strips prover memory, session transcripts, `result.json`, and `tlmc ctx`, and defaults to a different model provider (`review.independence: "distinct_provider"`).
- **Crash-resilient state:** Persistent state lives in PostgreSQL (`tlmc` schema via Alembic); heartbeats, locks, build semaphores, and account leases live in Redis.

---

## 5-Minute Quickstart (Zero Paid Accounts)

You can run the full 2-round worker pipeline (Round 1 rejected by `sorry` check → Round 2 fixed, verified, and approved by an isolated reviewer) without any API keys, GitHub tokens, or Mathlib downloads.

### Option A: One-Click Docker Deployment (recommended — includes real Lean 4 + LaTeX)

```bash
# 1. One-click deploy (generates .env, config.json, and SK/sk.json, runs db upgrade & doctor)
./scripts/deploy.sh --demo

# Or step-by-step with Docker Compose directly:
docker compose up -d postgres redis
docker compose run --rm app tlmc db upgrade
docker compose run --rm app tlmc doctor --offline --require-toolchain
docker compose run --rm app tlmc demo --real-toolchain
```

To deploy **standalone PostgreSQL and Redis containers** separately, or connect `tlmc` to **your own existing PostgreSQL & Redis**:

```bash
# Deploy only standalone PostgreSQL + Redis containers (docker/infra/compose.yaml)
./scripts/deploy.sh --infra-only

# Deploy only the app container against custom / external PostgreSQL & Redis
./scripts/deploy.sh --external-db \
  --pg-url "postgresql://tlmc:CHANGE_ME@127.0.0.1:5432/tlmc" \
  --redis-url "redis://:CHANGE_ME@127.0.0.1:6379/0"
```

You can also customize connections via `.env` (see `.env.example`), `TLMC_PG_URL` / `TLMC_REDIS_URL`, discrete host variables (`TLMC_PG_HOST`, `TLMC_REDIS_HOST`, etc.), or `SK/sk.json` (`tlmc init --pg-url ... --redis-url ...`). See [Operations & Multi-Account Manager](docs/operations.md) for details.

### Option B: Local Python 3.12+ (fast mode)

Requires Python 3.12+, a reachable PostgreSQL instance, and Redis:

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e '.[dev]'

# Generate safe config.json + SK/sk.json (0600) + var/
.venv/bin/tlmc init

# Either edit SK/sk.json or pass URLs via environment variables:
export TLMC_PG_URL="postgresql://tlmc:tlmc@127.0.0.1:5432/tlmc"
export TLMC_REDIS_URL="redis://127.0.0.1:6379/0"

.venv/bin/tlmc db upgrade
.venv/bin/tlmc doctor --offline
.venv/bin/tlmc demo
```

---

## Running Against Real Conjectures

1. Fork [RSI-Labs/The-Last-Math-Competition](https://github.com/RSI-Labs/The-Last-Math-Competition) on GitHub.
2. Provide infrastructure secrets via `SK/sk.json` (mode `0600`, git-ignored) or environment variables (`TLMC_PG_URL`, `TLMC_REDIS_URL`, `TLMC_ACCOUNT_MASTER_KEY`, `TLMC_CONTROL_HMAC_KEY`). Environment variables always take precedence over `SK/sk.json`.
3. Apply database migrations (which also seed the 5 built-in subscription providers, default profiles, and role routes):
   ```bash
   tlmc db upgrade
   ```
4. Install the agent CLI(s) you plan to use (`zcode`, `opencode`, `mcode`, `agy`, `claudecode`, and/or `codex`), then register your inference and GitHub accounts in PostgreSQL (credentials are encrypted with AES-256-GCM):
   ```bash
   # Import existing local CLI logins & SK/sk.json tokens, or add accounts directly:
   tlmc account import-ambient
   tlmc account login zai_sub --name zai-1
   tlmc account login agy --name agy-1

   # Optional: register a metered API provider (e.g. deepseek, openrouter, openai, anthropic, gemini)
   tlmc provider add --preset deepseek
   printf '%s\n' "$DEEPSEEK_API_KEY" | tlmc account add ds-1 --provider deepseek --api-key-stdin

   # Register a GitHub account for upstream sync and PR submission:
   printf '%s\n' "$GITHUB_PAT" | tlmc github add gh-main \
     --github-id <your-github-id> --fork <your-github-id>/The-Last-Math-Competition \
     --sync --submit --token-stdin

   # Inspect seeded profiles/role routes and verify environment health:
   tlmc role list
   tlmc doctor
   ```
5. Sync upstream conjectures and inspect status:
   ```bash
   tlmc sync
   tlmc status
   tlmc stats   # problem outcomes and AI usage statistics
   ```
6. Start the background services (opt-in safety lock — services will not autostart until `var/autostart` exists):
   ```bash
   touch var/autostart
   docker compose up -d
   ```
7. When a task reaches `READY_TO_SUBMIT`, inspect its workspace under `var/runs/<problem>/<task>/submission/`, verify the Lean proof and `report.pdf`, and only then approve submission:
   ```bash
   tlmc task show <task_id>
   tlmc submit <task_id>
   ```

---

## Companion Clients (Optional Submodules)

Initialize optional monitoring & control clients with `git submodule update --init --recursive`:

- **[Dashboard Server](The-Last-Math-Competition-AutoSolver-Dashboard-Server/README.md)** — Django + Uvicorn (ASGI) API server communicating with AutoSolver over the signed Redis Streams control channel (`tlmc:ctl:*`), including a built-in stateless Streamable HTTP MCP server at `/mcp` (77 1:1 tools + `tlmc://*` resources).
- **[Dashboard Frontend](The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/README.md)** — React + TypeScript + Vite web UI with bilingual (`en`/`zh`) support, dark/light themes, and zero-CDN self-hosted assets.
- **[Terminal TUI](The-Last-Math-Competition-AutoSolver-Terminal/README.md)** — Cross-platform Python Rich + Textual terminal client with full web dashboard parity, native OS keyring storage, and standalone executables.

---

## Documentation

- **[Project Architecture Wiki (DeepWiki)](https://honglouwang.github.io/The-Last-Math-Competition-AutoSolver/)** ([中文](https://honglouwang.github.io/The-Last-Math-Competition-AutoSolver/zh/) | [In-Repo Markdown](docs/wiki/index.md)) — Interactive Mermaid diagrams and source-linked chapters covering the unified Full-Stack topology, Core Engine (`tlmc`), Dashboard Server (`/mcp`), Web Frontend, and Terminal TUI.
- [Operations & Unified AI Routing Guide](docs/operations.md) ([中文](docs/operations.zh-CN.md)) — Docker deployment, supervisord control, environment variables, 4-layer AI routing (`provider`/`account`/`profile`/`role`), 6-rate model pricing, GitHub pool, PR rework, and Redis control channel.
- [Threat Model & Safety](docs/threat-model.md) ([中文](docs/threat-model.zh-CN.md)) — Prompt injection boundaries, sandbox isolation, and submission safeguards.
- [Design Specifications](docs/design/README.md) ([中文](docs/design/README.zh-CN.md)) — Core pipeline architecture, unified 4-layer AI routing & 6-rate costing spec, PR rework, and Dashboard v2 design docs.
- [Developer & Agent Guide](AGENTS.md) ([中文](AGENTS.zh-CN.md)) — Conventions, process layout, database schema, and test commands.

---

## Development

```bash
.venv/bin/pytest                                               # unit tests (no Postgres/network)
TLMC_TEST_PG_URL=postgresql://... .venv/bin/pytest -m integration  # integration tests
.venv/bin/ruff check src tests                                 # lint
```

---

## License

This project is licensed under the [GNU General Public License v3.0 (GPL-3.0)](./LICENSE).
