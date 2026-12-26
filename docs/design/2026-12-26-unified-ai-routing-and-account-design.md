# TLMC AutoSolver — Unified AI Routing, Provider/Model Catalog, and Account Governance Design Spec

[中文版](./2026-12-26-unified-ai-routing-and-account-design.zh-CN.md)

- **Date:** 2026-12-26
- **Status:** Implemented (Stages 1–4 landed across AutoSolver, Dashboard-Server, Frontend, and Terminal)
- **Evolves / Supersedes:**
  - `docs/design/2026-12-23-account-manager-design.md`
  - `docs/design/2026-12-26-decouple-coding-agent-and-account-design.md`
- **Scope:** Full-stack architectural redesign across:
  1. `The-Last-Math-Competition-AutoSolver` (PostgreSQL schema, routing/quota/cost engine, `worker`, `pr-rework`, Control RPC, CLI)
  2. `The-Last-Math-Competition-AutoSolver-Dashboard-Server` (Django REST facade & audit actions)
  3. `The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend` (React SPA `AI & Routing` workbench, `GitHub` view, slimmed `Config`)
  4. `The-Last-Math-Competition-AutoSolver-Terminal` (Textual TUI parity across `AI & Routing`, `GitHub`, and slimmed `Config`)

---

## 1. Forensic Diagnosis & Design Goals

### 1.1 Root Causes of Current Complexity

Auditing the existing implementation across `src/tlmc/`, `Dashboard-Server-Frontend`, and `Terminal` identified seven structural root causes behind configuration and operational friction:

| # | Symptom / Pain Point | Root Cause in Current Codebase | Architectural Resolution |
|---|---|---|---|
| 1 | **Conflated `provider` ontology** | `AccountProviderId` mixes protocol adapters (`openai_compat`, `anthropic_compat`, `gemini_api`), vendor platforms (`agy`, `zai`, `minimax`, `claude_sub`, `codex_sub`), and Git hosting (`github`). Two distinct vendors (e.g., DeepSeek and OpenRouter) both map to `openai_compat`, breaking `review.require_distinct_provider` and forcing manual account/model allowlists. | Introduce first-class `tlmc.providers` rows separating **5 built-in subscription providers** from **named custom/preset metered API providers** (each with its own slug, protocol, `base_url`, and model catalog). |
| 2 | **Four-way overlapping routing filters** | Account eligibility is simultaneously filtered by `Account.roles`, `Account.metadata.models` (CSV), `AgentProfile.account_provider` + `AgentProfile.accounts` (CSV), and `RoleCfg` inline/fallback specs. | Enforce a single top-down chain: `RoleRoute` -> `AgentProfile` -> `Provider` -> `Account` pool. Remove `Account.roles` and `Account.models` completely (keep only an optional advanced `profile_accounts` subset pin on `AgentProfile`). |
| 3 | **Split-brain persistence (`PostgreSQL` vs `config.json`)** | Accounts, `base_url`, `models`, and `pricing` live in PostgreSQL (`/accounts`), while `agent_profiles`, `triage/prover/reviewer` bindings, and `quota.*` live in `config.json` (`/config`), preventing SQL foreign-key integrity and unified backup/export. | Consolidate **all** AI routing entities (`providers`, `provider_models`, `accounts`, `agent_profiles`, `role_routes`) and `github_accounts` into **PostgreSQL** as the single source of truth; slim `config.json` strictly to static daemon/system knobs. |
| 4 | **Heavy legacy compatibility baggage** | `RoleCfg` carries duplicate inline fields (`cli`, `model`, `reasoning_level`, `effort`, `thinking_effort`, `disable_thinking_effort`, `accounts`); `FallbackEntry` accepts a 3-way union; empty `tlmc.accounts` triggers an implicit `single_account` ambient host-home mode; `pr-rework` `AgentSummarizer` bypasses `AccountPool` altogether. | Clean break with automated migration: remove all legacy inline role fields, remove unused `disable_thinking_effort`, abolish `single_account` dual-track runtime mode (unifying on the managed pool with one-command `import-ambient`), and route `rework` through `AccountPool`. |
| 5 | **Account-level pricing & missing cache-write TTL tiers** | Pricing is stored per `Account` (`metadata_json.pricing`) rather than per `(Provider, Model)`, making multi-model API keys impossible to meter accurately. `parse_usage_tokens` also lumps cache-creation tokens into `cache_miss_tokens` and lacks 30-minute vs 12-hour cache-write pricing/metrics. | Move pricing to `tlmc.provider_models` with **6 explicit rate columns** (including `cache_write_30m_per_1m_usd` and `cache_write_12h_per_1m_usd`), track 30m/12h cache-write tokens (defaulting unclassified cache writes to 12h), and persist exact `cost_usd` on every `AgentRun`. |
| 6 | **Rigid `Task` pinning & manual `Sync All Tasks`** | `worker.py` copies 6 prover columns (`account_id`, `profile`, `coding_agent`, `provider`, `model`, `thinking_effort`) onto `tlmc.tasks` on Round 1, blocking automatic failover when an account hits quota/cooldown and requiring a manual `Sync All Tasks` reset whenever profiles change. | Replace rigid task freezing with **Live Policy Resolution + Soft Session Affinity**: resolve the latest `RoleRoute` on every round; reuse `--resume` only while `(provider_id, coding_agent)` matches and the affinity account is healthy, otherwise seamlessly start a fresh CLI session on the next available account/fallback using workspace files. |
| 7 | **Z.ai / MiniMax Coding Plan API-key quota bug** | `AccountRecord.is_api_key_account()` treats any account with `auth_mode == "api_key"` as unmetered pay-as-you-go, causing Z.ai Coding Plan subscription API keys (`/api/coding/paas/v4`) to skip 5h/weekly subscription quota checks. | Separate `Provider.kind` (`subscription` vs `metered_api`) from `Account.auth_method` (`cli_oauth` vs `coding_plan_key` vs `api_key`). `zai_sub` and `minimax_sub` accept both `cli_oauth` and `coding_plan_key` while always enforcing subscription quota governance. |

### 1.2 Goals

1. **Orthogonal Four-Layer AI Domain Model:** Cleanly separate `Provider` (vendor endpoint + billing kind + model catalog), `Account` (encrypted credentials + quota/budget/concurrency), `AgentProfile` (`coding_agent` + `provider_id` + `model_id` + `thinking_effort`), and `RoleRoute` (`triage`, `prover`, `reviewer`, `rework` ordered profile chains + quota floors + selection policy).
2. **Dedicated GitHub Integration Domain:** Extract GitHub PATs and fork targets out of `tlmc.accounts` into `tlmc.github_accounts` with dedicated sync/submit governance, connection testing, CLI commands, and UI views.
3. **PostgreSQL Single Source of Truth with Relational Integrity:** Enforce `ON DELETE RESTRICT` across active routing references (`Provider` <- `Account` / `AgentProfile` <- `RoleRouteStep`) and `ON DELETE SET NULL` + immutable snapshot columns on historical audit tables (`agent_runs`, `rounds`, `tasks`), backed by a Redis generation counter (`tlmc:routing:gen`) for sub-millisecond daemon hot-reload.
4. **6-Rate Per-Model Pricing & 30m/12h Cache-Write Accounting:** Support `input`, `output`, `cache_hit`, `cache_miss`, `cache_write_30m`, and `cache_write_12h` rates (where explicit `0` means free and `NULL` falls back), classify 30m vs 12h cache-write tokens across CLIs (defaulting ambiguous cache writes to 12h), and persist `cost_usd` per `AgentRun`.
5. **Soft Session Affinity & Zero-Touch Policy Updates:** Make profile/role edits apply immediately to all non-running tasks without manual `Sync All Tasks`, while preserving CLI session continuity whenever the affinity account remains compatible and healthy.
6. **Turnkey Migration & Portable Bundles:** Provide an automated migration from existing `tlmc.accounts` + `config.json`, seeded defaults on fresh installs, `import-ambient` onboarding, and dual-mode `tlmc routing export/import` (redacted topology JSON for Git vs encrypted full bundle for cross-host migration).

### 1.3 Non-Goals & Preserved Safety Invariants

