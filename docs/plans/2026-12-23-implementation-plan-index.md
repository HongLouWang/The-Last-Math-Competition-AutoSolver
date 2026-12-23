# Dashboard control plane and PR rework — implementation plan index

Spec: `docs/design/2026-12-23-dashboard-control-and-pr-rework-design.md`

| Plan | Scope | Repo |
|---|---|---|
| [A — Resolver rework service](2026-12-23-A-resolver-rework-service.md) | `ReworkCfg`, schema/migration 0003, policy, PR feedback collector, summarizer, worker/submitter hooks, `pr-rework` service | AutoResolver |
| [B — Redis control channel](2026-12-23-B-control-channel.md) | config store (whitelist + revisions), signed Redis Streams protocol, `tlmc run control` consumer, read/write actions (no HTTP server) | AutoResolver |
| [C — Dashboard Server + Frontend](2026-12-23-C-dashboard-server-and-frontend.md) | access key + sessions, Redis RPC client + `/api/v1` facade, CORS, React gate and pages | Dashboard-Server, Dashboard-Server-Frontend |

## Execution order
1. **A1, A2** (config + schema) — foundation for everything else.
2. **B1, B2** (config store, signed protocol) — in parallel with **A3–A5** (different files).
3. **A6, A7** (service, CLI, docs), then **B3–B6** (B3 consumer loop first) (write actions need `rework.repo.unlock` from A3).
4. **C1–C4** (server) can start after B2 using `fakeredis` and the shared signing vectors; **C5–C7** (frontend) can start after C2 with stubbed fetch.
5. **C8** end-to-end check last.

## Cross-plan interfaces
- `Settings.rework` (A1) ← edited via `config_store` (B1) ← proxied (C4) ← Config/Rework pages (C7).
- `Rejection`, `Submission.attempt_no`, `rework_of_submission_id` (A2) ← `/prs`, `/problems/{id}` (B3) ← pages (C6).
- `rework.repo.unlock` (A3) ← action `rework.unlock` (B5) ← Rework page (C7).
- `Secrets.control_hmac_key` (B1) == Dashboard `control_hmac_key` (C1); `tests/fixtures/control_vectors.json` (B2) is copied into the Dashboard repo and checked by C4.

## Assumptions to confirm during execution
- No new runtime dependencies: the control channel uses redis-py; only `fakeredis` is added to the dev extra.
- The summarizer reuses the `triage` agent role/quota; if no agent runner is configured the heuristic summarizer is used alone.
- Rework tasks are spawned directly by `pr-rework` (the scheduler only claims `available` problems), subject to `max_parallel`/pause.
