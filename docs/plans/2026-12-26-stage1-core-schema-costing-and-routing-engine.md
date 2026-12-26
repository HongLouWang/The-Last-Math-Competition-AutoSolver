# Stage 1 — Core Schema, 6-Rate Costing & Unified Routing Engine Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Consolidate `Provider`, `ProviderModel` (with 6-rate pricing including 30m/12h cache writes), `Account`, `AgentProfile`, `RoleRoute` (`triage`, `prover`, `reviewer`, `rework`), and `GitHubAccount` into PostgreSQL via Alembic `0008`, implement 6-bucket cache-write TTL classification + per-run `cost_usd` persistence, slim `config.json` with an automatic legacy config migrator, and upgrade `worker.py` / `triage.py` / `pr-rework` to Soft Session Affinity and managed-only pooling with Redis generation-stamp hot-reload.

**Architecture:** Six normalized PostgreSQL tables (`providers`, `provider_models`, `accounts`, `agent_profiles` + `profile_accounts`, `role_routes` + `role_route_steps`, `github_accounts`) enforce active relational integrity via `ON DELETE RESTRICT` while execution/audit tables (`agent_runs`, `rounds`, `tasks`, `submissions`) use `ON DELETE SET NULL` plus immutable snapshot columns. Every routing write increments `tlmc:routing:gen` in Redis so `RoutingSnapshotCache` reloads in <1 ms across daemons; `worker.py` dynamically resolves `RoleRoute('prover')` each round with Soft Session Affinity, eliminating `Sync All Tasks` and `single_account` ambient fallback.

**Tech Stack:** Python 3.12, SQLAlchemy 2.0, Alembic, Pydantic v2, Redis-py, Fakeredis, HTTPX, Pytest.

**Spec:** `docs/design/2026-12-26-unified-ai-routing-and-account-design.md` (§1–§5, §6.1, §8.1–§8.2)

## Global Constraints

- **Repository language:** All code, comments, docstrings, log messages, and commit messages in English.
- **No secrets or machine-specific paths:** Never commit tokens, private hostnames/IPs, or absolute home paths; keep `dry_run: true` and `submit.mode: "manual"` in `config.example.json`.
- **Z.ai safety prohibition:** Never call `POST /api/v1/coding-plan/reset/status`.
- **Proprietary CLI lock:** `agy` -> `agy`, `claudecode` -> `claude_sub`, `codex` -> `codex_sub` strictly 1:1 with `STRIPPED_SUBSCRIPTION_ENV_KEYS` removed from subprocess environments.
- **6-rate explicit-zero vs NULL semantics:** `0.0` on any `ProviderModel` price column means `$0.00 / 1M tokens` (free); fallback (`miss -> input -> 0`, `hit -> miss`, `write_12h -> miss`, `write_30m -> write_12h`) triggers **only** when a price column is `None`.
- **Default-to-12h cache-write rule:** Any cache-write / cache-creation token count not explicitly tagged as `<= 1800s` (`5m`/`15m`/`30m`) is attributed to `cache_write_12h_tokens`. `cache_miss_tokens` stores pure uncached non-write input tokens only.
- **SQLite unit-test compatibility:** ORM models and queries must work under both PostgreSQL (`tlmc` schema) and in-memory SQLite (`execution_options={"schema_translate_map": {"tlmc": None}}` with `PRAGMA foreign_keys=ON`).

## File Structure

```text
The-Last-Math-Competition-AutoSolver/
  config.example.json                       # Modify: slim to static daemon/system knobs
  migrations/versions/
    0008_unified_ai_routing.py              # Create: schema DDL, seed rows, accounts/tasks data migration
  src/tlmc/
    db/models.py                            # Modify: add Provider, ProviderModel, AgentProfile, ProfileAccount,
                                            #   RoleRoute, RoleRouteStep, GitHubAccount, RoutingRevision;
                                            #   update Account, Task, Round, AgentRun, AgentStep, Submission
    accounts/
      crypto.py                             # Modify: extend legacy AAD provider fallback list (zai_sub/minimax_sub/...)
      models.py                             # Modify: ProviderKind, AuthMethod, ModelPricing, clean AccountRecord
      selector.py                           # Modify: simplified admission pipeline + soft affinity boost + 3-tier independence
      pool.py                               # Modify: RoutingSnapshot-backed acquire_agent, SUM(cost_usd) hydration
      onboarding.py                         # Modify: provider_id + auth_method onboarding, separate github_accounts import
      adapters/
        __init__.py                         # Modify: dynamic adapter resolution by (provider.kind, provider.protocol)
        zcode.py                            # Modify: provider="zai_sub", support cli_oauth & coding_plan_key with 5h/weekly quota
        mcode.py                            # Modify: provider="minimax_sub", support cli_oauth & coding_plan_key
        open_api.py                         # Modify: generic MeteredApiAdapter parameterized by ProviderRow
    agents/
      spec.py                               # Modify: remove disable_thinking_effort, validate against ProviderRow
      base.py                               # Modify: 6-bucket TokenUsage, 30m/12h TTL parser, compute_model_cost_usd
      zcode.py                              # Modify: propagate cache_write_30m_tokens & cache_write_12h_tokens
      opencode.py                           # Modify: propagate 6-bucket TokenUsage
      mcode.py                              # Modify: propagate 6-bucket TokenUsage
      agy.py                                # Modify: propagate 6-bucket TokenUsage
      claudecode.py                         # Modify: propagate 6-bucket TokenUsage
      codex.py                              # Modify: propagate 6-bucket TokenUsage
    archiver/
      steps.py                              # Modify: add cache_write_30m_tokens & cache_write_12h_tokens to Step
      service.py                            # Modify: persist cache_write_30m_tokens & cache_write_12h_tokens on AgentStep
      live.py                               # Modify: stream cache_write_30m_tokens & cache_write_12h_tokens
    routing/
      __init__.py                           # Create: public exports
      presets.py                            # Create: 5 built-in subscription seeds + metered API preset catalog
      cache.py                              # Create: Redis generation counter (tlmc:routing:gen) + RoutingSnapshotCache
      repo.py                               # Create: transactional CRUD, RESTRICT checks, auto-model upsert, revisions
      bundles.py                            # Create: redacted topology JSON & encrypted full-bundle export/import
      legacy_migrator.py                    # Create: idempotent config.json -> PostgreSQL importer + .pre-v2.bak backup
    github_pool.py                          # Create: dedicated GitHubAccountPool (acquire_sync, acquire_submit, test_pat)
    config.py                               # Modify: slim Settings, add ReviewIndependence enum, remove legacy role/quota blocks
    wiring.py                               # Modify: wire RoutingSnapshotCache, GitHubAccountPool, managed-only runners
    worker.py                               # Modify: Soft Session Affinity, 3-tier review independence, cost_usd persistence
    triage.py                               # Modify: managed-only RoutingEngine lease + cost_usd persistence
    rework/
      summarizer.py                         # Modify: ManagedAgentSummarizer leasing role="rework" with cost_usd persistence
      service.py                            # Modify: wire ManagedAgentSummarizer via AccountPool + RoutingSnapshotCache
    submitter.py                            # Modify: consume GitHubAccountPool & task.last_prover_* attribution
    sync/run.py                             # Modify: consume GitHubAccountPool
  tests/
    test_db_routing_schema_and_0008.py      # Create
    test_token_cache_ttl_and_costing.py     # Create
    test_slim_config_and_legacy_migrator.py # Create
    test_routing_repo_and_cache.py          # Create
    test_routing_pool_and_github_pool.py    # Create
    test_worker_soft_affinity_and_rework.py # Create
```