- **No solver HTTP listener:** `tlmc` continues to expose zero HTTP ports; all Dashboard/Terminal mutations traverse HMAC-SHA256 signed Redis Streams (`tlmc:ctl:*`).
- **Zero plaintext secret leakage:** Credentials remain encrypted with AES-256-GCM (`account_master_key` / `TLMC_ACCOUNT_MASTER_KEY`), materialized only into `0700` account sandboxes or ephemeral `0600` per-invocation config overlays unlinked in `finally:`, and never passed on `argv` or returned by read RPCs.
- **Proprietary CLI compliance lock preserved:** `agy`, `claudecode`, and `codex` remain strictly locked to their respective built-in subscription providers (`agy`, `claude_sub`, `codex_sub`) with third-party API environment variables stripped.
- **Z.ai reset endpoint prohibition:** Never call `POST /api/v1/coding-plan/reset/status`.
- **Safe defaults preserved:** `dry_run: true` and `submit.mode: "manual"` remain the defaults in `config.example.json`.

---

## 2. Canonical Domain Architecture

### 2.1 Four-Layer AI Routing + Dedicated GitHub Pool

```mermaid
erDiagram
    PROVIDERS ||--o{ PROVIDER_MODELS : "owns catalog & 6-rate pricing"
    PROVIDERS ||--o{ ACCOUNTS : "pools credentials (RESTRICT)"
    PROVIDERS ||--o{ AGENT_PROFILES : "supplies endpoint (RESTRICT)"
    PROVIDER_MODELS ||--o{ AGENT_PROFILES : "validates model_id (RESTRICT)"
    AGENT_PROFILES ||--o{ PROFILE_ACCOUNTS : "optional account subset"
    ACCOUNTS ||--o{ PROFILE_ACCOUNTS : "pinned in subset (RESTRICT)"
    ROLE_ROUTES ||--|{ ROLE_ROUTE_STEPS : "ordered primary + fallbacks"
    AGENT_PROFILES ||--o{ ROLE_ROUTE_STEPS : "referenced by step (RESTRICT)"
    ACCOUNTS |o--o{ AGENT_RUNS : "audited run (SET NULL + snapshot)"
    GITHUB_ACCOUNTS |o--o{ SUBMISSIONS : "fork PR identity (SET NULL)"
```

### 2.2 Entity Responsibility Matrix

| Layer | Entity (`tlmc.*`) | Owns | Explicitly Does NOT Own |
|---|---|---|---|
| **Layer 1** | **Provider** (`providers` + `provider_models`) | Slug `id`, `display_name`, `kind` (`subscription` \| `metered_api`), `is_builtin`, `protocol` / adapter type, `base_url`, non-secret `custom_headers`, registered `model_id` catalog, and 6 per-model USD token rates. | API keys, OAuth tokens, concurrency caps, pipeline roles, CLI `thinking_effort`. |
| **Layer 2** | **Account** (`accounts`) | `name`, `provider_id`, `auth_method` (`cli_oauth` \| `coding_plan_key` \| `api_key`), `region`, AES-256-GCM `encrypted_credentials`, health/cooldown state, `priority`, `max_concurrent`, subscription floors/token caps **or** metered daily/weekly USD budgets, `daily_request_limit`. | `roles` allowlists, `models` allowlists, token pricing, `base_url`, `wire_api`, GitHub tokens. |
| **Layer 3** | **Profile** (`agent_profiles` + `profile_accounts`) | Reusable execution preset: `name`, `coding_agent` (`zcode` \| `opencode` \| `mcode` \| `agy` \| `claudecode` \| `codex`), `provider_id`, `model_id`, native `thinking_effort` (`NULL` = omit/default), and optional `profile_accounts` subset allowlist. | Credentials, timeouts, quota floors, fallback ordering. |
| **Layer 4** | **Role Route** (`role_routes` + `role_route_steps`) | Pipeline stage policy for `triage`, `prover`, `reviewer`, `rework`: `enabled`, optional `follow_role` (e.g., `rework -> triage`), ordered profile chain `[step 0 = primary, step 1..k = fallbacks]`, `selection_policy`, subscription `weekly_min` / `five_hour_min` floors, `timeout_hours`. | Inline `cli`, inline `model`, inline `effort`/`reasoning_level`. |
| **Git Domain** | **GitHub Account** (`github_accounts`) | `name`, `github_id`, `fork_repo`, `can_sync`, `can_submit`, `encrypted_token`, `priority`, `max_concurrent`, `min_remaining_ratio`, REST/GraphQL rate-limit state. | Any LLM provider, model, or inference quota fields. |

### 2.3 Built-in Subscription Providers vs Preset/Custom Metered API Providers

1. **Five Built-in Subscription Providers (`kind = 'subscription'`, `is_builtin = true`, non-deletable):**

   | `provider_id` | Display Name | Allowed `auth_method` | Compatible `coding_agent`s | Quota / Governance |
   |---|---|---|---|---|
   | `agy` | Google Antigravity | `cli_oauth` (`agy login --no-browser`) | `agy` only | `agy usage --json` (`5h`, `weekly`) + token/request caps |
   | `claude_sub` | Claude Subscription | `cli_oauth` (`claude auth login` or `setup-token`) | `claudecode` only | Subscription cooldown/window + token/request caps |
   | `codex_sub` | ChatGPT / Codex Subscription | `cli_oauth` (`codex login --device-auth`) | `codex` only | `/backend-api/wham/usage` (`5h`, `weekly`) + token/request caps |
   | `zai_sub` | Z.ai / BigModel Coding Plan | `cli_oauth` (`zcode login`, optional `monitor_api_key`) **or** `coding_plan_key` (`/api/coding/paas/v4`) | `cli_oauth` -> `zcode` only;<br>`coding_plan_key` -> `zcode`, `opencode`, `mcode` | `/api/monitor/usage/quota/limit` + ZCode log fallback (`5h`, `weekly`) + token/request caps |
   | `minimax_sub` | MiniMax Coding Plan | `cli_oauth` (`mcode login`) **or** `coding_plan_key` (`api.minimax.io/anthropic` / `api.minimaxi.com/anthropic`) | `cli_oauth` -> `mcode` only;<br>`coding_plan_key` -> `mcode`, `zcode`, `opencode` | Subscription window/cooldown + token/request caps |

2. **User-Defined & One-Click Preset Metered API Providers (`kind = 'metered_api'`, `is_builtin = false`):**
   - Operators can create any number of named providers with unique slug `id` (matching `^[a-z][a-z0-9_-]{1,63}$`, e.g., `deepseek`, `openrouter`, `siliconflow`, `zai_api`, `minimax_api`, `openai`, `anthropic`, `gemini`).
   - Built-in UI/CLI templates pre-fill `protocol`, `base_url`, and common models/rates for: **DeepSeek**, **OpenRouter**, **Z.ai Open Platform (`/api/paas/v4`, Global & CN)**, **MiniMax Open Platform (Global & CN)**, **OpenAI**, **Anthropic API**, **Google Gemini AI Studio**, and **Custom OpenAI / Anthropic / Gemini Endpoint**.
   - Supported `protocol` values: `openai_chat`, `openai_responses`, `anthropic_messages`, `gemini`.
   - Compatible with all open Coding Agents (`zcode`, `opencode`, `mcode`) via per-run `0600` runtime config overlays.
   - Governed by per-model 6-rate USD pricing + per-account `daily_budget_usd` / `weekly_budget_usd` + `daily_request_limit`.

---

## 3. PostgreSQL Schema Specification (`tlmc` Schema, Alembic `0008`)

### 3.1 `tlmc.providers`

| Column | Type | Constraints / Default | Purpose |
|---|---|---|---|
| `id` | `VARCHAR(64)` | `PRIMARY KEY` | Stable slug (`agy`, `zai_sub`, `deepseek`, `openrouter`, ...) |
| `display_name` | `VARCHAR(128)` | `NOT NULL` | Human-readable label in UI/TUI/CLI |
| `kind` | `VARCHAR(24)` | `NOT NULL` (`'subscription'` \| `'metered_api'`) | Determines auth methods, quota vs USD budget governance, and UI form layout |
| `is_builtin` | `BOOLEAN` | `NOT NULL DEFAULT false` | `true` for the 5 built-in subscription providers; blocks deletion and protocol edits |
| `protocol` | `VARCHAR(32)` | `NOT NULL` | Built-in adapter ID (`agy`, `claude_sub`, `codex_sub`, `zai_sub`, `minimax_sub`) or wire protocol (`openai_chat`, `openai_responses`, `anthropic_messages`, `gemini`) |
| `base_url` | `TEXT` | `NULL` | Required for `metered_api` (normalized); `NULL` for built-in subscription providers (resolved per region/adapter) |
| `custom_headers` | `JSONB` | `NOT NULL DEFAULT '{}'::jsonb` | Optional non-secret static HTTP headers (e.g., `HTTP-Referer`, `X-Title`) |
| `enabled` | `BOOLEAN` | `NOT NULL DEFAULT true` | Master toggle to pause scheduling across an entire provider |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Creation timestamp |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Last modification timestamp |

