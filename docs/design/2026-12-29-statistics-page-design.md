# TLMC AutoSolver — Statistics Page Design Spec

[中文版](./2026-12-29-statistics-page-design.zh-CN.md)

- **Date:** 2026-12-29
- **Status:** Proposed (Pending Review)
- **Builds On:**
  - `docs/design/2026-12-22-tlmc-autosolver-design.md`
  - `docs/design/2026-12-25-dashboard-v2-fullstack-completion-design.md`
  - `docs/design/2026-12-26-unified-ai-routing-and-account-design.md`
  - `docs/design/2026-12-27-dashboard-mcp-server-design.md`
- **Scope:**
  1. `The-Last-Math-Competition-AutoSolver` (stats query module, `stats` control action, `tlmc stats` CLI, Alembic migration `0009`, archiver LLM-call / tool-call counting)
  2. `The-Last-Math-Competition-AutoSolver-Dashboard-Server` (`GET /api/v1/stats` facade route, `stats` MCP tool)
  3. `The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend` (new top-level "Statistics" page)
  4. `The-Last-Math-Competition-AutoSolver-Terminal` (new Statistics view)

---

## 1. Purpose & Goals

Operators currently have no single place to answer "how is the solver doing and what has it cost?". The Overview page shows live state (active tasks, quota, lifecycle funnel) but not cumulative outcomes or usage. This spec adds one read-only statistics surface with identical content across CLI, control RPC, Dashboard API/MCP, Web Frontend, and Terminal.

### 1.1 Goals

1. **Problem outcomes (full snapshot):** how many problems were triaged, proved, disproved, declared unprovable (by category), or ended without a conclusion; review pass rates; PR funnel; per-model / per-agent prover success rate.
2. **Usage (time-filtered):** token usage (all 6 token classes), recorded cost, run counts, LLM-call and tool-call counts, broken down by model, coding agent, role, provider, account, and agent profile; per-task averages; daily trend.
3. **Accurate call counts:** persist `llm_calls` and `tool_calls` on `agent_runs` so counts are cheap to aggregate and consistent across agents.
4. **One payload, five entry points:** the same `stats` action powers every client.

### 1.2 Non-Goals

- No new pre-aggregated / materialized tables; aggregation is live SQL with a short Redis cache.
- No cost re-pricing: the page displays the `agent_runs.cost_usd` already recorded (subscription providers record `0`).
- No per-problem drill-down beyond linking to existing Problems / Tasks pages.
- No change to the reviewer's acceptance logic or to how `tasks.outcome` is written.
- No new frontend chart dependency (see §7.2).

---

## 2. Architecture

```mermaid
flowchart LR
    CLI["tlmc stats"] --> Q
    Ctl["control action 'stats' (read)"] --> Cache
    Cache{"Redis cache<br/>tlmc:cache:stats:*  TTL 60s"} -- miss / fresh=true --> Q["tlmc.stats.compute_stats()"]
    Q --> PG[("PostgreSQL schema tlmc")]
    Dash["Dashboard GET /api/v1/stats"] --> Ctl
    MCP["MCP tool 'stats'"] --> Ctl
    Web["Frontend #/stats"] --> Dash
    TUI["Terminal Statistics view"] --> Dash
    Arch["archiver"] -- "writes llm_calls / tool_calls" --> PG
```

- **`src/tlmc/stats.py`** (new): pure query module. `compute_stats(session, params) -> dict` with two independent sections, `outcomes` and `usage`. No Redis, no I/O besides the DB session — unit-testable on SQLite.
- **`src/tlmc/control/queries.py`**: registers `@register("stats", "read", StatsBody)`. The handler builds a cache key from the normalized params, uses the existing `RedisState.cache_get` / `cache_set` (TTL 60 s), and bypasses the cache when `fresh=true`.
- **`tlmc stats`** (CLI): calls `compute_stats` directly against PostgreSQL (no cache), prints Rich tables, `--json` prints the raw payload.
- **Dashboard-Server**: one facade route `_Route("GET", ^stats$, "stats", "read", {})` with query params forwarded into the body; one MCP tool `stats` (tool count 76 → 77, control actions 70 → 71).
- **Frontend / Terminal**: render the payload; neither computes aggregates.

---

## 3. Request Parameters (`StatsBody`)

