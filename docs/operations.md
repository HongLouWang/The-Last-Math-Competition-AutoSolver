# Operations & Deployment Guide

[中文版](./operations.zh-CN.md)

This guide covers containerized deployment, configuration via environment variables, service management,
unified 4-layer AI routing & 6-rate costing (`provider` / `account` / `profile` / `role` / `github` / `routing`),
PR rework, and the Redis control channel.

---

## 1. Environment Variables & Configuration Precedence

All runtime paths and secrets can be configured via environment variables (which always take precedence
over `SK/sk.json`), enabling stateless containers and CI workflows without a secrets file on disk.

Database & Redis resolution order:
1. Full URL environment variables: `TLMC_PG_URL`, `TLMC_REDIS_URL`
2. Discrete host environment variables (active only when `*_HOST` is set): `TLMC_PG_HOST` / `TLMC_PG_PORT` / `TLMC_PG_USER` / `TLMC_PG_PASSWORD` / `TLMC_PG_DB` and `TLMC_REDIS_HOST` / `TLMC_REDIS_PORT` / `TLMC_REDIS_USER` / `TLMC_REDIS_PASSWORD` / `TLMC_REDIS_DB`
3. `SK/sk.json` (`pg_url`, `redis_url`)
4. Bundled container fallback (`TLMC_DEFAULT_PG_*` / `TLMC_DEFAULT_REDIS_*`, used only when `SK/sk.json` is absent or still has `CHANGE_ME`)

| Variable | Purpose | Default |
|---|---|---|
| `TLMC_ROOT` | Repository / app root directory | Package parent directory (`/app` in Docker) |
| `TLMC_VAR_DIR` | Mutable runtime data directory (`mirror/`, `runs/`, `reviews/`, `archive/`, `accounts/`, `logs/`) | `$TLMC_ROOT/var` |
| `TLMC_CONFIG` | Path to `config.json` (static system/daemon knobs) | `$TLMC_ROOT/config.json` |
| `TLMC_SECRETS` | Path to `SK/sk.json` | `$TLMC_ROOT/SK/sk.json` |
| `TLMC_PG_URL` | PostgreSQL connection URL (highest priority) | `SK/sk.json:pg_url` |
| `TLMC_PG_HOST` (+ `PORT`, `USER`, `PASSWORD`, `DB`) | Discrete PostgreSQL connection fields (used when `TLMC_PG_URL` is unset and `TLMC_PG_HOST` is non-empty) | unset |
| `TLMC_REDIS_URL` | Redis connection URL (highest priority) | `SK/sk.json:redis_url` |
| `TLMC_REDIS_HOST` (+ `PORT`, `USER`, `PASSWORD`, `DB`) | Discrete Redis connection fields (used when `TLMC_REDIS_URL` is unset and `TLMC_REDIS_HOST` is non-empty) | unset |
| `TLMC_GITHUB_TOKEN` | Fallback GitHub PAT for `sync` / `pr-tracker` / `doctor` when `tlmc.github_accounts` has no `sync` account (PR `submit` requires a `can_submit=true` row in `tlmc.github_accounts`) | `SK/sk.json:github_token` (or ambient `gh auth`) |
| `TLMC_ZAI_OAUTH_TOKEN` | Ambient Z.ai monitor key read during `tlmc account import-ambient` (alias: `ZAI_API_KEY`; not read directly by workers at runtime) | `SK/sk.json:ZAI_API_KEY` / `zai_oauth_token` |
| `TLMC_ACCOUNT_MASTER_KEY` | 256-bit URL-safe base64 key for AES-256-GCM encryption of `tlmc.accounts` and `tlmc.github_accounts` | `SK/sk.json:account_master_key` |
| `TLMC_CONTROL_HMAC_KEY` | 64-hex shared HMAC-SHA256 key for the Redis control channel (`tlmc:ctl:*`) | `SK/sk.json:control_hmac_key` |
| `TLMC_AUTO_MIGRATE` | Run `tlmc db upgrade` on container boot (`1` / `0`) | `1` |
| `TLMC_AUTOSTART` | Start supervisord daemons on container boot (`1` / `0`) | `0` (also enabled if `$TLMC_VAR_DIR/autostart` exists) |