### 3.2 `tlmc.provider_models`

| Column | Type | Constraints / Default | Purpose |
|---|---|---|---|
| `provider_id` | `VARCHAR(64)` | `PRIMARY KEY`, `FK -> providers(id) ON DELETE CASCADE ON UPDATE CASCADE` | Owning provider |
| `model_id` | `VARCHAR(128)` | `PRIMARY KEY` | Exact model identifier passed to CLI / API (`GLM-5.4`, `deepseek-reasoner`, ...) |
| `display_name` | `VARCHAR(128)` | `NULL` | Optional friendly alias |
| `input_per_1m_usd` | `DOUBLE PRECISION` | `NULL` (`>= 0`) | Standard uncached input rate ($ / 1M tokens); explicit `0` = free |
| `output_per_1m_usd` | `DOUBLE PRECISION` | `NULL` (`>= 0`) | Output completion rate ($ / 1M tokens); explicit `0` = free |
| `cache_hit_per_1m_usd` | `DOUBLE PRECISION` | `NULL` (`>= 0`) | Cache read / hit rate ($ / 1M tokens); `NULL` falls back to effective miss rate |
| `cache_miss_per_1m_usd` | `DOUBLE PRECISION` | `NULL` (`>= 0`) | Explicit cache-miss input rate ($ / 1M tokens); `NULL` falls back to `input_per_1m_usd` |
| `cache_write_30m_per_1m_usd` | `DOUBLE PRECISION` | `NULL` (`>= 0`) | **30-minute (short-TTL <= 30m) cache-write rate** ($ / 1M tokens); explicit `0` = free; `NULL` falls back to effective 12h write rate |
| `cache_write_12h_per_1m_usd` | `DOUBLE PRECISION` | `NULL` (`>= 0`) | **12-hour (long-TTL > 30m / default) cache-write rate** ($ / 1M tokens); explicit `0` = free; `NULL` falls back to effective miss rate |
| `source` | `VARCHAR(24)` | `NOT NULL DEFAULT 'manual'` | `'seed'` \| `'discovered'` \| `'manual'` \| `'auto_profile'` |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Creation timestamp |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Last modification timestamp |

> **Auto-Registration Invariant:** Saving an `AgentProfile` with `(provider_id, model_id)` atomically upserts `(provider_id, model_id)` into `tlmc.provider_models` (with `source = 'auto_profile'` and `NULL` pricing if absent) in the same database transaction before validating the composite foreign key. Deleting a `provider_model` row that is referenced by any `AgentProfile` is blocked by PostgreSQL `ON DELETE RESTRICT`.

### 3.3 `tlmc.accounts` (Pure Inference Credential & Quota Units)

| Column | Type | Constraints / Default | Purpose |
|---|---|---|---|
| `id` | `UUID` | `PRIMARY KEY` | Stable account UUID (used for sandbox directory & AES-GCM AAD) |
| `name` | `VARCHAR(64)` | `UNIQUE NOT NULL` | Operator-chosen slug (`^[A-Za-z0-9._-]{1,64}$`) |
| `provider_id` | `VARCHAR(64)` | `NOT NULL`, `FK -> providers(id) ON DELETE RESTRICT ON UPDATE CASCADE` | Owning LLM provider |
| `auth_method` | `VARCHAR(24)` | `NOT NULL` | `'cli_oauth'` \| `'coding_plan_key'` \| `'api_key'` |
| `region` | `VARCHAR(16)` | `NULL` | `'global'` \| `'cn'` (used by `zai_sub` and `minimax_sub` for endpoint/monitor routing) |
| `subject` | `VARCHAR(128)` | `NULL` | Inferred account email / user ID / masked key identifier |
| `priority` | `INTEGER` | `NOT NULL DEFAULT 100` | Lower number = higher priority under `priority_drain` and tie-breaking |
| `status` | `VARCHAR(24)` | `NOT NULL DEFAULT 'active'` | `'active'` \| `'cooldown'` \| `'needs_reauth'` \| `'disabled'` |
| `status_reason` | `TEXT` | `NULL` | Last error / cooldown / disable explanation |
| `cooldown_until` | `TIMESTAMPTZ` | `NULL` | Automatic recovery timestamp after `429` / quota exhaustion |
| `consecutive_rate_limits` | `INTEGER` | `NOT NULL DEFAULT 0` | Exponential backoff counter |
| `max_concurrent` | `INTEGER` | `NOT NULL DEFAULT 2` (`>= 1`) | Max simultaneous Redis leases |
| `weekly_min` | `DOUBLE PRECISION` | `NULL` (`0..1`) | Optional per-account override of Role's subscription weekly reserve floor |
| `five_hour_min` | `DOUBLE PRECISION` | `NULL` (`0..1`) | Optional per-account override of Role's subscription 5h reserve floor |
| `daily_token_limit` | `BIGINT` | `NULL` (`> 0`) | Optional local daily token cap (subscription accounts) |
| `weekly_token_limit` | `BIGINT` | `NULL` (`> 0`) | Optional local weekly token cap (subscription accounts) |
| `daily_budget_usd` | `DOUBLE PRECISION` | `NULL` (`> 0`) | Optional daily USD spend cap (metered API accounts, evaluated via `SUM(agent_runs.cost_usd)`) |
| `weekly_budget_usd` | `DOUBLE PRECISION` | `NULL` (`> 0`) | Optional weekly USD spend cap (metered API accounts, evaluated via `SUM(agent_runs.cost_usd)`) |
| `daily_request_limit` | `INTEGER` | `NULL` (`> 0`) | Optional daily invocation cap (all accounts) |
| `encrypted_credentials` | `TEXT` | `NOT NULL` | AES-256-GCM envelope |
| `credentials_sha256` | `VARCHAR(64)` | `NOT NULL` | Plaintext SHA-256 digest for sandbox change detection |
| `credentials_version` | `INTEGER` | `NOT NULL DEFAULT 1` | Monotonic rotation counter |
| `token_expires_at` | `TIMESTAMPTZ` | `NULL` | Inferred OAuth access-token expiry |
| `last_refreshed_at` | `TIMESTAMPTZ` | `NULL` | Last proactive refresh check |
| `last_quota_at` | `TIMESTAMPTZ` | `NULL` | Last remote quota probe |
| `last_used_at` | `TIMESTAMPTZ` | `NULL` | Last lease acquisition |
| `metadata_json` | `JSONB` | `NOT NULL DEFAULT '{}'::jsonb` | Diagnostic-only non-routing metadata (e.g., `has_monitor_api_key`, `base_url_override`) |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Creation timestamp |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Last modification timestamp |

### 3.4 `tlmc.agent_profiles` & `tlmc.profile_accounts`

`tlmc.agent_profiles`:

| Column | Type | Constraints / Default | Purpose |
|---|---|---|---|
| `name` | `VARCHAR(64)` | `PRIMARY KEY` | Reusable profile slug (`zcode-glm-max`, `opencode-deepseek-r1`, `agy-carbon-high`) |
| `coding_agent` | `VARCHAR(16)` | `NOT NULL` | `'zcode'` \| `'opencode'` \| `'mcode'` \| `'agy'` \| `'claudecode'` \| `'codex'` |
| `provider_id` | `VARCHAR(64)` | `NOT NULL`, `FK -> providers(id) ON DELETE RESTRICT ON UPDATE CASCADE` | Target provider |
| `model_id` | `VARCHAR(128)` | `NOT NULL` | Target model; composite `FK (provider_id, model_id) -> provider_models(provider_id, model_id) ON DELETE RESTRICT ON UPDATE CASCADE` |
| `thinking_effort` | `VARCHAR(24)` | `NULL` | Native effort enum for `coding_agent`, or `NULL` (omit flag / CLI default; forced `NULL` when `coding_agent == 'agy'` and `model_id` embeds a tier suffix) |
| `description` | `VARCHAR(256)` | `NULL` | Optional operator note |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Creation timestamp |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Last modification timestamp |

