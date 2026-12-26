# Decoupling CodingAgent from Account & Native Thinking Effort — Design Spec

[中文版](./2026-12-26-decouple-coding-agent-and-account-design.zh-CN.md)

> **Superseded:** This interim specification has been superseded by
> [2026-12-26-unified-ai-routing-and-account-design.md](./2026-12-26-unified-ai-routing-and-account-design.md)
> (which moved `agent_profiles` and role routes from `config.json` into PostgreSQL and separated `tlmc.providers` and `tlmc.github_accounts`).

- **Date:** 2026-12-26
- **Status:** Superseded (historical reference)
- **Scope:** Full-stack across `The-Last-Math-Competition-AutoSolver`, `The-Last-Math-Competition-AutoSolver-Dashboard-Server`, `The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend`, and `The-Last-Math-Competition-AutoSolver-Terminal`.

---

## 1. Goals & Invariants

1. **Decouple `CodingAgent` (CLI harness) from `Account` (upstream provider credentials):**
   - **6 CodingAgents:** `zcode`, `opencode`, `mcode`, `agy`, `claudecode`, `codex`.
   - **9 AccountProviders:**
     - **Proprietary subscription-only (strict 1:1 lock):**
       - `agy` -> `agy` CLI only (Google OAuth `agy login --no-browser`).
       - `claude_sub` -> `claudecode` CLI only (`claude auth login` OAuth or `claude setup-token` `CLAUDE_CODE_OAUTH_TOKEN`; `ANTHROPIC_API_KEY` and third-party gateways are strictly forbidden and stripped from subprocess env).
       - `codex_sub` -> `codex` CLI only (`codex login --device-auth` ChatGPT OAuth; `OPENAI_API_KEY` / `--with-api-key` are strictly forbidden and stripped from subprocess env).
     - **Official plan providers (credential-aware cross-CLI sharing):**
       - `zai` (Z.ai / BigModel GLM): OAuth-only (`zcode login`) works with `zcode`; API-key-backed (`api_key` + `region: global|cn` or `base_url`) is sharable across `zcode`, `opencode`, `mcode`.
       - `minimax` (MiniMax): OAuth-only (`mcode login`) works with `mcode`; API-key-backed (`api_key` + `region: global|cn` or `base_url`) is sharable across `mcode`, `zcode`, `opencode`.
     - **Open protocol API providers (100% sharable across `zcode`, `opencode`, `mcode`):**
       - `openai_compat` (`base_url`, `api_key`, `wire_api: chat_completions|responses`, optional `models` allowlist).
       - `anthropic_compat` (`base_url`, `api_key`, optional `models` allowlist).
       - `gemini_api` (`api_key`, optional `base_url`, optional `models` allowlist).
     - **Git hosting:** `github` (`sync`, `submit`).
2. **Named `agent_profiles` in `config.json`:**
   - Multiple roles (`triage`, `prover`, `reviewer`) and fallback entries may reference different profiles using the **same** `CodingAgent` with different `model`, `account_provider`, `thinking_effort`, and optional `accounts` allowlist.
   - Backward compatibility: legacy inline `cli`, `model`, `reasoning_level`, `effort` fields on roles remain accepted and auto-resolved into `ResolvedAgentSpec`.
3. **Unified `thinking_effort` with strict per-CLI native enums & disable guard:**
   - `agy`: `none | low | medium | high | xhigh | max`
   - `claudecode`: `low | medium | high | xhigh | max`
   - `codex`: `none | minimal | low | medium | high | xhigh`
   - `zcode`: `none | minimal | low | medium | high | xhigh | max | ultra_high`
   - `mcode`: `off | minimal | low | medium | high | xhigh | max`
   - `opencode`: `none | minimal | low | medium | high | xhigh | max`
   - `disable_thinking_effort: bool` explicitly locks `thinking_effort` to `null` (and `agy` models ending in `-(none|low|medium|high|xhigh|max)` are automatically rejected if `thinking_effort` is non-null, and locked in Web UI / TUI).
4. **Zero-race per-invocation `0600` overlays & zero secret leakage:**
   - Persistent sandboxes are isolated per `(provider, account_id, coding_agent)` (with transparent reuse of legacy single-level `var/accounts/<legacy>/<id>/home/` paths for existing sessions).
   - Per-run model, `thinking_effort`, and open API credentials are materialized into ephemeral `0600` files in `log_dir` (`ZCODE_PERSONAL_PROVIDER_CONFIG_FILE`, `mcode --config`, `opencode` `XDG_CONFIG_HOME`) and unlinked in `finally:` before archiving, never passed in `argv`.
5. **Reviewer independence (`review.require_distinct_provider`):**
   - Evaluates against the underlying **AccountProvider** (`account.provider`), allowing Prover and Reviewer to share an open CodingAgent CLI (e.g., `zcode` or `opencode`) when backed by distinct model providers.
6. **Smooth Alembic `0005` migration & legacy AES-GCM AAD compatibility:**
   - Widens `provider` columns to `VARCHAR(32)` and `model` columns to `VARCHAR(128)`.
   - Adds `agent_profile`, `coding_agent`, `thinking_effort`, `account_provider`, `model` audit columns on `tasks`, `rounds`, and `agent_runs`.
   - Migrates legacy `accounts.provider` (`zcode->zai`, `mcode->minimax`, `codex->codex_sub`, `claudecode->claude_sub`), disables legacy `codex`/`claudecode` `apikey` rows, and adds legacy-provider AAD fallback to `MasterKeyRing.decrypt_json`.
