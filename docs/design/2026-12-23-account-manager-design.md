# TLMC AutoSolver — Multi-Account & Quota Manager Design Spec

[中文版](./2026-12-23-account-manager-design.zh-CN.md)

> **Superseded:** This specification has been superseded by
> [2026-12-26-unified-ai-routing-and-account-design.md](./2026-12-26-unified-ai-routing-and-account-design.md)
> (4-layer PostgreSQL AI routing, 6-rate model pricing, soft session affinity, and dedicated `tlmc.github_accounts`).

- **Date:** 2026-12-23
- **Status:** Superseded (historical reference)
- **Depends on:** `docs/design/2026-12-22-tlmc-autosolver-design.md`
- **Scope:** An in-process + background-supervised **Account Manager** subsystem inside `tlmc`
  that manages multi-account credentials, OAuth / refresh-token lifecycles, isolated per-account
  CLI runtime sandboxes, and multi-dimensional quota / concurrency / rate-limit governance across
  **ZCode (GLM / Z.ai)**, **Antigravity (`agy` / Gemini)**, **Codex (OpenAI ChatGPT & API Key)**,
  and **GitHub (`gh` / `git`)**, including full pipeline integration of `CodexRunner` and context
  archiving.

---

## 1. Goals and non-goals

### Goals

1. **First-class multi-account management across four providers:** ZCode (`zcode`), Antigravity
   (`agy`), Codex (`codex`), and GitHub (`github`), behind a uniform `ProviderAdapter` interface
   extensible to future CLIs (e.g. Claude Code).
2. **Full pipeline flexibility with `CodexRunner`:** Add `CodexRunner` and Codex transcript/rollout
   archiving into `agent_steps` so `triage`, `prover`, and `reviewer` can each configure any of
   `zcode`, `agy`, or `codex` as primary CLI plus an ordered fallback chain, while enforcing
   configurable Prover/Reviewer provider independence (`review.require_distinct_provider = true`
   by default).
3. **GitHub read/write separation:** Pool multiple GitHub tokens for high-frequency read-only
   operations (`sync`, `pr-tracker`) while binding PR creation and branch pushes (`submit`) to
   designated submission accounts (`github_id` + `fork_repo`).
4. **Encrypted storage + persistent `0700` runtime sandboxes:** Store account metadata and
   AES-256-GCM encrypted credentials in PostgreSQL (`tlmc.accounts`), materialize per-account
   `0700` runtime home directories under `var/accounts/<provider>/<account_id>/home/`, and
   bidirectionally sync rotated `refresh_token` / `access_token` values back to PostgreSQL under a
   per-account Redis lock.
5. **Proactive token refresh & health daemon:** Run a lightweight `tlmc run account-manager`
   service under `supervisord` to refresh expiring OAuth tokens ahead of expiry (keeping idle
   fallback accounts warm), pre-warm per-account quota snapshots, clear expired cooldowns, and
   isolate revoked accounts (`needs_reauth`) without disrupting healthy accounts.
6. **Multi-dimensional quota & concurrency governance:**
   - Remote window floors (`5h` and `weekly`, or GitHub `1h` API core/GraphQL) with per-account
     reserve overrides (to protect human daily usage) layered over per-role and global defaults;
   - Per-account `max_concurrent` enforced via atomic Redis Lua leases tied to worker heartbeats;
   - Per-account exponential backoff cooldown on `429` / `1302` / `1313` (replacing global
     concurrency halving so one rate-limited account never throttles healthy accounts);
   - Local daily/weekly token and daily request hard caps (supporting API-key / pay-as-you-go
     accounts and strict local budgets);
   - Account-level role allowlists (`triage`, `prover`, `reviewer`, `sync`, `submit`).
7. **Three selectable load-balancing policies:** Implement all three selection policies —
   `earliest_reset_balanced` (default), `most_headroom`, and `priority_drain` — configurable
   globally and per role.
8. **Strict Prover session affinity:** Dynamically assign a healthy account at Round 1 of
   `PROVING`, then pin that `Task` to the chosen account for all subsequent `--resume` rounds and
   crash/quota resumptions (`PAUSED_QUOTA` waits on the pinned account's reset while `Scheduler`
   continues dispatching other tasks on remaining healthy accounts).
9. **Turnkey onboarding & zero-breakage legacy fallback:** Support interactive headless sandbox
   login (`tlmc account login`), one-command import of existing container logins
   (`tlmc account import-ambient`), encrypted cross-machine bundle export/import
   (`tlmc account export-bundle` / `import-bundle`), and automatic fallback to the v1
   single-account behavior whenever `tlmc.accounts` is empty.

### Non-goals

- No web UI or external RPC broker process (all cross-process coordination stays strictly in
  PostgreSQL + Redis, matching `tlmc` v1).
- No automatic mid-task cross-account migration of an active multi-round `PROVING` session
  (operator-initiated rebinding via `tlmc task rebind-account` is provided solely for permanent
  account revocation).
- Never call `POST /api/v1/coding-plan/reset/status` on Z.ai (consumes paid reset quota).

---

## 2. Decisions log

| Topic | Decision |
|---|---|
| Subsystem placement | Built into `tlmc` (`src/tlmc/accounts/`) + `supervisord` service `tlmc run account-manager`. |
| Initial providers | `zcode` (GLM / Z.ai), `agy` (Antigravity / Gemini), `codex` (OpenAI ChatGPT OAuth & API Key), `github` (PAT / OAuth token). |
| Pipeline role routing | `triage`, `prover`, `reviewer` accept `zcode` \| `agy` \| `codex` + ordered `fallbacks`; `CodexRunner` + Codex archiver added. GitHub splits `"sync"` (read pool) and `"submit"` (fork + PR identity). |
| Reviewer independence | `review.require_distinct_provider = true` (default): a task's reviewer cannot use the same provider as `task.prover_provider`; configurable in `config.json`. |
| Prover session affinity | **Strict sticky session:** Round 1 picks dynamically; Rounds 2..N and resumptions stay pinned to `task.prover_account_id` via `--resume`. Stateless stages (`triage`, `reviewer`, `sync`) lease dynamically on every run. |
| Credential storage & isolation | PostgreSQL stores metadata + AES-256-GCM encrypted credentials (`SK/sk.json:account_master_key` or `TLMC_ACCOUNT_MASTER_KEY`); runtime materializes persistent `0700` sandboxes at `var/accounts/<provider>/<account_id>/home/` with post-run sync-back on token rotation. |
| Quota & limit dimensions | Remote `5h`/`weekly` floors (account > role > global) + per-account `max_concurrent` + per-account `429`/`1302`/`1313` exponential cooldown + local daily/weekly token & daily request caps + per-account role allowlist. |
| Selection policies | All three implemented and selectable: `earliest_reset_balanced` (default), `most_headroom`, `priority_drain`. |
| Onboarding & compatibility | `tlmc account login`, `import-ambient`, `export-bundle` / `import-bundle`; empty `tlmc.accounts` table transparently falls back to v1 single-account mode. |

---

## 3. Architecture