`tlmc.profile_accounts` (optional account subset restriction; 0 rows = use all active compatible accounts under `provider_id`):

| Column | Type | Constraints |
|---|---|---|
| `profile_name` | `VARCHAR(64)` | `PRIMARY KEY`, `FK -> agent_profiles(name) ON DELETE CASCADE ON UPDATE CASCADE` |
| `account_id` | `UUID` | `PRIMARY KEY`, `FK -> accounts(id) ON DELETE RESTRICT` |

### 3.5 `tlmc.role_routes` & `tlmc.role_route_steps`

`tlmc.role_routes` (seeded with exactly 4 rows: `'triage'`, `'prover'`, `'reviewer'`, `'rework'`):

| Column | Type | Constraints / Default | Purpose |
|---|---|---|---|
| `role` | `VARCHAR(16)` | `PRIMARY KEY` | `'triage'` \| `'prover'` \| `'reviewer'` \| `'rework'` |
| `enabled` | `BOOLEAN` | `NOT NULL DEFAULT true` | Enables/disables `triage` or `rework` AI summarization (always `true` for `prover`/`reviewer`) |
| `follow_role` | `VARCHAR(16)` | `NULL`, `FK -> role_routes(role)` | Optional inheritance target (default `'triage'` for `'rework'`; `NULL` for others; acyclic validated) |
| `selection_policy` | `VARCHAR(32)` | `NOT NULL DEFAULT 'earliest_reset_balanced'` | `'earliest_reset_balanced'` \| `'most_headroom'` \| `'priority_drain'` |
| `weekly_min` | `DOUBLE PRECISION` | `NOT NULL DEFAULT 0.05` (`0..1`) | Role default weekly subscription quota reserve floor |
| `five_hour_min` | `DOUBLE PRECISION` | `NOT NULL DEFAULT 0.10` (`0..1`) | Role default 5-hour subscription quota reserve floor |
| `timeout_hours` | `DOUBLE PRECISION` | `NOT NULL` | Per-invocation timeout (`0.25` triage/rework, `48.0` prover, `6.0` reviewer) |
| `extra_options` | `JSONB` | `NOT NULL DEFAULT '{}'::jsonb` | Stage-specific execution flags (`{"session_db_per_task": false}` for `prover`, `{"isolated_project": true}` for `reviewer`) |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Last modification timestamp |

`tlmc.role_route_steps` (`step_idx = 0` is Primary, `step_idx >= 1` are ordered Fallbacks; required non-empty whenever `follow_role IS NULL`):

| Column | Type | Constraints |
|---|---|---|
| `role` | `VARCHAR(16)` | `PRIMARY KEY`, `FK -> role_routes(role) ON DELETE CASCADE` |
| `step_idx` | `INTEGER` | `PRIMARY KEY` (`>= 0`, contiguous `0..n-1`) |
| `profile_name` | `VARCHAR(64)` | `NOT NULL`, `FK -> agent_profiles(name) ON DELETE RESTRICT ON UPDATE CASCADE` |

### 3.6 `tlmc.github_accounts` & `tlmc.routing_revisions`

`tlmc.github_accounts`:

| Column | Type | Constraints / Default | Purpose |
|---|---|---|---|
| `id` | `UUID` | `PRIMARY KEY` | Stable GitHub credential UUID |
| `name` | `VARCHAR(64)` | `UNIQUE NOT NULL` | Operator-chosen slug (`gh-main`, `gh-sync-2`) |
| `github_id` | `VARCHAR(128)` | `NOT NULL` | GitHub username / login |
| `fork_repo` | `VARCHAR(200)` | `NULL` | `owner/The-Last-Math-Competition` (required when `can_submit = true`) |
| `can_sync` | `BOOLEAN` | `NOT NULL DEFAULT true` | Eligible for upstream sync & PR polling pool |
| `can_submit` | `BOOLEAN` | `NOT NULL DEFAULT false` | Eligible for pushing branches & opening upstream PRs |
| `priority` | `INTEGER` | `NOT NULL DEFAULT 100` | Selection tie-breaker |
| `max_concurrent` | `INTEGER` | `NOT NULL DEFAULT 8` | Max simultaneous GitHub operations |
| `min_remaining_ratio` | `DOUBLE PRECISION` | `NOT NULL DEFAULT 0.05` (`0..1`) | Minimum GitHub REST/GraphQL hourly remaining fraction |
| `status` | `VARCHAR(24)` | `NOT NULL DEFAULT 'active'` | `'active'` \| `'cooldown'` \| `'needs_reauth'` \| `'disabled'` |
| `status_reason` | `TEXT` | `NULL` | Diagnostic reason |
| `cooldown_until` | `TIMESTAMPTZ` | `NULL` | Rate-limit reset timestamp |
| `rate_limit_remaining` | `INTEGER` | `NULL` | Last observed remaining requests |
| `rate_limit_limit` | `INTEGER` | `NULL` | Last observed hourly limit |
| `rate_limit_reset_at` | `TIMESTAMPTZ` | `NULL` | Last observed reset timestamp |
| `encrypted_token` | `TEXT` | `NOT NULL` | AES-256-GCM encrypted PAT / OAuth token (AAD bound to `(id, "github")`) |
| `token_sha256` | `VARCHAR(64)` | `NOT NULL` | SHA-256 digest |
| `credentials_version` | `INTEGER` | `NOT NULL DEFAULT 1` | Rotation counter |
| `last_checked_at` | `TIMESTAMPTZ` | `NULL` | Last connection/rate-limit probe |
| `last_used_at` | `TIMESTAMPTZ` | `NULL` | Last sync/submit lease |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Creation timestamp |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Last modification timestamp |

`tlmc.routing_revisions`:
- Mirrors `tlmc.config_revisions`: `(id SERIAL PK, ts TIMESTAMPTZ, actor VARCHAR(64), action VARCHAR(64), reason TEXT, diff JSONB, snapshot JSONB)` recording non-secret snapshots of `providers`, `provider_models`, `agent_profiles`, and `role_routes` on every mutation.

### 3.7 Audit, Cost, Cache-TTL, and Affinity Columns on Execution Tables

1. **`tlmc.agent_runs`**:
   - `account_id`: change FK to `ON DELETE SET NULL`.
   - Snapshot columns (preserved even if account/profile/provider is later renamed or deleted):
     - `account_name_snapshot VARCHAR(64)`
     - `provider_id VARCHAR(64)` (replaces `account_provider`)
     - `agent_profile VARCHAR(64)`
     - `agent VARCHAR(16)` (`coding_agent`)
     - `model VARCHAR(128)`
     - `thinking_effort VARCHAR(24)`
   - Expanded token & cost columns:
     - `input_tokens BIGINT`
     - `output_tokens BIGINT`
     - `cache_hit_tokens BIGINT`
     - `cache_miss_tokens BIGINT` *(pure uncached non-write input tokens)*
     - `cache_write_30m_tokens BIGINT` *(short-TTL <= 30m cache creation tokens)*
     - `cache_write_12h_tokens BIGINT` *(long-TTL > 30m or unclassified cache creation tokens)*
     - `cost_usd DOUBLE PRECISION NOT NULL DEFAULT 0.0` *(computed and frozen at run completion)*
2. **`tlmc.agent_steps`**:
   - Add `cache_write_30m_tokens BIGINT` and `cache_write_12h_tokens BIGINT` alongside existing `input_tokens`, `output_tokens`, `cache_hit_tokens`, `cache_miss_tokens`.
3. **`tlmc.rounds`**:
   - `reviewer_account_id`: FK `ON DELETE SET NULL`, plus `reviewer_account_name_snapshot VARCHAR(64)` alongside `reviewer_agent_profile`, `reviewer_coding_agent`, `reviewer_provider`, `reviewer_model`, `reviewer_thinking_effort`.