| Field | Type | Default | Meaning |
|---|---|---|---|
| `range` | `"all" \| "24h" \| "7d" \| "30d" \| "custom"` | `"all"` | Usage time window over `agent_runs.started_at`. |
| `since` | ISO-8601 datetime, nullable | `null` | Required when `range="custom"`; inclusive. |
| `until` | ISO-8601 datetime, nullable | `null` | Optional for `custom`; exclusive; defaults to now. |
| `tz` | IANA zone name | `"UTC"` | Zone used for the daily trend buckets. Frontend sends the browser zone; Terminal sends the local zone. Invalid zone → `400 invalid_tz`. |
| `fresh` | bool | `false` | Skip the Redis cache and recompute (the "Refresh" button). |

Validation: `custom` without `since`, or `since >= until`, returns `400 invalid_range`. The time window applies **only** to the `usage` section; `outcomes` is always a full snapshot.

Cache key: `stats:` + SHA-256 of the normalized `(range, since, until, tz)`. For relative ranges (`24h`/`7d`/`30d`) the window end is "now" at compute time; the 60 s cache makes that drift acceptable. The payload carries `generated_at` and `cached: bool` so clients can show data age.

---

## 4. Outcomes Section (full snapshot)

### 4.1 Problem outcome classification

Deduplicated by problem: for each problem that has at least one task, take its **latest task** (`tasks.created_at DESC, id DESC`). The class is based on `tasks.outcome`, i.e. what the prover **claimed**, regardless of whether review passed.

| Class | Rule on the latest task |
|---|---|
| `proved` | `outcome = 'proved'` |
| `disproved` | `outcome = 'disproved'` |
| `unprovable` | `outcome = 'unprovable'`; sub-buckets by `problems.unprovable_category` (`ill_defined`, `equivalent_to_open_problem`, `missing_mathlib_infra`, `beyond_budget`, `other`, plus `unknown` when NULL) |
| `no_conclusion` | `outcome IS NULL` and `state IN ('FAILED_BUDGET','FAILED_CRASH','ABORTED')` |
| `in_progress` | `outcome IS NULL` and state is running or paused (`QUEUED`, `PROVING`, `CHECKING`, `REVIEWING`, `READY_TO_SUBMIT`, `PAUSED_*`, `CRASHED`) |

`in_progress` is not one of the four headline classes but is reported so that the classes sum to `problems_attempted`. Also reported: `problems_total` (all rows in `tlmc.problems`) and `problems_never_attempted` (no task).

A parallel **task-level** count (every task, not deduplicated) with the same classes is returned as `by_task` for reference.

### 4.2 Triage

| Metric | Definition |
|---|---|
| `scored` | `triage_score IS NOT NULL` and `triage_notes->>'missing'` is not true |
| `missing` | `triage_notes->>'missing' = 'true'` (batch returned no item for the problem; score was set to `0.0`) |
| `untriaged` | `triage_score IS NULL` |
| `batches` | count of `events` with `type = 'triage_batch'`; `failed_batches` counts `triage_failed` + `triage_unparseable` |
| `histogram` | `scored` problems bucketed into 10 equal-width bins over `[0, 1]` (the last bin is closed) |

### 4.3 Review pass rate & rounds

- **Reviewed round:** `rounds.review_verdict IS NOT NULL`. **Accepted round:** `rounds.status = 'accepted'`.
- `round_pass_rate = accepted rounds / reviewed rounds`.
- `task_pass_rate = tasks with ≥1 accepted round / tasks with ≥1 reviewed round`.
- `avg_rounds_to_accept` = mean of `tasks.round` over tasks with an accepted round; `avg_rounds_all` = mean of `tasks.round` over completed tasks (`COMPLETED_STATES`).

### 4.4 PR funnel

From `tlmc.submissions` and `tlmc.rejections`: `submitted` (all rows), `open`, `merged` (`pr_state = 'merged'`), `closed` (closed without merge), `rework_submissions` (`attempt_no > 1`), `rejections` (rows in `rejections`), and `problems_merged` (distinct `problem_id` with a merged PR).

### 4.5 Prover success rate by model and agent

Task-level, attributed to `tasks.last_prover_model` and `tasks.last_prover_coding_agent` (NULL → `unknown`). Denominator: tasks with an outcome or in a terminal failure state (`FAILED_BUDGET`, `FAILED_CRASH`, `ABORTED`). Numerator: `outcome IN ('proved','disproved')`. Each row returns `tasks`, `proved`, `disproved`, `unprovable`, `no_conclusion`, `success_rate`. Two tables: `by_model`, `by_agent`.

---

## 5. Usage Section (time-filtered on `agent_runs.started_at`)

### 5.1 Totals