```mermaid
flowchart LR
  subgraph Container["Container (supervisord)"]
    AM["account-manager\n(proactive refresh + quota warm)"]
    S[scheduler] -->|spawn detached| W[worker processes]
    R[resumer]
    P[pr-tracker]
    A[archiver]
  end

  subgraph Pool["tlmc.accounts (in-process library)"]
    SEL["AccountPool\n(6-layer filter + 3 policies + Lua lease)"]
    SBX["SandboxManager\n(AES-256-GCM <-> 0700 home)"]
    ADP["Adapters: zcode | agy | codex | github"]
  end

  S & R & W & P --> SEL
  AM --> ADP & SBX
  W --> SBX
  SBX -->|ZCODE_DATA_BASE_DIR / ZCODE_HOME| ZC["zcode CLI (per-account home)"]
  SBX -->|HOME + --no-server| AG["agy CLI (per-account home)"]
  SBX -->|CODEX_HOME| CX["codex exec (per-account home)"]
  SEL -->|in-memory GH_TOKEN| GH["GhClient / GitMirror"]
  AM & SEL & SBX & A --> PG[(PostgreSQL schema tlmc)]
  AM & SEL & SBX --> RD[(Redis tlmc:*)]
```

### Process responsibilities

| Process | Entry point | Account Manager interaction |
|---|---|---|
| `account-manager` | `tlmc run account-manager` | Singleton (`tlmc:lock:account_manager`). Every `accounts.refresh_interval_seconds` (default 300 s): refreshes tokens expiring within `refresh_lead_seconds` (900 s), probes remote quotas into `quota_snapshots` and Redis cache, clears expired `cooldown_until`, marks permanently rejected credentials `needs_reauth`. |
| `scheduler` | `tlmc run scheduler` | Checks `AccountPool.has_available(role="prover")` / `has_available(role="triage")`; computes effective dispatch capacity bounded by `settings.max_parallel` and available prover account slots; runs `sync` using a `"sync"`-role GitHub account lease. |
| `worker` | `tlmc worker <task_id>` | Acquires/renews account leases during `PROVING` (sticky after Round 1), `REVIEWING` (dynamic, distinct provider), and `READY_TO_SUBMIT` (`"submit"` GitHub account); materializes sandbox before CLI spawn; syncs rotated credentials and records `account_id` + token usage on `AgentRun` after CLI exit. |
| `resumer` | `tlmc run resumer` | For `PAUSED_QUOTA` tasks: checks the pinned `prover_account_id` when `resume_stage == PROVING`, or any eligible distinct-provider reviewer account when `resume_stage == REVIEWING`. |
| `pr-tracker` | `tlmc run pr-tracker` | Leases the lowest-pressure `"sync"` GitHub account per poll cycle to query upstream PR states. |
| `archiver` | `tlmc run archiver` | Resolves `AgentRun.account_id` sandbox paths (`zcode`, `agy`, or `codex`) so transcripts, SQLite messages, and rollouts inside `var/accounts/<provider>/<account_id>/home/` are archived and indexed identically to v1. |

---

## 4. Data model and encryption

### 4.1 PostgreSQL schema changes (Alembic revision `0002_account_manager.py`)

All tables live in schema `tlmc`. Because `0001_initial.py` calls `Base.metadata.create_all()`,
`0002_account_manager.py` uses SQLAlchemy ` inspect(bind)` guards (`has_table` / existing column
names) before each `op.create_table` and `op.add_column` so `alembic upgrade head` succeeds on both
existing `0001` production databases and fresh test databases.

#### New table: `tlmc.accounts`

| Column | Type | Nullable | Default | Meaning |
|---|---|---|---|---|
| `id` | `UUID` | PK | `uuid4` | Stable internal account identifier (also names the sandbox directory). |
| `name` | `String(64)` | No, Unique | — | Operator-friendly slug (`glm-pro-1`, `gemini-main`, `codex-plus-2`, `gh-main`). |
| `provider` | `String(16)` | No, Indexed | — | `"zcode"` \| `"agy"` \| `"codex"` \| `"github"`. |
| `subject` | `String(128)` | Yes | `None` | Discovered identity: email, OpenAI `account_id`, Z.ai user id, or GitHub login. |
| `roles` | `JsonB` | No | `[]` | Allowed roles subset of `["triage", "prover", "reviewer", "sync", "submit"]`. |
| `priority` | `Integer` | No | `100` | Lower number = higher priority (primary ordering for `priority_drain`, tie-breaker for other policies). |
| `status` | `String(24)` | No, Indexed | `"active"` | `"active"` \| `"cooldown"` \| `"needs_reauth"` \| `"disabled"`. |
| `status_reason` | `Text` | Yes | `None` | Human-readable reason for last status transition or error. |
| `cooldown_until` | `DateTime(tz)` | Yes | `None` | Account is skipped until this UTC timestamp. |
| `consecutive_rate_limits` | `Integer` | No | `0` | Exponent counter for per-account rate-limit backoff; reset to `0` on a clean run. |
| `max_concurrent` | `Integer` | No | `2` | Maximum simultaneous active leases on this account (`github` defaults to `8`). |
| `weekly_min` | `Float` | Yes | `None` | Optional per-account weekly reserve floor ∈ `[0, 1]` (overrides role & global floors). |
| `five_hour_min` | `Float` | Yes | `None` | Optional per-account 5-hour (or GitHub 1h) reserve floor ∈ `[0, 1]`. |
| `daily_token_limit` | `BigInteger` | Yes | `None` | Optional UTC-day `input_tokens + output_tokens` cap. |
| `weekly_token_limit` | `BigInteger` | Yes | `None` | Optional ISO-week `input_tokens + output_tokens` cap. |
| `daily_request_limit` | `Integer` | Yes | `None` | Optional UTC-day CLI invocation / API batch count cap. |
| `encrypted_credentials` | `Text` | No | — | AES-256-GCM envelope `v1:<key_id>:<nonce_b64>:<ciphertext_b64>`. |
| `credentials_sha256` | `String(64)` | No | — | SHA-256 of canonical plaintext JSON (detects no-op vs rotated credentials). |
| `credentials_version` | `Integer` | No | `1` | Monotonically incremented on every credential update. |
| `token_expires_at` | `DateTime(tz)` | Yes | `None` | Access-token or PAT expiration timestamp (drives proactive refresh). |
| `last_refreshed_at` | `DateTime(tz)` | Yes | `None` | Last successful token refresh or validation timestamp. |
| `last_quota_at` | `DateTime(tz)` | Yes | `None` | Last successful remote quota probe timestamp. |
| `last_used_at` | `DateTime(tz)` | Yes | `None` | Last lease acquisition timestamp. |
| `metadata_json` | `JsonB` | No | `{}` | Non-secret provider metadata (e.g. `{"github_id": "your-github-id", "fork_repo": "your-github-id/The-Last-Math-Competition"}`, `{"auth_mode": "chatgpt"}`, `{"has_zai_api_key": true}`). |
| `created_at` | `DateTime(tz)` | No | `now()` | Row creation timestamp. |
| `updated_at` | `DateTime(tz)` | No | `now()` | Auto-updated timestamp. |

#### Columns added to existing tables