4. **`tlmc.tasks`**:
   - Drop rigid columns (`zcode_session_id`, `prover_account_id`, `prover_agent_profile`, `prover_coding_agent`, `prover_provider`, `prover_model`, `prover_thinking_effort`, `prover_session_id`) after migrating data into:
     - **Soft Session Affinity:** `affinity_account_id UUID NULL FK -> accounts(id) ON DELETE SET NULL`, `affinity_provider_id VARCHAR(64) NULL`, `affinity_coding_agent VARCHAR(16) NULL`, `affinity_session_id VARCHAR(64) NULL`.
     - **Optional Operator Debug Pin (`NULL` by default):** `pinned_profile_name VARCHAR(64) NULL FK -> agent_profiles(name) ON DELETE SET NULL`, `pinned_account_id UUID NULL FK -> accounts(id) ON DELETE SET NULL`.
     - **Latest Prover Attribution (for Reviewer Independence & PR Body):** `last_prover_provider_id VARCHAR(64) NULL`, `last_prover_coding_agent VARCHAR(16) NULL`, `last_prover_model VARCHAR(128) NULL`.
5. **`tlmc.submissions`**:
   - Change `account_id` -> `github_account_id UUID NULL FK -> github_accounts(id) ON DELETE SET NULL` + `github_account_name_snapshot VARCHAR(64)`.

---

## 4. Token Normalization, 30m/12h Cache-Write Accounting & Cost Formula

### 4.1 6-Bucket `TokenUsage` Normalization

`TokenUsage` (`src/tlmc/agents/base.py`) is expanded to:

```python
@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int | None = None          # total prompt tokens processed (miss + hit + write_30m + write_12h)
    output_tokens: int | None = None         # completion / reasoning output tokens
    cache_hit_tokens: int | None = None      # cache read / hit tokens
    cache_miss_tokens: int | None = None     # pure uncached non-write input tokens
    cache_write_30m_tokens: int | None = None  # cache creation tokens with TTL <= 30m
    cache_write_12h_tokens: int | None = None  # cache creation tokens with TTL > 30m (or unspecified TTL)
```

### 4.2 TTL Classification & Default-to-12h Rule

When `parse_usage_tokens(usage)` inspects a CLI event/step usage payload across `zcode`, `opencode`, `mcode`, `claudecode`, `codex`, and `agy`:

1. **Extract explicit TTL-bucketed cache writes first:**
   - **30-minute (short-TTL <= 1800s) bucket (`w_30m`):**
     - Direct keys on `usage`, `usage.cache`, `usage.cache_creation`, or `usage.*_details`:
       `cache_write_30m_tokens`, `cacheWrite30mTokens`, `write_30m`, `write30m`, `ephemeral_30m_input_tokens`, `ephemeral_5m_input_tokens`, `ephemeral5mInputTokens`.
     - Array/dict entries carrying explicit `ttl` / `cache_ttl` <= `1800` seconds (e.g., `"5m"`, `"15m"`, `"30m"`).
   - **12-hour (long-TTL > 1800s) bucket (`w_12h`):**
     - Direct keys:
       `cache_write_12h_tokens`, `cacheWrite12hTokens`, `write_12h`, `write12h`, `ephemeral_12h_input_tokens`, `ephemeral_1h_input_tokens`, `ephemeral1hInputTokens`.
     - Array/dict entries carrying explicit `ttl` / `cache_ttl` > `1800` seconds (e.g., `"1h"`, `"12h"`, `"24h"`).
2. **Reconcile with aggregate cache-write fields (Default-to-12h Fallback):**
   - Read aggregate cache write `w_total` from `cache_creation_input_tokens`, `cacheCreationInputTokens`, `cache_write_tokens`, `cacheWriteTokens`, or `usage.cache.{write,creation,write_tokens,writeTokens}`.
   - If `w_total` is present and `w_total > (w_30m + w_12h)` (for example, when a CLI/provider reports only aggregate `cache_creation_input_tokens` without a TTL breakdown), the entire unclassified remainder `w_total - (w_30m + w_12h)` is **assigned to `cache_write_12h_tokens`**.
   - If only `w_30m` / `w_12h` are reported without `w_total`, `w_total = w_30m + w_12h`.
3. **Prevent double-billing in `cache_miss_tokens`:**
   - For Anthropic / AI-SDK style payloads where raw `input_tokens` excludes `cache_read_input_tokens` and `cache_creation_input_tokens` (`input_includes_cache=False`):
     - `cache_miss_tokens = raw_in` *(pure uncached non-write input — no longer adding `w_total` into `cache_miss_tokens`!)*
     - `cache_hit_tokens = hit`
     - `input_tokens = raw_in + hit + w_30m + w_12h`
   - For inclusive payloads where `raw_in` already includes `hit + w_total` (`input_includes_cache=True`):
     - `cache_miss_tokens = max(0, raw_in - hit - w_30m - w_12h)`
     - `input_tokens = raw_in`

### 4.3 Per-Run Dollar Cost Formula (`agent_runs.cost_usd`)

For a `ProviderModel` row with nullable rates `(p_in, p_out, p_hit, p_miss, p_w30m, p_w12h)`:

1. **Explicit `0.0` vs `NULL` Fallback Resolution:**
   - Every rate column preserves explicit `0.0` as **$0.00 / 1M tokens (free)**; fallback occurs **only** when a column is `NULL`:
     - `eff_in = p_in if p_in is not None else 0.0`
     - `eff_out = p_out if p_out is not None else 0.0`
     - `eff_miss = p_miss if p_miss is not None else eff_in`
     - `eff_hit = p_hit if p_hit is not None else eff_miss`
     - `eff_w12h = p_w12h if p_w12h is not None else eff_miss`
     - `eff_w30m = p_w30m if p_w30m is not None else eff_w12h`
   - If all 6 rate columns are `NULL` (or all resolved effective rates are `0.0`), `cost_usd = 0.0`.
2. **Exact Calculation:**
   - When cache breakdown metrics are present (`cache_hit_tokens`, `cache_miss_tokens`, `cache_write_30m_tokens`, or `cache_write_12h_tokens` is non-null):
     $$
     \text{cost\_usd} = \frac{
       t_{\text{miss}} \cdot \text{eff\_miss}
       + t_{\text{hit}} \cdot \text{eff\_hit}
       + t_{\text{w30m}} \cdot \text{eff\_w30m}
       + t_{\text{w12h}} \cdot \text{eff\_w12h}
       + t_{\text{out}} \cdot \text{eff\_out}
     }{1\,000\,000}
     $$
   - When the runner only reports total `(input_tokens, output_tokens)` with all cache buckets `NULL`:
     $$
     \text{cost\_usd} = \frac{t_{\text{in}} \cdot \text{eff\_in} + t_{\text{out}} \cdot \text{eff\_out}}{1\,000\,000}
     $$
3. **Persistence & O(1) Budget Aggregation:**
   - `worker.py`, `triage.py`, and `rework/summarizer.py` compute `cost_usd` upon finishing each `AgentRun` and store it directly in `tlmc.agent_runs.cost_usd`.
   - Daily and weekly account spend (`day_cost_usd`, `week_cost_usd`) are queried via `SELECT COALESCE(SUM(cost_usd), 0) FROM tlmc.agent_runs WHERE account_id = :aid AND started_at >= :window_start` (indexed by `(account_id, started_at)`), remaining accurate even when a single account runs multiple models with different prices or when model prices are later updated.

---

## 5. Runtime Routing Engine, Soft Session Affinity & Hot-Reload

### 5.1 Redis Generation Stamp Cache (`tlmc:routing:gen`)

- Every write transaction touching `providers`, `provider_models`, `accounts`, `agent_profiles`, `profile_accounts`, `role_routes`, `role_route_steps`, or `github_accounts` executes `INCR tlmc:routing:gen` in Redis upon commit.
- Long-running services (`scheduler`, `resumer`, `account-manager`, `pr-rework`, `control`) hold an in-memory `RoutingSnapshot` keyed by `(gen, loaded_at)` (re-checking `GET tlmc:routing:gen` with a 5-second safety TTL fallback if Redis was flushed), delivering instant zero-restart updates across all processes.

### 5.2 Streamlined Account Admission Pipeline

Given `role` (`triage` \| `prover` \| `reviewer` \| `rework`), `AccountPool.acquire_agent(role, ...)`:

