# Threat Model & Safety Boundaries

`tlmc` orchestrates autonomous AI agents that read untrusted upstream text, write Lean 4 and LaTeX
code, and execute build tools. Run it with container isolation and least privilege.

---

## 1. Threat Surfaces & Mitigations

| Surface | Risk | Built-in Mitigation | Operator Recommendation |
|---|---|---|---|
| **Upstream conjectures & PR metadata** | Prompt injection embedded in conjecture statements, `README.md`, or foreign PR titles/comments | Deterministic checks (`lake build`, `#print axioms`, forbidden token scan) cannot be bypassed by prompt text; `dry_run: true` and `submit.mode: "manual"` block unattended pushes | Always run inside Docker (not directly on your primary workstation) |
| **Agent shell & `scripts/verify` execution** | Prover-authored Lean build files or executable `submission/scripts/verify` run arbitrary local commands | Each managed account uses an isolated `0700` home sandbox; reviewer runs in a separate sandbox without secrets | Restrict container network egress if running untrusted proofs; never mount host SSH keys or unrelated cloud credentials |
| **Self-confirmation bias in review** | Reviewer rubber-stamps flawed proofs if it shares prover memory or model family | Reviewer sandbox strips prover transcripts, `result.json`, and `tlmc ctx`; `review.require_distinct_provider: true` enforces a different provider | Keep `review.mode: "layered_with_prior"` or `"layered_fresh"` (avoid `"gemini_only"`) |
| **Credential exposure** | Leakage of DB URLs, GitHub PATs, or OAuth refresh tokens via git, logs, or Docker layers | `SecretStr` masking, `SK/*` and `config.json` in `.gitignore` & `.dockerignore`, AES-256-GCM DB encryption, `0600` secret files, CI Gitleaks scanning | Bind PostgreSQL/Redis to `127.0.0.1` or internal Docker networks only; rotate any token suspected of exposure |
| **Upstream PR spam** | Misconfigured automation flooding the upstream competition repository | `dry_run: true` default, `submit.mode: "manual"` default, `submit.recheck_upstream: true`, `submit.max_prs_per_hour` rate limit, explicit AI-authorship disclosure in `templates/pr_body.md` | Keep `submit.mode: "manual"` and inspect `report.pdf` + `Main.lean` before running `tlmc submit <task_id>` |

---

## 2. Container & Network Hardening Checklist

1. Never expose PostgreSQL (`5432`) or Redis (`6379`) to `0.0.0.0` on a public host.
2. Keep `SK/sk.json` at mode `0600` (verified by `tlmc doctor`).
3. Prefer environment variables (`TLMC_PG_URL`, `TLMC_REDIS_URL`, `TLMC_GITHUB_TOKEN`) injected by your orchestrator over persistent plaintext files when possible.
4. Do not enable `var/autostart` until `tlmc doctor` passes and you have reviewed `config.json` (`dry_run`, `max_parallel`, `submit.mode`).