| Table | New column(s) | Purpose |
|---|---|---|
| `tasks` | `prover_account_id UUID NULL REFERENCES tlmc.accounts(id)`, `prover_provider VARCHAR(16) NULL`, `prover_model VARCHAR(64) NULL`, `prover_session_id VARCHAR(64) NULL` | Stores the sticky Prover account, provider, model, and CLI session/thread ID. `zcode_session_id` is kept synchronized when `prover_provider == "zcode"` for backward compatibility. |
| `rounds` | `reviewer_account_id UUID NULL REFERENCES tlmc.accounts(id)`, `reviewer_provider VARCHAR(16) NULL`, `reviewer_model VARCHAR(64) NULL`, `reviewer_session_id VARCHAR(64) NULL` | Records which reviewer account/provider/model audited each round (`gemini_conversation_id` remains populated when `reviewer_provider == "agy"`). |
| `agent_runs` | `account_id UUID NULL REFERENCES tlmc.accounts(id)` (indexed) | Links every run to its account for local token/request ledger queries and per-account sandbox archiving. |
| `quota_snapshots` | `account_id UUID NULL REFERENCES tlmc.accounts(id)` (indexed) | Per-account historical quota time series (`window` accepts `"5h"`, `"weekly"`, `"1h_core"`, `"1h_graphql"`). |
| `submissions` | `account_id UUID NULL REFERENCES tlmc.accounts(id)` | Records which `"submit"` GitHub account pushed the branch and opened the PR. |

### 4.2 Credential encryption (`src/tlmc/accounts/crypto.py`)

- **Dependency:** Add `cryptography>=43.0` to `pyproject.toml` and pin in `requirements.txt`.
- **Master key resolution:**
  1. Environment variable `TLMC_ACCOUNT_MASTER_KEY` (URL-safe base64 32-byte key, or `kid:b64key`);
  2. `SK/sk.json` key `"account_master_key"` (active key) plus optional `"account_master_keys": {"k1": "...", "k2": "..."}` keyring for zero-downtime key rotation.
  3. On `tlmc account login` / `import-*`, if neither is configured and `SK/sk.json` exists, generate 32 bytes from `os.urandom(32)`, write `"account_master_key"` atomically (`0600`) to `SK/sk.json`, and log the key ID (`default`).
- **Envelope format:** `v1:<key_id>:<nonce_b64>:<ciphertext_b64>`
  - Cipher: `AESGCM(key_bytes)` with a fresh 12-byte `os.urandom(12)` nonce on every write.
  - Associated Authenticated Data (AAD): `f"{account_id}:{provider}".encode("utf-8")`, preventing cross-row or cross-provider ciphertext substitution.
- **Cross-machine encrypted bundle (`tlmc-acct-bundle-v1`):**
  - JSON wrapper `{"format": "tlmc-acct-bundle-v1", "kdf": "pbkdf2-sha256", "iterations": 600000, "salt": "<b64>", "nonce": "<b64>", "ciphertext": "<b64>"}` encrypted with a user-supplied passphrase (via `--passphrase-stdin` or interactive hidden prompt, falling back to `account_master_key` when `--use-master-key` is specified).

---

## 5. Persistent isolated sandboxes and bidirectional sync

### 5.1 Directory layout

Each Coding Agent account owns a persistent `0700` sandbox root under `var/accounts/`:

```
var/accounts/<provider>/<account_id>/
  sandbox_meta.json                      # 0600: {"credentials_version": 4, "files_sha256": {...}}
  home/                                  # 0700
    # provider == "zcode"
    .zcode/
      v2/
        credentials.json                 # 0600
        provider_config.json             # 0600
      cli/
        config.json                      # 0600
        db/db.sqlite                     # per-account ZCode session DB (supports --resume)
        log/                             # per-account zcode-YYYY-MM-DD.jsonl
        rollout/                         # per-account model-io-sess_*.jsonl
      skills -> /root/.zcode/skills      # read-only symlink if ambient skills dir exists (prover/triage)

    # provider == "agy"
    .gemini/
      antigravity-cli/
        antigravity-oauth-token-unified  # 0600
        settings.json                    # 0600
        brain/                           # per-account conversation transcripts
        conversations/                   # per-account conversation DBs

    # provider == "codex"
    .codex/
      auth.json                          # 0600
      config.toml                        # 0600 (minimal trusted/headless defaults)
      sessions/                          # per-account Codex session rollouts (supports exec resume)
      log/
```

`github` accounts have **no** sandbox files on disk; tokens are decrypted in memory only for the
duration of a `GhClient` or `GitMirror` call.

### 5.2 Bidirectional sync protocol (`SandboxManager`)

To handle OAuth **Refresh Token Rotation** safely when `account-manager` background refresh and
long-running CLI workers operate concurrently:

1. **Pre-run materialization (`prepare_sandbox(account_id)`):**
   - Acquire Redis lock `tlmc:lock:acct-cred:<account_id>` (TTL 30 s, retry with 50 ms jitter up to
     10 s).
   - Read `Account` row from PostgreSQL. Compare `account.credentials_version` against
     `sandbox_meta.json.credentials_version` (and verify file existence).
   - If the sandbox is missing or behind `account.credentials_version`:
     - First check if an existing sandbox credential file has a *different* SHA-256 than
       `sandbox_meta.json.files_sha256` (meaning a crashed worker rotated the token on disk before
       syncing back). If so, parse & validate the newer disk token and merge/promote it; otherwise
       decrypt `account.encrypted_credentials` and write files atomically (`tempfile` + `os.chmod(0o600)` + `os.replace`), then update `sandbox_meta.json`.
   - Release `tlmc:lock:acct-cred:<account_id>`.
2. **Post-run sync-back (`sync_from_sandbox(account_id)`):**
   - Immediately after any CLI invocation (`zcode`, `agy`, `codex`) exits, compute SHA-256 of the
     watched credential file(s) in `home/`.
   - If unchanged from `sandbox_meta.json.files_sha256`, return immediately (zero DB write).
   - If changed: acquire `tlmc:lock:acct-cred:<account_id>`, parse the updated credential files via
     the provider adapter, re-encrypt with a fresh AES-GCM nonce, increment `credentials_version`,
     update `token_expires_at` / `credentials_sha256` in PostgreSQL, update `sandbox_meta.json`,
     and release the lock.

---

## 6. Provider adapters and `CodexRunner`

```python
class ProviderAdapter(Protocol):
    provider: ProviderId  # "zcode" | "agy" | "codex" | "github"

    def materialize(self, sandbox_home: Path, creds: dict) -> dict[str, str]: ...
    def extract_from_sandbox(self, sandbox_home: Path, prior_creds: dict) -> dict | None: ...
    def refresh_if_needed(self, account: Account, sandbox_home: Path, creds: dict, force: bool = False) -> RefreshOutcome: ...
    def probe_quota(self, account: Account, sandbox_home: Path, creds: dict) -> list[QuotaReading]: ...
    def build_env(self, sandbox_home: Path, creds: dict, base_env: dict[str, str]) -> dict[str, str]: ...
```

### 6.1 ZCode (`zcode` / GLM Coding Plan)

- **Plaintext credential schema:**
  ```json
  {
    "credentials_json": { "...": "encrypted entries from .zcode/v2/credentials.json" },
    "provider_config_json": { "...": "from .zcode/v2/provider_config.json" },
    "cli_config_json": { "...": "optional .zcode/cli/config.json" },
    "zai_api_key": "optional Z.ai API key / monitor token for quota API"
  }
  ```
- **Runtime environment:** `ZCODE_DATA_BASE_DIR=<sandbox>/home`, `ZCODE_HOME=<sandbox>/home/.zcode`,
  preserving `ZCODE_CREDENTIAL_SECRET_FILE` (default `/run/secrets/zcode_credential_secret` or host
  secret path) from the ambient environment so ZCode's cipher bridge can decrypt its entries.