---

### Task 1: ORM Schema, Seed Defaults, Legacy AAD Fallback & Alembic `0008`

**Files:**
- Modify: `src/tlmc/db/models.py`
- Modify: `src/tlmc/accounts/crypto.py`
- Create: `src/tlmc/routing/__init__.py`
- Create: `src/tlmc/routing/presets.py`
- Create: `migrations/versions/0008_unified_ai_routing.py`
- Test: `tests/test_db_routing_schema_and_0008.py`

**Interfaces:**
- Produces:
  - ORM classes in `tlmc.db.models`: `Provider`, `ProviderModel`, `Account` (with `provider_id`, `auth_method`, `region`, `daily_budget_usd`, `weekly_budget_usd`; no `roles`), `AgentProfile`, `ProfileAccount`, `RoleRoute`, `RoleRouteStep`, `GitHubAccount`, `RoutingRevision`, updated `Task` (`affinity_*`, `pinned_*`, `last_prover_*`), `Round` (`reviewer_account_name_snapshot`), `AgentRun` (`account_name_snapshot`, `provider_id`, `cache_write_30m_tokens`, `cache_write_12h_tokens`, `cost_usd`), `AgentStep` (`cache_write_30m_tokens`, `cache_write_12h_tokens`), `Submission` (`github_account_id`, `github_account_name_snapshot`).
  - `tlmc.routing.presets.BUILTIN_SUBSCRIPTION_PROVIDERS: tuple[dict[str, Any], ...]`
  - `tlmc.routing.presets.METERED_PROVIDER_PRESETS: tuple[dict[str, Any], ...]`
  - `tlmc.routing.presets.seed_builtin_routing(session: Session) -> None` (idempotently inserts the 5 built-in subscription providers, default seed models, default 3 profiles, and default 4 `role_routes` when tables are empty).
  - `MasterKeyRing.decrypt_json(account_id: uuid.UUID, provider_id: str, envelope: str) -> dict[str, Any]` supporting legacy AAD fallback across `("zai_sub", "zai", "zcode", "minimax_sub", "minimax", "mcode", "codex_sub", "codex", "claude_sub", "claudecode", "openai_compat", "anthropic_compat", "gemini_api", "agy", "github")`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_db_routing_schema_and_0008.py`:
```python
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError

from tlmc.accounts.crypto import MasterKeyRing, generate_master_key
from tlmc.db.models import (
    Account,
    AgentProfile,
    AgentRun,
    Base,
    GitHubAccount,
    Provider,
    ProviderModel,
    RoleRoute,
    RoleRouteStep,
)
from tlmc.db.session import session_scope, utcnow
from tlmc.routing.presets import seed_builtin_routing


