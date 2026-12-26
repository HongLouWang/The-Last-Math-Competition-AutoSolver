# TLMC AutoSolver Dashboard v2 — Full-Stack Gap Completion & Control Plane Design

[中文版](./2026-12-25-dashboard-v2-fullstack-completion-design.zh-CN.md)

> **Note:** Account/config management views described here were subsequently evolved into the 4-tab
> `AI & Routing` workbench, dedicated `GitHub` view, and slimmed `Config` center in
> [2026-12-26-unified-ai-routing-and-account-design.md](./2026-12-26-unified-ai-routing-and-account-design.md).

- **Date**: 2026-12-25
- **Status**: Approved design specification (ready for staged implementation)
- **Scope**: Cross-repository completion across `The-Last-Math-Competition-AutoSolver` (`tlmc` control channel & services), `The-Last-Math-Competition-AutoSolver-Dashboard-Server` (Django auth/session/audit & Redis RPC facade), and `The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend` (React SPA)
- **Builds On**:
  - `docs/design/2026-12-23-dashboard-control-and-pr-rework-design.md`
  - `docs/design/2026-12-23-account-manager-design.md`
  - `The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/docs/design/2026-12-25-frontend-redesign-design.md`

---

## 1. Context, Forensic Gap Audit, and Goals

### 1.1 Baseline Already Landed

The `2026-12-25` Frontend Redesign established a solid precision-console foundation in `Dashboard-Server-Frontend`:
- Three-state theme (`dark` / `light` / `system`), self-hosted `Geist` / `JetBrains Mono` / `KaTeX` assets (zero CDN), and bilingual `en` / `zh-CN` dictionaries.
- Stale-while-revalidate `useResource` polling with `503`/`504` snapshot retention, `AuthGate`, collapsible sidebar + `GlobalTelemetryBar`, and hash-query URL routing.
- Structured views for `Overview` (funnel, active tasks, `single_account` / `managed` quota matrix), `Problems` / `ProblemDetail`, `Tasks` / `TaskDetail` (6-item `check_result` matrix and graded `review_verdict`), `PullRequests` / `PrDetailSheet`, `Config`, and `Rework`.

### 1.2 Forensic Gap Audit Across All Three Repositories

Auditing the implemented code against the `2026-12-23` control-plane spec, `2026-12-23` account-manager spec, `2026-12-25` frontend spec, and existing `tlmc` CLI capabilities revealed three distinct tiers of unfinished work:

| Tier | Category | Concrete Missing Capabilities |
|---|---|---|
| **Tier A** | **Backend-ready endpoints/fields ignored by current frontend** | 1. `GET /api/v1/events` (`events.list`) is implemented end-to-end but has no Activity/Audit page or Overview feed.<br>2. `config_store.py` allows 45+ keys across `triage.*`, `prover.*`, `reviewer.*`, `review.*`, `quota.*`, `submit.*`, `pr_tracker.*`, `resumer.*`, `rework.*`, `isolation.*`, `lean.*`, `accounts.*`, `control.*`, `github_id`, `fork_repo`, `upstream_repo`, while `ConfigPage.tsx` edits only 17 fields and omits array editors (`fallbacks`, `blocked_urls`, `extra_blocked_paths`).<br>3. Missing list filters already supported by `queries.py`: `problems?max_triage`, `tasks?problem_id`, `prs?problem_id`.<br>4. `ReworkPage.tsx` hardcodes `prs?limit=50` (truncating rejected PRs beyond 50 rows), lacks per-problem limit editing / `PrDetailSheet` custom unlock limit, and lacks the dirty-field / `UnsavedChangesBar` pattern specified in `2026-12-25` §5.9.<br>5. `ConfigPage.tsx`, `UnsavedChangesBar.tsx`, and `ReworkPage.tsx` still contain hardcoded English strings in `zh` mode.<br>6. `PrDetailSheet` and `TaskDetail` do not synthesize direct GitHub links to `submission/lean/Main.lean`, `submission/report.tex`, `submission/report.pdf`, or commit diffs from `config` + `prs/:id`. |
| **Tier B** | **Original `2026-12-23` spec §3 action omitted in code** | `POST /api/v1/tasks/{id}/resume` (`tasks.resume`) was specified in `2026-12-23` §3 (`PAUSED_QUOTA` / `PAUSED_MANUAL` / `CRASHED` operator wake-up) but skipped during Plan B/C implementation. |
| **Tier C** | **Existing `tlmc` CLI / DB / Dashboard-Server capabilities not exposed to the web UI** | 1. **Proof artifacts & PDF preview**: Reading live workspace & historical round `.tar.zst` files (`.lean`, `report.tex`, `result.json`, `UNPROVABLE.md`) and streaming compiled `report.pdf` for human approval before `READY_TO_SUBMIT` -> PR creation.<br>2. **Agent trace & GIN full-text search (`tlmc ctx`)**: `AgentRun` metrics/tokens, `AgentStep` trace pagination (`thinking`/`text`/`tool_call`/`tool_result`), and `ctx.search` full-text search.<br>3. **Multi-account non-secret governance**: Full `Account` details (`subject`, `priority`, `status_reason`, `cooldown_until`, `consecutive_rate_limits`, `day_requests`/`daily_request_limit`, `token_expires_at`, `metadata_json`, `quota_snapshots` time series), web operations (`enable`, `disable`, `refresh`, `set_limits`, `remove`), and `tasks.rebind_account`.<br>4. **System health, watermarks & sync history**: Heartbeats for all 7 supervisord daemons, Redis runtime watermarks (`sem:lake`, `archive:queue`, `pr:rate`, `concurrency:effective`), and `sync_runs` history.<br>5. **Dashboard-Server SQLite governance**: Inspecting and revoking browser `Session` rows and querying `AuditLog` entries without SSH key rotation. |