| Field | Definition |
|---|---|
| `runs` | count of `agent_runs` in the window |
| `input_tokens`, `output_tokens` | `SUM` with NULL treated as 0 |
| `total_tokens` | `input_tokens + output_tokens` (cache tokens are **not** added) |
| `cache_hit_tokens`, `cache_miss_tokens`, `cache_write_30m_tokens`, `cache_write_12h_tokens` | listed separately |
| `cost_usd` | `SUM(cost_usd)` as recorded (subscription providers record 0) |
| `llm_calls`, `tool_calls` | `SUM` of the new columns (§6) |
| `runs_without_call_counts` | runs where `llm_calls IS NULL` (not yet archived or undeterminable), shown as a footnote |
| `runs_without_tokens` | runs where both `input_tokens` and `output_tokens` are NULL |
| `duration_s` | `SUM(ended_at - started_at)` over runs with `ended_at` |

### 5.2 Breakdowns

The same metric set (runs, 6 token classes, total tokens, cost, llm_calls, tool_calls, duration) grouped by each dimension, sorted by `total_tokens DESC`:

| Dimension | Column | NULL label |
|---|---|---|
| `model` | `agent_runs.model` | `unknown` |
| `coding_agent` | `agent_runs.agent` | — (NOT NULL) |
| `role` | `agent_runs.role` (`triage`, `prover`, `reviewer`, `rework`, …) | — |
| `provider` | `agent_runs.provider_id` | `unknown` |
| `account` | `agent_runs.account_name_snapshot` (survives account deletion) | `unknown` |
| `agent_profile` | `agent_runs.agent_profile` | `unknown` |

### 5.3 Per-task averages

Over runs in the window with `task_id IS NOT NULL` (triage runs have no task): `tasks = COUNT(DISTINCT task_id)`; `avg_total_tokens`, `avg_cost_usd`, `avg_duration_s`, `avg_llm_calls`, `avg_tool_calls` = sums ÷ `tasks`.

### 5.4 Daily trend

Bucket each run by its `started_at` converted to `tz` with `zoneinfo` (in Python, see §9); each point carries `runs`, `total_tokens`, `cache_hit_tokens`, `cost_usd`. Empty days inside the window are zero-filled server-side. For `range="all"` the series starts at the first run's day.

### 5.5 Indexing

Migration `0009` adds `ix_agent_runs_started_at` on `agent_runs(started_at)` (the existing index is `(account_id, started_at)` and does not serve global time-range scans).

---

## 6. LLM-Call and Tool-Call Counting

### 6.1 Schema (migration `0009_agent_run_call_counts`)

```text
agent_runs.llm_calls  INTEGER NULL
agent_runs.tool_calls INTEGER NULL
ix_agent_runs_started_at ON agent_runs(started_at)
```

NULL means "unknown" (never archived, or the parser could not determine it); `0` is a real zero.

### 6.2 Definitions

- **1 LLM call = 1 assistant turn** (one model response).
- **tool_calls** = number of archived steps with `kind = 'tool_call'`.

### 6.3 Archiver changes

Every step parser returns a `StepList` — a `list[Step]` subclass carrying `llm_calls: int | None` — so existing callers that treat the result as a list keep working. `archive_run` sums `llm_calls` across a run's transcripts (NULL if all parsers returned NULL), computes `tool_calls` from the final step list, and writes both onto `agent_runs` in the same transaction that writes `agent_steps`. Re-archiving a run overwrites both values.

| Agent / parser | Turn boundary counted |
|---|---|
| `zcode` (`zcode_steps`) | each `step-finish` part |
| `opencode` with DB parts | delegates to `zcode_steps` → `step-finish` |
| `opencode` JSONL fallback | each `step_finish` event (**new**) |
| `agy` (`agy_steps`) | each `PLANNER_RESPONSE` event |
| `claudecode` session JSONL | distinct `message.id` among `role = 'assistant'` lines (Claude Code splits one API response across several lines sharing an id); lines without an id count individually (**new**) |
| `claudecode` single-result CLI JSON | the `num_turns` field when present, else NULL (**new**) |
| `codex` (`codex_steps`) | each `turn.completed` event (**new**) |
| `mcode` (`mcode_steps`) | each maximal contiguous block of assistant-side events (thinking / assistant text / tool call) terminated by a tool result or user input (**new**) |

### 6.4 Historical backfill (inside migration `0009`)

- `tool_calls`: exact — `COUNT(*) FROM agent_steps WHERE kind = 'tool_call'` per archived run.
- `llm_calls`, processed per archived run in Python, streaming step kinds ordered by `step_idx`:
  1. If any step carries token usage (`input_tokens` or `output_tokens` NOT NULL — true for `zcode`, `agy`, `opencode`-DB, where the parsers attach usage to exactly one step per turn), `llm_calls` = number of such steps.
  2. Otherwise, `llm_calls` = number of maximal contiguous blocks of assistant-side steps (`thinking`, `tool_call`, `text` not prefixed with `[user] `) separated by `tool_result` or `[user]` steps.
