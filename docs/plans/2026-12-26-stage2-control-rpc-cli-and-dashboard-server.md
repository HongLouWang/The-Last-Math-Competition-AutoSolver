# Stage 2 — Control RPC, Flattened CLI & Dashboard Server Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Expose full CRUD, connection testing, `/models` discovery, 6-rate pricing updates, redacted topology export/import, revision history, dedicated GitHub pool governance, and task debug `pin`/`unpin` across the HMAC-signed Redis Streams control channel (`src/tlmc/control/`), the flattened `tlmc` CLI (`src/tlmc/cli.py`), and the Django `Dashboard-Server` REST facade (`dashboard/facade.py`).

**Architecture:** `src/tlmc/control/` adds modular handlers (`providers_ops.py`, `routing_ops.py`, `github_ops.py`) alongside slimmed `accounts_ops.py`, `config_store.py`, `actions.py`, `queries.py`, and `ctx_ops.py`, all backed by `RoutingRepository`, `AccountPool`, and `GitHubAccountPool` from Stage 1. `Dashboard-Server` maps `/api/v1/{routing,providers,accounts,profiles,roles,github-accounts,tasks}` 1:1 to control actions (using query parameters `?model_id=...` on model deletion so slashed model IDs like `deepseek/deepseek-r1` never trigger Apache/Nginx `%2F` path rejection) while redacting all secret keys in SQLite `AuditLog`.

**Tech Stack:** Python 3.12, Typer, Rich, Pydantic v2, SQLAlchemy 2.0, Redis-py, Fakeredis, HTTPX, Django >= 5.2, Pytest, Django `TestCase`.

**Spec:** `docs/design/2026-12-26-unified-ai-routing-and-account-design.md` (§6.1–§6.3, §8.2–§8.3)

## Global Constraints

- **Zero solver HTTP ports:** All control operations execute exclusively inside `tlmc run control` over HMAC-SHA256 signed Redis Streams (`tlmc:ctl:*`).
- **Zero secret serialization on read/RPC export:** `encrypted_credentials`, `encrypted_token`, `credentials_sha256`, `token_sha256`, `api_key`, `coding_plan_key`, `monitor_api_key`, `oauth_token`, and `token` must never appear in any control RPC response or `AuditLog` body. `routing.export` over RPC/HTTP forces `include_encrypted_secrets=False`; encrypted secret bundles are strictly CLI-only (`tlmc routing export --with-encrypted-secrets`).
- **Explicit `0.0` vs `None` pricing preservation:** `ModelPricingBody` must preserve explicit `0.0` (`$0.00 / 1M tokens`) separately from `None` (`Fallback`), never stripping `0.0` values when serializing or saving `ProviderModel` rows.
- **Apache/Nginx slash safety:** Never embed `model_id` (which may contain `/` such as `deepseek/deepseek-r1`) inside a URL path segment; pass `model_id` via query string (`DELETE /api/v1/providers/<id>/models?model_id=...`) or JSON body.
- **At-most-once write safety:** `tasks.pin` and `tasks.unpin` reject with `409 task_running` if `ctx.redis_state.is_alive(str(task_id))` is true.

## File Structure

```text
The-Last-Math-Competition-AutoSolver/
  src/tlmc/
    config_store.py                           # Modify: slim EDITABLE & PROTECTED to static system knobs
    task_ops.py                               # Modify: replace rebind_task_account & sync_tasks_policy with pin_task & unpin_task
    accounts/
      connection_test.py                      # Modify: probe against ProviderRow (protocol, base_url, custom_headers) + /models discovery helper
    control/
      __init__.py                             # Modify: import providers_ops, routing_ops, github_ops in register_all()
      providers_ops.py                        # Create: routing.capabilities, providers.list/create/update/delete/discover_models/upsert_model/delete_model
      routing_ops.py                          # Create: profiles.list/create/update/delete, roles.list/update, routing.export/import/revisions
      github_ops.py                           # Create: github.list/create/update/enable/disable/test/remove
      accounts_ops.py                         # Modify: inference-only accounts CRUD, Coding Plan key support, remove roles/models/pricing/github
      actions.py                              # Modify: register tasks.pin & tasks.unpin; remove tasks.rebind_account & tasks.sync_policy
      queries.py                              # Modify: project task affinity_*/pinned_*/last_prover_*, role slots, managed quota payload
      ctx_ops.py                              # Modify: project cache_write_30m_tokens, cache_write_12h_tokens, cost_usd, account_name_snapshot
    cli.py                                    # Modify: add provider_app, profile_app, role_app, github_app, routing_app; update account_app & task_app
  tests/
    test_control_providers_and_routing.py     # Create
    test_control_accounts_and_github.py       # Create
    test_control_tasks_and_ctx_v2.py          # Create
    test_cli_unified_routing.py               # Create

The-Last-Math-Competition-AutoSolver-Dashboard-Server/
  dashboard/
    facade.py                                 # Modify: add routing/providers/profiles/roles/github-accounts/tasks.pin|unpin routes & redaction keys
  dashboard/tests/
    test_facade_routing_v3.py                 # Create
```