### 1.3 Goals and Non-Goals

#### Goals
1. **Zero-gap fulfillment** of Tiers A, B, and C cleanly across a 3-stage delivery sequence (`Stage 1` pure-frontend -> `Stage 2` control channel & Dashboard-Server -> `Stage 3` full-stack frontend modules).
2. **Preserve the zero-HTTP-listener solver security model**: All solver data and actions continue to flow solely over HMAC-SHA256 signed Redis Streams (`tlmc:ctl:*`).
3. **Never expose secrets or credentials**: `Account.encrypted_credentials`, `credentials_sha256`, `SK/sk.json`, OAuth tokens, and GitHub PATs remain strictly inside PostgreSQL/AES-256-GCM and `0700` sandboxes. First-time OAuth/PAT login (`tlmc account login`) and encrypted bundle import/export remain CLI-only.
4. **Prevent arbitrary filesystem access or URL token leakage**: Artifact reading uses strict relative allowlists, symlink rejection, `.tar.zst` arcname stripping, and authenticated `fetch()` -> `Blob` URLs for PDF viewing.

#### Non-Goals
- No HTTP server inside `tlmc`.
- No direct PostgreSQL business queries or shared `var/` host-volume mounts in `Dashboard-Server`.
- No force-killing running worker processes (`SIGKILL`) or arbitrary task state mutations.
- No browser-based entry or transmission of raw API keys, OAuth tokens, or GitHub PATs.

---

## 2. Architecture and Security Invariants (Approach A)

### 2.1 End-to-End Topology

```mermaid
flowchart LR
  Browser["React SPA (Browser)\nBearer token in Authorization header\nBlob URL for PDF preview"]
  Server["Dashboard Server (Django ASGI)\nLocal SQLite: Session, LoginAttempt, AuditLog\n/api/auth/* + /api/v1/* facade"]
  Redis["Redis (tlmc:ctl:* ACL)\nHMAC-SHA256 Streams RPC\n<= 1 MiB per reply"]
  Control["AutoSolver: tlmc run control\nRead pool + Serialized writes\nAllow-listed var/runs & var/archive"]
  PG[("PostgreSQL (tlmc schema)\nproblems, tasks, rounds, accounts,\nagent_runs, agent_steps, sync_runs, ...")]

  Browser -- "HTTPS/HTTP + Bearer" --> Server
  Server -- "Signed XADD / BLPOP\n(512 KiB chunks for PDF)" --> Redis
  Redis -- "XREADGROUP / RPUSH" --> Control
  Control --> PG
  Control --> Redis
```

