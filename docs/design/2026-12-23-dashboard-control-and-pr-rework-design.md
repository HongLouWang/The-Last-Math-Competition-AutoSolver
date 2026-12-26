# Dashboard control plane and PR rework service — design

[中文版](./2026-12-23-dashboard-control-and-pr-rework-design.zh-CN.md)

> **Note:** The Redis Streams control-channel protocol (`tlmc:ctl:*`) and PR rework service defined here
> remain foundational; AI routing RPCs, `config.json` keys, and Dashboard UI views were expanded in
> [2026-12-25-dashboard-v2-fullstack-completion-design.md](./2026-12-25-dashboard-v2-fullstack-completion-design.md)
> and [2026-12-26-unified-ai-routing-and-account-design.md](./2026-12-26-unified-ai-routing-and-account-design.md).

Status: approved in discussion (2026-12-23); **revision 2**: the solver exposes no HTTP server, the Dashboard talks to it over a Redis control channel (see §2 and §10). No code has been written.

## 1. Goals

1. Let the Dashboard Server (Django) and Dashboard Frontend (React) observe and operate the AutoSolver:
   edit solver configuration, monitor task state, inspect each problem (status + triage), inspect each pull request.
2. Gate all frontend access behind a single access key, verified on first visit and remembered by the browser.
3. Add a `pr-rework` service that tracks PRs, detects rejection, collects the reason, reworks the proof and
   resubmits, with a configurable per-problem submission limit.

Non-goals (v1): terminating running workers, forcing state transitions, multi-user accounts/roles, editing secrets.

## 2. Architecture

```
Frontend (different origin) --CORS + Bearer--> Dashboard Server (Django)
                                                   | Redis Streams RPC (HMAC-signed, tlmc:ctl:*)
                                                   v
                                       AutoSolver `tlmc run control` (no HTTP)
                                                   |
                      PostgreSQL (schema tlmc) / Redis / config.json / services
                      pr-tracker --> pr-rework (new supervisord process)
```

- **Control channel** (§10): the solver adds one new process, `tlmc run control`, a Redis Streams consumer with no
  network listener. All reads and writes from the Dashboard are signed JSON messages; the process executes whitelisted
  *actions* (same semantics as the former REST routes) using existing code paths (pause, `problem reset`, submit
  approval, config store). The Dashboard never touches PostgreSQL or `config.json` and needs no `pg_url`.
- **Pull requests are handled by the solver only.** Polling, rejection detection, reason collection, rework and
  resubmission all run inside `pr-tracker`/`pr-rework`; the Dashboard only displays PR data and issues the
  allow-listed actions (unlock, set limit, approve, config edits).
- **Dashboard Server** becomes the auth, audit and Redis-RPC client layer. It keeps its own SQLite for sessions,
  rate-limit counters and the audit log. Existing PG/Redis probes remain as health checks (PG probe optional).
- **Frontend** gets: login, overview, problems, tasks, pull requests, configuration, rework settings.

## 3. Control actions (v1)

Each action name maps 1:1 to the former REST route (`GET /problems` → `problems.list`, `PUT /config` → `config.patch`, …); see §10 for the transport.

Read: `GET /status`, `/quota`, `/problems` (filters: local_status, upstream_status, triage range, text),
`/problems/{id}` (statement, triage score + rationale, tasks, submissions), `/tasks`, `/tasks/{id}` (state, rounds,
reviewer verdicts), `/prs`, `/prs/{id}` (state, comments, reviews, rejection records, resubmission history),
`/events` (cursor-paged), `/config`, `/config/schema`, `/rework/settings`.

Write: `PUT /config` (validated patch), `POST /pause {none|drain|stop}`, `POST /tasks/{id}/resume`,
`POST /problems/{id}/reset`, `POST /submissions/{task}/approve`, `POST /problems/{id}/rework/unlock`,
`PUT /problems/{id}/rework/limit`.

### Configuration editing
- Whitelist of editable keys with JSON-schema validation: `max_parallel`, `adaptive_concurrency`, `pause`, `triage.*`,
  model/reasoning fields of prover/reviewer, `review.*`, `quota.*_min`, `submit.mode`, `submit.max_prs_per_hour`,
  `pr_tracker.*`, `resumer.*`, `rework.*`.