---

## 2. Docker Compose Deployment Topologies

Three Compose topologies are provided so you can either deploy the full stack with one command or separate PostgreSQL & Redis from the application container:

### 2.1 Mode A: One-Click All-in-One Stack (`compose.yaml` + `scripts/deploy.sh`)

`compose.yaml` brings up PostgreSQL 16 (bound to `127.0.0.1` only), Redis 7, and the `app` container
with `init: true` so orphaned worker subprocesses are reaped cleanly.

```bash
# One-click deploy (creates .env, config.json, SK/sk.json, runs db upgrade, doctor & real-toolchain demo)
./scripts/deploy.sh --demo

# Or manually with Docker Compose:
docker compose build --build-arg LEAN_TOOLCHAIN=leanprover/lean4:v4.37.1 --build-arg TLMC_CODING_AGENTS=all
docker compose up -d postgres redis
docker compose run --rm app tlmc db upgrade
docker compose run --rm app tlmc doctor --offline --require-toolchain
docker compose run --rm app tlmc demo --real-toolchain
```

By default, `docker/Dockerfile` preinstalls Node.js 22 LTS and all 6 supported CodingAgent CLIs
(`zcode`, `opencode`, `mcode`, `agy`, `claudecode`, `codex`) via `TLMC_CODING_AGENTS=all`.
To install only a subset or skip them for a minimal image, set `TLMC_CODING_AGENTS` in `.env`
or pass `--build-arg TLMC_CODING_AGENTS=zcode,agy` / `--build-arg TLMC_CODING_AGENTS=none`.

If optional Dashboard submodules are checked out (`git submodule update --init --recursive`), `./scripts/deploy.sh`
automatically detects them and includes `docker/compose.dashboard.yaml` by default (pass `--no-dashboard` to skip,
or `--with-dashboard` to require it), starting the Dashboard Backend (`127.0.0.1:8011`) and Frontend (`127.0.0.1:8012`)
alongside the stack. Before calling `/api/v1/*` from the Dashboard or Terminal TUI:
1. Initialize `The-Last-Math-Competition-AutoSolver-Dashboard-Server/SK/sk.json` from its `SK/sk.json.example`;
2. Set the identical 64-hex `control_hmac_key` in both `SK/sk.json` (AutoSolver) and `Dashboard-Server/SK/sk.json`;
3. Generate a browser access key via `manage.py set_access_key` (see [Dashboard Server README](../The-Last-Math-Competition-AutoSolver-Dashboard-Server/README.md) and Section 4.2).

You can also connect to the Dashboard Backend using the cross-platform
[Terminal TUI client](../The-Last-Math-Competition-AutoSolver-Terminal/README.md).

### 2.2 Mode B: Standalone PostgreSQL & Redis (`docker/infra/compose.yaml`)

Deploy dedicated, decoupled PostgreSQL and Redis containers independently of the application lifecycle:

```bash
cp .env.example .env
# Edit TLMC_PG_PASSWORD, TLMC_REDIS_PASSWORD, TLMC_PG_PORT, TLMC_REDIS_PORT in .env
docker compose --env-file .env -f docker/infra/compose.yaml up -d
# Or via helper script:
./scripts/deploy.sh --infra-only
```

### 2.3 Mode C: App-Only Against Custom / External PostgreSQL & Redis (`docker/compose.app.yaml`)

Connect TLMC to an external PostgreSQL and Redis (either Mode B above or your own managed instances) without starting bundled DB containers:

