# TLMC AutoSolver — guide for coding agents and contributors

This repository contains `tlmc`, an unofficial pipeline that attempts conjectures from
[The Last Math Competition](https://github.com/RSI-Labs/The-Last-Math-Competition) with AI agents:
a prover writes a Lean 4 proof and a LaTeX report, deterministic checks and an independent AI
reviewer audit it, and (only when explicitly enabled) a pull request is opened upstream.

Design documents: `docs/design/`. Operations & multi-account guide: `docs/operations.md`.
Threat model & safety boundaries: `docs/threat-model.md`.

## Conventions

- Repository content (code, comments, docstrings, commit messages, PRs, issues, primary docs) is written in **English**. User-facing Simplified Chinese translations (`*.zh-CN.md`) may be maintained alongside their English counterparts.
- **Never commit secrets or machine-specific data**: tokens, passwords, private hostnames or IPs,
  absolute home-directory paths. Secrets live only in `SK/sk.json` (git-ignored) or environment
  variables; copy `SK/sk.json.example` and `config.example.json` to start.
- Machine-specific operator notes (servers, SSH ports, container passwords) belong in
  `AGENTS.local.md` (git-ignored) or a private repository, not here.
- Runtime data is written only under `var/`. Do not edit PostgreSQL schema `tlmc` by hand; use the `tlmc` CLI
  (for example `tlmc problem reset`) and Alembic migrations.
- Never call the z.ai `POST /api/v1/coding-plan/reset/status` endpoint (it consumes a limited reset allowance).
- Safe defaults must stay safe: `dry_run: true` and `submit.mode: "manual"` in `config.example.json`.

## Development

```bash
python3.12 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/tlmc init --github-id your-github-id
.venv/bin/tlmc doctor --offline
.venv/bin/pytest                               # unit tests (no PostgreSQL, no network)
TLMC_TEST_PG_URL=postgresql://... .venv/bin/pytest -m integration
```

## Process layout

Services run under supervisord (`docker/supervisord.conf`, symlinked at `deploy/supervisord.conf`, logs in `var/logs/`):

| Process | Entry point | Role |
|---|---|---|
| account-manager | `tlmc run account-manager` | Single instance (Redis lock). Refreshes expiring OAuth tokens, pre-warms quota snapshots, restores accounts after 429/1302 cooldowns, quarantines invalid credentials (`needs_reauth`) |
| scheduler | `tlmc run scheduler` | Single instance (Redis lock). Checks pause flags and quota/health slots, syncs upstream, claims problems, launches one worker per task |
| resumer | `tlmc run resumer` | Every 60 s: restarts crashed tasks, resumes `PAUSED_QUOTA` / `PAUSED_MANUAL` tasks, retries pending submissions |
| pr-tracker | `tlmc run pr-tracker` | Polls submitted PRs; calls `src/tlmc/hooks.py` when merged or closed |
| pr-rework | `tlmc run pr-rework` | Detects rejected PRs, summarizes actionable feedback, and spawns rework tasks |
| control | `tlmc run control` | Handles signed Redis Streams RPC (`tlmc:ctl:*`) for Dashboard / Terminal clients |
| archiver | `tlmc run archiver` | Consumes `tlmc:archive:queue`, archives agent context and builds the full-text index |
| worker | `tlmc worker <task_id>` | One task state machine: prover → deterministic checks → reviewer → submit |
| triage | `tlmc triage-batch` | Cheap batch assessment of problems into `problems.triage_score` |

Useful commands: `tlmc status`, `tlmc quota`, `tlmc pause drain|stop|none`, `tlmc task show|start <id>`,
`tlmc problem show|reset <id>`, `tlmc submit <task>` (approve a submission when `submit.mode = "manual"`),
`tlmc rework status|unlock`, `tlmc control call`, `tlmc init`, `tlmc doctor`, `tlmc demo`,
`supervisorctl -c docker/supervisord.conf status|restart tlmc:*` (restarting services does not kill running workers).

## Data locations

| Data | Location |
|---|---|
| Persistent state | PostgreSQL schema `tlmc`: `accounts`, `problems`, `tasks`, `rounds`, `agent_runs`, `agent_steps` (full-text index), `artifacts`, `submissions`, `quota_snapshots`, `sync_runs`, `events` |
| Ephemeral coordination | Redis (prefix `tlmc:`): pause flags, heartbeats, locks, account leases, usage counters, build semaphore, adaptive concurrency, archive queue, PR rate |
| Config / secrets | `config.json` (git-ignored, from `config.example.json`) / `SK/sk.json` (git-ignored) |
| Account sandboxes | `var/accounts/<provider>/<account_id>/home/` (mode `0700`) |
| Upstream mirror | `var/mirror/` (`upstream` = competition repo, `origin` = your fork) |
| Task workspaces | `var/runs/<problem>/<task>/` |
| Review sandboxes | `var/reviews/<task>/round-<n>/` |
| Archive | `var/archive/<problem>/<task>/round-<n>/...` |

## Querying history

Read-only `tlmc ctx` commands: `tlmc ctx history <problem_id>`, `tlmc ctx search "<keywords>"`,
`tlmc ctx show <agent_run_id>`, `tlmc ctx files <task_id>`. Direct SQL is also possible, for example
`SELECT agent_run_id, step_idx, kind FROM tlmc.agent_steps WHERE tsv @@ plainto_tsquery('simple', '...');`

## Review modes (`config.json` → `review.mode`)

| Mode | Deterministic checks | Reviewer session | Prior review provided |
|---|---|---|---|
| `layered_with_prior` (default) | yes | fresh each round | yes (`PRIOR_REVIEW.json`) |
| `layered_fresh` | yes | fresh each round | no |
| `gemini_only` | no | fresh each round | no |

The reviewer sandbox contains no prover memory, transcripts, `result.json`, or `tlmc ctx`, so the review stays independent.

## Multi-account manager & decoupled agent profiles

`tlmc` decouples **Coding Agents** (`zcode`, `opencode`, `mcode`, `agy`, `claudecode`, `codex`) from
**Account Providers** (`agy`, `claude_sub`, `codex_sub`, `zai`, `minimax`, `openai_compat`,
`anthropic_compat`, `gemini_api`, `github`). Named `agent_profiles` in `config.json` let different roles
and fallbacks reuse the same Coding Agent with different models and native `thinking_effort` settings,
while `agy`, `claudecode`, and `codex` remain strictly locked to their own official subscription providers
(`agy`, `claude_sub`, `codex_sub`) with API keys disallowed. Open API providers (`zai`/`minimax` API keys,
`openai_compat`, `anthropic_compat`, `gemini_api`) are shared across `zcode`, `opencode`, and `mcode` via
per-run `0600` temporary config overlays.

Credentials are encrypted with AES-256-GCM (master key in `SK/sk.json` → `account_master_key` or
`TLMC_ACCOUNT_MASTER_KEY`) and materialized into per-account `0700` sandboxes with quota-aware routing.
With an empty `tlmc.accounts` table the system falls back to single-account mode. Commands:
`tlmc account import-ambient|login|list|show|refresh|set-limits|enable|disable|remove`,
`tlmc account export-bundle|import-bundle`, `tlmc task rebind-account`. See `docs/operations.md`.

> Make sure your use of any pooled third-party account complies with that service's terms.