---

### Task 1 (`AutoSolver`): Slimmed `config_store.py`, `/models` Discovery & `providers_ops.py`

**Files:**
- Modify: `src/tlmc/config_store.py`
- Modify: `src/tlmc/accounts/connection_test.py`
- Create: `src/tlmc/control/providers_ops.py`
- Modify: `src/tlmc/control/__init__.py`
- Test: `tests/test_control_providers_and_routing.py`

**Interfaces:**
- Produces:
  - `discover_provider_models(protocol: str, base_url: str, api_key: str, custom_headers: dict[str, str] | None = None) -> list[str]` in `src/tlmc/accounts/connection_test.py`.
  - Control actions:
    - `routing.capabilities` (`{}`) -> `{coding_agents, open_coding_agents, native_thinking_efforts, agy_tier_suffixes, builtin_providers, metered_presets}`
    - `providers.list` (`{}`) -> `{items: [...]}` (each item includes `models: [...]` with all 6 nullable price fields, `accounts_count`, `profiles_count`)
    - `providers.create` (`{id, display_name, protocol, base_url, custom_headers={}, enabled=True, models=[]}`)
    - `providers.update` (`{id, display_name?, protocol?, base_url?, custom_headers?, enabled?}`)
    - `providers.delete` (`{id}`) -> `409 in_use` on `InUseError`
    - `providers.discover_models` (`{provider_id, account_name?, api_key?, save=True}`) -> `{discovered: [...], added_count: int, models: [...]}`
    - `providers.upsert_model` (`{provider_id, model_id, display_name?, input_per_1m_usd?, output_per_1m_usd?, cache_hit_per_1m_usd?, cache_miss_per_1m_usd?, cache_write_30m_per_1m_usd?, cache_write_12h_per_1m_usd?}`)
    - `providers.delete_model` (`{provider_id, model_id}`) -> `409 in_use` on `InUseError`

- [ ] **Step 1: Write the failing test**