- Runs with `archived = false` keep NULL; the archiver fills them when it processes them.
- Backfilled `llm_calls` for agents without per-step usage are an approximation; re-enqueuing a run for archival (if its raw transcripts still exist) replaces it with the exact parser count.
- `downgrade()` drops both columns and the index.

---

## 7. Clients

### 7.1 CLI: `tlmc stats`

```text
tlmc stats [--range all|24h|7d|30d] [--since ISO] [--until ISO] [--tz Asia/Shanghai] [--json]
```

Prints: outcome summary, triage, review, PR funnel, success-by-model/agent, usage totals, then one table per dimension. `--since` implies `range=custom`. Reads PostgreSQL directly, no cache.

### 7.2 Web Frontend: top-level `#/stats`

- New nav item `{ hash: "#/stats", pathname: "/stats", labelKey: "nav.stats", icon: BarChart3 }` placed after "Activity"; breadcrumb entry; `en.ts` / `zh.ts` message keys.
- `src/pages/Stats.tsx` + `src/features/stats/` components, data via the existing `useResource` hook against `GET /api/v1/stats`.
- Layout, top to bottom:
  1. **Header bar:** range selector (All / 24h / 7d / 30d / Custom with two datetime inputs), "Refresh" button (sends `fresh=true`), "Generated at … (cached)" note. Range is reflected in hash query params (`?range=7d`) so links are shareable.
  2. **Outcomes cards** (labelled "full snapshot, not affected by time range"): proved / disproved / unprovable (with category breakdown popover) / no conclusion / in progress; problem-level and task-level toggle.
  3. **Triage card** with scored / missing / untriaged / batches and a 10-bin histogram.
  4. **Review & PR card:** round and task pass rates, average rounds, PR funnel bar (reusing the `LifecycleFunnelBar` visual style).
  5. **Success-rate tables** by model and by agent.
  6. **Usage totals:** total tokens, input, output, 4 cache classes, cost, runs, LLM calls, tool calls, per-task averages, footnotes for `runs_without_call_counts` / `runs_without_tokens`.
  7. **Daily trend:** three small multiples (tokens, cost, runs).
  8. **Breakdown table** with tabs for the six dimensions (Radix Tabs, already a dependency).
- Charts (histogram, trend lines, funnel) are lightweight inline SVG components written in-repo; no new charting library.
- Tests: Vitest for the page (loading, error, range switching updates the request, refresh sends `fresh=true`) and for the chart components' empty-state handling.

### 7.3 Terminal: Statistics view

- New Textual view `ui/views/stats.py` registered in the shell navigation with an `en` / `zh` label.
- Same sections rendered as Rich tables; histogram and trend as Unicode block sparklines.
- Navigation key `s` (digits are taken by existing views). View key bindings: `a` / `h` / `w` / `m` switch All / 24h / 7d / 30d, `c` opens a custom-range modal, the global `r` refreshes with `fresh=true`; breakdown dimensions are tabs (`TabbedContent`).
- Tests follow the existing Terminal view test pattern with a mocked API client.

### 7.4 Dashboard-Server

- Facade: `_Route("GET", re.compile(r"^stats$"), "stats", "read", {})`; query params `range`, `since`, `until`, `tz`, `fresh` forwarded into the body.
- MCP: tool `stats` (`readOnlyHint: true`) with a strict JSON schema mirroring `StatsBody`; documentation and tool counts updated (77 tools, 71 control actions).
- Tests: facade route mapping and MCP schema/dispatch tests in the existing suites.

---

## 8. Response Shape (abridged)