```bash
./scripts/deploy.sh --external-db \
  --pg-url "postgresql://tlmc:CHANGE_ME@127.0.0.1:5432/tlmc" \
  --redis-url "redis://:CHANGE_ME@127.0.0.1:6379/0"
```

Alternatively, configure `.env` (`TLMC_PG_URL`/`TLMC_REDIS_URL` or `TLMC_PG_HOST`/`TLMC_REDIS_HOST`) or `SK/sk.json`, then run:

```bash
docker compose --env-file .env -f docker/compose.app.yaml -f docker/compose.config.yaml up -d --build
```

> **Linux Host Loopback Note:** If your standalone PostgreSQL/Redis binds strictly to `127.0.0.1` on a Linux Docker host, `host.docker.internal` inside a bridge-networked `app` container will not reach `127.0.0.1`. In that case, either attach both stacks to a shared Docker network, bind the DB port to the `docker0` bridge IP, or add `network_mode: host` in a local `compose.override.yaml`.

### Mounting Agent CLIs & Config

The open-source container image intentionally does not bundle proprietary third-party agent CLIs
(`zcode`, `opencode`, `mcode`, `agy`, `claudecode`, `codex`). To run real tasks, mount your `config.json`, `SK/sk.json` (`0600`), and
any required CLI binaries/auth directories via a local `compose.override.yaml` (git-ignored).

### Service Control (supervisord)

Background services are defined in `docker/supervisord.conf` (with `deploy/supervisord.conf` kept as a
compatibility symlink):

- `account-manager`: refreshes expiring OAuth tokens, pre-warms quota snapshots, clears expired cooldowns.
- `scheduler`: checks pause flags and quota slots, syncs upstream, claims problems, spawns workers.
- `resumer`: restarts crashed tasks, resumes `PAUSED_QUOTA` / `PAUSED_MANUAL` tasks, retries pending submissions.
- `pr-tracker`: polls submitted PRs and runs hooks on merge/close.
- `pr-rework`: detects rejected PRs, summarizes feedback (via the managed `rework` role with heuristic fallback), and spawns rework tasks (see Section 4.1).
- `control`: serves signed Redis Streams RPC requests for the Dashboard / Terminal clients (see Section 4.2).
- `archiver`: consumes `tlmc:archive:queue` and builds the full-text `agent_steps` index.

```bash
# Opt in to background daemons
touch var/autostart
docker compose up -d

# Inspect or restart services (never kills active workers)
docker compose exec app supervisorctl -c docker/supervisord.conf status
docker compose exec app supervisorctl -c docker/supervisord.conf restart tlmc:*
```

---

## 3. Unified 4-Layer AI Routing, 6-Rate Costing & GitHub Pool

> **Compliance Notice:** Before pooling accounts for any third-party service (`agy`, `claude_sub`,
> `codex_sub`, `zai_sub`, `minimax_sub`, metered API providers, or GitHub), verify that your usage
> complies with that provider's Terms of Service.

All AI routing entities and credentials live in **PostgreSQL** (`tlmc` schema, hot-reloaded across all
daemons via Redis generation stamp `tlmc:routing:gen`), while `config.json` holds only static system
knobs. All worker, triage, and PR rework invocations run through the unified managed `AccountPool`
(legacy single-account fallback has been retired; existing host logins can be onboarded in one step
with `tlmc account import-ambient`).

### 3.1 Four-Layer AI Domain Model + Dedicated GitHub Pool