- **Refresh & health validation:** Inspect JWT exp claim (if unencrypted metadata is present) and
  validate via `GET <glm_base_url>/api/monitor/usage/quota/limit` (when `zai_api_key` is present)
  or lightweight `zcode doctor --json` check. HTTP `401`/`403` transitions the account to
  `needs_reauth`. **Never** call `POST /api/v1/coding-plan/reset/status`.
- **Quota probe:** Calls `GET <glm_base_url>/api/monitor/usage/quota/limit` (`5h` `unit=3` and
  `weekly` `unit=6`, `CREDIT_LIMIT` / `TOKENS_LIMIT`), falling back to `latest_quota_block` over
  `<sandbox>/home/.zcode/cli/log/zcode-*.jsonl`. If an account has no `zai_api_key`, remote probe
  relies on its isolated ZCode failure logs plus local token/request limits.

### 6.2 Antigravity (`agy` / Gemini)

- **Plaintext credential schema:**
  ```json
  {
    "oauth_unified": {
      "token": {
        "access_token": "...",
        "token_type": "Bearer",
        "refresh_token": "...",
        "expiry": "2026-12-23T05:00:00Z"
      },
      "auth_method": "...",
      "unified": true,
      "id_token_email": "user@example.com"
    },
    "settings_json": {}
  }
  ```
- **Runtime environment & isolation:** `HOME=<sandbox>/home`. `AgyRunner.build_command` always
  passes `--no-server` when running under a managed account so `agy` runs an embedded server
  process instead of attaching to a shared daemon owned by another account. Role-specific flags:
  - When `req.role == "reviewer"`: attaches `--json-schema <review.schema.json>` and (if
    `isolated_project == true`) `--project tlmc-review`.
  - When `req.role in ("prover", "triage")`: omits `--json-schema` and `--project tlmc-review` so
    `agy` writes workspace files (`result.json`, Lean/LaTeX, or `triage.json`), and passes
    `--resume <req.resume_session>` when resuming a multi-round prover session.
- **Refresh & quota probe:** Because Google OAuth client credentials are compiled into `agy`,
  running `HOME=<sandbox>/home agy usage --json` both refreshes an expiring `access_token` in
  `antigravity-oauth-token-unified` and returns the `"Gemini Models"` `5h` and `weekly`
  `remaining_fraction` + `reset_time` buckets. After `agy usage --json` completes,
  `SandboxManager.sync_from_sandbox` persists any refreshed token and updates `token_expires_at`
  from `token.expiry`. If `agy usage` fails and `HOME=<sandbox>/home agy login --status` exits
  non-zero, the account is marked `needs_reauth`.

### 6.3 Codex (`codex` / OpenAI) and `CodexRunner`

- **Plaintext credential schema:**
  ```json
  {
    "auth_json": {
      "auth_mode": "chatgpt",
      "OPENAI_API_KEY": null,
      "tokens": {
        "id_token": "...",
        "access_token": "...",
        "refresh_token": "...",
        "oauth_provenance": {
          "issuer": "https://auth.openai.com",
          "client_id": "app_EMoamEEZ73f0CkXaXp7hrann"
        },
        "login_owner_id": "...",
        "account_id": "..."
      },
      "last_refresh": "2026-12-23T00:00:00Z"
    }
  }
  ```
  (For API-key accounts: `"auth_mode": "apikey"`, `"OPENAI_API_KEY": "sk-..."`, `"tokens": null`.)
- **Runtime environment:** `CODEX_HOME=<sandbox>/home/.codex` (and `OPENAI_API_KEY` injected only
  in `apikey` mode).
- **Proactive OAuth refresh (`auth_mode == "chatgpt"`):**
  - Parse `exp` from the `access_token` JWT payload (unverified base64url decode of claim `exp`,
    falling back to `last_refresh + 50m`).
  - When within `refresh_lead_seconds` (15 min) or `force=True`, `POST <issuer>/oauth/token`
    (`https://auth.openai.com/oauth/token`) with JSON/form body:
    `{"grant_type": "refresh_token", "client_id": "<client_id>", "refresh_token": "<refresh_token>"}`.
  - Update `access_token`, rotated `refresh_token` (if returned), `id_token` (if returned), and
    `last_refresh = utcnow().isoformat()`, write to `<sandbox>/home/.codex/auth.json` and encrypt
    into PostgreSQL. On HTTP `400`/`401` (`invalid_grant` / `refresh_token_expired`), transition to
    `needs_reauth`.
- **Quota probe:**
  - `auth_mode == "chatgpt"`: `GET https://chatgpt.com/backend-api/wham/usage` with headers
    `Authorization: Bearer <access_token>` and (when `account_id` is present)
    `ChatGPT-Account-Id: <account_id>`.
    - Parse `rate_limit.primary_window` → `window="5h"` and `rate_limit.secondary_window` →
      `window="weekly"`:
      `remaining = max(0.0, min(1.0, 1.0 - float(win["used_percent"]) / 100.0))` and
      `reset_at = datetime.fromtimestamp(win["reset_at"], UTC)` (or `now + timedelta(seconds=win["reset_after_seconds"])`).
  - `auth_mode == "apikey"`: no subscription 5h/weekly window exists; returns synthetic `1.0`
    remote windows (or fraction remaining from local `daily_token_limit` / `weekly_token_limit`
    when configured) so local budget caps and 429 cooldowns govern the account.
- **`CodexRunner` (`src/tlmc/agents/codex.py`):**
  - Fresh invocation (`req.resume_session is None`):
    ```
    codex exec --cd <req.cwd> --dangerously-bypass-approvals-and-sandbox \
      --skip-git-repo-check --json -o <log_dir>/codex-last-message.txt \
      [-m <cfg.model>] [-c model_reasoning_effort="<cfg.effort>"] \
      [--output-schema <schema_path>] <req.prompt>
    ```
    (`--output-schema templates/review.schema.json` is attached when `req.role == "reviewer"`.)
  - Resumed invocation (`req.resume_session is not None`; process `cwd` is set to `req.cwd`, as
    `codex exec resume` inherits the working directory rather than taking `--cd` after `resume`):
    ```
    codex exec resume --dangerously-bypass-approvals-and-sandbox --skip-git-repo-check \
      --json -o <log_dir>/codex-last-message.txt \
      [-m <cfg.model>] [-c model_reasoning_effort="<cfg.effort>"] \
      <req.resume_session> <req.prompt>
    ```
  - Output & event parsing from JSONL stdout (`codex-<role>-<stamp>.out`):
    - `session_id`: extracted from `{"type": "thread.started", "thread_id": "..."}` (or
      `req.resume_session`).
    - `input_tokens` / `output_tokens`: summed across `{"type": "turn.completed", "usage": ...}`
      events.
    - `output_text`: content of `<log_dir>/codex-last-message.txt` (falling back to the final
      `agent_message` item in JSONL).
    - Failure classification: `usage_limit_reached` / `quota_exceeded` / `insufficient_quota` →
      `FailureKind.quota` (with `reset_at` probed from `/wham/usage` or parsed error payload);
      `rate_limit_exceeded` / HTTP `429` → `FailureKind.rate_limit`; timeout / interrupt / non-zero
      exit mapped identically to `ZCodeRunner` and `AgyRunner`.
