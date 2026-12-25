# Operations & Deployment Guide

[中文版](./operations.zh-CN.md)

This guide covers containerized deployment, configuration via environment variables, service management,
and the optional multi-account manager.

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
| `TLMC_CONFIG` | Path to `config.json` | `$TLMC_ROOT/config.json` |
| `TLMC_SECRETS` | Path to `SK/sk.json` | `$TLMC_ROOT/SK/sk.json` |
| `TLMC_PG_URL` | PostgreSQL connection URL (highest priority) | `SK/sk.json:pg_url` |
| `TLMC_PG_HOST` (+ `PORT`, `USER`, `PASSWORD`, `DB`) | Discrete PostgreSQL connection fields (used when `TLMC_PG_URL` is unset and `TLMC_PG_HOST` is non-empty) | unset |
| `TLMC_REDIS_URL` | Redis connection URL (highest priority) | `SK/sk.json:redis_url` |
| `TLMC_REDIS_HOST` (+ `PORT`, `USER`, `PASSWORD`, `DB`) | Discrete Redis connection fields (used when `TLMC_REDIS_URL` is unset and `TLMC_REDIS_HOST` is non-empty) | unset |
| `TLMC_GITHUB_TOKEN` | GitHub PAT for `gh` / mirror push | `SK/sk.json:github_token` (or ambient `gh auth`) |
| `TLMC_ZAI_OAUTH_TOKEN` | Z.ai quota token (alias: `ZAI_API_KEY`) | `SK/sk.json:zai_oauth_token` / `ZAI_API_KEY` |
| `TLMC_ACCOUNT_MASTER_KEY` | 256-bit URL-safe base64 key for `tlmc.accounts` encryption | `SK/sk.json:account_master_key` |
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
# One-click deploy (creates .env, config.json, SK/sk.json, migrates DB, verifies doctor)
./scripts/deploy.sh --demo

# Or manually with Docker Compose:
docker compose build --build-arg LEAN_TOOLCHAIN=leanprover/lean4:v4.37.1
docker compose up -d postgres redis
docker compose run --rm app tlmc db upgrade
docker compose run --rm app tlmc doctor --offline --require-toolchain
docker compose run --rm app tlmc demo --real-toolchain
```

If optional Dashboard submodules are checked out (`git submodule update --init --recursive`), add
`-f docker/compose.dashboard.yaml` (or pass `--with-dashboard` to `./scripts/deploy.sh`) to start the
Dashboard Backend (`127.0.0.1:8011`) and Frontend (`127.0.0.1:8012`) alongside the stack. You can also
connect to the Dashboard Backend using the cross-platform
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
(`zcode`, `agy`, `codex`, `opencode`, `mcode`, `claudecode`). To run real tasks, mount your `config.json`, `SK/sk.json` (`0600`), and
any required CLI binaries/auth directories via a local `compose.override.yaml` (git-ignored).

### Service Control (supervisord)

Background services are defined in `docker/supervisord.conf` (with `deploy/supervisord.conf` kept as a
compatibility symlink):

- `account-manager`: refreshes expiring OAuth tokens, pre-warms quota snapshots, clears expired cooldowns.
- `scheduler`: checks pause flags and quota slots, syncs upstream, claims problems, spawns workers.
- `resumer`: restarts crashed tasks, resumes `PAUSED_QUOTA` / `PAUSED_MANUAL` tasks, retries pending submissions.
- `pr-tracker`: polls submitted PRs and runs hooks on merge/close.
- `pr-rework`: detects rejected PRs, summarizes feedback, and spawns rework tasks (see Section 4.1).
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

## 3. Advanced: Multi-Account Pool

> **Compliance Notice:** Before pooling multiple accounts for any third-party service (`agy`,
> `claude_sub`, `codex_sub`, `zai`, `minimax`, `openai_compat`, `anthropic_compat`, `gemini_api`, `github`),
> verify that your usage complies with that provider's Terms of Service.
> This feature is strictly optional: when the `tlmc.accounts` table is empty, `tlmc` runs in
> single-account mode.

`tlmc` decouples **Coding Agents** (`zcode`, `opencode`, `mcode`, `agy`, `claudecode`, `codex`) from
**Account Providers** (9 providers):

- **Proprietary official-subscription providers (strict 1:1 CLI binding, API keys forbidden):**
  - `agy` → `agy` CLI only (Google OAuth)
  - `claude_sub` → `claudecode` CLI only (official OAuth / setup-token)
  - `codex_sub` → `codex` CLI only (ChatGPT OAuth)
- **Open / shared providers (usable across `zcode`, `opencode`, `mcode` when backed by an API key):**
  - `zai`, `minimax` (pure OAuth stays bound to `zcode`/`mcode`; API key accounts are shared across open CLIs)
  - `openai_compat`, `anthropic_compat`, `gemini_api` (shared across `zcode`, `opencode`, `mcode` via per-run `0600` temporary overlays)
- **Repository provider:** `github` (`sync` / `submit`).

All pooled credentials are encrypted at rest in PostgreSQL using AES-256-GCM (master key in
`TLMC_ACCOUNT_MASTER_KEY` or `SK/sk.json:account_master_key`) and materialized into per-account
`0700` sandboxes under `$TLMC_VAR_DIR/accounts/<provider>/<account_id>/home/`.

### 3.1 Onboarding Accounts

Import existing logins from the current `$HOME` and `SK/sk.json`:

```bash
tlmc account import-ambient
```

Or authenticate a new account in an isolated `0700` sandbox (supports headless SSH):

```bash
# Z.ai (OAuth for zcode, or API key shared across zcode/opencode/mcode)
tlmc account login zai --name zai-1 --roles triage,prover --priority 20
printf '%s\n' "$ZAI_API_KEY" | tlmc account login zai --name zai-api-1 --api-key-stdin --models glm-5,glm-4.5

