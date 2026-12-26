# Threat Model & Safety Boundaries

[中文版](./threat-model.zh-CN.md)

`tlmc` orchestrates autonomous AI agents that read untrusted upstream text, write Lean 4 and LaTeX
code, and execute build tools. Run it with container isolation and least privilege.

---

## 1. Threat Surfaces & Mitigations

| Surface | Risk | Built-in Mitigation | Operator Recommendation |
|---|---|---|---|
| **Upstream conjectures & PR metadata** | Prompt injection embedded in conjecture statements, `README.md`, or foreign PR titles/comments | Deterministic checks (`lake build`, `#print axioms`, forbidden token scan) cannot be bypassed by prompt text; `dry_run: true` and `submit.mode: "manual"` block unattended pushes | Always run inside Docker (not directly on your primary workstation) |
| **Agent shell & `scripts/verify` execution** | Prover-authored Lean build files or executable `submission/scripts/verify` run arbitrary local commands | Each managed account uses an isolated `0700` home sandbox; reviewer runs in a separate sandbox without secrets; `isolation` in `config.json` enables OS filesystem sandboxing (`bwrap` / `sandbox-exec`), env secret stripping, and a selective URL blocklist proxy | Restrict container network egress if running untrusted proofs; never mount host SSH keys or unrelated cloud credentials |
| **Repo & upstream leakage during triage/resolve** | Agent reads local `The-Last-Math-Competition-AutoSolver` files, `var/mirror`, or fetches upstream solutions/PRs from GitHub | Configurable `isolation` (`enabled`, `triage`, `resolve`, `filesystem`, `network`, `block_configured_repos`, `blocked_urls`, `extra_blocked_paths`) blocks project paths, pre-renders `problem/HISTORY.md`, and enforces URL/CLI blacklisting | Keep `isolation.enabled: true` and review `isolation.blocked_urls` when adding forks or custom mirrors |
| **Self-confirmation bias in review** | Reviewer rubber-stamps flawed proofs if it shares prover memory or model family | Reviewer sandbox strips prover transcripts, `result.json`, and `tlmc ctx`; `review.independence: "distinct_provider"` enforces a different provider (or `"distinct_model"` for shared aggregators) | Keep `review.mode: "layered_with_prior"` or `"layered_fresh"` (avoid `"gemini_only"`) and `review.independence: "distinct_provider"` |
| **Credential exposure** | Leakage of DB URLs, GitHub PATs, or OAuth refresh tokens via git, logs, or Docker layers | `SecretStr` masking, `SK/*` and `config.json` in `.gitignore` & `.dockerignore`, AES-256-GCM DB encryption, `0600` secret files, CI Gitleaks scanning | Bind PostgreSQL/Redis to `127.0.0.1` or internal Docker networks only; rotate any token suspected of exposure |
| **Upstream PR spam** | Misconfigured automation flooding the upstream competition repository | `dry_run: true` default, `submit.mode: "manual"` default, `submit.recheck_upstream: true`, `submit.max_prs_per_hour` rate limit, explicit AI-authorship disclosure in `templates/pr_body.md` | Keep `submit.mode: "manual"` and inspect `report.pdf` + `Main.lean` before running `tlmc submit <task_id>` |

---

## 2. Container & Network Hardening Checklist

1. Never expose PostgreSQL (`5432`) or Redis (`6379`) to `0.0.0.0` on a public host.
2. Keep `SK/sk.json` at mode `0600` (verified by `tlmc doctor`).
3. Prefer environment variables (`TLMC_PG_URL`, `TLMC_REDIS_URL`, `TLMC_GITHUB_TOKEN`) injected by your orchestrator over persistent plaintext files when possible.
4. Do not enable `var/autostart` until `tlmc doctor` passes and you have reviewed `config.json` (`dry_run`, `max_parallel`, `submit.mode`).

## 3. Redis Control Channel & PR Rework Boundaries

- **No solver HTTP port:** All Dashboard reads and writes go over Redis Streams (`tlmc:ctl:req` / `tlmc:ctl:rep:*`)
  authenticated by HMAC-SHA256 (`control_hmac_key`), clock-skew checks (±60 s), and single-use nonces.
- **At-most-once writes:** `tlmc run control` acknowledges stream entries before executing write actions; pending entries
  left by a crash return `503 interrupted` and are never replayed.
- **Protected config keys:** `isolation.*`, `upstream_repo`, `lean.*`, `accounts.refresh_*`,
  `accounts.rate_limit_*`, and `control.*` require explicit `confirm: true` and a non-empty `reason`;
  `SK/sk.json` and raw encrypted credential envelopes are never exposed or returned through the control channel
  (Web/RPC `routing.export` always redacts secrets).
- **PR feedback ingestion:** Untrusted upstream PR comments and CI logs are summarized by `pr-rework` into
  `problem/REWORK.md`; deterministic Lean/axiom checks and isolated reviewer sandboxes remain enforced before any
  resubmission.