Create `tests/test_control_providers_and_routing.py`:
```python
from __future__ import annotations

from types import SimpleNamespace

import fakeredis
import pytest
from sqlalchemy import create_engine, event

from tlmc.config import load_settings, repo_root
from tlmc.control import register_all
from tlmc.control.registry import ACTIONS, ControlError
from tlmc.db.models import Base
from tlmc.db.session import session_scope
from tlmc.redis_state import RedisState
from tlmc.routing.cache import RoutingSnapshotCache
from tlmc.routing.presets import seed_builtin_routing


@pytest.fixture
def ctl_ctx(tmp_path):
    register_all()
    eng = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})

    @event.listens_for(eng, "connect")
    def _fk(c, _):
        c.cursor().execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(eng)
    with session_scope(eng) as s:
        seed_builtin_routing(s)
    rs = RedisState(fakeredis.FakeRedis())
    settings = load_settings(repo_root() / "config.example.json")
    cache = RoutingSnapshotCache(eng, rs)
    return SimpleNamespace(
        engine=eng,
        redis_state=rs,
        settings=settings,
        settings_fn=lambda: settings,
        routing_cache=cache,
        secrets_path=tmp_path / "sk.json",
    )


def test_providers_crud_and_six_rate_model_pricing_preserves_explicit_zero(ctl_ctx):
    cap_act = ACTIONS["routing.capabilities"]
    caps = cap_act.handler(ctl_ctx, cap_act.model(), "sess-1")
    assert "deepseek" in {p["preset_id"] for p in caps["metered_presets"]}

    c_act = ACTIONS["providers.create"]
    created = c_act.handler(
        ctl_ctx,
        c_act.model(
            id="openrouter",
            display_name="OpenRouter",
            protocol="openai_chat",
            base_url="https://openrouter.ai/api/v1",
            custom_headers={"X-Title": "TLMC"},
        ),
        "sess-1",
    )
    assert created["provider"]["id"] == "openrouter"

    m_act = ACTIONS["providers.upsert_model"]
    upserted = m_act.handler(
        ctl_ctx,
        m_act.model(
            provider_id="openrouter",
            model_id="deepseek/deepseek-r1",
            input_per_1m_usd=0.55,
            output_per_1m_usd=2.19,
            cache_hit_per_1m_usd=0.14,
            cache_miss_per_1m_usd=None,
            cache_write_30m_per_1m_usd=0.0,
            cache_write_12h_per_1m_usd=0.55,
        ),
        "sess-1",
    )
    m = upserted["model"]
    assert m["cache_write_30m_per_1m_usd"] == 0.0
    assert m["cache_write_12h_per_1m_usd"] == 0.55
    assert m["cache_miss_per_1m_usd"] is None

    # Built-in subscription provider cannot be deleted
    d_act = ACTIONS["providers.delete"]
    with pytest.raises(ControlError) as exc:
        d_act.handler(ctl_ctx, d_act.model(id="agy"), "sess-1")
    assert exc.value.status == 409
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_control_providers_and_routing.py -v`
Expected: FAIL (`KeyError: 'routing.capabilities'`).

- [ ] **Step 3: Implement slimmed `config_store.py`, `discover_provider_models`, and `providers_ops.py`**