- **Archiver & PR disclosure updates:**
  - `src/tlmc/archiver/sources.py` & `steps.py` & `service.py`: archive
    `<log_dir>/codex-*.out` + matching rollout files under `<sandbox>/home/.codex/sessions/` into
    `var/archive/<problem>/<task>/round-<n>/codex/run-<id>/`, and parse JSONL items into
    `AgentStep` rows (`reasoning` → `"thinking"`, `agent_message` → `"text"`,
    `command_execution` / `mcp_tool_call` / `file_change` → `"tool_call"` + `"tool_result"`).
  - `tlmc ctx search --agent` accepts `zcode | agy | codex`.
  - `templates/pr_body.md`: replace hardcoded `(via the ZCode CLI)` and
    `(via the Antigravity CLI)` with `{prover_cli_label}` and `{reviewer_cli_label}` derived from
    the task's actual `prover_provider`/`prover_model` and winning round's
    `reviewer_provider`/`reviewer_model`.

### 6.4 GitHub (`github`)

- **Plaintext credential schema:**
  ```json
  {
    "token": "github_pat_...",
    "github_id": "your-github-id",
    "fork_repo": "your-github-id/The-Last-Math-Competition"
  }
  ```
- **Quota & expiration probe:**
  - `GET https://api.github.com/rate_limit` with `Authorization: Bearer <token>`,
    `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2022-11-28`.
  - Produces two `QuotaReading` entries using dedicated GitHub 1-hour window identifiers:
    - `window="1h_core"`: `resources.core.remaining / resources.core.limit`, `reset_at` from
      `resources.core.reset` epoch seconds (UTC);
    - `window="1h_graphql"`: `resources.graphql.remaining / resources.graphql.limit`, `reset_at`
      from `resources.graphql.reset` epoch seconds (UTC).
    Both windows are evaluated against `account.five_hour_min` if set, otherwise
    `settings.accounts.github_min_remaining` (default `0.05`, i.e. ≥ 250 of 5000 requests
    remaining).
  - Parses response header `github-authentication-token-expiration` (e.g.
    `2027-01-15 00:00:00 UTC`) into `account.token_expires_at`; emits an `account_expiring_soon`
    event when `< 7 days` remain, and marks `needs_reauth` on HTTP `401`.
- **Read/write pool integration:**
  - `"sync"` role: `run_sync` (`GhClient.list_open_prs`, `GitMirror.fetch_upstream`) and
    `pr_tracker` (`GhClient.pr_view`) acquire a short-lived lease on the highest-headroom `"sync"`
    GitHub account. `repo_sync` in `run_sync` syncs every active `"submit"` account's `fork_repo`.
  - `"submit"` role: `PrSubmitter.submit` leases an active `"submit"` GitHub account, uses its
    `github_id`, `fork_repo`, and `token` to push `submission-<problem_id>` to that fork and call
    `gh pr create --head <github_id>:submission-<problem_id>`, and records `Submission.account_id`.

---

## 7. Quota governance, concurrency leases, and selection policies

### 7.1 Redis keys (`tlmc:` prefix on DB 5)

| Key | Type | TTL | Purpose |
|---|---|---|---|
| `tlmc:acct:leases:<account_id>` | ZSET (`lease_id -> unix_ts`) | None (entries pruned by score) | Active concurrency leases on one account (`stale_s = 120` for workers with 30 s heartbeats; `stale_s = 300` for one-shot sync calls). |
| `tlmc:cache:quota:acct:<account_id>` | String (JSON) | `quota.cache_seconds` (60 s) | Cached `QuotaReading` list for one account. |
| `tlmc:acct:usage:<account_id>:day:<YYYY-MM-DD>` | Hash (`tokens`, `requests`) | 48 h | Fast atomic counter for UTC-day token & request caps (backed by PG `agent_runs` on cache miss). |
| `tlmc:acct:usage:<account_id>:week:<YYYY-Www>` | Hash (`tokens`, `requests`) | 10 d | Fast atomic counter for ISO-week token cap (backed by PG `agent_runs` on cache miss). |
| `tlmc:lock:acct-cred:<account_id>` | String (`owner`) | 30 s | Mutual exclusion for sandbox credential materialization / refresh / sync-back. |
| `tlmc:lock:account_manager` | String (`owner`) | 600 s | Singleton lock for `tlmc run account-manager`. |

### 7.2 Atomic Redis Lua lease lifecycle

- **Acquire (`_ACQUIRE_ACCT_LEASE`):**
  ```lua
  redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', tonumber(ARGV[1]) - tonumber(ARGV[2]))
  if redis.call('ZCARD', KEYS[1]) < tonumber(ARGV[3]) then
    redis.call('ZADD', KEYS[1], ARGV[1], ARGV[4])
    return 1
  end
  return 0
  ```
  (`ARGV = [now_ts, stale_s, max_concurrent, lease_id]`).
- **Renew:** `ZADD XX` updates the score of `lease_id` to `now_ts` from the worker's 30 s
  heartbeat thread whenever a lease is currently held.
- **Release:** `ZREM KEYS[1] lease_id` in a `finally:` block immediately upon CLI / GitHub call
  completion.

### 7.3 Six-layer admission filter

Given `(role, candidate_providers, pinned_account_id=None, exclude_provider=None, now=utcnow())`:

1. **Status & Role:** `account.status in ("active", "cooldown")` (if `"cooldown"` and
   `account.cooldown_until <= now`, clear to `"active"`), `role in account.roles`, and
   `account.id == pinned_account_id` (if pinned).
2. **Reviewer independence:** If `exclude_provider` is set (i.e. `role == "reviewer"` and
   `settings.review.require_distinct_provider` is true), reject `account.provider == exclude_provider`.
3. **Cooldown gate:** Reject if `account.cooldown_until is not None and account.cooldown_until > now`.
4. **Local budget ledger:** Query/hydrate today's and this ISO week's `(tokens, requests)` for
   `account.id`; reject if any non-null `daily_token_limit`, `weekly_token_limit`, or
   `daily_request_limit` is reached or exceeded (`used >= limit`).
5. **Remote quota floor:** Fetch cached or fresh `probe_quota(account)`:
   - For Coding Agents (`zcode`, `agy`, `codex`), require windows `{"5h", "weekly"}` evaluated
     against effective floors
     `w_min = account.weekly_min if account.weekly_min is not None else settings.quota.thresholds_for(role)[0]`
     and
     `h_min = account.five_hour_min if account.five_hour_min is not None else settings.quota.thresholds_for(role)[1]`.
   - For GitHub (`github`), require window `"1h_core"` (and check `"1h_graphql"` if present)
     evaluated against
     `gh_min = account.five_hour_min if account.five_hour_min is not None else settings.accounts.github_min_remaining`.
   - Compute `headroom = min(r.remaining - floor_for(r.window) for r in readings)`.
   - Reject if any required window is missing or fails (`headroom < 0`). Note: consistent with v1
     `QuotaGate`, transient network probe errors (non-auth) log a warning and assume
     `headroom = 0.5` (`unknown -> allow`) so transient monitoring outages do not halt execution.
6. **Concurrency slot:** Attempt Lua `_ACQUIRE_ACCT_LEASE` against `account.max_concurrent` after
   scoring candidates in sorted order; the first candidate whose Lua acquire returns `1` wins.

### 7.4 Three configurable selection policies

Candidates are evaluated per step in the role's ordered provider chain (`[primary, *fallbacks]`) —
within each provider step, eligible accounts are ranked by the configured `selection_policy`
(`role_cfg.selection_policy or settings.accounts.selection_policy`):

