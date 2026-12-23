# Operations & Deployment Guide

This guide covers containerized deployment, configuration via environment variables, service management,
and the optional multi-account manager.

---

## 1. Environment Variables & Configuration Precedence

All runtime paths and secrets can be configured via environment variables (which always take precedence
over `SK/sk.json`), enabling stateless containers and CI workflows without a secrets file on disk.

| Variable | Purpose | Default |
|---|---|---|
| `TLMC_ROOT` | Repository / app root directory | Package parent directory (`/app` in Docker) |
| `TLMC_VAR_DIR` | Mutable runtime data directory (`mirror/`, `runs/`, `reviews/`, `archive/`, `accounts/`, `logs/`) | `$TLMC_ROOT/var` |
| `TLMC_CONFIG` | Path to `config.json` | `$TLMC_ROOT/config.json` |
| `TLMC_SECRETS` | Path to `SK/sk.json` | `$TLMC_ROOT/SK/sk.json` |
| `TLMC_PG_URL` | PostgreSQL connection URL | `SK/sk.json:pg_url` |
| `TLMC_REDIS_URL` | Redis connection URL | `SK/sk.json:redis_url` |
| `TLMC_GITHUB_TOKEN` | GitHub PAT for `gh` / mirror push | `SK/sk.json:github_token` (or ambient `gh auth`) |
| `TLMC_ZAI_OAUTH_TOKEN` | Z.ai quota token (alias: `ZAI_API_KEY`) | `SK/sk.json:zai_oauth_token` / `ZAI_API_KEY` |
| `TLMC_ACCOUNT_MASTER_KEY` | 256-bit URL-safe base64 key for `tlmc.accounts` encryption | `SK/sk.json:account_master_key` |
| `TLMC_AUTO_MIGRATE` | Run `tlmc db upgrade` on container boot (`1` / `0`) | `1` |
| `TLMC_AUTOSTART` | Start supervisord daemons on container boot (`1` / `0`) | `0` (also enabled if `$TLMC_VAR_DIR/autostart` exists) |

---

## 2. Docker Compose Deployment

`compose.yaml` brings up PostgreSQL 16 (bound to `127.0.0.1` only), Redis 7, and the `app` container
with `init: true` so orphaned worker subprocesses are reaped cleanly.

```bash
# Build with the Lean toolchain pinned in config.example.json
docker compose build --build-arg LEAN_TOOLCHAIN=leanprover/lean4:v4.37.1

# Start infrastructure and verify health
docker compose up -d postgres redis
docker compose run --rm app tlmc db upgrade
docker compose run --rm app tlmc doctor --offline --require-toolchain
docker compose run --rm app tlmc demo --real-toolchain
```

### Mounting Agent CLIs & Config

The open-source container image intentionally does not bundle proprietary third-party agent CLIs
(`zcode`, `agy`, `codex`). To run real tasks, mount your `config.json`, `SK/sk.json` (`0600`), and
any required CLI binaries/auth directories via a local `compose.override.yaml` (git-ignored).

### Service Control (supervisord)

Background services are defined in `docker/supervisord.conf` (with `deploy/supervisord.conf` kept as a
compatibility symlink):

- `account-manager`: refreshes expiring OAuth tokens, pre-warms quota snapshots, clears expired cooldowns.
- `scheduler`: checks pause flags and quota slots, syncs upstream, claims problems, spawns workers.
- `resumer`: restarts crashed tasks, resumes `PAUSED_QUOTA` / `PAUSED_MANUAL` tasks, retries pending submissions.
- `pr-tracker`: polls submitted PRs and runs hooks on merge/close.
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

> **Compliance Notice:** Before pooling multiple accounts for any third-party service (`zcode`, `agy`,
> `codex`, `github`), verify that your usage complies with that provider's Terms of Service.
> This feature is strictly optional: when the `tlmc.accounts` table is empty, `tlmc` runs in
> single-account mode.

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
# ZCode (optional ZAI_API_KEY via stdin for remote quota checks)
tlmc account login zcode --name zcode-1 --roles triage,prover --priority 20
printf '%s\n' "$ZAI_API_KEY" | tlmc account login zcode --name zcode-1 --zai-api-key-stdin

# Antigravity (Google OAuth)
tlmc account login agy --name agy-1 --roles reviewer --priority 20

# Codex (device-code OAuth or OpenAI API key)
tlmc account login codex --name codex-1 --roles triage,prover,reviewer --priority 10
printf '%s\n' "$OPENAI_API_KEY" | tlmc account login codex --name codex-api-1 --api-key-stdin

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

Example `config.json` excerpt:

```json
{
  "prover": {
    "cli": "zcode",
    "model": "GLM-5.4",
    "reasoning_level": "max",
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