@pytest.fixture
def pg_like_engine():
    eng = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})

    @event.listens_for(eng, "connect")
    def _enable_fk(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(eng)
    return eng


def test_seed_builtin_routing_and_restrict_constraints(pg_like_engine):
    with session_scope(pg_like_engine) as s:
        seed_builtin_routing(s)
        seed_builtin_routing(s)  # idempotent

        providers = {p.id: p for p in s.scalars(select(Provider))}
        assert set(providers) == {"agy", "claude_sub", "codex_sub", "zai_sub", "minimax_sub"}
        assert all(p.kind == "subscription" and p.is_builtin for p in providers.values())

        roles = {r.role: r for r in s.scalars(select(RoleRoute))}
        assert set(roles) == {"triage", "prover", "reviewer", "rework"}
        assert roles["rework"].follow_role == "triage"

        # Profile referenced by RoleRouteStep cannot be deleted (RESTRICT)
        prof = s.get(AgentProfile, "zcode-glm-max")
        assert prof is not None
        with pytest.raises(IntegrityError):
            s.delete(prof)
            s.flush()

    # Custom provider with an account cannot be deleted (RESTRICT), while AgentRun survives account deletion (SET NULL)
    acct_id = uuid.uuid4()
    with session_scope(pg_like_engine) as s:
        s.add(Provider(id="deepseek", display_name="DeepSeek", kind="metered_api", is_builtin=False,
                       protocol="openai_chat", base_url="https://api.deepseek.com/v1"))
        s.add(ProviderModel(
            provider_id="deepseek",
            model_id="deepseek-reasoner",
            input_per_1m_usd=0.55,
            output_per_1m_usd=2.19,
            cache_hit_per_1m_usd=0.14,
            cache_miss_per_1m_usd=0.55,
            cache_write_30m_per_1m_usd=0.0,
            cache_write_12h_per_1m_usd=0.55,
        ))
        s.flush()
        acct = Account(
            id=acct_id,
            name="ds-key-1",
            provider_id="deepseek",
            auth_method="api_key",
            encrypted_credentials="enc",
            credentials_sha256="0" * 64,
            daily_budget_usd=25.0,
        )
        s.add(acct)
        s.flush()
        run = AgentRun(
            account_id=acct_id,
            account_name_snapshot="ds-key-1",
            provider_id="deepseek",
            agent="opencode",
            agent_profile="ds-r1",
            model="deepseek-reasoner",
            role="prover",
            command=["opencode"],
            started_at=utcnow(),
            cache_write_30m_tokens=1000,
            cache_write_12h_tokens=4000,
            cost_usd=0.42,
        )
        s.add(run)
        s.flush()
        run_id = run.id

    with pytest.raises(IntegrityError):
        with session_scope(pg_like_engine) as s:
            s.delete(s.get(Provider, "deepseek"))
            s.flush()

    with session_scope(pg_like_engine) as s:
        s.delete(s.get(Account, acct_id))
        s.flush()
        saved_run = s.get(AgentRun, run_id)
        assert saved_run is not None
        assert saved_run.account_id is None
        assert saved_run.account_name_snapshot == "ds-key-1"
        assert saved_run.cost_usd == pytest.approx(0.42)


def test_keyring_decrypts_legacy_provider_aad_after_zai_sub_migration():
    ring = MasterKeyRing.from_sources(None, generate_master_key(), None)
    aid = uuid.uuid4()
    env, _ = ring.encrypt_json(aid, "zcode", {"api_key": "secret-123"})
    decrypted = ring.decrypt_json(aid, "zai_sub", env)
    assert decrypted == {"api_key": "secret-123"}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_db_routing_schema_and_0008.py -v`
Expected: FAIL (`ImportError: cannot import name 'Provider' from 'tlmc.db.models'`).

- [ ] **Step 3: Implement ORM models, `routing/presets.py`, `MasterKeyRing` AAD fallback, and `0008_unified_ai_routing.py`**

1. Update `src/tlmc/db/models.py` with `Provider`, `ProviderModel` (composite PK `(provider_id, model_id)` and all 6 pricing columns), `Account` (`provider_id` FK `ON DELETE RESTRICT`, `auth_method`, `region`, `daily_budget_usd`, `weekly_budget_usd`; drop `roles`), `AgentProfile` (composite `ForeignKeyConstraint(["provider_id", "model_id"], ["tlmc.provider_models.provider_id", "tlmc.provider_models.model_id"], ondelete="RESTRICT", onupdate="CASCADE")`), `ProfileAccount`, `RoleRoute`, `RoleRouteStep` (`ondelete="RESTRICT", onupdate="CASCADE"`), `GitHubAccount`, `RoutingRevision`, and the updated `Task` (`affinity_*`, `pinned_*`, `last_prover_*`), `Round` (`reviewer_account_id` `ondelete="SET NULL"`, `reviewer_account_name_snapshot`), `AgentRun` (`account_id` `ondelete="SET NULL"`, `account_name_snapshot`, `provider_id`, `cache_write_30m_tokens`, `cache_write_12h_tokens`, `cost_usd`), `AgentStep` (`cache_write_30m_tokens`, `cache_write_12h_tokens`), and `Submission` (`github_account_id`, `github_account_name_snapshot`).
2. Update `_LEGACY_AAD_PROVIDERS` in `src/tlmc/accounts/crypto.py` so `decrypt_json(account_id, provider, envelope)` tries `provider` first and falls back across `("zai_sub", "zai", "zcode", "minimax_sub", "minimax", "mcode", "codex_sub", "codex", "claude_sub", "claudecode", "openai_compat", "anthropic_compat", "gemini_api", "agy", "github")`.
3. Create `src/tlmc/routing/presets.py` defining `BUILTIN_SUBSCRIPTION_PROVIDERS`, `METERED_PROVIDER_PRESETS` (`deepseek`, `openrouter`, `zai_api_global`, `zai_api_cn`, `minimax_api_global`, `minimax_api_cn`, `openai`, `anthropic`, `gemini`), and `seed_builtin_routing(session)`.
4. Create `migrations/versions/0008_unified_ai_routing.py` (`revision = "0008"`, `down_revision = "0007"`) creating the new tables, seeding the 5 built-in subscription providers + default models/profiles/roles, migrating `accounts` (`github` -> `github_accounts`; `openai_compat`/`anthropic_compat`/`gemini_api` grouped by `(protocol, base_url)` into custom `metered_api` `providers` + `provider_models`; `zai`/`minimax` classified into `zai_sub`/`minimax_sub` `cli_oauth` vs `coding_plan_key` or `zai_api`/`minimax_api`), and migrating `tasks` pinned columns into `affinity_*` and `last_prover_*`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_db_routing_schema_and_0008.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tlmc/db/models.py src/tlmc/accounts/crypto.py src/tlmc/routing/__init__.py src/tlmc/routing/presets.py migrations/versions/0008_unified_ai_routing.py tests/test_db_routing_schema_and_0008.py
git commit -m "feat(db): add unified 4-layer AI routing schema, github_accounts, and migration 0008"
```

---

### Task 2: 6-Bucket `TokenUsage` (30m/12h Cache-Write Classification) & 6-Rate Per-Model Costing

**Files:**
- Modify: `src/tlmc/agents/base.py`
- Modify: `src/tlmc/agents/zcode.py`
- Modify: `src/tlmc/agents/opencode.py`
- Modify: `src/tlmc/agents/mcode.py`
- Modify: `src/tlmc/agents/agy.py`
- Modify: `src/tlmc/agents/claudecode.py`
- Modify: `src/tlmc/agents/codex.py`
- Modify: `src/tlmc/archiver/steps.py`
- Modify: `src/tlmc/archiver/service.py`
- Modify: `src/tlmc/archiver/live.py`
- Test: `tests/test_token_cache_ttl_and_costing.py`

**Interfaces:**
- Produces:
  - `TokenUsage(input_tokens, output_tokens, cache_hit_tokens, cache_miss_tokens, cache_write_30m_tokens, cache_write_12h_tokens)`
  - `AgentResult(..., cache_write_30m_tokens: int | None = None, cache_write_12h_tokens: int | None = None)`
  - `ModelPricing(input_per_1m_usd: float | None = None, output_per_1m_usd: float | None = None, cache_hit_per_1m_usd: float | None = None, cache_miss_per_1m_usd: float | None = None, cache_write_30m_per_1m_usd: float | None = None, cache_write_12h_per_1m_usd: float | None = None)`
  - `compute_model_cost_usd(pricing: ModelPricing | None, usage: TokenUsage) -> float`

- [ ] **Step 1: Write the failing test**

Create `tests/test_token_cache_ttl_and_costing.py`:
```python
from __future__ import annotations

import pytest

from tlmc.agents.base import ModelPricing, TokenUsage, TokenUsageAccumulator, compute_model_cost_usd, parse_usage_tokens


def test_parse_usage_tokens_explicit_30m_and_12h_cache_writes():
    # Anthropic / gateway payload with 5m (<=30m) and 1h (>30m -> 12h bucket) ephemeral creation breakdown
    usage = {
        "input_tokens": 100_000,
        "output_tokens": 50_000,
        "cache_read_input_tokens": 400_000,
        "cache_creation_input_tokens": 300_000,
        "cache_creation": {
            "ephemeral_5m_input_tokens": 100_000,
            "ephemeral_1h_input_tokens": 200_000,
        },
    }
    tok = parse_usage_tokens(usage, input_includes_cache=False)
    assert tok.cache_miss_tokens == 100_000  # pure uncached non-write input (no double counting!)
    assert tok.cache_hit_tokens == 400_000
    assert tok.cache_write_30m_tokens == 100_000
    assert tok.cache_write_12h_tokens == 200_000
    assert tok.input_tokens == 800_000
    assert tok.output_tokens == 50_000


def test_parse_usage_tokens_unclassified_cache_write_defaults_to_12h():
    usage = {
        "input_tokens": 50_000,
        "output_tokens": 10_000,
        "cache": {"read": 200_000, "write": 150_000},
    }
    tok = parse_usage_tokens(usage, input_includes_cache=False)
    assert tok.cache_miss_tokens == 50_000
    assert tok.cache_hit_tokens == 200_000
    assert tok.cache_write_30m_tokens == 0
    assert tok.cache_write_12h_tokens == 150_000
    assert tok.input_tokens == 400_000


def test_compute_model_cost_usd_explicit_zero_vs_null_fallbacks():
    tok = TokenUsage(
        input_tokens=1_000_000,
        output_tokens=100_000,
        cache_miss_tokens=200_000,
        cache_hit_tokens=500_000,
        cache_write_30m_tokens=100_000,
        cache_write_12h_tokens=200_000,
    )
    # Explicit 0.0 on cache_write_30m means FREE ($0), whereas None on cache_miss falls back to input ($2.0)
    pricing = ModelPricing(
        input_per_1m_usd=2.0,
        output_per_1m_usd=10.0,
        cache_hit_per_1m_usd=0.2,
        cache_miss_per_1m_usd=None,         # -> falls back to 2.0
        cache_write_30m_per_1m_usd=0.0,     # -> explicit FREE (0.0)
        cache_write_12h_per_1m_usd=4.0,     # -> 4.0
    )
    # miss: 0.2M * 2.0 = 0.40
    # hit:  0.5M * 0.2 = 0.10
    # w30m: 0.1M * 0.0 = 0.00
    # w12h: 0.2M * 4.0 = 0.80
    # out:  0.1M * 10.0 = 1.00  => total = $2.30
    assert compute_model_cost_usd(pricing, tok) == pytest.approx(2.30)

    # When both write rates are None, w12h falls back to eff_miss (2.0) and w30m falls back to eff_w12h (2.0)
    fallback_pricing = ModelPricing(input_per_1m_usd=2.0, output_per_1m_usd=10.0, cache_hit_per_1m_usd=0.0)
    # miss: 0.2M * 2.0 = 0.40; hit: 0.5M * 0.0 = 0.00; w30m: 0.1M * 2.0 = 0.20; w12h: 0.2M * 2.0 = 0.40; out: 1.00 => $2.00
    assert compute_model_cost_usd(fallback_pricing, tok) == pytest.approx(2.00)


def test_accumulator_sums_30m_and_12h_cache_writes():
    acc = TokenUsageAccumulator()
    acc.add({"input_tokens": 10_000, "output_tokens": 2_000, "cache_write_30m_tokens": 5_000}, input_includes_cache=False)
    acc.add({"input_tokens": 20_000, "output_tokens": 3_000, "cache_creation_input_tokens": 15_000}, input_includes_cache=False)
    res = acc.result()
    assert res.cache_miss_tokens == 30_000
    assert res.cache_write_30m_tokens == 5_000
    assert res.cache_write_12h_tokens == 15_000
    assert res.output_tokens == 5_000
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_token_cache_ttl_and_costing.py -v`
Expected: FAIL (`ImportError: cannot import name 'ModelPricing' from 'tlmc.agents.base'`).

- [ ] **Step 3: Implement 6-bucket `TokenUsage`, TTL parser, `ModelPricing`, `compute_model_cost_usd`, and runner/archiver propagation**

1. In `src/tlmc/agents/base.py`:
   - Add `cache_write_30m_tokens: int | None = None` and `cache_write_12h_tokens: int | None = None` to `TokenUsage` and `AgentResult`.
   - Implement `_parse_ttl_seconds(raw: object) -> int | None` supporting integer seconds (`300`, `1800`, `3600`, `43200`) and duration strings (`"5m"`, `"15m"`, `"30m"`, `"1h"`, `"12h"`, `"24h"`).
   - Extract `w_30m` from `("cache_write_30m_tokens", "cacheWrite30mTokens", "write_30m", "write30m", "ephemeral_30m_input_tokens", "ephemeral30mInputTokens", "ephemeral_5m_input_tokens", "ephemeral5mInputTokens")` across `usage`, `usage.get("cache")`, `usage.get("cache_creation")`, and `*_details`, plus any TTL-tagged entry with `ttl <= 1800`.
   - Extract `w_12h` from `("cache_write_12h_tokens", "cacheWrite12hTokens", "write_12h", "write12h", "ephemeral_12h_input_tokens", "ephemeral12hInputTokens", "ephemeral_1h_input_tokens", "ephemeral1hInputTokens")` plus any TTL-tagged entry with `ttl > 1800`.
   - Reconcile with aggregate `w_total` (`cache_creation_input_tokens`, `cacheCreationInputTokens`, `cache_write_tokens`, `cacheWriteTokens`, `cache.{write,creation,write_tokens,writeTokens}`): `if w_total > w_30m + w_12h: w_12h += w_total - (w_30m + w_12h)`.
   - Keep `cache_miss_tokens` strictly equal to pure uncached non-write input tokens (`tin` when `input_includes_cache is False`, or `max(0, tin - hit - w_30m - w_12h)` when `input_includes_cache is True`).
   - Add `ModelPricing` dataclass and `compute_model_cost_usd(pricing, usage)` implementing exact explicit-`0.0` vs `None` fallback resolution.
2. Update `ZCodeRunner`, `OpenCodeRunner`, `MCodeRunner`, `AgyRunner`, `ClaudeCodeRunner`, `CodexRunner`, `archiver/steps.py`, `archiver/service.py`, and `archiver/live.py` to pass `cache_write_30m_tokens` and `cache_write_12h_tokens` end-to-end.

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_token_cache_ttl_and_costing.py tests/test_agent_zcode.py tests/test_agent_opencode.py tests/test_agent_mcode.py tests/test_agent_agy.py tests/test_agent_claudecode.py tests/test_agent_codex.py tests/test_archiver_service.py tests/test_live_trace.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tlmc/agents/ src/tlmc/archiver/ tests/test_token_cache_ttl_and_costing.py
git commit -m "feat(costing): add 30m/12h cache-write token classification and 6-rate model pricing"
```

---

### Task 3: Slimmed `config.json` Schema & Idempotent Legacy `config.json` -> PostgreSQL Migrator

**Files:**
- Modify: `config.example.json`
- Modify: `src/tlmc/config.py`
- Modify: `src/tlmc/agents/spec.py`
- Create: `src/tlmc/routing/legacy_migrator.py`
- Test: `tests/test_slim_config_and_legacy_migrator.py`

**Interfaces:**
- Produces:
  - `ReviewIndependence = Literal["distinct_provider", "distinct_model", "none"]`
  - Slimmed `Settings` (`max_parallel`, `adaptive_concurrency`, `pause`, `dry_run`, `upstream_repo`, `triage: TriageSystemCfg(batch_size=10)`, `review: ReviewCfg(mode, max_rounds, independence)`, `lean`, `submit`, `pr_tracker`, `rework`, `accounts: AccountsDaemonCfg(quota_cache_seconds, refresh_interval_seconds, refresh_lead_seconds, rate_limit_cooldown_seconds, rate_limit_max_cooldown_seconds)`, `control`, `resumer`, `isolation`).
  - `migrate_legacy_config_if_needed(engine: Engine | None, config_path: Path) -> bool` (detects legacy keys in `config.json`, imports profiles/inline role chains/quota floors/github settings into PostgreSQL when `engine` is provided, writes `<config_path>.pre-v2.bak`, and atomically rewrites `<config_path>` to the slimmed schema).
  - Clean `validate_profile_compatibility(coding_agent: CodingAgentId, provider_id: str, provider_kind: str, model_id: str, thinking_effort: str | None) -> str | None` in `src/tlmc/agents/spec.py` (`disable_thinking_effort` removed).

- [ ] **Step 1: Write the failing test**

Create `tests/test_slim_config_and_legacy_migrator.py`:
```python
from __future__ import annotations

import json

from sqlalchemy import create_engine, event, select

from tlmc.config import load_settings, repo_root
from tlmc.db.models import AgentProfile, Base, RoleRoute, RoleRouteStep
from tlmc.db.session import session_scope
from tlmc.routing.legacy_migrator import migrate_legacy_config_if_needed
from tlmc.routing.presets import seed_builtin_routing


def test_config_example_json_matches_slimmed_settings():
    s = load_settings(repo_root() / "config.example.json")
    assert s.dry_run is True
    assert s.submit.mode == "manual"
    assert s.review.independence == "distinct_provider"
    assert not hasattr(s, "agent_profiles")
    assert not hasattr(s, "prover")
    assert not hasattr(s, "quota")


def test_legacy_config_migrates_to_postgres_and_writes_backup(tmp_path):
    eng = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})

    @event.listens_for(eng, "connect")
    def _fk(c, _):
        c.cursor().execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(eng)
    with session_scope(eng) as s:
        seed_builtin_routing(s)

    legacy_cfg = {
        "max_parallel": 6,
        "adaptive_concurrency": True,
        "pause": "none",
        "dry_run": True,
        "github_id": "alice",
        "fork_repo": "alice/The-Last-Math-Competition",
        "upstream_repo": "RSI-Labs/The-Last-Math-Competition",
        "agent_profiles": {
            "custom-zcode": {
                "coding_agent": "zcode",
                "account_provider": "zai",
                "model": "GLM-5.4-Air",
                "thinking_effort": "high",
                "disable_thinking_effort": False,
                "accounts": [],
            }
        },
        "triage": {"enabled": True, "batch_size": 25, "profile": "custom-zcode"},
        "prover": {
            "cli": "zcode",
            "model": "GLM-5.4",
            "reasoning_level": "max",
            "timeout_hours": 36,
            "fallbacks": ["custom-zcode"],
        },
        "reviewer": {"profile": "agy-carbon-high", "timeout_hours": 4},
        "review": {"mode": "layered_with_prior", "max_rounds": 20, "require_distinct_provider": False},
        "quota": {"weekly_min": 0.08, "five_hour_min": 0.15, "cache_seconds": 90},
        "lean": {"toolchain": "leanprover/lean4:v4.37.1", "mathlib_tag": "v4.37.1", "build_semaphore": 3},
        "submit": {"mode": "manual", "recheck_upstream": True, "max_prs_per_hour": 6},
    }
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps(legacy_cfg, indent=2), encoding="utf-8")

    migrated = migrate_legacy_config_if_needed(eng, cfg_path)
    assert migrated is True
    assert (tmp_path / "config.json.pre-v2.bak").is_file()

    slim = load_settings(cfg_path)
    assert slim.max_parallel == 6
    assert slim.triage.batch_size == 25
    assert slim.review.independence == "none"
    assert slim.accounts.quota_cache_seconds == 90

    with session_scope(eng) as s:
        prof = s.get(AgentProfile, "custom-zcode")
        assert prof is not None
        assert prof.provider_id == "zai_sub"
        assert prof.model_id == "GLM-5.4-Air"
        prover_route = s.get(RoleRoute, "prover")
        assert prover_route.timeout_hours == 36.0
        assert prover_route.weekly_min == 0.08
        steps = list(s.scalars(select(RoleRouteStep).where(RoleRouteStep.role == "prover").order_by(RoleRouteStep.step_idx)))
        assert len(steps) == 2
        assert steps[1].profile_name == "custom-zcode"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_slim_config_and_legacy_migrator.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'tlmc.routing.legacy_migrator'`).

- [ ] **Step 3: Implement `spec.py` cleanup, slimmed `config.py` / `config.example.json`, and `legacy_migrator.py`**

1. Update `src/tlmc/agents/spec.py` to remove `disable_thinking_effort`, auto-nullify `thinking_effort` only on validation error if non-null on tier-suffixed `agy` models (raising `ValueError`), and expose `BUILTIN_PROPRIETARY_LOCKS = {"agy": "agy", "claudecode": "claude_sub", "codex": "codex_sub"}`.
2. Rewrite `src/tlmc/config.py` and `config.example.json` to the slimmed schema (§6.1 of the design spec), keeping `dry_run: true` and `submit.mode: "manual"`.
3. Create `src/tlmc/routing/legacy_migrator.py` implementing `migrate_legacy_config_if_needed(engine, config_path)` so legacy `config.json` files are backed up to `.pre-v2.bak`, converted into `AgentProfile`, `ProviderModel`, `RoleRoute`, and `RoleRouteStep` rows in PostgreSQL, and rewritten cleanly.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_slim_config_and_legacy_migrator.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add config.example.json src/tlmc/agents/spec.py src/tlmc/config.py src/tlmc/routing/legacy_migrator.py tests/test_slim_config_and_legacy_migrator.py
git commit -m "feat(config): slim config.json to static knobs and add automatic PostgreSQL routing migrator"
```

