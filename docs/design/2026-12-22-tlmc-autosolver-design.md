# TLMC AutoSolver — Design Spec

[中文版](./2026-12-22-tlmc-autosolver-design.zh-CN.md)

> **Historical Note:** This is the v1 core pipeline specification. Multi-account governance, AI routing,
> `config.json` layout, and GitHub credential pooling have since evolved in
> [2026-12-26-unified-ai-routing-and-account-design.md](./2026-12-26-unified-ai-routing-and-account-design.md).

- **Date:** 2026-12-22
- **Status:** Approved in design review (sections 1–4), pending written-spec review
- **Scope:** An autonomous pipeline that picks open conjectures from
  [The Last Math Competition](https://github.com/RSI-Labs/The-Last-Math-Competition),
  has a coding agent produce a Lean 4 + LaTeX proof or disproof, has an independent
  agent review it, and opens a pull request upstream.

## 1. Goals and non-goals

### Goals

1. Run up to `max_parallel` (default 8) problem-solving tasks concurrently.
2. Prover: ZCode CLI with GLM-5.4 at maximum reasoning. Reviewer: Antigravity CLI (`agy`)
   with Gemini Carbon at maximum reasoning (`gemini-4-carbon-high`, `--effort max`).
3. Sync the problem set before every task; persist per-problem state in PostgreSQL; never
   work on a problem that is already solved upstream; gate task start on quota.
4. Track task state (at minimum *completed* and *paused*); automatically resume tasks that
   were paused by quota exhaustion or crashed.
5. Preserve as much agent context as possible (transcripts, CoT, memory, intermediate
   results), index it in PostgreSQL, and give agents documented commands to query it.
6. Record "unprovable" verdicts with a detailed reason and a pointer to the report; never
   re-select such problems automatically.
7. ZCode writes Lean 4 + LaTeX; Gemini reviews; any compile, format, or semantic problem
   sends the task back to ZCode.
8. All code, comments, commits, and PRs are in English.
9. On a passing review, push to the fork `<your-github-id>/The-Last-Math-Competition` and open a
   PR against `RSI-Labs/The-Last-Math-Competition`.
10. An independent service tracks every PR; merge/close hooks exist but are empty for now.

### Non-goals (v1)

- No web dashboard and no push notifications (CLI only).
- No semantic/vector search over context (PostgreSQL full-text search only).
- No modification of conjectures, README, leaderboard, or metadata upstream (forbidden by
  competition rules).
- Merge/close follow-up actions (hooks are stubs).

## 2. Environment and decisions log

| Topic | Decision |
|---|---|
| Runtime host | Dedicated Linux container on `your-server.example`. |
| PostgreSQL | PostgreSQL 16 instance (default port `5432`), schema `tlmc`. |
| Redis | Redis 7 instance at `127.0.0.1:6379`; all keys prefixed `tlmc:`. |
| Secrets | `SK/sk.json` (git-ignored). Holds `pg_url`, `redis_url`, `github_token`, `zai_oauth_token`. Nothing secret in `config.json`, `AGENTS.md`, or this spec. |
| Settings | `config.json` (committed). |
| Language | Python 3.12 package `tlmc`; SQLAlchemy + Alembic; Typer CLI. |
| Process manager | `supervisord` inside the container, started from `entrypoint.sh`. |
| Agent integration | Headless CLI subprocesses (approach A) behind an `AgentRunner` interface, so it can later be swapped for `zcode app-server` / `agy acp`. |
| GitHub identity | `<your-github-id>`; fine-grained token from `SK/sk.json`; `gh` installed in the image. |
| Lean / TeX | `elan` + TeX Live (scheme-medium + latexmk + common math packages) baked into the image; shared pinned Mathlib template. |

## 3. Architecture

```mermaid
flowchart LR
  subgraph Container["Container (supervisord)"]
    S[scheduler] -->|spawn detached, up to max_parallel| W[worker processes]
    R[resumer]
    P[pr-tracker]
    A[archiver]
  end
  W -->|zcode -p / --resume| Z[ZCode GLM-5.4 max]
  W -->|agy -p carbon-high, clean dir| G[Gemini Carbon]
  W -->|lake build / latexmk, semaphore| L[Lean+Mathlib template / TeX]
  S & W & R & P & A --> PG[(PostgreSQL schema tlmc)]
  S & W & R --> RD[(Redis tlmc:*)]
  S -->|git fetch, gh pr list| UP[RSI-Labs upstream]
  W -->|push branch, gh pr create| FK["Fork -> PR to RSI-Labs"]
```

Processes communicate **only** through PostgreSQL (durable state) and Redis (pause flags,
locks, heartbeats, semaphores, archive queue).

| Process | Responsibility |
|---|---|
| `scheduler` | Single instance (`tlmc:lock:scheduler`). Loop: sync upstream → check pause → check quota → select problems → claim (`SELECT … FOR UPDATE SKIP LOCKED`) → spawn a detached worker (own process group) per claimed task. Restarting the scheduler does not kill workers. |
| `worker` | One task, one problem. Drives the per-task state machine (§5) end to end. Writes a heartbeat every 30 s. |
| `resumer` | Every 60 s: revive crashed tasks, resume quota-paused tasks after reset, resume manually paused tasks after unpause. Resumed tasks take priority over new problems and count toward `max_parallel`. |
| `pr-tracker` | Every `pr_tracker.poll_minutes` (default 10): poll open PRs, persist state and review comments, fire `on_pr_merged` / `on_pr_closed` hooks (empty in v1). |
| `archiver` | Consumes the archive queue: copies agent context into the archive tree, records file index + sha256, parses steps into the full-text index. |

### 3.1 Concurrency control

- `max_parallel` (default 8) caps running workers.
- **Adaptive concurrency** (`adaptive_concurrency: true`): on z.ai codes `1302` / `1313`
  (rate limit / Fair Usage violation) the effective limit `tlmc:concurrency:effective` is
  halved (min 1) with exponential back-off; it recovers by +1 every 30 min without such
  errors. Rationale: z.ai's official guidance for Coding Plan concurrency is far below 8.
- `lean.build_semaphore` (default 3) caps concurrent `lake build` / `latexmk` runs via
  `tlmc:sem:lake` to avoid OOM.

### 3.2 Global pause

- Sources: `config.json` `pause` and Redis key `tlmc:pause`. Values: `none`, `drain`, `stop`.
  The stricter of the two wins.
- `drain`: scheduler stops dispatching new problems; running tasks finish normally.
- `stop`: additionally, workers send SIGINT to their running agent, persist the session id,
  and move to `PAUSED_MANUAL` (remembering the interrupted stage). When pause returns to
  `none`, the resumer resumes them.

## 4. Data model (PostgreSQL schema `tlmc`, Alembic migrations)

| Table | Purpose | Key columns |
|---|---|---|
| `problems` | One row per conjecture | `id` (11-digit text PK), `statement_md`, `statement_sha256`, `upstream_status` (`open`/`proven`/`disproven`), `first_solver`, `foreign_open_prs` (jsonb), `local_status` (`available`/`in_progress`/`ready_to_submit`/`submitted`/`merged`/`pr_closed`/`unprovable`/`solved_upstream`), `unprovable_category`, `unprovable_report_path`, `triage_score`, `triage_notes` (jsonb), `last_synced_at` |
| `sync_runs` | Audit of each sync | upstream commit sha, counts of new problems / newly solved / foreign open PRs, duration |
| `tasks` | One attempt at one problem | `id` (uuid), `problem_id`, `state`, `resume_stage`, `outcome` (`proved`/`disproved`/`unprovable`/null), `round`, `zcode_session_id`, `workspace_path`, `pid`, `crash_count`, `pause_reason`, `resume_after`, timestamps |
| `rounds` | One prover → check → review cycle | `task_id`, `n`, `check_result` (jsonb), `gemini_conversation_id`, `review_verdict` (jsonb), `review_report_path`, `status` |
| `agent_runs` | One CLI invocation | `agent` (`zcode`/`agy`), `role` (`triage`/`prover`/`reviewer`), session/conversation id, full command line, exit code, token usage, `failure_code` (e.g. `1308`, `1310`), `archive_path` |
| `artifacts` | Archived file index | `agent_run_id` / `task_id`, `kind` (`transcript`/`rollout`/`memory`/`lean`/`tex`/`pdf`/`review`/`unprovable_report`/`workspace_snapshot`/`check_log`), `path`, `sha256`, `bytes` |
| `agent_steps` | Parsed context for search | `agent_run_id`, `step_idx`, `kind` (`thinking`/`text`/`tool_call`/`tool_result`), `content`, `ts`, `tsv` (generated `tsvector`, GIN index) |
| `quota_snapshots` | Quota history | `provider` (`glm`/`gemini`), `window` (`5h`/`weekly`), `remaining_fraction`, `reset_at`, `taken_at` |
| `submissions` | Branch + PR | `task_id`, `problem_id`, `branch`, `submission_dir`, `commit_sha`, `pr_number`, `pr_url`, `pr_state` (`open`/`merged`/`closed`), `pr_comments` (jsonb), `last_polled_at`, `merged_at`, `closed_at` |
| `events` | Append-only audit log | `task_id`, `type`, `payload` (jsonb), `ts`; one row per state transition |

**Selection predicate:** `upstream_status = 'open' AND local_status = 'available' AND
foreign_open_prs = '[]'`. Ordering: `triage_score DESC` when triage is enabled, else `id ASC`.

### 4.1 Redis keys

| Key | Meaning |
|---|---|
| `tlmc:pause` | `none` / `drain` / `stop` |
| `tlmc:hb:<task_id>` | Worker heartbeat, TTL 90 s |
| `tlmc:lock:scheduler` | Scheduler singleton lock |
| `tlmc:sem:lake` | Build semaphore |
| `tlmc:concurrency:effective` | Current adaptive concurrency limit |
| `tlmc:quota:<provider>` | Cached quota probe, TTL 60 s |
| `tlmc:archive:queue` | Archive job queue |
| `tlmc:pr:rate` | Sliding window for `submit.max_prs_per_hour` |

## 5. Task state machine

```mermaid
stateDiagram-v2
  [*] --> QUEUED
  QUEUED --> PROVING
  PROVING --> CHECKING: ZCode claims proved/disproved
  PROVING --> UNPROVABLE: ZCode claims unprovable
  CHECKING --> PROVING: deterministic check failed (send back)
  CHECKING --> REVIEWING
  REVIEWING --> PROVING: Gemini rejects (send back, round+1)
  REVIEWING --> READY_TO_SUBMIT: Gemini passes
  READY_TO_SUBMIT --> SUBMITTED: recheck upstream, push, open PR
  READY_TO_SUBMIT --> ABORTED: solved upstream or foreign PR appeared
  PROVING --> FAILED_BUDGET: round > max_rounds or timeout
  PROVING --> PAUSED_QUOTA
  REVIEWING --> PAUSED_QUOTA
  PROVING --> PAUSED_MANUAL
  REVIEWING --> PAUSED_MANUAL
  PROVING --> CRASHED
  REVIEWING --> CRASHED
  PAUSED_QUOTA --> PROVING: resumer
  PAUSED_QUOTA --> REVIEWING: resumer
  PAUSED_MANUAL --> PROVING: unpause
  PAUSED_MANUAL --> REVIEWING: unpause
  CRASHED --> PROVING: resumer
  CRASHED --> REVIEWING: resumer
  CRASHED --> FAILED_CRASH: crash_count > 3
  SUBMITTED --> [*]
  UNPROVABLE --> [*]
```

- **Completed** states: `SUBMITTED`, `UNPROVABLE`, `FAILED_BUDGET`, `ABORTED`, `FAILED_CRASH`.
- **Paused** states: `PAUSED_QUOTA` (auto-resumed), `PAUSED_MANUAL` (resumed on unpause).
  `CRASHED` is auto-resumed. All three store `resume_stage`.
- `FAILED_BUDGET` sets the problem to `local_status = 'unprovable'`,
  `unprovable_category = 'beyond_budget'`.
- `ABORTED` sets the problem to `solved_upstream` (or leaves it `available` if only a
  foreign PR appeared and that PR is later closed — re-evaluated on next sync).
- If `submit.mode = "manual"`, `READY_TO_SUBMIT` waits for `tlmc submit <task>`.
- Every transition writes an `events` row.

## 6. Per-problem pipeline

### 6.1 Sync (before every task; again before opening a PR if `submit.recheck_upstream`)

1. Dedicated clone at `var/mirror` (remotes: `origin` = fork, `upstream` = RSI-Labs);
   independent of any local checkout of the upstream repo. `git fetch upstream`.
2. Parse `metadata.csv` → `upstream_status`, `first_solver`.
3. Parse `conjectures/*.md` → `statement_md`, `statement_sha256`; new IDs are inserted; a
   changed hash emits a `statement_changed` event.
4. `gh pr list --repo RSI-Labs/The-Last-Math-Competition --state open --json number,title,files,author`
   → map PRs to problem IDs via `solutions/<id>/` paths (title regex as fallback) →
   `foreign_open_prs` (our own PRs excluded).
5. All upserts in one transaction; write a `sync_runs` row.
6. `gh repo sync <your-github-id>/The-Last-Math-Competition` to keep the fork's `main` current.
7. Problems that became solved upstream while a local task is running cause that task to
   be aborted at the next checkpoint.

### 6.2 Triage (optional, `triage.enabled`, default true)

- Batched `zcode -p` runs (lower reasoning effort, `triage.batch_size` problems each) emit
  structured JSON per problem: `well_defined`, `likely_false`, `small_counterexample_hint`,
  `est_difficulty`, `score` ∈ [0, 1].
- Stored in `problems.triage_score` / `triage_notes`. Triage runs are archived like any
  other agent run. When disabled, selection is by ascending ID.

### 6.3 Task workspace `var/runs/<problem>/<task>/`

```
problem/ORIGINAL.md        # conjecture text (EN + ZH) copied from upstream
RULES.md                   # competition rules excerpt (solver + reviewer rules)
AGENTS.md                  # from templates/AGENTS.task.md: task brief, output contract, tlmc ctx usage
.zcode/config.json         # pins GLM-5.4 at maximum reasoning
submission/
  report.tex               # LaTeX template
  lean/                    # generated from the shared Mathlib template (lakefile, lean-toolchain, Main.lean)
  README.md                # how to build and verify
  scripts/                 # optional auxiliary code (Python etc.)
result.json                # written by ZCode (output contract)
UNPROVABLE.md              # written by ZCode when verdict = unprovable
```

**Output contract** (`result.json`):

```json
{
  "verdict": "proved | disproved | unprovable",
  "main_theorem": "TLMC.Problem00000000001.main",
  "formalization_notes": "How the Lean statement encodes the conjecture (or its negation).",
  "unprovable_category": "ill_defined | equivalent_to_open_problem | missing_mathlib_infra | beyond_budget | other"
}
```

- ZCode decides the direction itself; both proofs and disproofs count as solved.
- `unprovable` is allowed only when neither direction succeeds; `UNPROVABLE.md` must explain
  in detail the routes attempted, where each one failed, and why the problem is judged
  unprovable (e.g. ambiguous definition with quotes from the statement, reduction to a
  known open problem with references).

### 6.4 Prover stage (ZCode)

- Round 1: `zcode -p <prompt> --cwd <workspace> --mode yolo --json`.
- Later rounds: `zcode -p <feedback> --resume <zcode_session_id> --cwd <workspace> --mode yolo --json`,
  where feedback is the failing `check_result.json` or the verbatim Gemini rejection JSON.
- Hard timeout `prover.timeout_hours` (default 48 h) per invocation.
- Outcome classification after exit (exit code + `turn.failed` events of this session in
  `~/.zcode/cli/log/zcode-<date>.jsonl`):
  - `1308` / `1310` → `PAUSED_QUOTA`; `resume_after` parsed from
    `"Your limit will reset at YYYY-MM-DD HH:MM:SS"` (UTC+8).
  - `1302` / `1313` → adaptive concurrency back-off, then `PAUSED_QUOTA` with a short delay.
  - Other failures → one immediate retry, then `CRASHED`.
- Missing or invalid `result.json` after a clean exit counts as a failed round with feedback
  "output contract violated".

### 6.5 Deterministic checks (no model quota)

Run by the worker under `tlmc:sem:lake`; output `check_result.json`.

1. `lake build` succeeds.
2. Generated `CheckAxioms.lean` with `#print axioms <main_theorem>`; only `propext`,
   `Classical.choice`, `Quot.sound` allowed.
3. Forbidden-token scan over Lean sources: `sorry`, `admit`, `native_decide`, `axiom`,
   `unsafe`, `implemented_by`, `extern`, `opaque`.
4. `latexmk -pdf report.tex` succeeds and produces `report.pdf`.
5. Required files present (`report.tex`, `report.pdf`, `lean/` project with
   `lean-toolchain` and lakefile), no `.lake/`, size limits respected, auxiliary scripts
   run if a `scripts/verify` entry point exists.

Any failure sends the task back to `PROVING` (round + 1) with the log excerpt.

### 6.6 Independent Gemini review

- Fresh sandbox per round: `var/reviews/<task>/<round>/` containing **only** the conjecture,
  `RULES.md`, a copy of `submission/`, a reviewer-specific `AGENTS.md`
  (`templates/AGENTS.review.md`), and — in `layered_with_prior` mode — the reviewer's own
  report from the previous round. No ZCode memory, transcripts, `result.json`, or `tlmc ctx`
  access. The reviewer `AGENTS.md` forbids reading outside the sandbox.
- Invocation: `agy -p <prompt> --model gemini-4-carbon-high --effort max --output-format json
  --json-schema templates/review.schema.json --print-timeout 6h --dangerously-skip-permissions`,
  cwd = sandbox. Always a new conversation.
- The reviewer re-compiles independently and checks that the Lean theorem actually
  establishes the conjecture or its negation, that the LaTeX report matches, and that the
  format follows the competition rules.
- Verdict schema: `{pass, compiled, semantic_match, format_ok, issues: [{severity, location,
  description, fix_hint}]}`. Gemini may reject for any reason, including a wrong proof
  direction, even after deterministic checks passed; a rejection is passed verbatim to ZCode.
- Quota exhaustion during review → `PAUSED_QUOTA`; on resume the review round restarts in
  a fresh sandbox.
- Review modes (`review.mode`):

| Mode | Deterministic checks | Gemini conversation | Prior review report given |
|---|---|---|---|
| `layered_with_prior` (default) | yes, before Gemini | new each round | yes (own previous report) |
| `layered_fresh` | yes, before Gemini | new each round | no |
| `gemini_only` | no | new each round | no |

### 6.7 Submission

1. If `submit.recheck_upstream` (default true): sync again; abort if the problem is solved
   or has a foreign open PR.
2. Enforce `submit.max_prs_per_hour` (default 6); wait if exceeded.
3. In `var/mirror`: branch `submission-<id>` from `upstream/main`.
4. Copy `submission/` (excluding `.lake/`, `result.json`) to
   `solutions/<id>/<your-github-id>_submission_<UTC yyyymmddHHMMSS>/`.
5. Commit (English): `Add submission for conjecture <id> (<proof|disproof>)`.
6. Push to `origin` (fork); `gh pr create --repo RSI-Labs/The-Last-Math-Competition
   --head <your-github-id>:submission-<id> --base main` with the English body from
   `templates/pr_body.md` (verdict, main theorem, build instructions, axioms output,
   disclosure that it was written by GLM-5.4 via ZCode and reviewed by Gemini Carbon).
7. Insert `submissions` row; problem → `submitted`; task → `SUBMITTED`.

The mirror is the only upstream checkout the pipeline touches; nothing in this repository
tracks the upstream repo.

### 6.8 Unprovable

`UNPROVABLE.md` is archived; `problems.local_status = 'unprovable'`,
`unprovable_category` from `result.json`, `unprovable_report_path` points to the archived
file. The scheduler never re-selects it; `tlmc problem reset <id>` re-opens it manually.

## 7. Quota gate

| Provider | Source | 5 h window | Weekly window |
|---|---|---|---|
| GLM (ZCode) | `GET https://api.z.ai/api/monitor/usage/quota/limit` with OAuth token (`quota.glm_token_source`: `sk_json` or `zcode_cli`); also reads `GET /api/biz/subscription/list` and `GET /api/v1/coding-plan/reset/status` for diagnostics | `TOKENS_LIMIT` with `unit=3, number=5`; remaining = 100 − `percentage` | `TOKENS_LIMIT` with `unit=6` |
| Gemini (agy) | `agy usage --json` → group "Gemini Models" | bucket `window = "5h"` `remaining_fraction` | bucket `window = "weekly"` |

- Gate per provider: `weekly_remaining ≥ quota.weekly_min` (0.05) **and**
  `five_hour_remaining ≥ quota.five_hour_min` (0.10).
- GLM gate is checked before starting or resuming a prover stage (and before triage);
  Gemini gate before starting or resuming a review stage. The scheduler requires the GLM
  gate to start a new task.
- Fallback for GLM: if the API is unavailable, an unexpired `1308`/`1310` reset time from
  the ZCode log means remaining = 0 until that time.
- **Never** call `POST /api/v1/coding-plan/reset/status` (it consumes a reset).
- Probes cached 60 s in Redis; every probe writes `quota_snapshots`.

## 8. Resumer

Every 60 s:

1. **Crash detection:** tasks in an active stage whose heartbeat expired and whose PID is
   gone → `CRASHED` → respawn worker at `resume_stage`; after `crash_count > 3` →
   `FAILED_CRASH`.
2. **Quota resume:** `PAUSED_QUOTA` with `resume_after ≤ now` → re-probe quota → respawn if
   the gate passes; tasks without a known reset time are probed every 15 min.
3. **Manual resume:** `PAUSED_MANUAL` when effective pause is `none`.

Resume semantics: prover stage → `zcode --resume <session>` with a short continuation prompt
plus a state summary; review stage → restart the round in a fresh sandbox. Resumed tasks are
dispatched before new problems.

## 9. Context archive and agent memory

### 9.1 Archive layout

After each agent run, the worker enqueues an archive job; the archiver writes
`var/archive/<problem>/<task>/round-<n>/`:

| Subdir | Contents |
|---|---|
| `zcode/` | Session `message` + `part` rows exported read-only from `~/.zcode/cli/db/db.sqlite` as JSONL; `~/.zcode/cli/rollout/model-io-sess_<id>.jsonl`; `~/.zcode/cli/memories/projects/<workspace>-<hash>/`; `~/.zcode/cli/agents/sess_<id>/`; `~/.zcode/cli/artifacts/sess_<id>/` |
| `agy/` | `~/.gemini/antigravity/brain/<conv>/` (incl. `.system_generated/logs/transcript_full.jsonl`); `~/.gemini/antigravity/conversations/<conv>.db` |
| `workspace/` | `tar.zst` snapshot of the task workspace (submission, `result.json`, `UNPROVABLE.md`) |
| `checks/` | `check_result.json`, build and latexmk logs, review verdict JSON |

Each file gets an `artifacts` row with sha256. Transcripts are parsed into `agent_steps`
(thinking, text, tool calls, tool results) with a GIN full-text index.

### 9.2 `tlmc ctx` (read-only)

| Command | Purpose |
|---|---|
| `tlmc ctx search "<query>" [--problem ID] [--task ID] [--agent zcode\|agy] [--kind thinking\|text\|tool_call\|tool_result]` | Full-text search over `agent_steps` |
| `tlmc ctx show <agent_run_id> [--steps a..b]` | Print steps of one run |
| `tlmc ctx history <problem_id>` | All prior attempts: verdicts, rejection reasons, unprovable reports |
| `tlmc ctx files <task_id>` | List archived files with paths |

### 9.3 Memory for agents

- `templates/AGENTS.task.md` (injected into every prover workspace) documents `tlmc ctx`,
  requires running `tlmc ctx history <id>` at the start of each round, and states the
  output contract.
- `templates/AGENTS.review.md` deliberately contains **no** ctx access (reviewer
  independence).
- The repository root `AGENTS.md` gains a section describing the system for coding agents
  working on this codebase: process layout, where data lives, how to query it, and the
  differences between the three review modes.

## 10. PR tracker

- Polls each `submissions` row with `pr_state = 'open'` via
  `gh pr view <n> --repo RSI-Labs/The-Last-Math-Competition --json state,mergedAt,closedAt,comments,reviews`.
- Persists state, timestamps, and comments/reviews (`pr_comments`).
- On transition calls `tlmc.hooks.on_pr_merged(submission)` / `on_pr_closed(submission)`
  — empty in v1. Problem `local_status` → `merged` / `pr_closed`; `pr_closed` problems are
  not re-selected until a hook defines otherwise.

## 11. Configuration

`config.json` (committed, no secrets):

```json
{
  "max_parallel": 8,
  "adaptive_concurrency": true,
  "pause": "none",
  "github_id": "your-github-id",
  "fork_repo": "your-github-id/The-Last-Math-Competition",
  "upstream_repo": "RSI-Labs/The-Last-Math-Competition",
  "triage": { "enabled": true, "batch_size": 50 },
  "prover": { "cli": "zcode", "model": "GLM-5.4", "reasoning": "max", "timeout_hours": 48 },
  "reviewer": { "cli": "agy", "model": "gemini-4-carbon-high", "effort": "max", "timeout_hours": 6 },
  "review": { "mode": "layered_with_prior", "max_rounds": 30 },
  "quota": { "weekly_min": 0.05, "five_hour_min": 0.10, "glm_token_source": "sk_json" },
  "lean": { "toolchain": "<pinned at implementation>", "mathlib_tag": "<pinned at implementation>", "build_semaphore": 3 },
  "submit": { "mode": "auto", "recheck_upstream": true, "max_prs_per_hour": 6 },
  "pr_tracker": { "poll_minutes": 10 },
  "resumer": { "interval_seconds": 60, "max_crash_retries": 3 }
}
```

`SK/sk.json` (git-ignored): `pg_url`, `redis_url`, `github_token`, `zai_oauth_token`.

Configuration is re-read every scheduler loop, so `pause`, `max_parallel`, `review.mode`,
and `submit.*` take effect without restarts.

## 12. Repository layout

```
config.json
SK/sk.json                      # git-ignored
src/tlmc/
  config.py  db/ (models, alembic)  sync.py  triage.py  quota/ (glm.py, gemini.py)
  agents/ (base.py AgentRunner, zcode.py, agy.py, fake.py)
  pipeline/ (prover.py, checker.py, reviewer.py, submitter.py)
  services/ (scheduler.py, worker.py, resumer.py, pr_tracker.py, archiver.py)
  ctx.py  hooks.py  cli.py
templates/ (AGENTS.task.md, AGENTS.review.md, review.schema.json, report.tex, pr_body.md, lean-template/)
deploy/ (supervisord.conf, Dockerfile.patch, entrypoint.patch)
tests/
var/                            # git-ignored runtime: mirror/, runs/, reviews/, archive/, lean-template-build/
```

## 13. CLI surface (Typer)

`tlmc status`, `tlmc task show <id>`, `tlmc problem show <id>`, `tlmc problem reset <id>`,
`tlmc pause drain|stop|none` (sets Redis key), `tlmc submit <task>`, `tlmc sync`,
`tlmc quota`, `tlmc ctx …`, `tlmc run <service>` (supervisord entry points).

## 14. Error handling summary

| Failure | Handling |
|---|---|
| GLM quota exhausted (1308/1310) | `PAUSED_QUOTA` with parsed reset time; resumer resumes |
| GLM rate / Fair Usage (1302/1313) | Adaptive concurrency halving + delayed resume |
| Gemini quota exhausted | `PAUSED_QUOTA` using `agy usage` reset time |
| Worker/agent crash, container restart | Heartbeat loss → `CRASHED` → resume (≤ 3) → `FAILED_CRASH` |
| Output contract violated | Counts as a failed round with explicit feedback |
| Upstream solved mid-task | Abort at next checkpoint → `ABORTED` |
| `gh` / git push failure | Retry with back-off (3×); stay in `READY_TO_SUBMIT`, event logged |
| PostgreSQL / Redis unavailable | Services back off and retry; workers let the running agent continue and retry state writes with exponential back-off (no transition is considered done until persisted) |

## 15. Testing strategy

- **State machine and services:** `FakeAgentRunner` replays scripted outcomes (pass,
  reject ×N, quota pause, crash, 30-round exhaustion, upstream solved mid-task, manual stop).
- **Parsers:** regression tests on real samples — ZCode log `turn.failed` 1310 lines, `agy
  usage --json`, `transcript_full.jsonl`, ZCode db.sqlite export, z.ai quota JSON,
  `metadata.csv`, `gh pr list` JSON.
- **Database:** integration tests against a dedicated `tlmc_test` schema.
- **Checker:** fixtures of Lean projects with `sorry`, extra axioms, `native_decide`, and a
  clean one.
- **End-to-end:** `--dry-run` stops at `READY_TO_SUBMIT` (no push, no PR); smoke test on one
  problem before enabling `submit.mode = auto`.

## 16. Implementation spikes (resolve first)

1. ZCode config key for GLM-5.4 maximum reasoning (no CLI flag in `zcode --help` 0.18.4).
2. GLM OAuth token acquisition and expiry for the quota API (`sk_json` vs `zcode_cli`).
3. Eight concurrent `zcode` processes sharing one `db.sqlite` (WAL contention); fallback:
   per-task `ZCODE_SESSION_DB_PATH`, with the archiver reading from the per-task DB.
4. Whether `--effort max` takes effect with `gemini-4-carbon-high`; whether `agy` loads any
   global knowledge/memory that would compromise reviewer independence (mitigation: a
   dedicated `--project` for reviews).
5. Current stable Lean toolchain + Mathlib tag to pin; hard-link reuse of `.lake/packages`
   from the template.

## 17. Requirement traceability

| # | Requirement | Where addressed |
|---|---|---|
| 1 | Parallel tasks, max 8, configurable | §3, §3.1, §11 `max_parallel` |
| 2 | ZCode GLM-5.4 max for proofs, Gemini Carbon max for review | §2, §6.4, §6.6, §11, spike 1 & 4 |
| 3 | Sync before each task, PG state, skip solved, quota gate 5 % / 10 % | §6.1, §4, §7 |
| 4 | Completed/paused states, auto-resume after quota exhaustion | §5, §8 |
| 5 | Preserve context/memory/CoT, PG index, agent memory on how to query | §9 |
| 6 | Unprovable verdict with detailed reason, recorded, never re-selected | §6.3, §6.8, §4 |
| 7 | ZCode writes Lean + LaTeX, Gemini reviews, any issue sends back | §6.4–§6.6, §5 |
| 8 | English for code, comments, commits, PRs | §1, §6.7 |
| 9 | On pass, push to fork and PR to RSI-Labs | §6.7 |
| 10 | Independent PR tracker with empty merge/close hooks | §10 |