1. **Layer 1 — Providers & Model Catalog (`tlmc.providers`, `tlmc.provider_models`):**
   - **5 built-in subscription providers (`kind = "subscription"`, non-deletable):**
     - `agy` → `agy` CLI only (`cli_oauth`)
     - `claude_sub` → `claudecode` CLI only (`cli_oauth` / `setup-token`)
     - `codex_sub` → `codex` CLI only (`cli_oauth`)
     - `zai_sub` → `cli_oauth` (`zcode` only) or `coding_plan_key` (shared across `zcode`, `opencode`, `mcode`, with `5h`/`weekly` quota monitoring enforced)
     - `minimax_sub` → `cli_oauth` (`mcode` only) or `coding_plan_key` (shared across `mcode`, `zcode`, `opencode`)
   - **Custom & preset metered API providers (`kind = "metered_api"`):**
     - Create any number of named providers with protocols `openai_chat`, `openai_responses`, `anthropic_messages`, or `gemini`, or instantiate from 9 built-in presets: `deepseek`, `openrouter`, `zai_api_global`, `zai_api_cn`, `minimax_api_global`, `minimax_api_cn`, `openai`, `anthropic`, `gemini`.
     - Shared across open Coding Agents (`zcode`, `opencode`, `mcode`) via per-run `0600` temporary config overlays.
     - Each `(provider_id, model_id)` stores **6 per-model USD rates** ($ / 1M tokens): `input`, `output`, `cache_hit`, `cache_miss`, `cache_write_30m`, and `cache_write_12h`. Explicit `0.0` means free ($0.00); `NULL` falls back (`miss -> input -> 0`, `hit -> miss`, `write_12h -> miss`, `write_30m -> write_12h`). Unclassified cache-write tokens default to the `12h` bucket.
2. **Layer 2 — Inference Accounts (`tlmc.accounts`):**
   - Encrypted at rest with AES-256-GCM (`TLMC_ACCOUNT_MASTER_KEY` or `SK/sk.json:account_master_key`).
   - `cli_oauth` accounts materialize persistent `0700` sandboxes under `$TLMC_VAR_DIR/accounts/<provider>/<account_id>[/<coding_agent>]/home/`; `api_key` / `coding_plan_key` accounts use ephemeral per-run `0600` overlays.
   - Subscription accounts enforce `5h`/`weekly` quota reserve floors and optional daily/weekly token caps; metered API accounts enforce optional `daily_budget_usd` / `weekly_budget_usd` caps via `SUM(agent_runs.cost_usd)`.
3. **Layer 3 — Agent Profiles (`tlmc.agent_profiles`, `tlmc.profile_accounts`):**
   - Reusable `(coding_agent, provider_id, model_id, thinking_effort)` presets with optional account subset pinning (`--accounts`). Saving a profile automatically registers `(provider_id, model_id)` into `tlmc.provider_models`.
4. **Layer 4 — Role Routes (`tlmc.role_routes`, `tlmc.role_route_steps`):**
   - Ordered Primary + Fallback profile chains for `triage`, `prover`, `reviewer`, and `rework` (default `follow_role = "triage"`), plus `selection_policy`, `weekly_min`, `five_hour_min`, and `timeout_hours`.
5. **Dedicated GitHub Pool (`tlmc.github_accounts`):**
   - Encrypted GitHub PATs with explicit `can_sync` / `can_submit` flags, `github_id`, `fork_repo`, and hourly API rate-limit tracking.

### 3.2 Providers, Model Discovery & 6-Rate Pricing (`tlmc provider`)

```bash
# List built-in subscription and custom metered API providers
tlmc provider list
tlmc provider show deepseek

# Add a metered API provider from a preset or custom endpoint
tlmc provider add --preset deepseek
tlmc provider add my-gw --protocol openai_chat --base-url https://gw.example.com/v1 --header X-Title=TLMC

# Discover models from upstream /models and save into provider_models
tlmc provider models deepseek --discover --account ds-1

# Set 6-rate USD pricing per 1M tokens (explicit 0.0 = free; omit to fall back)
tlmc provider set-model deepseek deepseek-reasoner \
  --input-price 0.55 --output-price 2.19 \
  --cache-hit-price 0.14 --cache-miss-price 0.55 \
  --cache-write-30m-price 0.0 --cache-write-12h-price 0.0

tlmc provider edit my-gw --disabled
tlmc provider remove-model my-gw old-model
tlmc provider remove my-gw
```

