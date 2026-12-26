# Stage 4 — Terminal TUI Parity (`AI & Routing`, `GitHub`, Slimmed `Config` & 6-Bucket Cost Trace) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Upgrade `The-Last-Math-Competition-AutoSolver-Terminal` Textual TUI to 1:1 functional and visual parity with Stage 2 and Stage 3: replace `AccountsView` with the 4-tab `RoutingView` (`Providers & Models` with 6-rate model pricing modals, `Accounts`, `Profiles`, `Role Routing`), add `GitHubView` (`[g]` binding + Command Palette), slim `ConfigView` (removing `AgentProfilesModal`, `FallbackChainModal`, and `Sync All Tasks`), replace `RebindAccountModal` with `PinTaskModal`, and display 6-bucket cache-write metrics + `$cost_usd` in `AgentTracePane`.

**Architecture:** `AppShellScreen` (`src/tlmc_terminal/ui/shell.py`) updates `PRIMARY_ROUTES` so `[7]` opens `routing` (`AI & Routing`, aliasing legacy `"accounts"` history entries) and `[g]` opens `github` (`GitHub`). `RoutingView` uses Textual `TabbedContent` / `TabPane` across 4 tabs backed by `client.api_json(...)` against Stage 2 `/api/v1/{routing,providers,accounts,profiles,roles}` routes, preserving explicit `0.0` (`Free`) vs blank (`None` = `Fallback`) across all 6 model pricing inputs and 1:1 `en.py` / `zh.py` localization parity.

**Tech Stack:** Python 3.12, Textual, HTTPX, Pytest + `pytest-asyncio` (`app.run_test()` Textual `Pilot`).

**Spec:** `docs/design/2026-12-26-unified-ai-routing-and-account-design.md` (§4, §6.2, §7)

## Global Constraints

- **1:1 Bilingual Dictionary Parity:** Every key added to `src/tlmc_terminal/i18n/en.py` must have an exact counterpart in `src/tlmc_terminal/i18n/zh.py`, verified by `tests/test_i18n_and_utils.py`.
- **Explicit `0.0` vs Blank (`None`) Pricing Preservation:** `parse_nullable_rate(raw: str) -> float | None` returns `None` on `""`, `0.0` on `"0"` / `"0.0"`, and `float(raw)` otherwise across all 6 model price fields (`input`, `output`, `cache_hit`, `cache_miss`, `cache_write_30m`, `cache_write_12h`).
- **Slash-Safe Model Deletion:** Always call `await client.api_json("DELETE", f"providers/{quote(provider_id, safe='')}/models?{urlencode({'model_id': model_id})}")`.
- **Zero Secret Persistence:** Never write API keys, Coding Plan keys, OAuth tokens, or GitHub PATs to local terminal config files or logs; hold them solely in transient modal `Input(password=True)` widgets.

## File Structure