1. **Resolve Role Route:** Load `role_routes[role]`. If `follow_role` is set (e.g., `rework -> triage`), resolve the profile steps and `(weekly_min, five_hour_min, selection_policy)` from the target role while keeping `role`'s own `enabled` and `timeout_hours`.
2. **Apply Explicit Task Debug Pin (if set on `Task`):**
   - If `task.pinned_profile_name` is set, restrict the profile chain to `[pinned_profile]`.
   - If `task.pinned_account_id` is also set, restrict candidate accounts to `{pinned_account_id}`.
3. **Iterate Ordered Profile Steps `[step_0, step_1, ...]`:**
   For each `AgentProfile`:
   - Skip if `provider.enabled == false`.
   - **Review Independence Filter (`role == 'reviewer'`):**
     Read `settings.review.independence` (`'distinct_provider'` \| `'distinct_model'` \| `'none'`):
     - `'distinct_provider'` (default): skip step if `profile.provider_id == task.last_prover_provider_id`.
     - `'distinct_model'`: skip step if `(profile.provider_id, profile.model_id) == (task.last_prover_provider_id, task.last_prover_model)` or `profile.model_id == task.last_prover_model`.
     - `'none'`: allow all steps.
   - **Filter Candidate Accounts under `profile.provider_id`:**
     1. `account.status` not in `('disabled', 'needs_reauth')` and (`cooldown_until IS NULL OR cooldown_until <= now`).
     2. If `profile_accounts` is non-empty for this profile (and no `pinned_account_id`), `account.id` must be in `profile_accounts`.
     3. `profile.coding_agent` must be compatible with `(provider, account.auth_method)` (e.g., `zai_sub` with `cli_oauth` admits `zcode` only; `zai_sub` with `coding_plan_key` admits `zcode`, `opencode`, `mcode`).
     4. **Cap & Quota Gate:**
        - Check `daily_request_limit` (if set).
        - If `provider.kind == 'subscription'`: check `daily_token_limit`, `weekly_token_limit`, and remote `5h`/`weekly` quota readings against `(account.weekly_min ?? role.weekly_min, account.five_hour_min ?? role.five_hour_min)`.
        - If `provider.kind == 'metered_api'`: check `day_cost_usd < daily_budget_usd` and `week_cost_usd < weekly_budget_usd` (when non-null).
     5. **Active Concurrency Pre-check:** `active_leases < account.max_concurrent`.
   - **Soft Session Affinity Boost (`role == 'prover'`):**
     - On `step_0` (or the first eligible step whose `(provider_id, coding_agent)` equals `(task.affinity_provider_id, task.affinity_coding_agent)`), if `task.affinity_account_id` is among the admitted candidates, place `affinity_account_id` **first** ahead of `selection_policy` tie-breaking and attach `resume_session = task.affinity_session_id`.
     - Otherwise, rank admitted candidates by `role.selection_policy` (`earliest_reset_balanced` \| `most_headroom` \| `priority_drain`), acquire the atomic Redis Lua lease, and set `resume_session = None` (starting a clean CLI session against the existing task workspace).

### 5.3 Soft Session Affinity Lifecycle in `worker.py`

```mermaid
flowchart TD
    A["Worker enters PROVING (Round n)"] --> B["Load latest RoleRoute('prover') from RoutingSnapshot"]
    B --> C{"Affinity account matches current Profile's\n(provider_id, coding_agent)\nAND passes quota/cooldown/concurrency?"}
    C -- "Yes" --> D["Lease affinity_account_id\nPass --resume affinity_session_id\nApply latest Profile model_id & thinking_effort"]
    C -- "No (config changed OR account\nin cooldown / out of quota / busy)" --> E["Lease best healthy account across\nPrimary or Fallback Profiles\nresume_session = None (fresh CLI session)"]
    D --> F["Run Prover against existing workspace\n(Main.lean, report.tex, HISTORY.md, feedback)"]
    E --> F
    F --> G["Update task.affinity_{account_id,provider_id,coding_agent,session_id}\nUpdate task.last_prover_{provider_id,coding_agent,model}\nPersist AgentRun with 6-bucket tokens & cost_usd"]
```

- **Result:** Editing a Profile's `model_id` or `thinking_effort`, switching `prover`'s primary Profile, or having one account hit a 5-hour quota wall requires **zero** manual `Sync All Tasks` clicks. Tasks seamlessly migrate or adopt the new policy on their next turn/round while keeping all Lean proof files, `report.tex`, `problem/HISTORY.md`, and `last_feedback`.
- **Unified Managed-Only Runtime:** `Worker._managed()` and `single_account_quota_provider()` are removed. If `tlmc.accounts` has zero active accounts for a required role, the task transitions cleanly to `PAUSED_QUOTA` with a clear actionable reason (`"no configured accounts for provider '<id>'; run 'tlmc account login' or 'tlmc account import-ambient'"`), surfaced prominently in Overview, CLI `tlmc doctor`, and TUI.

### 5.4 `pr-rework` `AgentSummarizer` Lease Integration

- `ReworkService` no longer instantiates a static ambient `AgentRunner` at startup.
- On each newly detected rejected PR requiring summarization, `ManagedAgentSummarizer` calls `pool.acquire_agent("rework")` (which follows `triage` by default unless customized), runs inside the leased account's sandbox / `0600` runtime overlay with full `AgentRun` token + `cost_usd` logging, releases the lease in `finally:`, and falls back to `HeuristicSummarizer` if no `rework` account is currently available or if `role_routes['rework'].enabled == false`.

---

## 6. Slimmed `config.json`, Control RPC Contract & CLI Commands

### 6.1 Slimmed `config.example.json`

All `agent_profiles`, role `profile`/`cli`/`model`/`effort`/`reasoning_level`/`accounts`/`fallbacks`/`selection_policy`, `quota.*`, `github_id`, `fork_repo`, and `accounts.selection_policy` / `accounts.github_min_remaining` keys are removed from `config.json`:

```json
{
  "max_parallel": 4,
  "adaptive_concurrency": true,
  "pause": "none",
  "dry_run": true,
  "upstream_repo": "RSI-Labs/The-Last-Math-Competition",
  "triage": { "batch_size": 10 },
  "review": {
    "mode": "layered_with_prior",
    "max_rounds": 30,
    "independence": "distinct_provider"
  },
  "lean": {
    "toolchain": "leanprover/lean4:v4.37.1",
    "mathlib_tag": "v4.37.1",
    "build_semaphore": 3
  },
  "submit": {
    "mode": "manual",
    "recheck_upstream": true,
    "max_prs_per_hour": 6
  },
  "pr_tracker": { "poll_minutes": 10 },
  "rework": {
    "mode": "manual",
    "detect": "closed",
    "resubmit_strategy": "new_pr",
    "max_submissions_per_problem": 10,
    "poll_minutes": 10
  },
  "accounts": {
    "quota_cache_seconds": 60,
    "refresh_interval_seconds": 300,
    "refresh_lead_seconds": 900,
    "rate_limit_cooldown_seconds": 300,
    "rate_limit_max_cooldown_seconds": 3600
  },
  "control": {
    "read_workers": 4,
    "max_reply_bytes": 1048576,
    "stream_maxlen": 10000,
    "clock_skew_seconds": 60
  },
  "resumer": {
    "interval_seconds": 60,
    "max_crash_retries": 3,
    "unknown_reset_probe_minutes": 15
  },
  "isolation": {
    "enabled": true,
    "triage": true,
    "resolve": true,
    "filesystem": true,
    "network": true,
    "block_configured_repos": true,
    "blocked_urls": [
      "github.com/RSI-Labs/The-Last-Math-Competition",
      "github.com/HongLouWang/The-Last-Math-Competition-AutoSolver"
    ],
    "extra_blocked_paths": []
  }
}
```

### 6.2 Control RPC (`tlmc:ctl:*`) & Dashboard Server REST Endpoints

All endpoints preserve HMAC-SHA256 signing, Django session authentication, and `AuditLog` recording (redacting secret fields `api_key`, `oauth_token`, `monitor_api_key`, `token` before audit persistence):