# MiniMax (OAuth for mcode, or API key shared across zcode/opencode/mcode)
tlmc account login minimax --name minimax-1 --roles triage,prover,reviewer --priority 20
printf '%s\n' "$MINIMAX_API_KEY" | tlmc account login minimax --name minimax-api-1 --api-key-stdin

# Proprietary official subscriptions (OAuth / setup-token only; API keys are rejected)
tlmc account login agy --name agy-1 --roles reviewer --priority 20
tlmc account login codex_sub --name codex-1 --roles triage,prover,reviewer --priority 10
tlmc account login claude_sub --name claude-1 --roles triage,prover,reviewer --priority 20

# Open third-party API providers (shared across zcode, opencode, mcode)
printf '%s\n' "$OPENAI_API_KEY" | tlmc account login openai_compat --name oai-1 --base-url https://api.openai.com/v1 --models gpt-5.4,o3 --api-key-stdin
printf '%s\n' "$ANTHROPIC_API_KEY" | tlmc account login anthropic_compat --name anth-1 --base-url https://api.anthropic.com --models claude-opus-4-6 --api-key-stdin
printf '%s\n' "$GEMINI_API_KEY" | tlmc account login gemini_api --name gem-1 --models gemini-2.5-pro --api-key-stdin

# GitHub (sync-only by default unless --fork-repo is provided)
tlmc account login github --name gh-sync --github-id <your-id> --roles sync
tlmc account login github --name gh-submit --github-id <your-id> --fork-repo <owner/repo> --roles sync,submit
```

### 3.2 Day-to-Day Commands

```bash
tlmc account list
tlmc account list --provider codex --role prover
tlmc account show codex-1
tlmc quota
tlmc account refresh --all
tlmc account set-limits codex-1 --priority 10 --max-concurrent 3 --daily-tokens 20000000
tlmc account set-limits codex-1 --daily-tokens -1   # pass -1 to clear a limit
tlmc account disable codex-1 --reason "maintenance"
tlmc account enable codex-1
tlmc account remove codex-1 --purge-sandbox
```

### 3.3 Sticky Prover Binding & Rebinding

- **Prover stickiness:** Once a task binds to a prover account (`tasks.prover_account_id`), later rounds
  and `PAUSED_QUOTA` resumes reuse that account to preserve CLI session context.
- **Distinct reviewer provider:** With `review.require_distinct_provider: true` (default), reviewers
  exclude the prover's provider and fail over immediately on 429/quota exhaustion.
- **Manual rebind** (clears CLI session ID while keeping all files in `var/runs/`):
  ```bash
  tlmc task rebind-account <task_id> --account codex-1
  tlmc task rebind-account <task_id> --auto
  ```

### 3.4 Cross-Machine Encrypted Bundles

Export accounts on a workstation with a browser and import them on a headless host using PBKDF2-SHA256 + AES-256-GCM (`0600`):

```bash
tlmc account export-bundle /tmp/accounts.tlmc-bundle
tlmc account import-bundle /tmp/accounts.tlmc-bundle --overwrite
```

### 3.5 Selection Policies & Configuration

Supported `selection_policy` values (defined in `src/tlmc/config.py`):

- `earliest_reset_balanced` (default): balances quota utilization favoring windows that reset sooner.
- `most_headroom`: prefers the account with the highest remaining quota headroom.
- `priority_drain`: drains lower-`priority` (higher precedence) accounts first.

Example `config.json` excerpt using decoupled `agent_profiles`:

```json
{
  "agent_profiles": {
    "prover_zai": {
      "coding_agent": "zcode",
      "account_provider": "zai",
      "model": "glm-5",
      "thinking_effort": "max"
    },
    "prover_codex": {
      "coding_agent": "codex",
      "account_provider": "codex_sub",
      "model": "gpt-5.4",
      "thinking_effort": "high"
    },
    "reviewer_agy": {
      "coding_agent": "agy",
      "account_provider": "agy",
      "model": "gemini-3.1-pro-high",
      "disable_thinking_effort": true
    }
  },
  "prover": {
    "profile": "prover_zai",
    "selection_policy": "earliest_reset_balanced",
    "fallbacks": [
      { "cli": "codex", "model": "gpt-5.4", "effort": "high" }
    ]
  },
  "reviewer": {
    "cli": "agy",
    "model": "gemini-4-carbon-high",
    "selection_policy": "most_headroom",
    "fallbacks": [
      { "cli": "codex", "model": "gpt-5.4", "effort": "high" }
    ]
  },
  "review": {
    "mode": "layered_with_prior",
    "max_rounds": 30,
    "require_distinct_provider": true
  },
  "accounts": {
    "selection_policy": "earliest_reset_balanced",
    "refresh_interval_seconds": 300,
    "refresh_lead_seconds": 900,
    "rate_limit_cooldown_seconds": 300,
    "rate_limit_max_cooldown_seconds": 3600,
    "github_min_remaining": 0.05
  }
}
```

### 3.6 Troubleshooting

- **`needs_reauth` status:** Re-run `tlmc account login <provider> --name <existing-name>` to overwrite credentials and restore `active` status.
- **Z.ai reset endpoint:** Never call `POST /api/v1/coding-plan/reset/status` manually; it consumes a limited reset allowance.

---

## 4. PR Rework Service & Redis Control Channel

### 4.1 PR Rework (`tlmc run pr-rework`)

`pr-rework` runs alongside `pr-tracker` under supervisord. It detects rejected PRs (configured via `rework.detect`:
`closed`, `changes_requested`, or `both`), collects PR comments/reviews/inline comments/failed CI logs, summarizes
actionable reasons (AI summarizer with heuristic fallback; unknown reasons are marked `reason_unknown` for manual
review), and spawns a new rework task through the standard prover → checks → reviewer pipeline.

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