```text
The-Last-Math-Competition-AutoSolver-Terminal/
  src/tlmc_terminal/
    types.py                                # Modify: add ProviderItem, ProviderModelItem (6 rates), ProfileItem,
                                            #   RoleRouteItem, GitHubAccountItem, 6-bucket cache & cost_usd TypedDicts
    i18n/
      en.py                                 # Modify: add nav.routing, nav.github, routing.*, github.*, taskPin.*, trace cache keys
      zh.py                                 # Modify: 1:1 Simplified Chinese translations
    ui/
      shell.py                              # Modify: PRIMARY_ROUTES ([7] routing, [g] github), BINDINGS, Command Palette
      views/
        routing.py                          # Create: 4-tab RoutingView (Providers & Models, Accounts, Profiles, Role Routing)
        github.py                           # Create: GitHubView (upstream_repo banner + github_accounts DataTable & actions)
        accounts.py                         # Delete (superseded by routing.py Tab 2)
        config_fields.py                    # Modify: remove all 20+ legacy agent/profile/quota/github fields
        config.py                           # Modify: remove AgentProfilesModal, FallbackChainModal, and Sync All Tasks button
        task_detail.py                      # Modify: display Soft Affinity / Pinned state and open PinTaskModal
        overview.py                         # Modify: render managed role slot summary & per-account quota/budget table
      modals/
        provider_modal.py                   # Create: ProviderCreateEditModal (with preset selector) & ModelPricingModal (6 rates)
        account_modal.py                    # Create: unified subscription (headless OAuth / Coding Plan key) & metered API modal
        profile_modal.py                    # Create: ProfileEditModal (CLI, Provider, Model, single thinking_effort, account subset)
        role_route_modal.py                 # Create: RoleRouteEditModal (follow_role, ordered steps reorder, policy, floors, timeout)
        github_modal.py                     # Create: GitHubAccountModal (PAT, github_id, fork_repo, can_sync/can_submit)
        pin_task.py                         # Create: PinTaskModal (profile_name + optional account_name + unpin)
        account_limits.py                   # Delete
        agent_profiles.py                   # Delete
        fallback_chain.py                   # Delete
        rebind_account.py                   # Delete
      drawers/
        account_detail.py                   # Modify: align with clean inference AccountSummary (provider_id, auth_method, USD budgets)
        agent_trace.py                      # Modify: display Input, Output, Cache Hit, Cache Miss, 30m Cache Write, 12h Cache Write, $cost_usd
  tests/
    test_i18n_and_utils.py                  # Modify: assert new routing/github/pricing keys parity
    test_tui_routing_and_github.py          # Create: Textual Pilot tests for 4-tab RoutingView, 6-rate pricing modal, and GitHubView
    test_tui_config.py                      # Modify: assert slimmed ConfigView without legacy fields or Sync All Tasks
    test_tui_tasks.py                       # Modify: test PinTaskModal and 6-bucket cache/cost trace rendering
```

---

### Task 1: Typed Contracts (`types.py`) & Bilingual `en.py` / `zh.py` Parity

**Files (in submodule `The-Last-Math-Competition-AutoSolver-Terminal`):**
- Modify: `src/tlmc_terminal/types.py`
- Modify: `src/tlmc_terminal/i18n/en.py`
- Modify: `src/tlmc_terminal/i18n/zh.py`
- Modify: `tests/test_config_and_types.py`
- Modify: `tests/test_i18n_and_utils.py`

**Interfaces:**
- Produces:
  - `parse_nullable_rate(raw: str) -> float | None` and `format_nullable_rate(val: float | None) -> str` in `src/tlmc_terminal/types.py`.
  - `ProviderModelItem`, `ProviderItem`, `ProfileItem`, `RoleRouteItem`, `GitHubAccountItem`, and updated `AccountSummary`, `CtxRunItem`, `CtxStepItem` `TypedDict` definitions matching Stage 2 & Stage 3 1:1.

- [ ] **Step 1: Add failing unit tests in `tests/test_config_and_types.py` and `tests/test_i18n_and_utils.py`**

Assert `parse_nullable_rate("") is None`, `parse_nullable_rate("0") == 0.0`, `parse_nullable_rate("0.55") == 0.55`, and `set(EN_MESSAGES) == set(ZH_MESSAGES)` including `"nav.routing"`, `"nav.github"`, `"routing.priceCacheWrite30m"`, and `"routing.priceCacheWrite12h"`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd The-Last-Math-Competition-AutoSolver-Terminal && .venv/bin/pytest tests/test_config_and_types.py tests/test_i18n_and_utils.py -v`
Expected: FAIL (`ImportError: cannot import name 'parse_nullable_rate'`).

- [ ] **Step 3: Implement `types.py` contracts/helpers and `en.py` / `zh.py` translations**

Update `src/tlmc_terminal/types.py`, `src/tlmc_terminal/i18n/en.py`, and `src/tlmc_terminal/i18n/zh.py`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd The-Last-Math-Competition-AutoSolver-Terminal && .venv/bin/pytest tests/test_config_and_types.py tests/test_i18n_and_utils.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
cd The-Last-Math-Competition-AutoSolver-Terminal
git add src/tlmc_terminal/types.py src/tlmc_terminal/i18n/ tests/test_config_and_types.py tests/test_i18n_and_utils.py
git commit -m "feat(types,i18n): add unified AI routing, 6-rate model pricing, and GitHub pool types and translations"
```

---

### Task 2: `AppShellScreen` Navigation & 4-Tab `RoutingView` + Modals

