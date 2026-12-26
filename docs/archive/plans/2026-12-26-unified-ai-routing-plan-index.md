# Unified AI Routing, Provider/Model Catalog & Account Governance — Implementation Plan Index

**Design Specs:**
- English (canonical): `docs/design/2026-12-26-unified-ai-routing-and-account-design.md`
- Simplified Chinese: `docs/design/2026-12-26-unified-ai-routing-and-account-design.zh-CN.md`

| Stage | Plan File | Target Repositories | Dependencies |
|---|---|---|---|
| **Stage 1** | [Core Schema, 6-Rate Costing & Routing Engine](2026-12-26-stage1-core-schema-costing-and-routing-engine.md) | `The-Last-Math-Competition-AutoSolver` | None |
| **Stage 2** | [Control RPC, Flattened CLI & Dashboard Server](2026-12-26-stage2-control-rpc-cli-and-dashboard-server.md) | `The-Last-Math-Competition-AutoSolver` + `The-Last-Math-Competition-AutoSolver-Dashboard-Server` | Stage 1 |
| **Stage 3** | [Web Dashboard Frontend (`AI & Routing` + `GitHub` + Slimmed `Config`)](2026-12-26-stage3-web-dashboard-frontend.md) | `The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend` | Stage 2 |
| **Stage 4** | [Terminal TUI Parity (`AI & Routing` + `GitHub` + Slimmed `Config`)](2026-12-26-stage4-terminal-tui.md) | `The-Last-Math-Competition-AutoSolver-Terminal` | Stage 2 (can run in parallel with Stage 3) |

---

## Execution Order & Git Submodule Workflow

1. **Stage 1 (`AutoSolver` Core):**
   - Lands Alembic migration `0008_unified_ai_routing.py` (`down_revision = "0007"`), creating `tlmc.providers`, `tlmc.provider_models` (with 6 pricing columns including `cache_write_30m_per_1m_usd` and `cache_write_12h_per_1m_usd`), `tlmc.agent_profiles`, `tlmc.profile_accounts`, `tlmc.role_routes`, `tlmc.role_route_steps`, `tlmc.github_accounts`, and `tlmc.routing_revisions`, while migrating existing `tlmc.accounts` and `tlmc.tasks` with zero credential re-login.
   - Expands `TokenUsage` to 6 buckets (`input`, `output`, `cache_hit`, `cache_miss`, `cache_write_30m`, `cache_write_12h`), classifying `<= 1800s` vs `> 1800s` cache writes, defaulting unclassified cache writes to `12h`, preventing double-billing of cache writes inside `cache_miss_tokens`, and freezing `cost_usd` on `tlmc.agent_runs`.
   - Slims `config.json` (`Settings`) and runs an idempotent `migrate_legacy_config()` importer (`config.json` -> PostgreSQL + `config.json.pre-v2.bak`).
   - Replaces rigid 6-column `Task` pinning and `single_account` runtime fallback with `RoutingEngine`, Redis generation cache `tlmc:routing:gen`, `GitHubAccountPool`, `worker.py` Soft Session Affinity, 3-tier `review.independence`, and `ManagedAgentSummarizer` leasing the `"rework"` role.
2. **Stage 2 (`AutoSolver` Control/CLI + `Dashboard-Server`):**
   - Exposes `routing.capabilities`, `providers.*`, `accounts.*` (inference-only), `profiles.*`, `roles.*`, `github.*`, `routing.export|import|revisions`, and `tasks.pin|unpin` over the HMAC-signed Redis Streams control channel, and updates `ctx.*` / `tasks.*` queries with 6-bucket cache metrics and `cost_usd`.
   - Replaces legacy CLI commands with flattened `tlmc provider`, `tlmc account`, `tlmc profile`, `tlmc role`, `tlmc github`, `tlmc routing`, and `tlmc task pin|unpin`.
   - Updates `Dashboard-Server/dashboard/facade.py` allow-listed REST routes and `_REDACTED_BODY_KEYS` (`coding_plan_key`, `monitor_api_key`, `api_key`, `oauth_token`, `token`).