---

### Task 4: `RoutingRepository`, Redis Generation Cache (`tlmc:routing:gen`), Bundles & Dual-Mode Adapters

**Files:**
- Create: `src/tlmc/routing/cache.py`
- Create: `src/tlmc/routing/repo.py`
- Create: `src/tlmc/routing/bundles.py`
- Modify: `src/tlmc/accounts/adapters/zcode.py`
- Modify: `src/tlmc/accounts/adapters/mcode.py`
- Modify: `src/tlmc/accounts/adapters/open_api.py`
- Modify: `src/tlmc/accounts/adapters/__init__.py`
- Test: `tests/test_routing_repo_and_cache.py`

**Interfaces:**
- Produces:
  - `RoutingSnapshot` (immutable in-memory projection of active `providers`, `models_by_provider`, `profiles`, `role_routes`, and resolved `chain_for_role(role)`).
  - `RoutingSnapshotCache(engine: Engine, redis_state: RedisState, ttl_s: float = 5.0)`: `.get() -> RoutingSnapshot`, `.bump() -> int` (`INCR tlmc:routing:gen`).
  - `RoutingRepository(engine: Engine, cache: RoutingSnapshotCache)`: transactional CRUD for `providers`, `provider_models`, `agent_profiles`, `role_routes` with automatic `(provider_id, model_id)` upsert, friendly `InUseError` diagnostics before `RESTRICT`, and `RoutingRevision` audit logging.
  - `export_routing_bundle(engine: Engine, include_encrypted_secrets: bool = False) -> dict[str, Any]` and `import_routing_bundle(engine: Engine, cache: RoutingSnapshotCache, payload: dict[str, Any], overwrite: bool = False, actor: str = "cli") -> dict[str, int]`.
  - Updated `ZCodeAdapter` (`provider = "zai_sub"`) and `MCodeAdapter` (`provider = "minimax_sub"`): support both `auth_method == "cli_oauth"` (native CLI only) and `auth_method == "coding_plan_key"` (`zcode`, `opencode`, `mcode` via `RuntimeProviderOverlay`) while **always** running subscription 5h/weekly quota probing.
  - `MeteredApiAdapter(provider_row)` in `open_api.py`: builds `RuntimeProviderOverlay` using `provider.protocol`, `provider.base_url`, `provider.custom_headers`, and `creds["api_key"]`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_routing_repo_and_cache.py`:
```python
from __future__ import annotations