### 2.2 Credential Zero-Exposure Invariant

- `accounts.list` and `accounts.get` **never** serialize `encrypted_credentials`, `credentials_sha256`, `credentials_version`, or raw `metadata_json` blindly.
- `metadata_json` is projected through a strict safe-key allowlist: `{"github_id", "fork_repo", "auth_mode", "has_zai_api_key"}`.
- Account onboarding (`login`, `import-ambient`, `export-bundle`, `import-bundle`) stays strictly on the CLI so plaintext secrets never traverse browser memory, Django logs, or Redis Streams.

### 2.3 Safe Artifact & `.tar.zst` Snapshot Reader Invariant

Two artifact sources exist per task:
1. **Live Workspace (`source = "workspace"`)**: Root is `Path(task.workspace_path).resolve()` (validated non-null and inside `runs_dir().resolve()`).
2. **Archived Round Snapshot (`source = "round-<n>"`)**: Located via `AgentRun` (`task_id = tid, round_n = n, role = "prover"`) -> `Artifact(kind="workspace_snapshot", agent_run_id=run.id)` or canonical path `archive_dir() / task.problem_id / str(task.id) / f"round-{n}" / "workspace" / f"run-{run.id}.tar.zst"`.

**Strict Relative Allowlist** (after normalizing POSIX separators, rejecting `..`, leading `/`, null bytes, and backslashes):
- `submission/**` excluding any path containing `.lake` as a path segment or LaTeX build artifacts (`*.aux`, `*.log`, `*.fls`, `*.fdb_latexmk`, `*.synctex.gz`)
- `result.json`
- `UNPROVABLE.md`
- `problem/ORIGINAL.md`, `problem/HISTORY.md`, `problem/REWORK.md`
- `.tlmc/reviews/round-*.json`

**Explicitly Blocked**: `.zcode/**`, `.gemini/**`, `.codex/**`, `.tlmc/zcode-db*`, `.tlmc/logs/**`, and any file outside `workspace_path` or `archive_dir`.

**Live Filesystem Guard**:
- Verify every parent component and target file under `root` satisfies `not p.is_symlink()` and `target.resolve().is_relative_to(root)`.

**`.tar.zst` Arcname Normalization**:
- `snapshot_workspace(ws, dst)` (`src/tlmc/archiver/sources.py`) writes archive members with `arcname=ws.name` (`<task_id>/submission/lean/Main.lean`).
- The snapshot reader streams via `zstandard.ZstdDecompressor().stream_reader(...)` + `tarfile.open(fileobj=..., mode="r|")`, checks `ti.isfile()` (skipping symlinks/hardlinks/devices), strips a leading `<task_id>/` segment if present, and matches the remaining relative path against the allowlist.
- **Size Caps**: Text reads cap at `524_288` bytes (`512 KiB`) with `truncated: true` if exceeded; PDF chunking caps total PDF size at `20 MiB` (`20 * 1024 * 1024`) and reads `524_288`-byte (`512 KiB`) chunks (`offset`, `chunk_bytes`) base64-encoded (`~699 KB` JSON, safely under `ControlCfg.max_reply_bytes = 1_048_576`).

### 2.4 Authenticated Binary PDF Delivery (No Token in URL)

Browser `<iframe>` / `<a>` tags cannot attach `Authorization: Bearer <token>` headers, and putting session tokens in query strings leaks credentials into Apache/Nginx access logs and browser history. Therefore:
1. Frontend calls `apiFetchBlob("tasks/<uuid>/artifacts/pdf?source=...", abortSignal)` using `fetch()` with `Authorization: Bearer <token>`.
2. Django `facade.py` calls `artifacts.read_pdf_chunk` sequentially (`offset = 0, next_offset, ...`, capped at 40 iterations / `20 MiB`), verifies each HMAC reply signature, decodes base64 chunks, and returns `HttpResponse(pdf_bytes, content_type="application/pdf")` with `Cache-Control: no-store`.
3. Frontend creates `URL.createObjectURL(blob)` for `<iframe title="Report PDF">` and `<a download="report-<problem_id>.pdf">`, revoking the object URL on component unmount or source change.