3. **Stage 3 (`Dashboard-Server-Frontend`):**
   - Replaces `#/accounts` with the 4-tab `#/routing` (`AI & Routing`) workbench (`Providers & Models` with 6-column pricing editor, `Accounts`, `Profiles`, `Role Routing`), adds `#/github` (`GitHub` integration pool), slims `#/config` (removing `Sync All Tasks`, `AgentProfilesEditor`, and `FallbackChainEditor`), and renders 6-bucket cache tokens + `$cost_usd` in `TaskDetailPage` / `AgentRunTraceSheet`.
4. **Stage 4 (`Terminal`):**
   - Brings `The-Last-Math-Competition-AutoSolver-Terminal` to 1:1 parity with Stage 2 & Stage 3 (`[7] AI & Routing` 4-tab view + modals, `[g] GitHub` view, `[0] Config` slimmed view, `Pin/Unpin` task modal, and 6-bucket cache/cost trace drawer).
5. **Submodule Commit Hygiene:**
   - Commit and run test suites inside each submodule (`The-Last-Math-Competition-AutoSolver-Dashboard-Server`, `The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend`, `The-Last-Math-Competition-AutoSolver-Terminal`) first, then commit submodule pointer updates in the root `The-Last-Math-Competition-AutoSolver` repository.

---

## Cross-Stage Contract Invariants

- **PostgreSQL Single Source of Truth:** `providers`, `provider_models`, `accounts`, `agent_profiles`, `profile_accounts`, `role_routes`, `role_route_steps`, and `github_accounts` live exclusively in PostgreSQL. Active links enforce `ON DELETE RESTRICT`; historical audit rows (`agent_runs`, `rounds`, `tasks`, `submissions`) enforce `ON DELETE SET NULL` + snapshot name columns.
- **6-Rate Pricing & Explicit-Zero Semantics:** Across DB, Python, Django REST, TypeScript, and Textual, `0` / `0.0` on any of `(input_per_1m_usd, output_per_1m_usd, cache_hit_per_1m_usd, cache_miss_per_1m_usd, cache_write_30m_per_1m_usd, cache_write_12h_per_1m_usd)` means **$0.00 / 1M tokens (free)**; only `null` triggers the fallback chain (`miss -> input -> 0`, `hit -> miss`, `write_12h -> miss`, `write_30m -> write_12h`).
- **Default-to-12h Cache-Write Attribution:** Any cache-creation/write token count without an explicit `<= 1800s` (`5m`/`15m`/`30m`) vs `> 1800s` (`1h`/`12h`/`24h`) TTL tag is recorded in `cache_write_12h_tokens` and billed at `eff_w12h`. `cache_miss_tokens` records pure uncached non-write input tokens only.
- **Zero Plaintext Secret Leakage:** Read RPCs and `routing.export` over HTTP/Redis never emit encrypted envelopes, hashes, API keys, Coding Plan keys, OAuth tokens, or GitHub PATs. `--with-encrypted-secrets` bundle export/import is CLI-only.
- **Z.ai Safety Rule:** Never call `POST /api/v1/coding-plan/reset/status`.

---

## End-to-End Verification Checklist

```bash
# 1. AutoSolver Core, Control RPC & CLI
ruff check src tests migrations
.venv/bin/pytest
TLMC_TEST_PG_URL=postgresql://tlmc:tlmc@localhost:5435/tlmc .venv/bin/pytest -m integration
gitleaks detect --config .gitleaks.toml --no-banner

# 2. Dashboard-Server (Django ASGI Facade)
cd The-Last-Math-Competition-AutoSolver-Dashboard-Server
ruff check .
.venv/bin/python manage.py check
.venv/bin/python manage.py makemigrations --check --dry-run
.venv/bin/python manage.py test
gitleaks detect --config ../.gitleaks.toml --no-banner

# 3. Dashboard-Server-Frontend (React + TypeScript + Vitest)
cd ../The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend
npm test
npm run build
gitleaks detect --config ../.gitleaks.toml --no-banner

# 4. Terminal TUI (Textual + Pytest)
cd ../The-Last-Math-Competition-AutoSolver-Terminal
ruff check src tests
.venv/bin/pytest
gitleaks detect --config ../.gitleaks.toml --no-banner
```