1. Update `EDITABLE` and `PROTECTED` in `src/tlmc/config_store.py` to remove `agent_profiles*`, `prover.*`, `reviewer.*`, `quota.*`, `github_id`, `fork_repo`, `accounts.selection_policy`, and `accounts.github_min_remaining`, keeping `triage.batch_size`, `review.{mode,max_rounds,independence}`, `accounts.{quota_cache_seconds,refresh_*,rate_limit_*}`, and the static daemon/isolation settings.
2. Add `discover_provider_models(protocol, base_url, api_key, custom_headers)` in `src/tlmc/accounts/connection_test.py` (calling `GET {base_url}/models` for `openai_chat`/`openai_responses`, `GET {base_url}/v1/models` with `x-api-key` + `anthropic-version: 2023-06-01` for `anthropic_messages`, and `GET {base_url}/models` with `x-goog-api-key` for `gemini`).
3. Create `src/tlmc/control/providers_ops.py` and register it in `src/tlmc/control/__init__.py`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_control_providers_and_routing.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tlmc/config_store.py src/tlmc/accounts/connection_test.py src/tlmc/control/providers_ops.py src/tlmc/control/__init__.py tests/test_control_providers_and_routing.py
git commit -m "feat(control): slim config_store and add providers/models 6-rate pricing & discovery RPCs"
```

---

### Task 2 (`AutoSolver`): `routing_ops.py` (`profiles.*`, `roles.*`, `routing.export|import|revisions`)

**Files:**
- Create: `src/tlmc/control/routing_ops.py`
- Modify: `src/tlmc/control/__init__.py`
- Modify: `tests/test_control_providers_and_routing.py`

**Interfaces:**
- Produces:
  - `profiles.list` (`{}`) -> `{items: [{name, coding_agent, provider_id, provider_kind, model_id, thinking_effort, description, allowed_accounts, referenced_by_roles}]}`
  - `profiles.create` (`{name, coding_agent, provider_id, model_id, thinking_effort?, description?, allowed_accounts=[]}`)
  - `profiles.update` (`{name, new_name?, coding_agent?, provider_id?, model_id?, thinking_effort?, description?, allowed_accounts?}`)
  - `profiles.delete` (`{name}`) -> `409 in_use` when referenced by any `RoleRouteStep`
  - `roles.list` (`{}`) -> `{items: [{role, enabled, follow_role, effective_steps, steps, selection_policy, weekly_min, five_hour_min, timeout_hours, extra_options, available_slots}]}`
  - `roles.update` (`{role, enabled?, follow_role?, steps?, selection_policy?, weekly_min?, five_hour_min?, timeout_hours?, extra_options?}`)
  - `routing.export` (`{}`) -> `{bundle: {...}}` (strictly redacted, zero secrets)
  - `routing.import` (`{bundle: {...}, overwrite=False}`) -> `{summary: {...}}`
  - `routing.revisions` (`{limit=50, offset=0}`) -> `{total, items}`

- [ ] **Step 1: Append failing tests for `profiles.*`, `roles.*`, and `routing.*` in `tests/test_control_providers_and_routing.py`**

```python
def test_profiles_roles_and_redacted_export_rpc(ctl_ctx):
    p_create = ACTIONS["providers.create"]
    p_create.handler(
        ctl_ctx,
        p_create.model(id="deepseek", display_name="DeepSeek", protocol="openai_chat", base_url="https://api.deepseek.com/v1"),
        "sess-1",
    )

    prof_create = ACTIONS["profiles.create"]
    res = prof_create.handler(
        ctl_ctx,
        prof_create.model(
            name="ds-prover",
            coding_agent="opencode",
            provider_id="deepseek",
            model_id="deepseek-reasoner",
            thinking_effort="max",
        ),
        "sess-1",
    )
    assert res["profile"]["model_id"] == "deepseek-reasoner"

    role_upd = ACTIONS["roles.update"]
    updated_role = role_upd.handler(
        ctl_ctx,
        role_upd.model(
            role="prover",
            steps=["ds-prover", "zcode-glm-max"],
            selection_policy="most_headroom",
            weekly_min=0.05,
            five_hour_min=0.12,
            timeout_hours=36.0,
        ),
        "sess-1",
    )
    assert updated_role["role"]["steps"] == ["ds-prover", "zcode-glm-max"]

    prof_del = ACTIONS["profiles.delete"]
    with pytest.raises(ControlError) as exc:
        prof_del.handler(ctl_ctx, prof_del.model(name="ds-prover"), "sess-1")
    assert exc.value.status == 409

    exp_act = ACTIONS["routing.export"]
    exported = exp_act.handler(ctl_ctx, exp_act.model(), "sess-1")
    assert "accounts" not in exported["bundle"]
    assert any(p["name"] == "ds-prover" for p in exported["bundle"]["profiles"])
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_control_providers_and_routing.py -v`
Expected: FAIL (`KeyError: 'profiles.create'`).

- [ ] **Step 3: Implement `src/tlmc/control/routing_ops.py` and register in `src/tlmc/control/__init__.py`**

Implement `profiles.*`, `roles.*`, `routing.export` (forcing `include_encrypted_secrets=False` and rejecting any `routing.import` payload containing `accounts` or `github_accounts` keys over RPC with `422 secrets_disallowed_over_rpc`), and `routing.revisions`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_control_providers_and_routing.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tlmc/control/routing_ops.py src/tlmc/control/__init__.py tests/test_control_providers_and_routing.py
git commit -m "feat(control): add profiles, role routes, redacted bundle export/import, and routing revisions RPCs"
```

---

### Task 3 (`AutoSolver`): Inference-Only `accounts_ops.py`, Dedicated `github_ops.py`, `tasks.pin|unpin` & 6-Bucket `ctx_ops.py`

**Files:**
- Modify: `src/tlmc/control/accounts_ops.py`
- Create: `src/tlmc/control/github_ops.py`
- Modify: `src/tlmc/task_ops.py`
- Modify: `src/tlmc/control/actions.py`
- Modify: `src/tlmc/control/queries.py`
- Modify: `src/tlmc/control/ctx_ops.py`
- Modify: `src/tlmc/control/__init__.py`
- Test: `tests/test_control_accounts_and_github.py`
- Test: `tests/test_control_tasks_and_ctx_v2.py`