Let:
- $H_a = \min_{w \in \{5\text{h}, \text{wk}\}} (\text{remaining}_{a,w} - \text{floor}_{a,w}) \ge 0$
  (if a local token budget is also set, cap $H_a$ by $\min(H_a, 1 - \text{used\_tokens}/\text{token\_limit})$);
- $L_a \in [0, \text{max\_concurrent}_a - 1]$ be the current active lease count (`ZCARD`);
- $\Delta t_a$ be hours until the earliest reset among windows with $\text{remaining}_{a,w} < 0.99$
  ($\Delta t_a = \infty$ if no `reset_at` is known).

1. **`earliest_reset_balanced` (default):**
   Prioritizes burning quota that will reset soonest so expiring windows are not wasted, while
   load-balancing across concurrent slots:
   $$\text{urgency}_a = \begin{cases} 1 + \dfrac{6}{\max(\Delta t_a, 0.25)} & \text{if } \Delta t_a \le 24\text{ h} \\ 1.0 & \text{otherwise} \end{cases}$$
   $$\text{score}_a = \frac{(H_a + 0.02) \cdot \text{urgency}_a}{L_a + 1}$$
   Sort descending by `(score_a, -account.priority, account.id)`.

2. **`most_headroom`:**
   Maximizes available runway per concurrent worker:
   $$\text{score}_a = \frac{H_a}{L_a + 1}$$
   Sort descending by `(score_a, -account.priority, account.id)`.

3. **`priority_drain`:**
   Strictly drains accounts in operator-assigned priority order until an account hits its
   `max_concurrent` or quota floor before spilling over to the next account:
   Sort ascending by `(account.priority, account.created_at, account.id)`.

### 7.5 Per-account rate-limit backoff and quota exhaustion handling

- **`FailureKind.rate_limit` (`429`, GLM `1302` / `1313`):**
  - Increment `account.consecutive_rate_limits` ($k \ge 1$).
  - Set `cooldown_s = min(settings.accounts.rate_limit_max_cooldown_seconds, settings.accounts.rate_limit_cooldown_seconds * (2 ** (k - 1)))` (default `300 s` → `600 s` → `1200 s` → max `3600 s`).
  - Persist `account.status = "cooldown"`, `account.cooldown_until = now + cooldown_s`,
    `account.status_reason = f"rate_limit {code}"`, and emit `account_cooldown` event.
  - **Do not** halve global `tlmc:concurrency:effective` when managed accounts are active (global
    adaptive concurrency applies only in empty-table legacy single-account fallback mode).
- **`FailureKind.quota` (GLM `1308`/`1310`, Gemini `RESOURCE_EXHAUSTED`, Codex `usage_limit_reached`):**
  - Invalidate `tlmc:cache:quota:acct:<account_id>`, set `account.cooldown_until = res.reset_at or now + 15m`,
    and record a `0.0` `QuotaSnapshot` for the account.
- **Clean run (`res.ok`):**
  - Reset `account.consecutive_rate_limits = 0`; increment Redis daily/weekly token & request
    counters (`HINCRBY`).

---

## 8. Pipeline integration

### 8.1 Empty-table legacy fallback

`AccountPool.is_managed_mode()` checks whether `SELECT EXISTS(SELECT 1 FROM tlmc.accounts)` is true.
When `False`:
- `QuotaGate`, `ZCodeRunner`, `AgyRunner`, `GhClient`, `GitMirror`, `Scheduler`, `Worker`, and
  `Resumer` execute the exact v1 single-account code path (`SK/sk.json` + ambient `~/.zcode` and
  `~/.gemini`), keeping all existing unit tests and unmigrated deployments working unchanged.

### 8.2 Sticky Prover (`PROVING`)

- **Round 1 (`task.prover_account_id is None`):**
  - `Worker._prove` calls `AccountPool.acquire(role="prover", specs=settings.prover_chain())`.
  - If no account can be leased: transition task to `PAUSED_QUOTA` (`resume_stage=PROVING`,
    `resume_after = earliest_pool_resume_after`).
  - On lease success: persist `task.prover_account_id = lease.account.id`,
    `task.prover_provider = lease.spec.cli`, `task.prover_model = lease.spec.model` before
    spawning the CLI.
  - Materialize sandbox, build the runner for `lease.spec` (`ZCodeRunner`, `AgyRunner`, or
    `CodexRunner`), run with `lease` renewed by `Worker._background`, sync sandbox back, record
    `AgentRun(account_id=lease.account.id, ...)`, persist `task.prover_session_id = res.session_id`
    (and `task.zcode_session_id = res.session_id` if `cli == "zcode"`), and release the lease.
- **Round 2+ and resumptions (`task.prover_account_id is not None`):**
  - `Worker._prove` calls `AccountPool.acquire(role="prover", pinned_account_id=task.prover_account_id)`.
  - If the pinned account is in cooldown, over quota, at `max_concurrent`, or `needs_reauth`:
    transition task to `PAUSED_QUOTA` (`resume_stage=PROVING`,
    `pause_reason=f"pinned account {acct.name}: {reason}"`, `resume_after=acct_resume_after`).
  - Never switch to a different account automatically; `--resume <task.prover_session_id>` always
    executes against the exact sandbox where the session was created.

### 8.3 Stateless Reviewer (`REVIEWING`) and Triage (`triage-batch`)

- **`Worker._review`:**
  - Calls `AccountPool.acquire(role="reviewer", specs=settings.reviewer_chain(), exclude_provider=task.prover_provider if settings.review.require_distinct_provider else None)`.
  - If no eligible reviewer account is available, moves to `PAUSED_QUOTA` (`resume_stage=REVIEWING`,
    `resume_after=earliest_reviewer_resume_after`).
  - If the leased reviewer fails with `FailureKind.rate_limit` or `FailureKind.quota`, marks that
    account in cooldown and makes **one immediate retry** if a *different* healthy reviewer account
    is available right now (creating a clean review sandbox); otherwise enters `PAUSED_QUOTA`.
  - Records `reviewer_account_id`, `reviewer_provider`, `reviewer_model`, `reviewer_session_id` on
    `Round`.
- **`triage-batch`:**
  - Dynamically leases one `"triage"` account across `settings.triage_chain()`, runs the batch in
    its sandbox, records `AgentRun.account_id`, syncs credentials, and releases the lease.

### 8.4 `Scheduler` and `Resumer` changes

- **`Scheduler.tick`:**
  - Prover gate passes if `AccountPool.available_slots(role="prover") > 0`; triage gate passes if
    `AccountPool.available_slots(role="triage") > 0`.
  - `available_slots(role)` sums `max(0, acct.max_concurrent - active_leases)` across all currently
    admissible accounts for that role.
  - New-task dispatch count is bounded by
    `min(global_remaining_capacity, AccountPool.available_slots(role="prover"))`.
- **`Resumer.tick`:**
  - For a `PAUSED_QUOTA` task with `resume_stage == PROVING`:
    - If `task.prover_account_id` is set, checks admissibility of **only** that pinned account; if
      blocked, updates `task.resume_after` to that account's next reset/cooldown expiry without
      spawning a worker.
    - If `task.prover_account_id` is `None`, checks `AccountPool.available_slots(role="prover") > 0`.
  - For `resume_stage == REVIEWING`: checks `AccountPool.available_slots(role="reviewer", exclude_provider=...) > 0`.