- Read-only or double-confirm (explicit `confirm: true` plus reason): `dry_run`, `isolation.*`, paths, anything secret.
  Secrets (`SK/sk.json`) are never exposed.
- Every write is atomic (temp file + rename), versioned in a `config_revisions` table, and audited. Services already
  obtain settings through `settings_fn`, so changes are hot-loaded without restart; a failed validation rejects the write.

## 4. Access key and sessions

- The key's **hash** (argon2/scrypt) is stored in the Dashboard's `SK/sk.json`; plaintext is never stored.
- First visit: frontend shows a key prompt → `POST /auth/login {key}` → server returns an opaque random session token.
  The frontend stores it in **localStorage** and sends `Authorization: Bearer <token>` on every request.
  (Cross-origin deployment makes cookies awkward, so localStorage is chosen.) Without a valid token the frontend only shows the prompt.
- Session TTL 30 days, sliding. `POST /auth/logout` revokes it. Only token hashes are stored server-side.
- Login rate limit: 5 attempts/minute per IP, then exponential backoff; failures are audited.
- Key rotation: `manage.py rotate_key` writes a new hash and revokes all sessions.
- CORS allows only origins listed in `cors_allowed_origins` (`SK/sk.json` or env). All endpoints except `/healthz`
  and `/auth/login` require the token. Responses never include raw exception text, hostnames or credentials.

## 5. pr-rework service

New process `tlmc run pr-rework`, single instance (Redis lock), configured next to `pr-tracker`.
It extends the existing pr-tracker/hook flow rather than replacing it.

### 5.1 Rejection detection (`rework.detect`)
- `closed` (default): PR CLOSED and not merged.
- `changes_requested`: PR open with a latest review state CHANGES_REQUESTED (or maintainer comment requesting changes).
- `both`.

### 5.2 Reason collection
Fetch PR comments, reviews, inline review comments, and failing check logs; store raw text in a new
`rejections` table. A cheap AI step summarises into `{category, summary, action_items[]}`; raw text is kept.
If nothing actionable is found → `reason_unknown`: no automatic rework, surfaced in the Dashboard for a human.

### 5.3 Rework task
- Creates a new task (new `Submission` row; `submissions.task_id` stays unique, a problem may have many submissions)
  carrying a rework context: previous PR URL, rejection summary + raw text, previous Lean file and report.
  Prover → deterministic checks → reviewer pipeline is reused unchanged apart from the extra prompt input.
- Skip if a rework task for the problem is already running, or the problem is `solved_upstream`/`merged`.
- Approval: follows `submit.mode`, overridable by `rework.mode` (`auto` | `manual`).

### 5.4 Resubmission (`rework.resubmit_strategy`)
- `new_pr` (default): new branch + new PR referencing the old one.
- `update_or_new`: open PR → push to the same branch; closed PR → new branch/PR.
- `reopen`: push to the old branch and attempt reopen.
Each attempt counts as one submission.

### 5.5 Limits
- `rework.max_submissions_per_problem` default **10** (first submission included), editable globally in the Dashboard.
- Per-problem override in `problems.rework_max_submissions` (nullable → use global).
- Reaching the limit marks the problem `resubmit_exhausted` (new `LocalStatus`): no more automatic action until
  `rework/unlock` or a raised limit.
- Existing `submit.max_prs_per_hour` and account quota checks still apply to reworks.

### 5.6 Config additions
```json
"rework": { "enabled": true, "mode": "manual", "detect": "closed",
            "resubmit_strategy": "new_pr", "max_submissions_per_problem": 10, "poll_minutes": 10 }
```
`dry_run` remains true by default.

## 6. Data model changes (Alembic)
- `problems.rework_max_submissions int null`; `LocalStatus.resubmit_exhausted`.
- `rejections(id, submission_id, problem_id, detected_at, kind, raw jsonb, category, summary, action_items jsonb, status)`.
- `submissions.rework_of_submission_id` (nullable FK), `submissions.attempt_no`.
- `config_revisions(id, ts, actor, diff jsonb)` (solver side) and audit/session tables in the Dashboard's SQLite.

