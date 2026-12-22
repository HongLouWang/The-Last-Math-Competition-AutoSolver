# Spike Results (2026-12-22)

Each section records: command(s) run, observed evidence (trimmed), decision, and the
config value Plans 1–3 must use.

## S1 — ZCode headless model and reasoning level

Command (container): `zcode -p "Reply with exactly: OK" --cwd /tmp/tlmc-s1 --mode yolo --json`

- Exit 0. `--json` stdout is one JSON document with top-level keys `sessionId`, `traceId`,
  `turnId`, `response`, `usage{source,modelRequestCount,inputTokens,outputTokens,totalTokens,
  cacheReadTokens,cacheWriteTokens,reasoningTokens,...}`, `eventCount`, `projection`.
- **The session id is in stdout** (`sess_...`), so no DB lookup by directory is needed
  (the lookup still works and is kept as a fallback).
- `message.data.modelSelection` of the user message:
  `{"providerId":"account:zai-individual-coding-plan","modelId":"GLM-5.4","options":{"reasoningLevel":"max"}}`
- stderr carries a harmless `ZCode Built-in stale revision=52 source=CDN` line.

Decision: no workspace pin needed; the default is GLM-5.4 at `max`.

## S2 — GLM quota API authentication

BLOCKED: `SK/sk.json` is not on disk (it is open unsaved in the editor, and absent in the
container too). Without a key the endpoint answers `code 1001` (raw header) and `401`
(Bearer). To be completed once the file is saved.

## S3 — Concurrent ZCode sessions sharing db.sqlite

- Three concurrent headless runs in separate cwd: all `exit=0`; no `database is locked` /
  `SQLITE_BUSY` in stderr or in the day's ZCode log (count 0).
- `ZCODE_SESSION_DB_PATH=/tmp/tlmc-s3-db/db.sqlite` works: the session row landed in the
  per-task DB (`sess_5b54...`, directory `/tmp/tlmc-s3-db`).

Decision: `prover.session_db_per_task = false` (override path stays implemented as fallback).

## S4 — agy Carbon max effort, JSON output, reviewer isolation

- `--model gemini-4-carbon-high --effort max` is **rejected**: `conflicts with --effort=max`.
  `--model gemini-4-carbon --effort max` is rejected too: `no "max" effort (available: low,
  medium, high)`. Carbon's top tier is therefore **High**; `--effort` must be omitted when
  the tier is part of the model id.
- `agy -p ... --model gemini-4-carbon-high --output-format json --json-schema <schema>
  --print-timeout 10m --dangerously-skip-permissions`: exit 0, JSON with `conversation_id`,
  `status: "SUCCESS"`, `response` (a JSON **string**), and `structured_output` (an
  already-parsed **object**, preferred), `json_schema`, `usage`.
- Brain path is `/root/.gemini/antigravity-cli/brain/<conv>/` (not `antigravity/brain`);
  the transcript model field reads `gemini-4-carbon-high`. The `thinking` field was empty
  for this trivial prompt.
- Global config has skills (`lean-proof`, `lean4`, `lean-mwe`, ...) and an Orca hook, no
  `knowledge/` dir and no global `GEMINI.md`/`AGENTS.md`. The skills could bias the reviewer.
- `agy usage --json` prints groups/buckets (fixture saved). At the time of the spike Gemini
  weekly remaining was 19% and 5h 96%.

Decision: `reviewer.model = "gemini-4-carbon-high"`, `reviewer.effort = null` (flag omitted),
`reviewer.isolated_project = true`. Fixtures: `tests/fixtures/agy_print_result.json`,
`tests/fixtures/agy_usage.json`.

> Plan impact: Plan 2 (`AgyRunner`) must not pass `--effort` together with a tier model,
> and should read `structured_output` first.

## S5 — Lean toolchain / Mathlib pin and template reuse
## Decisions summary

| Key | Value |
|---|---|
| `prover.model` | |
| `prover.reasoning_level` | |
| `prover.session_db_per_task` | |
| `quota.glm_auth_header` | |
| `reviewer.model` | |
| `reviewer.effort` | |
| `reviewer.isolated_project` | |
| `lean.toolchain` | |
| `lean.mathlib_tag` | |