**Interfaces:**
- Produces:
  - Inference-only `accounts.list`, `accounts.get`, `accounts.create` (`{name, provider_id, auth_method?, api_key?, coding_plan_key?, monitor_api_key?, oauth_token?, region?, priority=100, max_concurrent=2, weekly_min?, five_hour_min?, daily_token_limit?, weekly_token_limit?, daily_budget_usd?, weekly_budget_usd?, daily_request_limit?, overwrite=False}`), `accounts.update`, `accounts.test_connection`, `accounts.enable|disable|refresh|refresh_all|remove|import_ambient`, `accounts.login.{start,status,input,cancel}`.
  - `github.list`, `github.create`, `github.update`, `github.enable`, `github.disable`, `github.test`, `github.remove`.
  - `tasks.pin` (`{task_id, profile_name, account_name?}`) and `tasks.unpin` (`{task_id}`).
  - Updated `ctx.runs` (`cost_usd`, `cache_write_30m_tokens`, `cache_write_12h_tokens`, `account_name_snapshot`, `provider_id`) and `ctx.steps` (`cache_write_30m_tokens`, `cache_write_12h_tokens`).

- [ ] **Step 1: Write failing tests in `tests/test_control_accounts_and_github.py` and `tests/test_control_tasks_and_ctx_v2.py`**

Create `tests/test_control_accounts_and_github.py`:
```python
from __future__ import annotations

from types import SimpleNamespace

import fakeredis
import pytest
from sqlalchemy import create_engine, event

from tlmc.config import load_settings, repo_root
from tlmc.control import register_all
from tlmc.control.registry import ACTIONS
from tlmc.db.models import Base
from tlmc.db.session import session_scope
from tlmc.redis_state import RedisState
from tlmc.routing.cache import RoutingSnapshotCache
from tlmc.routing.presets import seed_builtin_routing


@pytest.fixture
def acct_ctx(tmp_path):
    register_all()
    eng = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})

    @event.listens_for(eng, "connect")
    def _fk(c, _):
        c.cursor().execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(eng)
    with session_scope(eng) as s:
        seed_builtin_routing(s)
    rs = RedisState(fakeredis.FakeRedis())
    settings = load_settings(repo_root() / "config.example.json")
    return SimpleNamespace(
        engine=eng,
        redis_state=rs,
        settings=settings,
        settings_fn=lambda: settings,
        routing_cache=RoutingSnapshotCache(eng, rs),
        secrets_path=tmp_path / "sk.json",
        sandboxes_dir=tmp_path / "accounts",
    )


def test_zai_sub_coding_plan_account_and_dedicated_github_account_crud(acct_ctx):
    create_acct = ACTIONS["accounts.create"]
    res = create_acct.handler(
        acct_ctx,
        create_acct.model(
            name="zai-plan-1",
            provider_id="zai_sub",
            auth_method="coding_plan_key",
            coding_plan_key="zai-cp-secret",
            region="global",
            weekly_min=0.05,
            five_hour_min=0.10,
        ),
        "sess-1",
    )
    acct = res["account"]
    assert acct["provider_id"] == "zai_sub"
    assert acct["provider_kind"] == "subscription"
    assert acct["auth_method"] == "coding_plan_key"
    assert set(acct["compatible_agents"]) == {"zcode", "opencode", "mcode"}
    assert "roles" not in acct
    assert "zai-cp-secret" not in str(acct)

    gh_create = ACTIONS["github.create"]
    gh_res = gh_create.handler(
        acct_ctx,
        gh_create.model(
            name="gh-primary",
            github_id="alice",
            fork_repo="alice/The-Last-Math-Competition",
            token="ghp_secret_pat",
            can_sync=True,
            can_submit=True,
        ),
        "sess-1",
    )
    gh = gh_res["github_account"]
    assert gh["github_id"] == "alice"
    assert gh["can_submit"] is True
    assert "ghp_secret_pat" not in str(gh)
```