### 3.3 Onboarding & Managing Inference Accounts (`tlmc account`)

Import existing local CLI logins (`~/.zcode`, `~/.gemini`, `~/.codex`, `~/.claude`, `~/.minimax`) and `SK/sk.json` tokens in one command:

```bash
tlmc account import-ambient
```

Interactively authenticate a subscription CLI account in an isolated `0700` sandbox (supports headless SSH):

```bash
tlmc account login zai_sub --name zai-1 --region global --priority 20
tlmc account login minimax_sub --name mm-1 --region global --priority 20
tlmc account login agy --name agy-1 --priority 20
tlmc account login codex_sub --name codex-1 --priority 10
tlmc account login claude_sub --name claude-1 --priority 20
```

Non-interactively add a metered API key, Coding Plan key, or Claude `setup-token`:

```bash
# Metered API key (after creating provider via `tlmc provider add`)
printf '%s\n' "$DEEPSEEK_API_KEY" | tlmc account add ds-1 --provider deepseek --api-key-stdin --daily-budget-usd 10.0

# Z.ai / MiniMax Coding Plan key (shared across zcode, opencode, mcode with 5h/weekly quota checks)
printf '%s\n' "$ZAI_CODING_KEY" | tlmc account add zai-plan-1 --provider zai_sub --coding-plan-key-stdin --region global

# Claude subscription setup-token
tlmc account add claude-2 --provider claude_sub --oauth-token "$CLAUDE_SETUP_TOKEN"
```

Day-to-day inference account operations:

```bash
tlmc account list
tlmc account list --provider codex_sub --status active
tlmc account show codex-1
tlmc account test ds-1
tlmc quota
tlmc account refresh --all
tlmc account edit codex-1 --priority 10 --max-concurrent 3 --daily-tokens 20000000
tlmc account edit ds-1 --daily-budget-usd 25.0 --weekly-budget-usd 100.0
tlmc account edit codex-1 --daily-tokens -1   # pass -1 to clear a numeric limit/budget
tlmc account disable codex-1 --reason "maintenance"
tlmc account enable codex-1
tlmc account remove codex-1 --purge-sandbox
```

#### Statistics (`tlmc stats`)

`tlmc stats` prints problem outcomes (full snapshot: proved / disproved / unprovable by category / no conclusion / in progress, triage, review pass rates, PR funnel, prover success by model and agent) and AI usage for a time window (`--range all|24h|7d|30d`, or `--since/--until` for a custom window; `--tz` sets the daily bucket zone). `--json` emits the same payload served by the `stats` control action, `GET /api/v1/stats`, and the `stats` MCP tool. Dashboard/Terminal responses are cached in Redis for 60 s; the Refresh button bypasses the cache.

`llm_calls` counts assistant turns; codex counts only outer `turn.completed` turns, and mcode plus pre-0009 history for agents without per-step usage are approximations. Runs not yet archived show up as "runs without call counts".

### 3.4 Agent Profiles & Role Routing (`tlmc profile`, `tlmc role`)

Supported `selection_policy` values:
- `earliest_reset_balanced` (default): balances utilization favoring quota windows that reset sooner.
- `most_headroom`: prefers the account with the highest remaining headroom.
- `priority_drain`: drains lower-`priority` (higher precedence) accounts first.

```bash
# Create / edit / rename reusable profiles
tlmc profile list
tlmc profile add zcode-ds-r1 --agent zcode --provider deepseek --model deepseek-reasoner --effort high
tlmc profile add codex-gpt54 --agent codex --provider codex_sub --model gpt-5.4 --effort high
tlmc profile edit zcode-ds-r1 --accounts ds-1,ds-2
tlmc profile rename zcode-ds-r1 zcode-deepseek-r1
tlmc profile remove old-profile

# Configure ordered Primary + Fallback chains per role (triage, prover, reviewer, rework)
tlmc role list
tlmc role set prover --primary zcode-glm-max --fallbacks zcode-deepseek-r1,codex-gpt54 \
  --policy earliest_reset_balanced --weekly-min 0.05 --five-hour-min 0.10 --timeout-hours 48
tlmc role set reviewer --primary agy-carbon-high --fallbacks codex-gpt54 --policy most_headroom
tlmc role set rework --follow triage
```