```json
{
  "generated_at": "2026-12-29T08:00:00Z",
  "cached": false,
  "window": {"range": "7d", "since": "...", "until": "...", "tz": "Asia/Shanghai"},
  "outcomes": {
    "problems_total": 0, "problems_attempted": 0, "problems_never_attempted": 0,
    "by_problem": {"proved": 0, "disproved": 0, "unprovable": 0, "no_conclusion": 0, "in_progress": 0,
                    "unprovable_by_category": {"ill_defined": 0, "...": 0}},
    "by_task": {"...": "same keys"},
    "triage": {"scored": 0, "missing": 0, "untriaged": 0, "batches": 0, "failed_batches": 0,
               "histogram": [{"lo": 0.0, "hi": 0.1, "count": 0}]},
    "review": {"reviewed_rounds": 0, "accepted_rounds": 0, "round_pass_rate": null,
               "reviewed_tasks": 0, "accepted_tasks": 0, "task_pass_rate": null,
               "avg_rounds_to_accept": null, "avg_rounds_all": null},
    "prs": {"submitted": 0, "open": 0, "merged": 0, "closed": 0, "rework_submissions": 0,
            "rejections": 0, "problems_merged": 0},
    "success": {"by_model": [{"key": "...", "tasks": 0, "proved": 0, "disproved": 0, "unprovable": 0,
                               "no_conclusion": 0, "success_rate": null}],
                "by_agent": []}
  },
  "usage": {
    "totals": {"runs": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0,
               "cache_hit_tokens": 0, "cache_miss_tokens": 0, "cache_write_30m_tokens": 0,
               "cache_write_12h_tokens": 0, "cost_usd": 0.0, "llm_calls": 0, "tool_calls": 0,
               "duration_s": 0, "runs_without_call_counts": 0, "runs_without_tokens": 0},
    "per_task": {"tasks": 0, "avg_total_tokens": null, "avg_cost_usd": null, "avg_duration_s": null,
                 "avg_llm_calls": null, "avg_tool_calls": null},
    "breakdowns": {"model": [{"key": "...", "runs": 0, "...": "same metrics as totals"}],
                   "coding_agent": [], "role": [], "provider": [], "account": [], "agent_profile": []},
    "daily": [{"day": "2026-12-29", "runs": 0, "total_tokens": 0, "cache_hit_tokens": 0, "cost_usd": 0.0}]
  }
}
```

Rates and averages are `null` when their denominator is 0. All counts are integers; `cost_usd` is a float rounded to 6 decimals.

---

## 9. Error Handling & Performance

- Validation errors → `400` (`invalid_range`, `invalid_tz`) via `ControlError`; DB errors propagate as the standard `500 internal` control reply.
- `tlmc.stats` fetches narrow column projections with SQLAlchemy and aggregates them in Python (outcomes, histogram, per-dimension usage, durations, time-zone daily buckets). This keeps the module identical on PostgreSQL and SQLite (unit tests) and avoids dialect-specific `date_trunc` / interval arithmetic; the usage scan is bounded by the time window and served by `ix_agent_runs_started_at`.
- Daily bucketing needs IANA zone data in the runtime image, so `tzdata` is added as a Python dependency.
- Expected scale (thousands of problems, tens of thousands of runs) keeps a cold compute well under the facade's 10 s read timeout; the 60 s cache absorbs repeated page loads and multiple dashboard users.
- The cache stores the serialized payload only (no secrets; account names are already non-secret in existing views).

---

## 10. Testing

| Layer | Tests |
|---|---|
| `tlmc.stats` | SQLite fixtures covering every outcome class, latest-task dedup, `unknown` category, triage missing vs. scored vs. untriaged, histogram bin edges, review rates with zero denominators, PR funnel, success rates, each usage dimension, NULL token handling, `total_tokens` excluding cache, per-task averages excluding triage runs, daily zero-fill and `tz` bucketing, `range` validation |
| control action | cache hit / miss / `fresh=true` bypass with a fake Redis; error codes |
| archiver | per-parser `llm_calls` fixtures for all 6 agents (including claudecode shared `message.id`, codex `turn.completed`, opencode JSONL `step_finish`, mcode blocks); `tool_calls` written; re-archive overwrites |
| migration `0009` | backfill on a seeded SQLite DB: token-bearing steps path, block-heuristic path, unarchived runs stay NULL; upgrade/downgrade round-trip |
| CLI | `tlmc stats --json` smoke test via Typer `CliRunner` |
| Dashboard / Frontend / Terminal | as listed in §7 |

---

## 11. Rollout

1. AutoSolver: migration `0009`, archiver changes, `tlmc.stats`, control action, CLI, docs (`docs/operations.md`, README command list, `AGENTS.md` command list).
2. Dashboard-Server: facade route, MCP tool, docs/tool count.
3. Frontend: Statistics page.
4. Terminal: Statistics view.
5. Bump submodule pointers in the parent repository.

Deploy order follows the list: the control action must exist before the Dashboard route is used; older Dashboards simply never call it.

---

## 12. Known Limitations

- **Codex LLM calls are coarse:** `codex exec --json` exposes `turn.completed` per outer turn, not per model request, so codex `llm_calls` undercount relative to other agents.
- **mcode and backfilled non-usage agents are heuristic:** block counting approximates turns when a transcript format carries no explicit turn boundary.
- **Outcome is a claim:** `proved` / `disproved` reflect the prover's claim, not reviewer acceptance or upstream merge; the review and PR sections show how many claims survived.
- **Relative windows drift by up to the cache TTL (60 s).**