## 7. Error handling and safety
- GitHub/AI failures: bounded retries, then an event; reason collection is idempotent per PR event.
- Every write operation is audited (session id, time, request, result).
- No solver HTTP port exists. Redis must not be reachable from untrusted networks; the Dashboard uses a dedicated Redis ACL user limited to `tlmc:ctl:*` commands needed for RPC.
- Safe defaults preserved: `dry_run: true`, `submit.mode: "manual"`, `rework.mode: "manual"`.

## 8. Testing
- Unit: config validation/whitelist, auth (login, rate limit, rotation, expiry), rejection detection, limit logic, state transitions.
- Integration (mocked `gh`): closed PR → rejection record → rework task → new PR; limit exhaustion; unknown reason path.
- Frontend: vitest for login gate and each page's data states.
- Existing `pytest` suites must stay green.

## 9. Implementation phases (each = its own plan)
1. Solver: Alembic migration + `rework` settings + config store with revisions.
2. Solver: Redis control channel (`tlmc run control`: protocol, read actions, then write actions).
3. Solver: `pr-rework` service (detect → reason → rework task → resubmit) and supervisord entry.
4. Dashboard Server: auth/session/rate-limit/audit + Redis RPC client exposed as `/api/v1/*` to the frontend.
5. Frontend: login gate, monitoring pages, config and rework settings pages.
6. Docs: update `docs/operations.md`, `docs/threat-model.md`, deployment examples.

## 10. Redis control channel protocol

Keys (prefix `tlmc:ctl:`):
- `tlmc:ctl:req` — stream of requests, `XADD ... MAXLEN ~ 10000`; consumer group `control`.
- `tlmc:ctl:rep:<id>` — list holding exactly one reply, `RPUSH` then `EXPIRE 60`.
- `tlmc:ctl:nonce:<nonce>` — `SET NX EX 120` for replay protection.
- `tlmc:ctl:lock` — single-instance lock for `tlmc run control`.

Request fields: `v=1`, `id` (uuid4), `action`, `ts` (unix ms), `nonce`, `actor` (e.g. `session-12`), `body` (JSON string),
`sig` = hex HMAC-SHA256(key, `"\n".join([v, id, action, ts, nonce, actor, body])`).
Reply JSON: `{id, status, data | error:{code, detail}, ts, sig}` with `sig` over `id\nstatus\nts\n<canonical json of data|error>`;
`status` reuses HTTP-style codes (200, 400, 404, 409, 422, 429, 500, 503, 504 client-side). The Dashboard waits with
`BLPOP` (10 s reads, 30 s writes → 504 `timeout`) and verifies the reply signature.

Control process:
- Verifies signature (constant time), `|now − ts| ≤ 60 s`, unseen nonce, known action, schema of `body`. Failures reply
  400/401-style errors (`bad_signature`, `stale`, `replay`, `unknown_action`) and are logged; invalid messages are acked.
- Single instance (Redis lock). The main thread reads the group, executes **writes sequentially**, and hands **reads** to a
  read-only thread pool (default 4). Entries are acked *before* a write executes (at-most-once): after a crash, pending
  entries found at startup are answered `503 interrupted` and acked, never replayed, so no write runs twice.
- Replies larger than 1 MiB become `413 too_large` (clients must paginate; list actions cap `limit` at 200).
- Shared secret: `control_hmac_key` (≥ 32 random bytes, hex) in `SK/sk.json` on both sides (env `TLMC_CONTROL_HMAC_KEY`).
  Dashboard Redis ACL (recommended): `user tlmc_dashboard on >pw ~tlmc:ctl:* -@all +xadd +blpop +ping`.
- Settings: `control: {read_workers: 4, max_reply_bytes: 1048576, stream_maxlen: 10000, clock_skew_seconds: 60}`
  (protected keys: editing requires confirm + reason).
- Actions keep the §3 validation and audit rules (`events` row `ctl_<action>` with the signed `actor`).