### 2.5 Daemon Heartbeats (`run_loop` + Supervisor Probe)

- `RedisState` adds `service_heartbeat(name: str, ttl: int = 180)` writing JSON `{"pid": os.getpid(), "ts": time.time(), "host": socket.gethostname()}` to `tlmc:svc:hb:<name>`, and `read_service_heartbeats(names)` returning `{name: {alive, ts, pid, age_seconds}}`.
- `run_loop(...)` (`src/tlmc/services/loop.py`), `run_account_manager(...)`, and `ControlServer.run(...)` emit a heartbeat every iteration (`control` also refreshes on lock renewal).
- `system.health` aggregates:
  1. All 7 daemons (`account-manager`, `scheduler`, `resumer`, `pr-tracker`, `pr-rework`, `control`, `archiver`) combining Redis `tlmc:svc:hb:<name>`, Redis singleton lock state (`tlmc:lock:<name>`), and optional `/tmp/tlmc-supervisor.sock` `supervisor.getAllProcessInfo()` (gracefully returning `supervisor_available: false` when absent in tests or split containers).
  2. Redis watermarks: `sem:lake` active count vs `settings.lean.build_semaphore`, `archive:queue` length (`LLEN`), `pr:rate` current-hour count (`ZCOUNT`) vs `settings.submit.max_prs_per_hour`, `effective_concurrency` vs `settings.max_parallel`, and `pause` flags.
  3. Latest `sync_runs` summary.

---

## 3. Complete Frontend Information Architecture (10 Views)

### 3.1 Grouped Collapsible Sidebar

| Group | Route Hash | Nav Label (`en` / `zh`) | Role |
|---|---|---|---|
| **Monitor** | `#/` | `Overview` / `系统总览` | 3-tier command center + Tier 4 Recent Key Activity (latest 8 events) |
| **Monitor** | `#/problems` | `Problems` / `题目与分诊` | Problem list (`local_status`, `upstream_status`, `min_triage`, `max_triage`, debounced `q`) + `ProblemDetail` (with `UNPROVABLE.md` & triage trace link) |
| **Monitor** | `#/tasks` | `Tasks` / `任务与轮次` | Task list (`state`, `problem_id`) + `TaskDetail` (4-tab workspace + `Resume` / `Rebind`) |
| **Monitor** | `#/prs` | `Pull Requests` / `拉取请求` | PR list (`state`, `problem_id`) + cross-page `PrDetailSheet` (with GitHub proof links & custom unlock limit) |
| **Monitor** | `#/context` | `Context` / `推理检索` | Full-text search (`tlmc ctx search`) across `AgentStep` (`thinking`, `text`, `tool_call`, `tool_result`) |
| **Monitor** | `#/activity` | `Activity` / `事件与审计` | Dual-tab stream: `Solver Events` (cursor live tail) + `HTTP Audit Log` (`Dashboard-Server`) |
| **Control** | `#/accounts` | `Accounts` / `账号池管理` | Multi-account pool table + `AccountDetailSheet` (`quota_snapshots` chart, limits, enable/disable/refresh/remove) |
| **Control** | `#/rework` | `Rework` / `重做与驳回` | Policy form with dirty-bar parity, server-paginated rejected PRs (`has_rejection=true`), inline limit edit |
| **Control** | `#/system` | `System` / `系统健康` | 7-daemon heartbeat matrix, Redis watermarks, `sync_runs` history, Browser Session governance |
| **Control** | `#/config` | `Config` / `系统配置` | Common/Advanced grouped editor covering 100% of `EDITABLE` & `PROTECTED` keys + array editors |

### 3.2 Key Screen Enhancements