---

## 9. Background daemon: `tlmc run account-manager`

Added to `deploy/supervisord.conf` under `[group:tlmc]`:
`programs=account-manager,scheduler,resumer,pr-tracker,archiver`.

### Tick loop (`src/tlmc/services/account_manager.py`)

Runs every `settings.accounts.refresh_interval_seconds` (default `300 s`) while holding
`tlmc:lock:account_manager` (TTL `600 s`):

1. **Cooldown recovery:** Select all accounts with `status == "cooldown"` and
   `cooldown_until <= now`; reset `status = "active"`, `cooldown_until = None`,
   `status_reason = None`.
2. **Credential refresh & sync:** For each account with `status in ("active", "cooldown")`:
   - Acquire `tlmc:lock:acct-cred:<account.id>`.
   - Sync any newer token rotated on disk by a worker (`sync_from_sandbox`).
   - If `token_expires_at is not None and token_expires_at <= now + timedelta(seconds=refresh_lead_seconds)`
     (or `last_refreshed_at` is older than `6 hours` for OAuth accounts): call
     `adapter.refresh_if_needed(...)`.
   - If refreshed, encrypt & bump `credentials_version`, materialize updated file to sandbox, set
     `last_refreshed_at = now`.
   - If refresh fails permanently (`AuthRevokedError`: HTTP `401` / `invalid_grant`), set
     `status = "needs_reauth"`, `status_reason = str(err)[:500]`, and write an
     `account_needs_reauth` row to `tlmc.events`.
3. **Quota pre-warming:** For each `"active"` account, call `adapter.probe_quota(...)`, update
   `tlmc:cache:quota:acct:<account.id>` (TTL `max(cache_seconds, refresh_interval_seconds)` when
   idle, invalidated after runs) and insert `QuotaSnapshot(account_id=account.id, ...)`.

---

## 10. Configuration schema (`config.json`)

All new keys have defaults so existing `config.json` files validate without edits:

```json
{
  "triage": {
    "enabled": true,
    "batch_size": 10,
    "cli": "zcode",
    "model": "GLM-5.4",
    "reasoning_level": "max",
    "selection_policy": null,
    "fallbacks": []
  },
  "prover": {
    "cli": "zcode",
    "model": "GLM-5.4",
    "reasoning_level": "max",
    "effort": null,
    "timeout_hours": 48,
    "session_db_per_task": false,
    "selection_policy": null,
    "fallbacks": [
      { "cli": "codex", "model": "gpt-5.4", "effort": "high" }
    ]
  },
  "reviewer": {
    "cli": "agy",
    "model": "gemini-4-carbon-high",
    "effort": null,
    "timeout_hours": 6,
    "isolated_project": true,
    "selection_policy": null,
    "fallbacks": [
      { "cli": "codex", "model": "gpt-5.4", "effort": "high" }
    ]
  },
  "review": {
    "mode": "layered_with_prior",
    "max_rounds": 30,
    "require_distinct_provider": true
  },
  "accounts": {
    "selection_policy": "earliest_reset_balanced",
    "refresh_interval_seconds": 300,
    "refresh_lead_seconds": 900,
    "rate_limit_cooldown_seconds": 300,
    "rate_limit_max_cooldown_seconds": 3600,
    "github_min_remaining": 0.05
  }
}
```

---

## 11. CLI surface (`tlmc account`, `tlmc quota`, `tlmc task`)