| Domain | Control RPC Action | Dashboard REST Route | Description |
|---|---|---|---|
| **Capabilities & Presets** | `routing.capabilities` | `GET /api/v1/routing/capabilities` | Coding agents, native `thinking_effort` enums, built-in providers, and metered API provider preset templates |
| **Providers & Models** | `providers.list` | `GET /api/v1/providers` | List all providers with embedded `models` catalog, account counts, and referencing profile counts |
| | `providers.create` | `POST /api/v1/providers` | Create custom/preset `metered_api` provider (+ optional initial models) |
| | `providers.update` | `PUT /api/v1/providers/{id}` | Update `display_name`, `protocol`, `base_url`, `custom_headers`, `enabled` (built-in guards enforced) |
| | `providers.delete` | `DELETE /api/v1/providers/{id}` | Delete custom provider (`409 in_use` if accounts or profiles reference it) |
| | `providers.discover_models` | `POST /api/v1/providers/{id}/discover-models` | Query upstream `/models` using a specified account or temporary `api_key` and optionally merge into `provider_models` |
| | `providers.upsert_model` | `PUT /api/v1/providers/{id}/models` | Create/update a `(provider_id, model_id)` entry and its 6 pricing fields (`input`, `output`, `cache_hit`, `cache_miss`, `cache_write_30m`, `cache_write_12h`) |
| | `providers.delete_model` | `DELETE /api/v1/providers/{id}/models/{model_id}` | Delete model from catalog (`409 in_use` if referenced by any `AgentProfile`) |
| **Inference Accounts** | `accounts.list` / `accounts.get` | `GET /api/v1/accounts`, `GET /api/v1/accounts/{name}` | List/inspect inference accounts (`provider_id`, `provider_kind`, `auth_method`, `compatible_agents`, leases, quota windows **or** USD spend/budgets) |
| | `accounts.create` | `POST /api/v1/accounts` | Direct non-interactive creation (`api_key`, `coding_plan_key`, or `claude_sub` `oauth_token`) |
| | `accounts.login.*` | `POST /api/v1/accounts/login/start`, `GET/POST .../{sid}` | Interactive headless CLI OAuth sandbox login (`agy`, `claude_sub`, `codex_sub`, `zai_sub`, `minimax_sub`) |
| | `accounts.update` | `PUT /api/v1/accounts/{name}` | Update priority, concurrency, quota floors/token caps or USD budgets, region, or rotate API key |
| | `accounts.test_connection` | `POST /api/v1/accounts/test-connection` | Probe saved or draft API / Coding Plan key against `provider.base_url` |
| | `accounts.enable` / `disable` / `refresh` / `refresh_all` / `remove` / `import_ambient` | `POST/DELETE /api/v1/accounts/...` | Lifecycle operations (`remove` returns `409 in_use` if pinned in `profile_accounts` unless `force=true`) |
| **Agent Profiles** | `profiles.list` | `GET /api/v1/profiles` | List profiles with resolved compatibility status and referencing roles |
| | `profiles.create` / `update` | `POST /api/v1/profiles`, `PUT /api/v1/profiles/{name}` | Create/update/rename profile (auto-upserts `(provider_id, model_id)` into `provider_models`) |
| | `profiles.delete` | `DELETE /api/v1/profiles/{name}` | Delete profile (`409 in_use` with exact `role_route_steps` list if referenced by any Role) |
| **Role Routes** | `roles.list` | `GET /api/v1/roles` | Return all 4 `role_routes` (`triage`, `prover`, `reviewer`, `rework`) with ordered `steps` and live available slot counts |
| | `roles.update` | `PUT /api/v1/roles/{role}` | Atomically update `enabled`, `follow_role`, ordered `steps` (profile names), `selection_policy`, `weekly_min`, `five_hour_min`, `timeout_hours`, `extra_options` |
| **GitHub Pool** | `github.list` / `create` / `update` / `enable` / `disable` / `test` / `remove` | `GET/POST/PUT/DELETE /api/v1/github-accounts...` | Dedicated CRUD, PAT rotation, `gh` / REST rate-limit probe, and fork verification |
| **Bundle & Audit** | `routing.export` / `routing.import` | `POST /api/v1/routing/export`, `POST /api/v1/routing/import` | Export/import redacted topology JSON (`include_secrets=false` only over Web/RPC; encrypted secret bundles stay CLI-only) |
| | `routing.revisions` | `GET /api/v1/routing/revisions` | Audit history of provider/model/profile/role changes |
| **Task Debug Pin** | `tasks.pin` / `tasks.unpin` | `POST /api/v1/tasks/{id}/pin`, `POST /api/v1/tasks/{id}/unpin` | Optional operator debug pin/unpin to a specific `profile_name` (+ optional `account_name`); `tasks.sync_policy` is retired |

### 6.3 Flattened `tlmc` CLI Command Tree

```text
tlmc provider list | show <id> | add <id> [--preset ...] | edit <id> | remove <id>
tlmc provider models <id> [--discover]
tlmc provider set-model <id> <model_id> [--input-price ...] [--output-price ...] \
    [--cache-hit-price ...] [--cache-miss-price ...] \
    [--cache-write-30m-price ...] [--cache-write-12h-price ...]
tlmc provider remove-model <id> <model_id>

tlmc account list [--provider <id>] | show <name> | login <provider_id> --name <name>
tlmc account add <name> --provider <id> [--api-key ... | --coding-plan-key ...]
tlmc account edit <name> [...] | test <name> | refresh [<name>|--all]
tlmc account enable <name> | disable <name> | remove <name> | import-ambient

tlmc profile list | show <name> | add <name> --agent <cli> --provider <id> --model <m> [--effort <e>]
tlmc profile edit <name> [...] | rename <old> <new> | remove <name>

tlmc role list | show <role>
tlmc role set <role> --primary <profile> [--fallbacks p2,p3] [--follow <role>] \
    [--policy ...] [--weekly-min ...] [--five-hour-min ...] [--timeout-hours ...]

tlmc github list | add <name> --github-id <user> [--fork <owner/repo>] [--sync/--no-sync] [--submit/--no-submit]
tlmc github edit <name> [...] | test [<name>] | enable <name> | disable <name> | remove <name>

tlmc routing export [-o routing.json] [--with-encrypted-secrets]
tlmc routing import -i routing.json [--overwrite] [--allow-secrets/--no-allow-secrets]

tlmc task pin <task_id> --profile <name> [--account <name>]
tlmc task unpin <task_id>
```

---

## 7. Web Dashboard & Terminal TUI Information Architecture

### 7.1 Unified Navigation Across Web SPA & Textual TUI

Both `Dashboard-Server-Frontend` (`AppShell.tsx`) and `Terminal` (`shell.py`) adopt the exact same control-section layout:

- **Monitor Section (unchanged):** `Overview` (`1`), `Problems` (`2`), `Tasks` (`3`), `PRs` (`4`), `Context` (`5`), `Activity` (`6`).
- **Control Section:**
  1. **`AI & Routing` (`#/routing`, legacy `#/accounts` auto-redirects; key `7`):** Four-tab workbench:
     - **Tab 1 — `Providers & Models`:**
       - Top grid: 5 built-in subscription provider cards + custom metered API provider cards + `+ Add API Provider` dialog (with one-click preset selector: DeepSeek, OpenRouter, Z.ai API, MiniMax API, OpenAI, Anthropic, Gemini, Custom).
       - Expandable / side-sheet **Model Catalog & 6-Column Pricing Table** per provider: `Model ID`, `Input ($/1M)`, `Output ($/1M)`, `Cache Hit ($/1M)`, `Cache Miss ($/1M)`, `30m Cache Write ($/1M)`, `12h Cache Write ($/1M)` (explicit `0` shown as `$0.00 (Free)`, blank shown as `Fallback`), plus `Discover /models` button.
     - **Tab 2 — `Accounts`:**
       - Clean inference-only account table filtered by `Provider` and `Status`.
       - `Add / Edit Account` dialog adapts strictly to `Provider.kind`:
         - `subscription`: Headless CLI OAuth terminal **or** Coding Plan Key (for `zai_sub` / `minimax_sub`), `5h` / `weekly` reserve floor overrides, daily/weekly token caps.
         - `metered_api`: API Key, `Test Connection`, `daily_budget_usd` / `weekly_budget_usd`, daily request cap.
       - Zero role checkboxes, zero model CSV fields, zero per-account pricing inputs.
     - **Tab 3 — `Profiles`:**
       - Structured profile cards: `Name`, `Coding Agent` dropdown, `Provider` dropdown (auto-locked for `agy` / `claudecode` / `codex`), `Model` combobox (dropdown of `provider_models` + free-text typing with `"Auto-register new model"` badge), `Thinking Effort` dropdown (`Default (omit)` + native CLI enum; auto-locked to `Default` for tier-suffixed `agy` models), and collapsible `Advanced: Restrict to specific accounts` multi-select.
       - Shows live badges of which `Role`s currently use each profile; delete button is disabled with a tooltip when referenced by a Role.
     - **Tab 4 — `Role Routing`:**
       - Four side-by-side / stacked pipeline cards for **`Triage`**, **`Prover`**, **`Reviewer`**, and **`Rework`** (with `Follow Triage` switch on `Rework`).
       - Each card provides an ordered Primary + Fallback Profile chain editor (profile selector + up/down reorder + live healthy-slot count badge per step), `Selection Policy`, `Timeout (h)`, and subscription `Weekly / 5h Quota Reserve Floors`, plus `Reviewer Independence` (`distinct_provider` | `distinct_model` | `none`) on the `Reviewer` card.
  2. **`GitHub` (`#/github`, or dedicated sub-route / key `g` via Command Palette & System/GitHub tab):**
     - Displays `upstream_repo` alongside the `github_accounts` table (`Name`, `GitHub ID`, `Fork Repo`, `Capabilities: Sync / Submit`, `Hourly Rate Limit`, `Status`, `Test PAT` action).
  3. **`Rework` (`#/rework`, key `8`):** Rejected PR queue & unlock governance.
  4. **`System` (`#/system`, key `9`):** Supervisord heartbeats, Redis watermarks, sync history, sessions & audit logs.
  5. **`Config` (`#/config`, key `0`):** Slimmed strictly to Concurrency, Review Mode/Max Rounds, Submit/Polling/Rework Policy, Account Refresh/Cooldown Timers, and Protected Safety/Isolation/Lean settings. The obsolete `Sync All Tasks` button and all 20+ legacy inline agent fields are removed.