1. **`TaskDetailPage` (`#/tasks/:id?tab=pipeline|artifacts|trace|events&round=<n>&run=<id>&step=<idx>`)**:
   - **Header Actions**:
     - `READY_TO_SUBMIT`: existing emerald Approval Banner + `Approve Submission`.
     - `PAUSED_QUOTA` / `PAUSED_MANUAL` / `CRASHED` (when `!alive`): `Resume Task` button (`POST /api/v1/tasks/:id/resume`) with Radix `AlertDialog` warning about quota/pause checks.
     - Non-finished tasks (when `!alive` and `managed` mode or `prover_account_id` set): `Rebind Account` button (`POST /api/v1/tasks/:id/rebind-account`) opening dialog with radio choice `Auto (unpin)` vs specific active prover account dropdown.
   - **4 Workspace Tabs**:
     - `Pipeline & Review`: existing `RoundPipelineInspector` (`ChecksMatrix` + `ReviewVerdictPane`).
     - `Proof Artifacts`: Source selector (`Live Workspace` vs archived `Round <n>` snapshots), left file tree grouped by `Lean 4`, `LaTeX / Report`, `Metadata / Reviews`, right previewer (`CodeViewer` with offline Lean/LaTeX syntax highlighting & line numbers, `MarkdownMath` for `.md`, formatted JSON for `result.json` / reviews, and `PdfBlobViewer` for `submission/report.pdf`).
     - `Agent Trace`: List of `AgentRun` cards (`#id`, `role/agent`, `account_name`, `exit_code`, duration, `input_tokens`/`output_tokens`, `archived` badge) + step inspector with `kind` filter chips (`all`, `thinking`, `text`, `tool_call`, `tool_result`), pagination (`offset`/`limit`), and deep-link highlight when `?run=<id>&step=<idx>` is present.
     - `Events`: existing structured task event timeline.

2. **`ProblemDetailPage` (`#/problems/:id`)**:
   - When `unprovable_report_path` / `local_status === "unprovable"` is present, renders an embedded `Unprovable Report (UNPROVABLE.md)` `MarkdownMath` card fetched from `GET /api/v1/problems/:id/unprovable-report` (with graceful empty/archived notice if file missing).
   - In `TriageDiagnosticsCard`, `triage_notes.agent_run_id` becomes an interactive button opening a slide-over `AgentRunTraceSheet` (`GET /api/v1/ctx/runs/:id/steps`) so operators can audit why a conjecture was scored high/low or flagged `likely_false`.

3. **`ConfigPage` (`#/config`) Complete Schema Coverage**:
   - Organizes all `config_store.EDITABLE` and `config_store.PROTECTED` keys into semantic cards with **Common** fields visible by default and an expandable **Advanced** disclosure per card:
     - **Concurrency & Pause**: Common (`max_parallel`, `adaptive_concurrency`, `pause`)
     - **Triage**: Common (`triage.enabled`, `triage.batch_size`, `triage.cli`, `triage.model`, `triage.reasoning_level`), Advanced (`triage.effort`, `triage.selection_policy`, `triage.fallbacks` via `FallbackChainEditor`)
     - **Prover**: Common (`prover.cli`, `prover.model`, `prover.reasoning_level`, `prover.timeout_hours`), Advanced (`prover.effort`, `prover.session_db_per_task`, `prover.selection_policy`, `prover.fallbacks`)
     - **Reviewer & Review Policy**: Common (`reviewer.cli`, `reviewer.model`, `review.mode`, `review.max_rounds`), Advanced (`reviewer.reasoning_level`, `reviewer.effort`, `reviewer.timeout_hours`, `reviewer.isolated_project`, `reviewer.selection_policy`, `review.require_distinct_provider`, `reviewer.fallbacks`)
     - **Quota Thresholds**: Common (`quota.weekly_min`, `quota.five_hour_min`), Advanced (`quota.cache_seconds`, `quota.triage.weekly_min`, `quota.triage.five_hour_min`, `quota.prover.weekly_min`, `quota.prover.five_hour_min`, `quota.reviewer.weekly_min`, `quota.reviewer.five_hour_min`)
     - **Submission, PR Tracker & Resumer**: Common (`submit.mode`, `submit.max_prs_per_hour`, `pr_tracker.poll_minutes`, `resumer.interval_seconds`), Advanced (`submit.recheck_upstream`, `resumer.max_crash_retries`, `resumer.unknown_reset_probe_minutes`)
     - **Protected Safety & Infrastructure** (inside locked `Edit Protected…` card, requiring `confirm: true` + non-empty `reason`):
       - Common Protected: `dry_run`, `isolation.enabled`
       - Advanced Protected: `isolation.triage`, `isolation.resolve`, `isolation.filesystem`, `isolation.network`, `isolation.block_configured_repos`, `isolation.blocked_urls` (`StringListEditor`), `isolation.extra_blocked_paths` (`StringListEditor`), `github_id`, `fork_repo`, `upstream_repo`, `lean.toolchain`, `lean.mathlib_tag`, `lean.build_semaphore`, `quota.glm_token_source`, `quota.glm_auth_header`, `quota.glm_base_url`, `accounts.selection_policy`, `accounts.refresh_interval_seconds`, `accounts.refresh_lead_seconds`, `accounts.rate_limit_cooldown_seconds`, `accounts.rate_limit_max_cooldown_seconds`, `accounts.github_min_remaining`, `control.read_workers`, `control.max_reply_bytes`, `control.stream_maxlen`, `control.clock_skew_seconds`.