| Command | Behavior |
|---|---|
| `tlmc account login <zcode\|agy\|codex\|github> --name <slug> [--roles r1,r2] [--priority N] [--max-concurrent N] [--weekly-min F] [--five-hour-min F] [--daily-tokens N] [--weekly-tokens N] [--daily-requests N] [--api-key-stdin] [--zai-api-key-stdin] [--github-id ID] [--fork-repo OWNER/REPO]` | Creates a temporary/persistent `0700` sandbox, runs interactive headless login (`zcode login zai --no-browser`, `agy login --no-browser`, `codex login --device-auth` or `--with-api-key`, or reads GitHub PAT from prompt/stdin), extracts & encrypts credentials into `tlmc.accounts`, probes initial quota, and prints summary. Default roles if omitted: `zcode`→`triage,prover`; `agy`→`reviewer`; `codex`→`triage,prover,reviewer`; `github`→`sync` (or `sync,submit` if `--fork-repo` / `--submit` given). |
| `tlmc account import-ambient [--prefix ambient]` | Scans existing `/root/.zcode` (`~/.zcode`), `/root/.gemini` (`~/.gemini`), `/root/.codex` (`~/.codex`), and `SK/sk.json` (`ZAI_API_KEY`, `github_token`), imports any discovered credentials idempotently into `tlmc.accounts` (copying session DBs/auth files into each account's `0700` sandbox without mutating `/root/.*`), and runs an initial quota probe. |
| `tlmc account export-bundle <path> [--accounts name1,name2] [--use-master-key]` | Exports selected (or all) accounts' metadata + credentials into an encrypted `tlmc-acct-bundle-v1` file (`0600`). Prompts for passphrase (or `--passphrase-stdin`) unless `--use-master-key` is passed. |
| `tlmc account import-bundle <path> [--overwrite] [--use-master-key]` | Decrypts a `tlmc-acct-bundle-v1` bundle, upserts accounts re-encrypted under the target host's master key, and materializes their `0700` sandboxes. |
| `tlmc account list [--provider P] [--role R]` | Tabular overview: name, provider, subject, status, roles, priority, `leases/max_concurrent`, `5h` & `weekly` remaining + reset, local token usage, token expiry. |
| `tlmc account show <name>` | Detailed view of one account (limits, cooldown, last refresh/probe timestamps, recent events, sandbox path; **never** prints secret tokens). |
| `tlmc account refresh [<name> \| --all]` | Immediately runs token refresh + quota probe for one or all accounts. |
| `tlmc account enable <name>` / `disable <name> [--reason TEXT]` | Enables an account (clearing cooldown/`needs_reauth` after verify) or disables it (preventing new leases). |
| `tlmc account set-limits <name> [--roles ...] [--priority N] [--max-concurrent N] [--weekly-min F] [--five-hour-min F] [--daily-tokens N] [--weekly-tokens N] [--daily-requests N]` | Live-updates per-account limits, reserve floors, roles, or priority (pass `-1` or `none` to clear optional caps). |
| `tlmc account remove <name> [--purge-sandbox]` | Deletes an unused account (refuses if active tasks are pinned unless `--force` is given) and optionally wipes its `var/accounts/` directory. |
| `tlmc task rebind-account <task_id> [--account <name> \| --auto]` | Operator escape hatch when a pinned Prover account is permanently disabled/banned: clears `prover_session_id` (preserving workspace Lean/LaTeX files and `last_feedback`) and binds the task to `<name>` (or `None` for dynamic selection on next resume). |
| `tlmc quota` | In managed mode: prints per-account quota, active leases, cooldown/expiry, local token budgets, and a per-role summary (`triage`, `prover`, `reviewer`, `sync`, `submit` total healthy slots). Falls back to v1 output when `tlmc.accounts` is empty. |

---

## 12. Repository layout additions

```
migrations/versions/
  0002_account_manager.py
src/tlmc/
  accounts/
    __init__.py
    crypto.py          # MasterKeyRing, AES-256-GCM envelope, PBKDF2 bundle cipher
    models.py          # DTOs: AccountSpec, Lease, RefreshOutcome, AccountHealth, BundlePayload
    sandbox.py         # SandboxManager: 0700 materialization, SHA-256 rotation detection, Redis lock
    leases.py          # Redis Lua atomic concurrency lease + daily/weekly token/request counters
    selector.py        # 6-layer admission filter + 3 selection policies
    pool.py            # High-level AccountPool facade used by Worker, Scheduler, Resumer, GhClient
    onboarding.py      # Interactive headless login, import-ambient, bundle export/import
    adapters/
      __init__.py
      base.py          # ProviderAdapter protocol
      zcode.py         # ZCode sandbox, GLM quota + per-sandbox log fallback
      agy.py           # Agy sandbox, --no-server env, agy usage refresh + probe
      codex.py         # Codex sandbox, OAuth token refresh, /wham/usage probe
      github.py        # GitHub in-memory token, /rate_limit + token expiry header probe
  agents/
    codex.py           # CodexRunner (codex exec / resume, --json, --output-schema)
  archiver/
    codex.py           # Codex JSONL & rollout session export + AgentStep parser
  services/
    account_manager.py # Background proactive refresh & quota pre-warm service
```

---

## 13. Error handling summary

| Failure scenario | Handling |
|---|---|
| OAuth `refresh_token` expired / revoked (`400 invalid_grant`, `401`) | Account marked `needs_reauth`, `account_needs_reauth` event logged; pool immediately routes stateless work and new tasks to remaining accounts; tasks pinned to this account pause in `PAUSED_QUOTA` until `tlmc account login` re-authenticates it or operator runs `tlmc task rebind-account`. |
| Single account hits `429` / GLM `1302` / `1313` | Only that account enters `cooldown` with exponential backoff (`5m`..`60m`); global concurrency is untouched; stateless stages retry once on another healthy account. |
| Single account hits `5h` / `weekly` quota floor or local token cap | Filtered out by Layer 4 / Layer 5; pinned Prover task pauses until `reset_at` (or next UTC day / ISO week boundary for local token caps); other accounts continue serving new and active tasks. |
| CLI rotates `refresh_token` mid-run while `account-manager` ticks | Serialized by `tlmc:lock:acct-cred:<id>`; `prepare_sandbox` and `sync_from_sandbox` inspect disk file SHA-256 against `sandbox_meta.json` before overwriting, guaranteeing rotated tokens on disk are promoted to PG rather than overwritten. |
| Worker crashes while holding an account concurrency lease | Worker 30 s heartbeat stops renewing `tlmc:acct:leases:<id>`; Lua `ZREMRANGEBYSCORE` prunes the stale entry after `120 s`, automatically recovering the slot. |
| Reviewer fallback chain has only the same provider as `task.prover_provider` | When `review.require_distinct_provider` is `true`, Layer 2 rejects same-provider accounts and task waits in `PAUSED_QUOTA` (`resume_stage=REVIEWING`) rather than violating review independence. |
| Remote quota endpoint temporarily unreachable (DNS / `5xx` timeout) | Logged as warning; Layer 5 permits execution (`unknown -> allow`) so monitoring hiccups do not stall workers; actual exhaustion is caught by the CLI runner. |
| Master key missing or mismatched on `decrypt` | Fails fast with clear `CredentialDecryptionError` naming the missing `key_id`; never wipes sandbox or DB ciphertext. |

---

## 14. Testing strategy

1. **Cryptography & bundles (`tests/test_accounts_crypto.py`):** AES-256-GCM round-trip, AAD
   tampering rejection (swapping `account_id` or `provider`), multi-key rotation keyring, PBKDF2
   encrypted bundle export/import and wrong-passphrase failure.
2. **Sandbox & rotation sync (`tests/test_accounts_sandbox.py`):** `0700`/`0600` permission
   assertions, fresh materialization, CLI-side `refresh_token` rotation detected via SHA-256 and
   promoted to PG with bumped `credentials_version`, crash-before-sync recovery on next
   `prepare_sandbox`, Redis credential lock contention.
3. **Adapters & `CodexRunner` (`tests/test_adapters_*.py`, `tests/test_agent_codex.py`, `tests/test_archiver_codex.py`):**
   - ZCode sandbox env + per-account GLM quota & isolated log fallback;
   - Agy `HOME` + `--no-server` flag + `agy usage --json` token refresh sync-back + `needs_reauth`
     detection;
   - Codex OIDC `/oauth/token` refresh rotation, `/backend-api/wham/usage` parser, `apikey` mode,
     `CodexRunner` fresh/resume/reviewer-schema command building & JSONL parsing, and Codex
     archiver `AgentStep` extraction;
   - GitHub `/rate_limit` + `github-authentication-token-expiration` header parsing, `"sync"` vs
     `"submit"` pool routing.
4. **Leases, admission & 3 selection policies (`tests/test_accounts_selector.py`):** `fakeredis[lua]`
   atomic lease cap enforcement and stale-lease expiration; per-account reserve floor override;
   local daily/weekly token & request budget enforcement; `require_distinct_provider` filtering;
   deterministic ranking verification for `earliest_reset_balanced`, `most_headroom`, and
   `priority_drain`.
5. **Pipeline, daemon & CLI (`tests/test_accounts_pipeline.py`, `tests/test_accounts_cli.py`):**
   - Sticky Prover across multi-round rejections and `PAUSED_QUOTA` on pinned account while a
     second task proceeds on another account;
   - Reviewer rate-limit immediate failover to a second reviewer account;
   - `account-manager` daemon tick (proactive refresh, cooldown expiry, `needs_reauth` isolation);
   - `import-ambient`, `export-bundle` / `import-bundle`, `set-limits`, `task rebind-account`,
     `tlmc quota` multi-account rendering, and empty-table v1 fallback regression across the full
     existing test suite.
6. **Database migration (`tests/test_db_schema.py`):** Verify Alembic upgrade `0001 -> 0002` on
   both pre-populated `0001` schema and clean database.

---

## 15. Requirement traceability

| # | Requirement | Where addressed |
|---|---|---|
| 1 | Manage all logged-in accounts across ZCode, Antigravity (`agy`), Codex, and GitHub inside `tlmc` | §1, §3, §4.1, §6.1–§6.4, §11 |
| 2 | Secure refresh-token storage, proactive refresh, rotation sync-back, and per-account CLI isolation | §4.2, §5.1–§5.2, §6.1–§6.3, §9 |
| 3 | Full pipeline integration of Codex (`CodexRunner`, archiving, fallback chains) + distinct-provider review independence | §2, §6.3, §7.3, §8.3, §10 |
| 4 | GitHub read-only API pool (`sync` / `pr-tracker`) separated from PR submission identity (`submit`) | §2, §6.4, §8.3 |
| 5 | Sticky Prover session affinity (`--resume` pinned to Round-1 account) | §2, §4.1, §8.2, §8.4 |
| 6 | Multi-dimensional quota limits: remote 5h/weekly floors + per-account reserve + per-account `max_concurrent` + per-account 429/1302 cooldown + local token/request caps + role allowlists | §4.1, §7.1–§7.5 |
| 7 | All three account selection policies (`earliest_reset_balanced`, `most_headroom`, `priority_drain`) configurable | §7.4, §10 |
| 8 | Interactive headless login, ambient import, cross-machine bundle export/import, and empty-table legacy compatibility | §4.2, §8.1, §11 |