**Files (in submodule `The-Last-Math-Competition-AutoSolver-Terminal`):**
- Modify: `src/tlmc_terminal/ui/shell.py`
- Create: `src/tlmc_terminal/ui/views/routing.py`
- Create: `src/tlmc_terminal/ui/modals/provider_modal.py`
- Create: `src/tlmc_terminal/ui/modals/account_modal.py`
- Create: `src/tlmc_terminal/ui/modals/profile_modal.py`
- Create: `src/tlmc_terminal/ui/modals/role_route_modal.py`
- Modify: `src/tlmc_terminal/ui/drawers/account_detail.py`
- Delete: `src/tlmc_terminal/ui/views/accounts.py`
- Delete: `src/tlmc_terminal/ui/modals/account_limits.py`
- Create: `tests/test_tui_routing_and_github.py`

**Interfaces:**
- Produces:
  - `PRIMARY_ROUTES` entry `("7", "routing", "nav.routing", "control")` and `("g", "github", "nav.github", "control")` in `shell.py` (with `"accounts"` route alias redirecting cleanly to `"routing"` with `initial_state={"tab": "accounts"}`).
  - `RoutingView(initial_state)` hosting 4 `TabPane`s (`tab-providers`, `tab-accounts`, `tab-profiles`, `tab-roles`) + Topology Export JSON button, keyboard-accessible `DataTable`s, and `ProviderCreateEditModal`, `ModelPricingModal` (all 6 rate inputs), `AccountFormModal` (headless OAuth polling, Coding Plan key, or metered API key + connection test + USD budgets), `ProfileEditModal`, and `RoleRouteEditModal`.

- [ ] **Step 1: Write failing Textual Pilot tests in `tests/test_tui_routing_and_github.py`**

Test pressing `7` to open `RoutingView`, adding a `deepseek` provider via `ProviderCreateEditModal`, saving a `ModelPricingModal` with `cache_write_30m_per_1m_usd = "0"` (`0.0`) and `cache_miss_per_1m_usd = ""` (`None`), creating a `zai_sub` `coding_plan_key` account in `AccountFormModal`, creating a profile in `ProfileEditModal`, and updating `prover` steps in `RoleRouteEditModal`.

- [ ] **Step 2: Run test to verify it fails**

Run: `cd The-Last-Math-Competition-AutoSolver-Terminal && .venv/bin/pytest tests/test_tui_routing_and_github.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'tlmc_terminal.ui.views.routing'`).

- [ ] **Step 3: Implement `RoutingView`, all 4 routing modals, `AccountDetailDrawer` update, and `shell.py` wiring**

Build `routing.py` and the 4 modals, wire `"routing"` into `AppShellScreen._mount_route`, and remove obsolete `views/accounts.py` and `modals/account_limits.py`.

- [ ] **Step 4: Run test to verify it passes**

Run: `cd The-Last-Math-Competition-AutoSolver-Terminal && .venv/bin/pytest tests/test_tui_routing_and_github.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
cd The-Last-Math-Competition-AutoSolver-Terminal
git add src/tlmc_terminal/ui/ tests/test_tui_routing_and_github.py
git commit -m "feat(tui-routing): add 4-tab AI & Routing view and 6-rate pricing/account/profile/role modals"
```

---

### Task 3: Dedicated `GitHubView` & `GitHubAccountModal` (`[g]`)

**Files (in submodule `The-Last-Math-Competition-AutoSolver-Terminal`):**
- Create: `src/tlmc_terminal/ui/views/github.py`
- Create: `src/tlmc_terminal/ui/modals/github_modal.py`
- Modify: `src/tlmc_terminal/ui/shell.py`
- Modify: `tests/test_tui_routing_and_github.py`

**Interfaces:**
- Produces:
  - `GitHubView` displaying `upstream_repo`, `DataTable` of `github_accounts` (`Name`, `GitHub ID`, `Fork Repo`, `Sync`, `Submit`, `Rate Limit`, `Status`), and quick action buttons (`Add PAT`, `Edit`, `Test PAT`, `Enable/Disable`, `Remove`).
  - `GitHubAccountModal` validating `fork_repo` is required when `can_submit` is enabled.

- [ ] **Step 1: Extend `tests/test_tui_routing_and_github.py` with failing `GitHubView` Pilot test**