---

## 4. Complete Cross-Repository API & RPC Contract Specification

### 4.1 Stage 1 — Existing Endpoints Newly Wired by Frontend (Zero Backend Changes)

| Frontend Feature | Existing Endpoint | Parameters / Fields Consumed |
|---|---|---|
| `ActivityPage` & `RecentActivityCard` | `GET /api/v1/events` | `after_id` (int `>= 0`), `limit` (`1..200`); returns `{ items: EventItem[], next_after_id: number }` |
| `ProblemsPage` upper bound | `GET /api/v1/problems` | `max_triage` (float `0..1`) |
| `TasksPage` problem filter | `GET /api/v1/tasks` | `problem_id` (string) |
| `PullRequestsPage` & `ReworkPage` | `GET /api/v1/prs` | `problem_id` (string), `offset` pagination (multi-page walk in Stage 1; `has_rejection=true` in Stage 3) |
| `ConfigPage` full coverage | `GET /api/v1/config`, `PUT /api/v1/config` | All `EDITABLE` and `PROTECTED` dotted paths defined in `tlmc/config_store.py` |
| `PrDetailSheet` & `TaskDetail` GitHub links | Derived client-side | `config.fork_repo`, `config.upstream_repo`, `submission.branch`, `submission.commit_sha`, `submission.submission_dir` |

### 4.2 Stage 2 — New AutoSolver Control Actions (`src/tlmc/control/`) & Dashboard-Server Routes

All control actions use `ControlClient` HMAC-SHA256 Redis Streams RPC (`read` timeout `10s`, `write` timeout `30s`). Every `write` action logs an `events` row (`ctl_<action_underscored>`) inside AutoSolver PostgreSQL AND an `AuditLog` row inside Dashboard-Server SQLite.

#### A. New AutoSolver Control Actions & `facade.py` Routes

