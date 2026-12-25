# Operations & Deployment Guide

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
Dashboard Backend (`127.0.0.1:8011`) and Frontend (`127.0.0.1:8012`) alongside the stack.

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

AutoResolver exposes **no HTTP server**. The Dashboard Server communicates with AutoResolver over signed Redis Streams
RPC (`tlmc:ctl:*`):

1. Generate a shared 64-hex HMAC key and place the identical value in `SK/sk.json` (`control_hmac_key`) or env
   `TLMC_CONTROL_HMAC_KEY` on both AutoResolver and the Dashboard Server:
   ```bash
   python3 -c "import secrets; print(secrets.token_hex(32))"
   ```
2. Restrict the Dashboard's Redis account with an ACL limited to the control prefix:
   ```
   user tlmc_dashboard on >STRONG_PASSWORD ~tlmc:ctl:* -@all +xadd +blpop +ping
   ```
3. Verify locally with `tlmc control call status '{}'`.

---

## 5. Automated CI/CD & Zero-Interruption Server Deployment

Each repository (`The-Last-Math-Competition-AutoResolver`, `Dashboard-Server`, and `Dashboard-Server-Frontend`) runs
GitHub-hosted CI (`ubuntu-latest`) on every push to `main`:

- **Main repository (`deploy-main`):** runs Ruff, Gitleaks, bytecode compilation + wheel build, unit tests, PostgreSQL + Redis integration tests, and Docker smoke tests before invoking the deploy job.
- **Dashboard Backend (`deploy-dashboard-server`):** runs Ruff, Gitleaks, bytecode compilation, Django migration/system checks, unit tests, and Docker `/healthz` smoke test.
- **Dashboard Frontend (`deploy-dashboard-frontend`):** runs Gitleaks, `npm test`, `tsc -b && vite build`, and Nginx container smoke tests.

### 5.1 Active Worker Zero-Interruption Guarantee

When `deploy-main` updates the AutoResolver server:

- **No container restarts:** `The-Last-Math-Competition-AutoResolver`, PostgreSQL, and Redis containers are never stopped or recreated.
- **Active proving workers remain untouched:** `tlmc worker <task_id>` and `tlmc triage-batch` run in detached POSIX sessions (`start_new_session=True`) with `stopasgroup=false` / `killasgroup=false` in `docker/supervisord.conf`. Stopping only `tlmc:*` supervisord services (`account-manager`, `scheduler`, `resumer`, `pr-tracker`, `pr-rework`, `control`, `archiver`) pauses new dispatches without signaling running workers, and the global pause flag is never modified.
- **Atomic code rollout & rollback:** The runner streams a verified `git bundle` over SSH `stdin`, checks out atomically, compiles bytecode, runs `tlmc db upgrade` and `tlmc doctor --offline`, reloads `supervisord`, and rolls back cleanly if verification fails.

### 5.2 Server Setup & Repository Configuration

1. Install the restricted deploy handler on the target host:
   ```bash
   install -m 0755 scripts/server-ci-deploy.sh /usr/local/sbin/tlmc-ci-deploy
   ```
2. Create a dedicated Ed25519 deploy SSH keypair and restrict it in `/root/.ssh/authorized_keys`:
   ```
   command="/usr/local/sbin/tlmc-ci-deploy",no-port-forwarding,no-X11-forwarding,no-agent-forwarding,no-pty ssh-ed25519 <PUBLIC_KEY> tlmc-github-actions-deploy
   ```
3. Configure GitHub Actions repository secrets (`DEPLOY_SSH_HOST`, `DEPLOY_SSH_PORT`, `DEPLOY_SSH_USER`, `DEPLOY_SSH_KEY`, `DEPLOY_SSH_KNOWN_HOSTS`) and repository variable `AUTO_DEPLOY_ENABLED=true` on each repository you want to auto-deploy.
4. Manual re-deploy / forced rollback is available via `workflow_dispatch` with `deploy=true`.