Create `tests/test_control_tasks_and_ctx_v2.py` verifying `tasks.pin` / `tasks.unpin` (including `409` when `redis_state.is_alive(task_id)` is true) and `ctx.runs` / `ctx.steps` returning `cache_write_30m_tokens`, `cache_write_12h_tokens`, and `cost_usd`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_control_accounts_and_github.py tests/test_control_tasks_and_ctx_v2.py -v`
Expected: FAIL (`KeyError: 'github.create'` / `ValidationError` on `accounts.create`).

- [ ] **Step 3: Implement refactored `accounts_ops.py`, `github_ops.py`, `task_ops.py`, `actions.py`, `queries.py`, and `ctx_ops.py`**

1. Refactor `src/tlmc/control/accounts_ops.py` for inference-only accounts (`provider_id`, `provider_kind`, `auth_method`, `accounts.update` replacing `accounts.set_limits` while keeping `accounts.set_limits` as an alias only if needed internally — prefer clean `accounts.update`).
2. Create `src/tlmc/control/github_ops.py` implementing `github.list|create|update|enable|disable|test|remove`.
3. Replace `rebind_task_account` and `sync_tasks_policy` in `src/tlmc/task_ops.py` and `src/tlmc/control/actions.py` with `pin_task(ctx, task_id, profile_name, account_name=None)` and `unpin_task(ctx, task_id)`.
4. Project `cache_write_30m_tokens`, `cache_write_12h_tokens`, `cost_usd`, and `account_name_snapshot` in `src/tlmc/control/ctx_ops.py` and `src/tlmc/control/queries.py`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_control_accounts_and_github.py tests/test_control_tasks_and_ctx_v2.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tlmc/control/ src/tlmc/task_ops.py tests/test_control_accounts_and_github.py tests/test_control_tasks_and_ctx_v2.py
git commit -m "feat(control): split inference accounts from github pool, add task pin/unpin, and expose 6-bucket cache/cost metrics"
```

---

### Task 4 (`AutoSolver`): Flattened `tlmc` CLI Subcommand Groups

**Files:**
- Modify: `src/tlmc/cli.py`
- Modify: `src/tlmc/doctor.py`
- Test: `tests/test_cli_unified_routing.py`

**Interfaces:**
- Produces CLI subcommands:
  - `tlmc provider list | show | add | edit | remove | models | set-model | remove-model`
  - `tlmc account list | show | login | add | edit | test | refresh | enable | disable | remove | import-ambient`
  - `tlmc profile list | show | add | edit | rename | remove`
  - `tlmc role list | show | set`
  - `tlmc github list | add | edit | test | enable | disable | remove`
  - `tlmc routing export [-o FILE] [--with-encrypted-secrets] | import -i FILE [--overwrite]`
  - `tlmc task pin <task_id> --profile <name> [--account <name>] | unpin <task_id>`

- [ ] **Step 1: Write the failing test**

Create `tests/test_cli_unified_routing.py` using `typer.testing.CliRunner` against an isolated SQLite + FakeRedis context to exercise `tlmc provider add --preset deepseek`, `tlmc provider set-model deepseek deepseek-reasoner --input-price 0.55 --output-price 2.19 --cache-write-30m-price 0 --cache-write-12h-price 0.55`, `tlmc profile add`, `tlmc role set`, `tlmc github add`, and `tlmc routing export` (both redacted and `--with-encrypted-secrets`).

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_cli_unified_routing.py -v`
Expected: FAIL (`No such command 'provider'`).

- [ ] **Step 3: Implement `provider_app`, `profile_app`, `role_app`, `github_app`, `routing_app`, and updated `account_app`/`task_app`/`doctor`**

Update `src/tlmc/cli.py` and `src/tlmc/doctor.py` so every command supports `--json` output and human-readable Rich tables.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_cli_unified_routing.py tests/test_cli.py tests/test_cli_json.py tests/test_doctor.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tlmc/cli.py src/tlmc/doctor.py tests/test_cli_unified_routing.py tests/test_cli.py tests/test_cli_json.py tests/test_doctor.py
git commit -m "feat(cli): add flattened provider, account, profile, role, github, and routing CLI command groups"
```

---

### Task 5 (`Dashboard-Server`): Django REST Facade Routes & Secret Redaction

**Files (in submodule `The-Last-Math-Competition-AutoSolver-Dashboard-Server`):**
- Modify: `dashboard/facade.py`
- Test: `dashboard/tests/test_facade_routing_v3.py`