| HTTP Route (`Dashboard-Server`) | Control Action | Kind | Request Body / Query Params | Response `data` Shape & Error Codes |
|---|---|---|---|---|
| `GET /api/v1/system/health` | `system.health` | read | `{}` | `{ daemons: DaemonStatus[], redis: RedisWatermarks, supervisor_available: boolean }` |
| `GET /api/v1/sync-runs` | `sync_runs.list` | read | `limit` (`1..200`, default `50`), `offset` (`>= 0`) | `{ items: SyncRunItem[], total: number, limit: number, offset: number }` |
| `GET /api/v1/accounts` | `accounts.list` | read | `provider?`, `role?`, `status?` | `{ mode: "single_account" \| "managed", accounts: AccountSummary[] }` |
| `GET /api/v1/accounts/<name>` | `accounts.get` | read | `name` (`[A-Za-z0-9._-]{1,64}`), `snapshots_limit` (`1..200`, default `48`) | `{ account: AccountDetail, snapshots: QuotaSnapshotItem[], pinned_tasks: number, recent_events: EventItem[] }` (`404 not_found`) |
| `POST /api/v1/accounts/<name>/enable` | `accounts.enable` | write | `name` | `{ name, status: "active" }` (`404 not_found`) |
| `POST /api/v1/accounts/<name>/disable` | `accounts.disable` | write | `name`, `{ reason?: string }` | `{ name, status: "disabled", reason }` (`404 not_found`) |
| `POST /api/v1/accounts/<name>/refresh` | `accounts.refresh` | write | `name` | `{ name, refreshed: boolean, token_expires_at: string \| null, readings: QuotaReading[] }` (`404 not_found`, `409 disabled_or_no_keyring`) |
| `PUT /api/v1/accounts/<name>/limits` | `accounts.set_limits` | write | `{ roles?, priority?, max_concurrent?, weekly_min?, five_hour_min?, daily_token_limit?, weekly_token_limit?, daily_request_limit? }` (`null` clears nullable caps) | `{ account: AccountDetail }` (`404 not_found`, `422 invalid_body`) |
| `DELETE /api/v1/accounts/<name>` | `accounts.remove` | write | `name`, `{ force?: boolean, purge_sandbox?: boolean }` | `{ name, removed: true }` (`404 not_found`, `409 pinned_tasks` when unfinished tasks pinned and `force=false`) |
| `POST /api/v1/tasks/<uuid>/resume` | `tasks.resume` | write | `task_id` (UUID) | `{ task_id, state, result: "already_running" \| "started" }` (`404 not_found`, `409 illegal_state`) |
| `POST /api/v1/tasks/<uuid>/rebind-account` | `tasks.rebind_account` | write | `task_id` (UUID), `{ account?: string \| null, auto?: boolean }` | `{ task_id, account: string, prover_provider: string \| null }` (`404 not_found`, `409 task_running_or_completed`, `422 invalid_body`) |
| `GET /api/v1/prs` (extended) | `prs.list` | read | Existing + `has_rejection?: boolean` | Filters `Submission` joined/exists against `Rejection` (`has_rejection=true` / `false`) |
| `GET /api/v1/problems/<11 digits>/unprovable-report` | `problems.unprovable_report` | read | `id` (11 digits) | `{ problem_id, path: string \| null, content: string, truncated: boolean }` (`404 not_found`) |
| `GET /api/v1/tasks/<uuid>/artifacts` | `artifacts.list` | read | `task_id` (UUID), `source?` (`"workspace"` or `"round-<n>"`, default `"workspace"`) | `{ task_id, source, available_sources: string[], items: ArtifactEntry[] }` (`404 not_found`) |
| `GET /api/v1/tasks/<uuid>/artifacts/text` | `artifacts.read_text` | read | `task_id` (UUID), `source?`, `path` (allow-listed relpath) | `{ task_id, source, path, size_bytes, truncated, content: string }` (`403 forbidden_path`, `404 not_found`, `415 binary_file`) |
| *(Internal RPC used by `/artifacts/pdf`)* | `artifacts.read_pdf_chunk` | read | `task_id` (UUID), `source?`, `offset` (`>= 0`), `chunk_bytes` (`1..524288`, default `524288`) | `{ task_id, source, path, total_bytes, sha256, offset, next_offset: number \| null, eof: boolean, b64: string }` |
| `GET /api/v1/tasks/<uuid>/artifacts/pdf` | *(Facade streaming helper)* | read | `source?` (`"workspace"` or `"round-<n>"`) | Raw `application/pdf` HTTP response assembled from `artifacts.read_pdf_chunk` (`Content-Disposition: inline; filename="report-<problem_id>.pdf"`, `404` if missing) |
| `GET /api/v1/ctx/runs` | `ctx.runs` | read | `task_id?` (UUID), `problem_id?`, `role?`, `agent?`, `limit` (`1..200`), `offset` (`>= 0`) | `{ items: AgentRunSummary[], total: number, limit: number, offset: number }` |
| `GET /api/v1/ctx/runs/<id>/steps` | `ctx.steps` | read | `run_id` (`int >= 1`), `kind?` (`thinking\|text\|tool_call\|tool_result`), `limit` (`1..200`, default `100`), `offset` (`>= 0`) | `{ run: AgentRunSummary, items: AgentStepItem[], total: number, limit: number, offset: number }` (`404 not_found`) |
| `GET /api/v1/ctx/search` | `ctx.search` | read | `q` (non-empty string), `problem_id?`, `task_id?`, `agent?`, `kind?`, `limit` (`1..100`, default `30`) | `{ items: CtxSearchHit[] }` |