import fakeredis
import pytest
from sqlalchemy import create_engine, event

from tlmc.accounts.adapters.zcode import ZCodeAdapter
from tlmc.db.models import Base
from tlmc.db.session import session_scope
from tlmc.redis_state import RedisState
from tlmc.routing.bundles import export_routing_bundle, import_routing_bundle
from tlmc.routing.cache import RoutingSnapshotCache
from tlmc.routing.presets import seed_builtin_routing
from tlmc.routing.repo import InUseError, RoutingRepository


@pytest.fixture
def routing_env():
    eng = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})

    @event.listens_for(eng, "connect")
    def _fk(c, _):
        c.cursor().execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(eng)
    with session_scope(eng) as s:
        seed_builtin_routing(s)
    rs = RedisState(fakeredis.FakeRedis())
    cache = RoutingSnapshotCache(eng, rs)
    repo = RoutingRepository(eng, cache)
    return eng, rs, cache, repo


def test_repo_auto_registers_model_bumps_generation_and_blocks_in_use_deletes(routing_env):
    _eng, _rs, cache, repo = routing_env
    snap0 = cache.get()
    assert snap0.generation == 0

    repo.create_provider(
        provider_id="openrouter",
        display_name="OpenRouter",
        protocol="openai_chat",
        base_url="https://openrouter.ai/api/v1",
        custom_headers={"X-Title": "TLMC"},
        actor="test",
    )
    repo.upsert_profile(
        name="or-deepseek-r1",
        coding_agent="opencode",
        provider_id="openrouter",
        model_id="deepseek/deepseek-r1",
        thinking_effort="high",
        allowed_account_names=[],
        actor="test",
    )
    snap1 = cache.get()
    assert snap1.generation > snap0.generation
    assert "deepseek/deepseek-r1" in snap1.models_by_provider["openrouter"]

    repo.update_role_route(
        role="prover",
        steps=["or-deepseek-r1", "zcode-glm-max"],
        actor="test",
    )
    with pytest.raises(InUseError, match="prover"):
        repo.delete_profile("or-deepseek-r1", actor="test")
    with pytest.raises(InUseError, match="or-deepseek-r1"):
        repo.delete_provider("openrouter", actor="test")