Press `g` in `AppShellScreen`, verify `GitHubView` mounts, open `GitHubAccountModal`, submit a `can_sync + can_submit` account, and trigger `Test PAT`.

- [ ] **Step 2: Run test to verify it fails**

Run: `cd The-Last-Math-Competition-AutoSolver-Terminal && .venv/bin/pytest tests/test_tui_routing_and_github.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement `views/github.py`, `modals/github_modal.py`, and mount `"github"` in `shell.py`**

Wire `"github"` into `AppShellScreen`.

- [ ] **Step 4: Run test to verify it passes**

Run: `cd The-Last-Math-Competition-AutoSolver-Terminal && .venv/bin/pytest tests/test_tui_routing_and_github.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
cd The-Last-Math-Competition-AutoSolver-Terminal
git add src/tlmc_terminal/ui/views/github.py src/tlmc_terminal/ui/modals/github_modal.py src/tlmc_terminal/ui/shell.py tests/test_tui_routing_and_github.py
git commit -m "feat(tui-github): add dedicated GitHub PAT and fork pool management screen"
```

---

### Task 4: Slimmed `ConfigView`, `PinTaskModal` & 6-Bucket Cache/Cost `AgentTracePane`

**Files (in submodule `The-Last-Math-Competition-AutoSolver-Terminal`):**
- Modify: `src/tlmc_terminal/ui/views/config_fields.py`
- Modify: `src/tlmc_terminal/ui/views/config.py`
- Delete: `src/tlmc_terminal/ui/modals/agent_profiles.py`
- Delete: `src/tlmc_terminal/ui/modals/fallback_chain.py`
- Create: `src/tlmc_terminal/ui/modals/pin_task.py`
- Delete: `src/tlmc_terminal/ui/modals/rebind_account.py`
- Modify: `src/tlmc_terminal/ui/views/task_detail.py`
- Modify: `src/tlmc_terminal/ui/drawers/agent_trace.py`
- Modify: `src/tlmc_terminal/ui/views/overview.py`
- Modify: `tests/test_tui_config.py`
- Modify: `tests/test_tui_tasks.py`
- Modify: `tests/test_tui_accounts_rework_system.py`
- Modify: `tests/test_tui_overview_and_prs.py`

**Interfaces:**
- Produces:
  - Slimmed `ConfigView` matching Stage 2/3 static `config.json` fields (including `review.independence` enum), removing `AgentProfilesModal`, `FallbackChainModal`, and `Sync All Tasks`.
  - `PinTaskModal` calling `POST tasks/<id>/pin` and `POST tasks/<id>/unpin`.
  - `AgentTracePane` rendering `in / out / hit / miss / w30m / w12h` token metrics and `$cost_usd` in `#trace-run-summary` and per-step headers.

- [ ] **Step 1: Update `tests/test_tui_config.py` and `tests/test_tui_tasks.py` with failing assertions**

Assert `ConfigView` has no `Sync All Tasks` or `agent_profiles` controls, `TaskDetailView` opens `PinTaskModal` and dispatches `POST tasks/<id>/pin`, and `AgentTracePane` formats `w30m: 100k`, `w12h: 200k`, and `$0.4250`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd The-Last-Math-Competition-AutoSolver-Terminal && .venv/bin/pytest tests/test_tui_config.py tests/test_tui_tasks.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement slimmed `config.py`/`config_fields.py`, `pin_task.py`, `agent_trace.py` 6-bucket summary, and `overview.py` updates**

Delete obsolete modal files (`agent_profiles.py`, `fallback_chain.py`, `rebind_account.py`) and update existing TUI test fixtures to match the Stage 2 API payloads.

- [ ] **Step 4: Run full Terminal TUI test suite & linter**

Run: `cd The-Last-Math-Competition-AutoSolver-Terminal && ruff check src tests && .venv/bin/pytest`
Expected: PASS across all TUI tests.

- [ ] **Step 5: Commit submodule and root repo**

```bash
cd The-Last-Math-Competition-AutoSolver-Terminal
git add -A
git commit -m "feat(tui): slim ConfigView, add PinTaskModal, and render 30m/12h cache-write & cost metrics"
cd ..
git add The-Last-Math-Competition-AutoSolver-Terminal
git commit -m "chore(submodule): bump Terminal TUI for unified AI routing parity"
```