**Interfaces:**
- Produces HTTP REST endpoints under `/api/v1/`:
  - `GET routing/capabilities` -> `routing.capabilities`
  - `GET routing/revisions` -> `routing.revisions`
  - `POST routing/export` -> `routing.export`
  - `POST routing/import` -> `routing.import`
  - `GET providers`, `POST providers`, `PUT providers/<id>`, `DELETE providers/<id>`, `POST providers/<id>/discover-models`, `PUT providers/<id>/models`, `DELETE providers/<id>/models` (`?model_id=...` query param)
  - `GET accounts`, `POST accounts`, `POST accounts/test-connection`, `POST accounts/import-ambient`, `POST accounts/refresh-all`, `POST accounts/login/start`, `GET/POST accounts/login/<session_id>[/input|/cancel]`, `GET accounts/<name>`, `PUT accounts/<name>`, `POST accounts/<name>/enable|disable|refresh`, `DELETE accounts/<name>`
  - `GET profiles`, `POST profiles`, `PUT profiles/<name>`, `DELETE profiles/<name>`
  - `GET roles`, `PUT roles/<role>` (`triage|prover|reviewer|rework`)
  - `GET github-accounts`, `POST github-accounts`, `POST github-accounts/test`, `PUT github-accounts/<name>`, `POST github-accounts/<name>/enable|disable`, `DELETE github-accounts/<name>`
  - `POST tasks/<uuid>/pin`, `POST tasks/<uuid>/unpin`
- Expands `_REDACTED_BODY_KEYS` to include `"coding_plan_key"` and `"monitor_api_key"` (and recursive dict redaction for nested objects) so `AuditLog` never stores plaintext secrets.

- [ ] **Step 1: Write the failing test**

Create `The-Last-Math-Competition-AutoSolver-Dashboard-Server/dashboard/tests/test_facade_routing_v3.py` testing:
1. `PUT /api/v1/providers/openrouter/models` and `DELETE /api/v1/providers/openrouter/models?model_id=deepseek%2Fdeepseek-r1` forward exact decoded `{"provider_id": "openrouter", "model_id": "deepseek/deepseek-r1"}` to `ControlClient`.
2. `POST /api/v1/accounts` with `coding_plan_key` and `monitor_api_key` and `POST /api/v1/github-accounts` with `token` redact all secret values to `"[REDACTED]"` in `AuditLog.objects.latest("id")`.
3. `PUT /api/v1/roles/prover`, `POST /api/v1/profiles`, and `POST /api/v1/tasks/<uuid>/pin` map cleanly to their control actions.

- [ ] **Step 2: Run test to verify it fails**

Run: `cd The-Last-Math-Competition-AutoSolver-Dashboard-Server && .venv/bin/python manage.py test dashboard.tests.test_facade_routing_v3`
Expected: FAIL (`404 Not Found` on `/api/v1/providers/...` and `/api/v1/roles/prover`).

- [ ] **Step 3: Update `ROUTES`, query/body merging for `DELETE`, and recursive `_redact_audit_payload` in `dashboard/facade.py`**

1. Update `ROUTES` in `dashboard/facade.py` to add the new endpoints and remove retired `tasks/sync-policy` and `tasks/<id>/rebind-account`.
2. Ensure `DELETE` requests merge `_coerce_query(request.GET)` with optional JSON body and regex `param_map` so `DELETE /api/v1/providers/openrouter/models?model_id=deepseek%2Fdeepseek-r1` populates `{"provider_id": "openrouter", "model_id": "deepseek/deepseek-r1"}`.
3. Expand `_REDACTED_BODY_KEYS` with `"coding_plan_key"` and `"monitor_api_key"` and redact recursively across nested dicts/lists.

- [ ] **Step 4: Run full Dashboard-Server & AutoSolver verification**

Run:
```bash
cd The-Last-Math-Competition-AutoSolver-Dashboard-Server
ruff check . && .venv/bin/python manage.py check && .venv/bin/python manage.py test
cd ..
ruff check src tests && .venv/bin/pytest
```
Expected: PASS.

- [ ] **Step 5: Commit submodule and root repo**

```bash
cd The-Last-Math-Competition-AutoSolver-Dashboard-Server
git add dashboard/facade.py dashboard/tests/test_facade_routing_v3.py
git commit -m "feat(facade): add unified routing, 6-rate models, github pool, and task pin REST endpoints"
cd ..
git add The-Last-Math-Competition-AutoSolver-Dashboard-Server
git commit -m "chore(submodule): bump Dashboard-Server for unified AI routing REST facade"
```