def test_zai_sub_coding_plan_key_unlocks_open_clis_and_keeps_subscription_quota():
    called = []

    class _FakeResp:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "success": True,
                "data": {"limits": [{"type": "TOKENS_LIMIT", "unit": 3, "usage": 100, "remaining": 75, "nextResetTime": None}]},
            }

    class _FakeClient:
        def get(self, url, headers=None):
            called.append((url, headers))
            return _FakeResp()

    adapter = ZCodeAdapter(client=_FakeClient())
    creds = {"api_key": "cp-key-123", "region": "global"}
    compat = adapter.compatible_coding_agents(creds, {"auth_method": "coding_plan_key"})
    assert compat == frozenset({"zcode", "opencode", "mcode"})
    overlay = adapter.build_runtime_overlay(creds, {"auth_method": "coding_plan_key"})
    assert overlay is not None
    assert overlay.base_url == "https://api.z.ai/api/coding/paas/v4"
    readings = adapter.probe_quota(None, None, creds)
    assert len(called) == 1
    assert readings[0].remaining == pytest.approx(0.75)


def test_redacted_routing_bundle_roundtrip(routing_env):
    eng, _rs, cache, repo = routing_env
    repo.create_provider("deepseek", "DeepSeek", "openai_chat", "https://api.deepseek.com/v1", actor="test")
    repo.upsert_model(
        "deepseek",
        "deepseek-reasoner",
        input_per_1m_usd=0.55,
        output_per_1m_usd=2.19,
        cache_write_30m_per_1m_usd=0.0,
        cache_write_12h_per_1m_usd=0.55,
        actor="test",
    )
    bundle = export_routing_bundle(eng, include_encrypted_secrets=False)
    assert "accounts" not in bundle
    summary = import_routing_bundle(eng, cache, bundle, overwrite=True, actor="test")
    assert summary["providers"] >= 6
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_routing_repo_and_cache.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'tlmc.routing.cache'`).

- [ ] **Step 3: Implement `cache.py`, `repo.py`, `bundles.py`, and adapter updates**

1. Create `src/tlmc/routing/cache.py` reading `tlmc:routing:gen` from Redis and building `RoutingSnapshot` in a single read transaction.
2. Create `src/tlmc/routing/repo.py` providing CRUD methods for `providers`, `provider_models`, `agent_profiles` (with automatic `ProviderModel` upsert and proprietary CLI lock check), and `role_routes` (checking acyclic `follow_role` and contiguous `role_route_steps`), recording `RoutingRevision` diffs and calling `cache.bump()`.
3. Create `src/tlmc/routing/bundles.py` supporting redacted topology JSON export/import and `--with-encrypted-secrets` full-bundle export/import (including `accounts` and `github_accounts`).
4. Update `ZCodeAdapter` (`provider = "zai_sub"`), `MCodeAdapter` (`provider = "minimax_sub"`), and `MeteredApiAdapter` (`open_api.py`), plus dynamic adapter lookup in `src/tlmc/accounts/adapters/__init__.py`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_routing_repo_and_cache.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tlmc/routing/cache.py src/tlmc/routing/repo.py src/tlmc/routing/bundles.py src/tlmc/accounts/adapters/ tests/test_routing_repo_and_cache.py
git commit -m "feat(routing): add RoutingRepository, Redis generation cache, bundles, and dual-mode subscription adapters"
```

---

### Task 5: Unified `AccountPool` (Soft Session Affinity + 3-Tier Independence + `SUM(cost_usd)`) & `GitHubAccountPool`

**Files:**
- Modify: `src/tlmc/accounts/models.py`
- Modify: `src/tlmc/accounts/selector.py`
- Modify: `src/tlmc/accounts/pool.py`
- Modify: `src/tlmc/accounts/onboarding.py`
- Create: `src/tlmc/github_pool.py`
- Modify: `src/tlmc/sync/run.py`
- Modify: `src/tlmc/submitter.py`
- Test: `tests/test_routing_pool_and_github_pool.py`

**Interfaces:**
- Produces:
  - `AccountPool.acquire_agent(role: Literal["triage", "prover", "reviewer", "rework"], *, affinity_account_id: uuid.UUID | None = None, affinity_provider_id: str | None = None, affinity_coding_agent: str | None = None, affinity_session_id: str | None = None, pinned_profile_name: str | None = None, pinned_account_id: uuid.UUID | None = None, last_prover_provider_id: str | None = None, last_prover_model: str | None = None) -> tuple[AccountLease | None, str | None, datetime | None]` (where `AccountLease` includes `resume_session: str | None` and `model_pricing: ModelPricing | None`).
  - `AccountPool.hydrate_cost_usd(account_id: uuid.UUID, now: datetime) -> tuple[float, float]` using `SELECT COALESCE(SUM(AgentRun.cost_usd), 0)`.
  - `GitHubAccountPool`: `.acquire_sync()`, `.acquire_submit()`, `.active_submit_targets()`, `.test_token()`, `.release()`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_routing_pool_and_github_pool.py`:
```python
from __future__ import annotations

import uuid

import fakeredis
import pytest
from sqlalchemy import create_engine, event

from tlmc.accounts.crypto import MasterKeyRing, generate_master_key
from tlmc.accounts.models import BundleAccountEntry
from tlmc.accounts.onboarding import upsert_account_entry
from tlmc.accounts.pool import AccountPool
from tlmc.config import Settings
from tlmc.db.models import AgentRun, Base
from tlmc.db.session import session_scope, utcnow
from tlmc.github_pool import GitHubAccountPool
from tlmc.redis_state import RedisState
from tlmc.routing.cache import RoutingSnapshotCache
from tlmc.routing.presets import seed_builtin_routing
from tlmc.routing.repo import RoutingRepository


