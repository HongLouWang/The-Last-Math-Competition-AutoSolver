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

- `GET https://api.z.ai/api/monitor/usage/quota/limit` with `SK/sk.json:ZAI_API_KEY` works with
  **both** `Authorization: <key>` and `Authorization: Bearer <key>` (HTTP 200, `success: true`).
  No web OAuth token is needed.
- `data.level = "pro"`; `data.limits[]` has two entries of type **`CREDIT_LIMIT`** (not
  `TOKENS_LIMIT`): `unit=3, number=5` is the 5-hour window and `unit=6, number=1` is weekly.
  Fields: `usage` (total credits), `currentValue` (used), `remaining`, `percentage` (USED %,
  rounded), `nextResetTime` (epoch ms).
- At probe time: 5h used 36/12000 (remaining 99.7%); weekly used 40474/60000 (remaining 32.5%).
- Sanitized response saved as `tests/fixtures/glm_quota.json` (no identifiers in it).

Decision: `quota.glm_auth_header = "raw"`; secret key name `ZAI_API_KEY` (Plan 1 maps it to
`Secrets.zai_oauth_token`; the field name is historical). Parser accepts `TOKENS_LIMIT` and
`CREDIT_LIMIT` and prefers `remaining/usage` over the rounded `percentage`.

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

- Newest Mathlib release tag: `v4.37.1` (then 4.37.0, 4.36.0). Toolchain `leanprover/lean4:v4.37.1`.
- Template (`lake update && lake exe cache get && lake build`): cache restored 9211 oleans,
  build completed in ~71 s; `.lake` is 7.6 GB.
- Reuse (`cp -al template/.lake/packages proj/.lake/packages`, new `Main.lean` with
  `import Mathlib` + a `norm_num` theorem): build completed in ~70 s wall (most of it is
  loading Mathlib oleans, ~5 s CPU). Hard links share the 7.6 GB (`du` counts it once per
  tree; extra disk per run is small). `cp -al` needs the same filesystem: `var/` holds both
  the template and the runs.
- Lean warns that Mathlib "is designed for use with the module system"; harmless, but the
  checker must not treat warnings as failures except `sorry`/errors.

Decision: `lean.toolchain = "leanprover/lean4:v4.37.1"`, `lean.mathlib_tag = "v4.37.1"`.
Per-check budget: assume ~70 s fixed overhead per `lake build` (relevant for
`lean.build_semaphore`).
## Decisions summary

| Key | Value |
|---|---|
| `prover.model` | `GLM-5.4` |
| `prover.reasoning_level` | `max` |
| `prover.session_db_per_task` | `false` |
| `quota.glm_auth_header` | `raw` (bearer also works) |
| `reviewer.model` | `gemini-4-carbon-high` |
| `reviewer.effort` | `null` (flag omitted) |
| `reviewer.isolated_project` | `true` |
| `lean.toolchain` | `leanprover/lean4:v4.37.1` |
| `lean.mathlib_tag` | `v4.37.1` |

## Triage reasoning level

Tried `.zcode/config.json` with `"model": {"default": "account:zai-individual-coding-plan/GLM-5.4$low"}` in a scratch
workspace. The stored user message still had `modelSelection.options.reasoningLevel = "max"`, so the key is ignored.
Decision: no `templates/zcode.triage.json`; `triage.reasoning_level` is `"max"` so the runner guard matches reality.
