# TLMC AutoSolver — guide for coding agents and contributors

[中文版](./AGENTS.zh-CN.md)

This repository contains `tlmc`, an unofficial pipeline that attempts conjectures from
[The Last Math Competition](https://github.com/RSI-Labs/The-Last-Math-Competition) with AI agents:
a prover writes a Lean 4 proof and a LaTeX report, deterministic checks and an independent AI
reviewer audit it, and (only when explicitly enabled and approved) a pull request is opened upstream.

Design documents: `docs/design/` (see [docs/design/README.md](docs/design/README.md)).
Operations & unified AI routing guide: [docs/operations.md](docs/operations.md).
Threat model & safety boundaries: [docs/threat-model.md](docs/threat-model.md).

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
.venv/bin/tlmc init
.venv/bin/tlmc db upgrade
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
| control | `tlmc run control` | Handles signed Redis Streams RPC (`tlmc:ctl:*`) for Dashboard / Terminal clients and the Dashboard Server's built-in stateless Streamable HTTP MCP server at `/mcp` (77 1:1 tools + `tlmc://*` resources) |
| archiver | `tlmc run archiver` | Consumes `tlmc:archive:queue`, archives agent context and builds the full-text index |
| worker | `tlmc worker <task_id>` | One task state machine: prover → deterministic checks → reviewer → submit |
| triage | `tlmc triage-batch` | Cheap batch assessment of problems into `problems.triage_score` |

Useful commands: `tlmc status`, `tlmc quota`, `tlmc stats [--range all|24h|7d|30d] [--since ISO] [--json]`, `tlmc pause drain|stop|none`, `tlmc task show|start|pin|unpin <id>`,
`tlmc problem show|reset <id>`, `tlmc submit <task>` (approve a submission when `submit.mode = "manual"`),
`tlmc rework status|unlock`, `tlmc control call`, `tlmc init`, `tlmc db upgrade`, `tlmc doctor`, `tlmc demo`,
`tlmc provider|account|profile|role|github|routing`,
`supervisorctl -c docker/supervisord.conf status|restart tlmc:*` (restarting services does not kill running workers).

## Data locations

| Data | Location |
|---|---|
| Persistent state | PostgreSQL schema `tlmc`: `providers`, `provider_models`, `accounts`, `agent_profiles`, `profile_accounts`, `role_routes`, `role_route_steps`, `github_accounts`, `routing_revisions`, `problems`, `tasks`, `rounds`, `agent_runs`, `agent_steps` (full-text index), `artifacts`, `submissions`, `rejections`, `quota_snapshots`, `sync_runs`, `config_revisions`, `events` |
| Ephemeral coordination | Redis (prefix `tlmc:`): pause flags, heartbeats, locks, account leases, usage counters, build semaphore, adaptive concurrency, archive queue, PR rate, control channel (`tlmc:ctl:*`), routing hot-reload generation stamp (`tlmc:routing:gen`) |
| Config / secrets | `config.json` (git-ignored, static system parameters from `config.example.json`) / `SK/sk.json` (git-ignored) |
| Account sandboxes | `var/accounts/<provider>/<account_id>[/<coding_agent>]/home/` (mode `0700`, for `cli_oauth` accounts only) |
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

## Unified 4-layer AI routing, 6-rate costing & dedicated GitHub pool

`tlmc` stores all AI routing topology and encrypted credentials in PostgreSQL (hot-reloaded across daemons without restart via Redis `tlmc:routing:gen`), keeping `config.json` strictly for static system and daemon parameters:

1. **Providers & model catalog (`tlmc.providers`, `tlmc.provider_models`)**: 5 built-in subscription providers (`agy`, `claude_sub`, `codex_sub`, `zai_sub`, `minimax_sub`) plus arbitrary custom/preset metered API providers (`openai_chat`, `openai_responses`, `anthropic_messages`, `gemini`), supporting 6 per-model USD rates (`input`, `output`, `cache_hit`, `cache_miss`, `cache_write_30m`, `cache_write_12h`; explicit `0` = free, `NULL` falls back by rule).
2. **Inference account pool (`tlmc.accounts`)**: Encrypted with AES-256-GCM (master key in `SK/sk.json` → `account_master_key` or `TLMC_ACCOUNT_MASTER_KEY`). Subscription providers enforce `5h`/`weekly` quota floors and token caps (`zai_sub`/`minimax_sub` support both `cli_oauth` and shared `coding_plan_key`); metered API providers enforce daily/weekly USD budget caps over `SUM(agent_runs.cost_usd)`.
3. **Agent profiles (`tlmc.agent_profiles`, `tlmc.profile_accounts`)**: Reusable `(coding_agent, provider_id, model_id, thinking_effort)` execution presets. `agy`, `claudecode`, and `codex` remain strictly locked to their official subscription providers (`agy`, `claude_sub`, `codex_sub`) with third-party API env vars stripped; open CLIs (`zcode`, `opencode`, `mcode`) share `metered_api` and `coding_plan_key` accounts via per-run `0600` temporary config overlays.
4. **Role routing (`tlmc.role_routes`, `tlmc.role_route_steps`)**: Ordered primary/fallback profile chains for `triage`, `prover`, `reviewer`, and `rework` (defaults to `follow_role = "triage"`). Prover uses **Soft Session Affinity** (`tasks.affinity_*`) with seamless failover on cooldown/exhaustion or routing updates; Reviewer enforces `review.independence` (`distinct_provider` | `distinct_model` | `none`).
5. **Dedicated GitHub pool (`tlmc.github_accounts`)**: Separately manages encrypted PATs for `sync` and `submit` (`github_id` + `fork_repo`).

All worker, triage, and rework runs execute through the managed `AccountPool` (legacy single-account fallback has been retired; onboard local logins with `tlmc account import-ambient`). Flattened CLI command groups:
`tlmc provider`, `tlmc account`, `tlmc profile`, `tlmc role`, `tlmc github`, `tlmc routing export|import`, and `tlmc task pin|unpin`. See [docs/operations.md](docs/operations.md) and [docs/design/2026-12-26-unified-ai-routing-and-account-design.md](docs/design/2026-12-26-unified-ai-routing-and-account-design.md).

> Make sure your use of any pooled third-party account complies with that service's terms.