#### B. New Dashboard-Server Local SQLite Endpoints (No Redis RPC)

Handled directly inside `Dashboard-Server` (protected by `TokenAuthMiddleware` Bearer auth, never touching PostgreSQL or Redis):

| HTTP Route | Handler | Behaviour |
|---|---|---|
| `GET /api/auth/sessions` | `views_auth.sessions_list` | Returns active & recent non-expired/revoked `Session` rows (`id`, `created_at`, `last_seen_at`, `expires_at`, `ip`, `revoked`, `is_current: s.pk == request.dashboard_session.pk`). Never returns `token_digest`. |
| `POST /api/auth/sessions/<int:session_id>/revoke` | `views_auth.session_revoke` | Marks target `Session(revoked=True)`, creates `AuditLog` row, returns `200 {"id": session_id, "revoked": true}` (`404` if missing). |
| `POST /api/auth/sessions/revoke-others` | `views_auth.sessions_revoke_others` | Marks all `Session` rows with `pk != request.dashboard_session.pk` and `revoked=False` as `revoked=True`, creates `AuditLog` row, returns `200 {"revoked_count": n}`. |
| `GET /api/v1/audit-logs` | `views_audit.audit_logs_list` | Paginates `AuditLog` (`limit` `1..200`, `offset`, optional `method`, `status`, `session_id`, `q` substring filter on `path`/`detail`), returning `{ items, total, limit, offset }`. Registered in `dashboard/urls.py` **before** `api/v1/<path:path>` so it is served locally without forwarding to `facade.py`. |

---

## 5. Error Handling, Graceful Degradation, and Verification Strategy

### 5.1 Progressive Compatibility & Degradation

- **Stage 1 runs standalone** against the currently deployed `Dashboard-Server` and `tlmc run control` without any backend restart.
- **Stage 3 handles partial/fallback states cleanly**:
  - When `accounts.list` returns `mode === "single_account"`, `AccountsPage` displays the `Single-Account Fallback` guidance banner plus role health cards instead of an empty table.
  - When an `AgentRun` is still running (`archived === false`), `AgentTracePane` displays live run metadata (`started_at`, `agent`, `role`, `account_name`) and explains steps are indexed once `archiver` completes after run exit.
  - When `/tmp/tlmc-supervisor.sock` is unreachable (container split or unit tests), `system.health` still reports accurate Redis heartbeats and singleton lock states without failing the endpoint.
  - When `tasks.resume` or `tasks.rebind_account` hits a live worker (`redis_state.is_alive(task_id)`), the backend refuses with `409 illegal_state` / `409 task_running` and the frontend displays the actionable error toast.

### 5.2 Multi-Repository Verification Matrix

| Repository | Automated Checks | Scope |
|---|---|---|
| `The-Last-Math-Competition-AutoSolver` | `ruff check src tests`, `pytest`, `TLMC_TEST_PG_URL=... pytest -m integration`, `gitleaks detect --config .gitleaks.toml` | `system_ops`, `accounts_ops`, `task_ops`, `artifacts_ops` (traversal, symlinks, `.tar.zst`, chunked PDF), `ctx_ops`, `prs.list(has_rejection)` |
| `The-Last-Math-Competition-AutoSolver-Dashboard-Server` | `ruff check .`, `.venv/bin/python manage.py check`, `makemigrations --check --dry-run`, `manage.py test`, `gitleaks detect --config .gitleaks.toml` | `sessions` governance, `audit-logs` querying, expanded `facade.py` allowlist, PDF chunk assembly, signature verification |
| `The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend` | `npm test` (Vitest + Testing Library), `npm run build` (`tsc -b && vite build`), `gitleaks detect --config .gitleaks.toml` | Stage 1 (`Activity`, full `Config`, filters, `Rework` pagination/dirty-bar, GitHub links, `en`/`zh` parity) and Stage 3 (`Accounts`, `Artifacts` + `PdfBlobViewer`, `AgentTrace`, `Context`, `System`, `AuditLog`) |