@pytest.fixture
def pool_env(tmp_path):
    eng = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})

    @event.listens_for(eng, "connect")
    def _fk(c, _):
        c.cursor().execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(eng)
    with session_scope(eng) as s:
        seed_builtin_routing(s)
    rs = RedisState(fakeredis.FakeRedis())
    ring = MasterKeyRing.from_sources(None, generate_master_key(), None)
    cache = RoutingSnapshotCache(eng, rs)
    repo = RoutingRepository(eng, cache)
    settings = Settings(
        max_parallel=4,
        dry_run=True,
        upstream_repo="RSI-Labs/The-Last-Math-Competition",
        lean={"toolchain": "leanprover/lean4:v4.37.1", "mathlib_tag": "v4.37.1", "build_semaphore": 2},
    )
    pool = AccountPool(eng, lambda: settings, rs, ring, tmp_path / "sandboxes", routing_cache=cache)
    gh_pool = GitHubAccountPool(eng, rs, ring)
    return eng, rs, ring, repo, pool, gh_pool


def test_soft_affinity_reuses_healthy_account_and_fails_over_when_budget_exhausted(pool_env):
    eng, _rs, ring, repo, pool, _gh = pool_env
    repo.create_provider("deepseek", "DeepSeek", "openai_chat", "https://api.deepseek.com/v1", actor="test")
    repo.upsert_model("deepseek", "deepseek-reasoner", input_per_1m_usd=1.0, output_per_1m_usd=2.0, actor="test")
    repo.upsert_profile("ds-r1", "opencode", "deepseek", "deepseek-reasoner", "high", [], actor="test")
    repo.update_role_route("prover", steps=["ds-r1"], actor="test")

    a1 = upsert_account_entry(
        eng, pool.rs, ring, pool._sandboxes_dir,
        BundleAccountEntry(name="ds-1", provider_id="deepseek", auth_method="api_key", priority=100,
                           max_concurrent=2, daily_budget_usd=5.0, credentials={"api_key": "k1"}),
    )
    a2 = upsert_account_entry(
        eng, pool.rs, ring, pool._sandboxes_dir,
        BundleAccountEntry(name="ds-2", provider_id="deepseek", auth_method="api_key", priority=50,
                           max_concurrent=2, daily_budget_usd=5.0, credentials={"api_key": "k2"}),
    )

    # Even though ds-2 has higher priority (50 < 100), soft affinity keeps ds-1 with --resume sess-abc while healthy
    lease1, err, _ = pool.acquire_agent(
        "prover",
        affinity_account_id=a1.id,
        affinity_provider_id="deepseek",
        affinity_coding_agent="opencode",
        affinity_session_id="sess-abc",
    )
    assert err is None and lease1 is not None
    assert lease1.account.id == a1.id
    assert lease1.resume_session == "sess-abc"
    pool.release_agent(lease1)

    # Exhaust ds-1 daily USD budget ($5.50 >= $5.00) -> automatically fails over to ds-2 with fresh session (None)!
    with session_scope(eng) as s:
        s.add(AgentRun(account_id=a1.id, provider_id="deepseek", agent="opencode", role="prover",
                       command=["opencode"], started_at=utcnow(), cost_usd=5.50))

    lease2, err2, _ = pool.acquire_agent(
        "prover",
        affinity_account_id=a1.id,
        affinity_provider_id="deepseek",
        affinity_coding_agent="opencode",
        affinity_session_id="sess-abc",
    )
    assert err2 is None and lease2 is not None
    assert lease2.account.id == a2.id
    assert lease2.resume_session is None
    pool.release_agent(lease2)


def test_distinct_provider_vs_distinct_model_review_independence_and_github_pool(pool_env):
    eng, _rs, ring, repo, pool, gh_pool = pool_env
    repo.create_provider("openrouter", "OpenRouter", "openai_chat", "https://openrouter.ai/api/v1", actor="test")
    repo.upsert_profile("or-claude", "opencode", "openrouter", "anthropic/claude-opus-4-6", "high", [], actor="test")
    repo.update_role_route("reviewer", steps=["or-claude"], actor="test")
    upsert_account_entry(
        eng, pool.rs, ring, pool._sandboxes_dir,
        BundleAccountEntry(name="or-1", provider_id="openrouter", auth_method="api_key", priority=100,
                           max_concurrent=2, credentials={"api_key": "orkey"}),
    )

    # Under default distinct_provider, openrouter == openrouter is blocked
    blocked, reason, _ = pool.acquire_agent("reviewer", last_prover_provider_id="openrouter", last_prover_model="deepseek/deepseek-r1")
    assert blocked is None and "provider" in (reason or "")

    # Switch independence to distinct_model -> same aggregator provider openrouter with different model succeeds!
    pool._settings_fn().review.independence = "distinct_model"
    allowed, err, _ = pool.acquire_agent("reviewer", last_prover_provider_id="openrouter", last_prover_model="deepseek/deepseek-r1")
    assert err is None and allowed is not None
    pool.release_agent(allowed)

    # Dedicated GitHub pool
    gh_rec = gh_pool.upsert_account(
        name="gh-main",
        github_id="alice",
        fork_repo="alice/The-Last-Math-Competition",
        token="ghp_test_token",
        can_sync=True,
        can_submit=True,
    )
    assert gh_rec.github_id == "alice"
    gh_lease, gh_err, _ = gh_pool.acquire("submit")
    assert gh_err is None and gh_lease is not None
    assert gh_pool.active_submit_targets() == [("alice", "alice/The-Last-Math-Competition", "ghp_test_token", gh_rec.id, "gh-main")]
    gh_pool.release(gh_lease)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_routing_pool_and_github_pool.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'tlmc.github_pool'`).

- [ ] **Step 3: Implement `selector.py`, `AccountPool`, `onboarding.py`, `GitHubAccountPool`, `sync/run.py`, and `submitter.py`**

1. Refactor `src/tlmc/accounts/models.py` and `src/tlmc/accounts/selector.py` to remove `Account.roles`, `Account.supported_models()`, and `github` special cases; implement soft-affinity prioritization and 3-tier review independence (`distinct_provider` | `distinct_model` | `none`).
2. Update `src/tlmc/accounts/pool.py` to consume `RoutingSnapshotCache`, resolve adapters dynamically per `ProviderRow`, attach `ModelPricing` and `resume_session` to `AccountLease`, and hydrate USD spend via `SELECT COALESCE(SUM(AgentRun.cost_usd), 0)`.
3. Create `src/tlmc/github_pool.py` managing `tlmc.github_accounts` encryption, Redis concurrency leases, rate-limit tracking, and `active_submit_targets()`, and wire `src/tlmc/sync/run.py` + `src/tlmc/submitter.py` to `GitHubAccountPool`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_routing_pool_and_github_pool.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tlmc/accounts/ src/tlmc/github_pool.py src/tlmc/sync/run.py src/tlmc/submitter.py tests/test_routing_pool_and_github_pool.py
git commit -m "feat(pool): unify AccountPool with soft session affinity, SUM(cost_usd), and dedicated GitHubAccountPool"
```

---

### Task 6: `Worker` Soft Session Affinity, `triage.py`, `ManagedAgentSummarizer` (`rework`) & Removal of `single_account` Fallback