- **Run & Trace Cost Breakdown (`TaskDetail` / `AgentRunTraceSheet`):**
  - Displays all 6 token metrics (`Input`, `Output`, `Cache Hit`, `Cache Miss`, `Cache Write 30m`, `Cache Write 12h`) and persisted `Cost ($)` on `AgentRun` rows and step traces.

---

## 8. Zero-Data-Loss Migration, Bootstrap & Phased Delivery Plan

### 8.1 Automated Upgrade Path (Alembic `0008` + Startup Config Migrator)

1. **Schema & Seed Migration (`migrations/versions/0008_unified_ai_routing.py`):**
   - Creates `providers`, `provider_models`, `agent_profiles`, `profile_accounts`, `role_routes`, `role_route_steps`, `github_accounts`, and `routing_revisions`; adds new columns on `accounts`, `tasks`, `rounds`, `agent_runs`, `agent_steps`, and `submissions`.
   - Seeds the 5 built-in subscription providers (`agy`, `claude_sub`, `codex_sub`, `zai_sub`, `minimax_sub`) and default common models (`GLM-5.4`, `gemini-4-carbon-high`, `gpt-5.4`, `claude-opus-4-6`, `MiniMax-M2`).
   - **Migrates existing `tlmc.accounts` rows without re-login:**
     - Rows with `provider = 'github'` move into `tlmc.github_accounts` (`can_sync = 'sync' in roles`, `can_submit = 'submit' in roles`), updating `submissions.github_account_id`.
     - Rows with `provider in ('agy', 'claude_sub', 'codex_sub')` map 1:1 to `provider_id` with `auth_method = 'cli_oauth'`.
     - Rows with `provider in ('zai', 'minimax')`:
       - If `credentials` has non-empty OAuth files (`credentials_json` / `auth_json`) and no standalone `api_key`, map to `zai_sub` / `minimax_sub` with `auth_method = 'cli_oauth'`.
       - If `credentials` has `api_key`: if `base_url` points to `/api/paas/v4` (pay-as-you-go) or `has_nonzero_pricing()`, create/attach a metered `zai_api` / `minimax_api` provider; otherwise map to `zai_sub` / `minimax_sub` with `auth_method = 'coding_plan_key'` (preserving 5h/weekly quota probing!).
     - Rows with `provider in ('openai_compat', 'anthropic_compat', 'gemini_api')` are grouped by normalized `(protocol, base_url)` to auto-create named `metered_api` providers (e.g., `api-deepseek-com`, `openrouter-ai`, `openai-compat-1`), migrating `metadata_json.models` and `metadata_json.pricing` onto `tlmc.provider_models`.
     - `MasterKeyRing.decrypt_json` retains legacy provider-name AAD fallback (`zcode`, `zai`, `mcode`, `minimax`, `codex`, `claudecode`, `openai_compat`, `anthropic_compat`, `gemini_api`) so zero existing encrypted envelopes break.
   - **Migrates existing `tlmc.tasks`:** Copies `prover_account_id -> affinity_account_id`, `prover_provider -> affinity_provider_id & last_prover_provider_id`, `prover_coding_agent -> affinity_coding_agent & last_prover_coding_agent`, `prover_model -> last_prover_model`, and `coalesce(prover_session_id, zcode_session_id) -> affinity_session_id`, then drops the legacy pinned columns.
2. **Idempotent `config.json` -> PostgreSQL Importer (`tlmc.routing.migrate_legacy_config`):**
   - Runs automatically during `tlmc db upgrade` / service startup if `config.json` still contains legacy keys (`agent_profiles`, `prover.model`, `quota.weekly_min`, `github_id`, etc.):
     - Converts `config.json:agent_profiles` and any inline `triage`/`prover`/`reviewer` primary or fallback specs into `tlmc.agent_profiles` + `tlmc.provider_models` + `tlmc.role_routes` + `tlmc.role_route_steps` (and seeds `rework` with `follow_role = 'triage'`).
     - Copies `quota.*` reserve floors and `*.selection_policy` onto `tlmc.role_routes`.
     - Writes a backup `config.json.pre-v2.bak` and atomically rewrites `config.json` to the slimmed schema.

### 8.2 Fresh Install Bootstrap & Export/Import

- **Fresh Install:** `alembic upgrade head` seeds the 5 built-in subscription providers, default model catalog, default profiles (`zcode-glm-low`, `zcode-glm-max`, `agy-carbon-high`), and default 4 `role_routes`. Running `tlmc init --github-id <id>` or `tlmc account import-ambient` imports host CLI sessions (`~/.zcode`, `~/.gemini`, `~/.codex`, `~/.minimax`, `~/.claude`) and `SK/sk.json` tokens directly into `tlmc.accounts` and `tlmc.github_accounts`.
- **Dual-Mode Export/Import (`tlmc routing export` / `import`):**
  - Default (redacted / Web UI export): Exports portable JSON containing `providers`, `provider_models` (with all 6 pricing columns), `agent_profiles`, and `role_routes` — safe to commit to Git or share across environments.
  - `--with-encrypted-secrets` (CLI-only): Includes `accounts` and `github_accounts` with AES-256-GCM encrypted credential envelopes for full cross-machine disaster recovery / migration.

### 8.3 Staged Full-Stack Implementation Sequence

1. **Stage 1 — Core Schema, Migration, 6-Rate Costing & Routing Engine (`AutoSolver`):**
   Alembic `0008`, legacy `config.json` migrator, 6-bucket `TokenUsage` (`30m`/`12h` cache-write parser + `cost_usd` persistence), `RoutingEngine` + Redis generation cache, `worker.py` soft session affinity, `rework` pool integration, and `github_accounts` pool.
2. **Stage 2 — Control RPC, Slimmed `config_store` & CLI (`AutoSolver`):**
   `providers.*`, `accounts.*`, `profiles.*`, `roles.*`, `github.*`, `routing.*`, `tasks.pin/unpin` RPC handlers and flattened `tlmc provider|account|profile|role|github|routing` CLI subcommands.
3. **Stage 3 — Dashboard Server & Web Frontend (`Dashboard-Server` + `Dashboard-Server-Frontend`):**
   Django REST facade routes + secret-redacted auditing; React `AI & Routing` 4-tab workbench (with 6-column model pricing editor), `GitHub` integration view, slimmed `ConfigPage`, and 6-bucket cache/cost trace display.
4. **Stage 4 — Terminal TUI Parity (`Terminal`):**
   Update Textual `AI & Routing` 4-tab screen, `GitHub` screen, slimmed `Config` screen, and run/trace token & USD cost widgets.