### 3.5 Dedicated GitHub Accounts (`tlmc github`)

```bash
# Sync-only token
printf '%s\n' "$GH_SYNC_PAT" | tlmc github add gh-sync --github-id <your-id> --sync --no-submit --token-stdin

# Sync + PR submit token (requires --fork)
printf '%s\n' "$GH_SUBMIT_PAT" | tlmc github add gh-main \
  --github-id <your-id> --fork <your-id>/The-Last-Math-Competition \
  --sync --submit --token-stdin

tlmc github list
tlmc github test gh-main
tlmc github edit gh-main --priority 10
tlmc github disable gh-main --reason "rotating PAT"
tlmc github enable gh-main
tlmc github remove gh-sync
```

### 3.6 Soft Session Affinity & Optional Task Debug Pinning

- **Soft session affinity:** On every proving round, the worker resolves the latest `RoleRoute("prover")`.
  If the task's `affinity_account_id` still matches the active profile's `(provider_id, coding_agent)` and
  is healthy, it resumes the existing CLI session (`--resume`). If the account hits quota/cooldown or you
  change the route/profile, the worker automatically starts a fresh CLI session on the next healthy account
  or fallback profile using the existing workspace files — no manual reset required.
- **Reviewer independence:** Controlled by `config.json` → `review.independence`:
  - `"distinct_provider"` (default): excludes the prover's `provider_id`.
  - `"distinct_model"`: allows the same aggregator provider (e.g. `openrouter`) as long as `model_id` differs.
  - `"none"`: disables independence filtering (for single-provider testing).
- **Operator debug pin** (pins an unfinished, non-running task to a specific profile and optional account):
  ```bash
  tlmc task pin <task_id> --profile codex-gpt54 --account codex-1
  tlmc task unpin <task_id>
  ```

### 3.7 Portable Routing Bundles (`tlmc routing`)

Export and import unified routing topology (v2 JSON format). By default secrets are redacted (safe for Git);
pass `--with-encrypted-secrets` on the CLI to include AES-256-GCM encrypted `accounts` and `github_accounts`
for cross-machine migration (written with mode `0600`, requiring the same `account_master_key`):

```bash
# Redacted topology backup (providers, models & 6-rate pricing, profiles, role routes)
tlmc routing export -o routing-topology.json
tlmc routing import -i routing-topology.json --overwrite

# Full cross-host backup including encrypted accounts & GitHub PATs (CLI-only)
tlmc routing export -o /tmp/full-routing.json --with-encrypted-secrets
tlmc routing import -i /tmp/full-routing.json --overwrite
```

### 3.8 Slimmed `config.json` & Automatic Legacy Migration

`config.json` now contains only static daemon/system knobs (`max_parallel`, `adaptive_concurrency`, `pause`,
`dry_run`, `upstream_repo`, `triage.batch_size`, `review.*`, `lean.*`, `submit.*`, `pr_tracker.*`,
`rework.*`, `accounts.*` timers, `control.*`, `resumer.*`, `isolation.*` — see `config.example.json`).
Running `tlmc db upgrade` automatically migrates legacy `config.json` routing keys into PostgreSQL, saves
a backup at `config.json.pre-v2.bak`, and rewrites the slimmed `config.json`.

### 3.9 Troubleshooting