**Files:**
- Modify: `src/tlmc/wiring.py`
- Modify: `src/tlmc/worker.py`
- Modify: `src/tlmc/triage.py`
- Modify: `src/tlmc/rework/summarizer.py`
- Modify: `src/tlmc/rework/service.py`
- Modify: `src/tlmc/services/scheduler.py`
- Modify: `src/tlmc/services/resumer.py`
- Test: `tests/test_worker_soft_affinity_and_rework.py`

**Interfaces:**
- Produces:
  - Managed-only `Worker` persisting `cache_write_30m_tokens`, `cache_write_12h_tokens`, `cost_usd`, and `account_name_snapshot` on every `AgentRun`, updating `task.affinity_*` and `task.last_prover_*`, and pausing cleanly with an actionable message when no healthy account is available.
  - `ManagedAgentSummarizer(account_pool: AccountPool, runner_factory: Callable[[AccountLease], AgentRunner], settings_fn: Callable[[], Settings], engine: Engine, redis_state: RedisState, workdir_base: Path | None = None)` leasing `role="rework"` and recording `AgentRun` + `cost_usd`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_worker_soft_affinity_and_rework.py`:
```python
from __future__ import annotations

import json
from pathlib import Path

import fakeredis
from sqlalchemy import create_engine, event, select

from tlmc.accounts.crypto import MasterKeyRing, generate_master_key
from tlmc.accounts.models import BundleAccountEntry
from tlmc.accounts.onboarding import upsert_account_entry
from tlmc.accounts.pool import AccountPool
from tlmc.agents.base import AgentRequest, AgentResult
from tlmc.config import Settings
from tlmc.db.models import AgentRun, Base, Problem, Task
from tlmc.db.session import session_scope, utcnow
from tlmc.redis_state import RedisState
from tlmc.rework.summarizer import ManagedAgentSummarizer
from tlmc.routing.cache import RoutingSnapshotCache
from tlmc.routing.presets import seed_builtin_routing
from tlmc.routing.repo import RoutingRepository


def test_managed_rework_summarizer_leases_rework_role_and_persists_cost_usd(tmp_path):
    eng = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})

    @event.listens_for(eng, "connect")
    def _fk(c, _):
        c.cursor().execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(eng)
    with session_scope(eng) as s:
        seed_builtin_routing(s)
    rs = RedisState(fakeredis.FakeRedis())
    ring = MasterKeyRing.from_sources(None, generate_master_key(), None)
    cache = RoutingSnapshotCache(eng, rs)
    repo = RoutingRepository(eng, cache)
    settings = Settings(
        max_parallel=2,
        dry_run=True,
        upstream_repo="RSI-Labs/The-Last-Math-Competition",
        lean={"toolchain": "leanprover/lean4:v4.37.1", "mathlib_tag": "v4.37.1", "build_semaphore": 1},
    )
    pool = AccountPool(eng, lambda: settings, rs, ring, tmp_path / "sandboxes", routing_cache=cache)

    repo.create_provider("deepseek", "DeepSeek", "openai_chat", "https://api.deepseek.com/v1", actor="test")
    repo.upsert_model(
        "deepseek",
        "deepseek-chat",
        input_per_1m_usd=0.30,
        output_per_1m_usd=1.20,
        cache_write_12h_per_1m_usd=0.50,
        actor="test",
    )
    repo.upsert_profile("ds-triage", "opencode", "deepseek", "deepseek-chat", "low", [], actor="test")
    repo.update_role_route("triage", steps=["ds-triage"], actor="test")
    # rework defaults to follow_role='triage'
    upsert_account_entry(
        eng, rs, ring, pool._sandboxes_dir,
        BundleAccountEntry(name="ds-triage-acct", provider_id="deepseek", auth_method="api_key",
                           priority=100, max_concurrent=2, credentials={"api_key": "k-sum"}),
    )

    class _FakeSummarizerRunner:
        name = "opencode"

        def run(self, req: AgentRequest) -> AgentResult:
            (Path(req.cwd) / "rejection.json").write_text(
                json.dumps({"category": "axioms", "summary": "Used sorryAx", "action_items": ["Remove sorry"]}),
                encoding="utf-8",
            )
            now = utcnow()
            return AgentResult(
                agent="opencode",
                command=["opencode"],
                exit_code=0,
                session_id="s-sum",
                failure=None,
                failure_code=None,
                reset_at=None,
                output_text="DONE",
                started_at=now,
                ended_at=now,
                input_tokens=200_000,
                output_tokens=50_000,
                cache_miss_tokens=100_000,
                cache_hit_tokens=0,
                cache_write_30m_tokens=0,
                cache_write_12h_tokens=100_000,
            )

    summarizer = ManagedAgentSummarizer(
        account_pool=pool,
        runner_factory=lambda _lease: _FakeSummarizerRunner(),
        settings_fn=lambda: settings,
        engine=eng,
        redis_state=rs,
        workdir_base=tmp_path,
    )
    out = summarizer.summarize({"comments": [{"body": "axiom sorryAx detected"}]})
    assert out.known is True
    assert out.category == "axioms"

    with session_scope(eng) as s:
        run = s.scalar(select(AgentRun).where(AgentRun.role == "rework"))
        assert run is not None
        assert run.account_name_snapshot == "ds-triage-acct"
        assert run.cache_write_12h_tokens == 100_000
        # 0.1M * 0.30 ($0.03) + 0.1M * 0.50 ($0.05) + 0.05M * 1.20 ($0.06) = $0.14
        assert abs(run.cost_usd - 0.14) < 1e-6
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_worker_soft_affinity_and_rework.py -v`
Expected: FAIL (`ImportError: cannot import name 'ManagedAgentSummarizer' from 'tlmc.rework.summarizer'`).

- [ ] **Step 3: Wire `Worker`, `triage.py`, `rework`, `scheduler.py`, `resumer.py`, and `wiring.py` to managed-only `RoutingEngine`**

1. Update `src/tlmc/worker.py` to remove `_managed()` and `_gate()`, always leasing through `AccountPool.acquire_agent("prover" | "reviewer")`, applying Soft Session Affinity (`task.affinity_*` + `task.pinned_*`), enforcing `settings.review.independence` via `task.last_prover_provider_id` / `task.last_prover_model`, and persisting `cache_write_30m_tokens`, `cache_write_12h_tokens`, `cost_usd`, and `account_name_snapshot` on `AgentRun` and `Round`.
2. Update `src/tlmc/triage.py`, `src/tlmc/rework/summarizer.py` (`ManagedAgentSummarizer`), `src/tlmc/rework/service.py`, `src/tlmc/services/scheduler.py`, `src/tlmc/services/resumer.py`, and `src/tlmc/wiring.py` to use `AccountPool` + `RoutingSnapshotCache` + `GitHubAccountPool`, and update legacy unit tests in `tests/` whose fixtures constructed pre-v2 `Settings` or `Account` rows.

- [ ] **Step 4: Run full Stage 1 unit test suite**

Run: `ruff check src tests migrations && .venv/bin/pytest`
Expected: PASS across the entire `AutoSolver` unit test suite.

- [ ] **Step 5: Commit**

```bash
git add src/ tests/
git commit -m "feat(worker): switch worker, triage, and pr-rework to soft session affinity and managed routing engine"
```