- **`needs_reauth` status:** Re-run `tlmc account login <provider_id> --name <existing-name>` (for OAuth) or `tlmc account edit <name> --api-key ...` / `tlmc account enable <name>` to restore `active` status.
- **Tasks immediately entering `PAUSED_QUOTA` on fresh install:** Confirm at least one active inference account exists for the active `prover`/`reviewer` profiles (`tlmc quota` and `tlmc role list`).
- **Z.ai reset endpoint:** Never call `POST /api/v1/coding-plan/reset/status` manually; it consumes a limited reset allowance.

---

## 4. PR Rework Service & Redis Control Channel

### 4.1 PR Rework (`tlmc run pr-rework`)

`pr-rework` runs alongside `pr-tracker` under supervisord. It detects rejected PRs (configured via `rework.detect`:
`closed`, `changes_requested`, or `both`), collects PR comments/reviews/inline comments/failed CI logs, summarizes
actionable reasons (via the managed `rework` role in `tlmc.role_routes`, which follows `triage` by default, with
deterministic `HeuristicSummarizer` fallback; unknown reasons are marked `reason_unknown` for manual review), and
spawns a new rework task through the standard prover → checks → reviewer pipeline.

- **Submission limits:** Global default `rework.max_submissions_per_problem` (default `10`, first submission included)
  plus optional per-problem overrides (`problems.rework_max_submissions`). Once reached, the problem transitions to
  `resubmit_exhausted` until unlocked via `tlmc rework unlock <problem_id> [--limit N]` or the Dashboard.
- **Resubmission strategies (`rework.resubmit_strategy`):** `new_pr` (default, new branch + PR superseding the old one),
  `update_or_new`, or `reopen`.

### 4.2 Redis Control Channel (`tlmc run control`)

AutoSolver exposes **no HTTP server**. The Dashboard Server communicates with AutoSolver over signed Redis Streams
RPC (`tlmc:ctl:*`):

1. Generate a shared 64-hex HMAC key and place the identical value in `SK/sk.json` (`control_hmac_key`) or env
   `TLMC_CONTROL_HMAC_KEY` on both AutoSolver and the Dashboard Server:
   ```bash
   python3 -c "import secrets; print(secrets.token_hex(32))"
   ```
2. Restrict the Dashboard's Redis account with an ACL limited to the control prefix:
   ```
   user tlmc_dashboard on >STRONG_PASSWORD ~tlmc:ctl:* -@all +xadd +blpop +ping
   ```
3. Verify locally with `tlmc control call status '{}'`.

### 4.3 Dashboard Streamable HTTP MCP Server (`/mcp`)

`Dashboard-Server` also embeds a stateless **Streamable HTTP MCP server** at `/mcp` (and `/mcp/`) that exposes **77 1:1 flat tools** (37 read + 40 write) and read-only `tlmc://*` resources over the same signed Redis Streams control channel, requiring no local wrapper or extra ports and working safely across multi-worker Uvicorn and Apache `mod_proxy_http`.

- **Client setup (Antigravity / Claude Code / Cursor):**
  ```json
  {
    "mcpServers": {
      "tlmc": {
        "type": "http",
        "url": "https://<YOUR_SERVER_HOST>/mcp",
        "headers": {
          "Authorization": "Bearer <YOUR_ACCESS_KEY_OR_SESSION_TOKEN>"
        }
      }
    }
  }
  ```
- **Dual Bearer Auth:** Accepts either a 30-day sliding `Session` token (`mcp:session-<id>`) or the static `Access Key` (`mcp:access-key`, protected by `LoginAttempt` 5-failures/minute/IP rate limiting and a 5-minute process-local SHA-256 verification cache).
- **Audit Trail:** All 40 MCP write tools write secret-redacted entries to `AuditLog` with `method="MCP"` and `path="/mcp/<tool_name>"`. Filter MCP activity via `GET /api/v1/audit-logs?method=MCP` or the `audit_logs_list` tool. See [2026-12-27-dashboard-mcp-server-design.md](./design/2026-12-27-dashboard-mcp-server-design.md) for the full tool & resource catalog.
