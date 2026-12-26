# Stage 3 — Web Dashboard Frontend (`AI & Routing`, `GitHub`, Slimmed `Config` & 6-Bucket Cost Trace) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rebuild the React SPA control plane in `The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend` around the 4-tab `AI & Routing` workbench (`Providers & Models` with 6-column pricing including 30m/12h cache writes, `Accounts`, `Profiles`, `Role Routing`), add the dedicated `GitHub` integration view, slim `ConfigPage` to static system parameters (removing `Sync All Tasks` and 20+ legacy agent fields), and surface 6-bucket cache-write metrics + persisted `cost_usd` in task run/step traces.

**Architecture:** `AppShell.tsx` and `App.tsx` replace `#/accounts` in `CONTROL_NAV` with `#/routing` (`AI & Routing`, keeping `#/accounts` redirected to `#/routing?tab=accounts`) and add `#/github` (`GitHub`). Each tab in `src/features/routing/` consumes Stage 2 `/api/v1/{routing,providers,accounts,profiles,roles}` endpoints via `useResource` stale-while-revalidate hooks, enforces 100% EN/ZH dictionary parity (`src/i18n/messages/{en,zh}.ts`), and preserves explicit `0` (`$0.00 Free`) vs empty (`null` = `Fallback`) inputs across all 6 model pricing columns.

**Tech Stack:** React 18, TypeScript, Vite, Radix UI (`@radix-ui/react-dialog`, `@radix-ui/react-tooltip`), Lucide Icons, Tailwind / CSS Tokens (`src/styles/tokens.css`), Vitest + Testing Library.

**Spec:** `docs/design/2026-12-26-unified-ai-routing-and-account-design.md` (§4, §6.2, §7)

## Global Constraints

- **Self-hosted assets & zero hardcoded copy:** Zero external CDN imports; every visible label, tooltip, badge, placeholder, and toast must come from `src/i18n/messages/en.ts` and `src/i18n/messages/zh.ts` with 1:1 key parity verified by `ThemeAndI18n.test.tsx`.
- **Explicit `0` vs blank (`null`) pricing semantics:** In the 6-column model pricing form (`input`, `output`, `cache_hit`, `cache_miss`, `cache_write_30m`, `cache_write_12h`), typing `"0"` or `"0.00"` must serialize to JSON `0` (displayed as `$0.00 (Free)`), while clearing an input to `""` must serialize to JSON `null` (displayed as `Fallback`).
- **Apache/Nginx slash-safe model deletion:** Call `api("DELETE", \`providers/${encodeURIComponent(providerId)}/models?model_id=${encodeURIComponent(modelId)}\`)` — never place `modelId` in a URL path segment.
- **No secret retention:** Clear `apiKey`, `codingPlanKey`, `monitorApiKey`, `oauthToken`, and GitHub `token` React state immediately when closing dialogs.

## File Structure

```text
The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/
  src/
    types.ts                                    # Modify: add ProviderItem, ProviderModelItem (6 rates), InferenceAccountSummary,
                                                #   ProfileItem, RoleRouteItem, GitHubAccountItem, RoutingCapabilitiesPayload,
                                                #   and 6-bucket cache + cost_usd fields on CtxRunItem / CtxStepItem
    i18n/messages/
      en.ts                                     # Modify: add routing.*, github.*, taskPin.*, trace cacheWrite30m/12h/costUsd keys
      zh.ts                                     # Modify: 1:1 Simplified Chinese translations
    app/
      AppShell.tsx                              # Modify: CONTROL_NAV -> #/routing ("AI & Routing"), #/github ("GitHub"), #/rework, #/system, #/config
    App.tsx                                     # Modify: mount RoutingPage on /routing (and /accounts -> /routing?tab=accounts) & GitHubPage on /github
    pages/
      Routing.tsx                               # Create: export RoutingPage
      GitHub.tsx                                # Create: export GitHubPage
      Accounts.tsx                              # Modify: thin redirect/alias wrapper to RoutingPage(tab="accounts")
    features/
      routing/
        RoutingPage.tsx                         # Create: 4-tab workbench header + Topology Export/Import JSON buttons + Tabs
        ProvidersModelsTab.tsx                  # Create: 5 built-in cards + custom API cards + preset create/edit dialog + 6-rate model table & /models discovery
        AccountsTab.tsx                         # Create: inference-only accounts table + AccountDetailSheet + Import Ambient + Refresh All
        AccountFormDialog.tsx                   # Create: unified subscription (headless OAuth / Coding Plan key) vs metered_api (API key + USD budgets + test) dialog
        ProfilesTab.tsx                         # Create: profile cards (CodingAgent + Provider + auto-registering Model combobox + single thinking_effort + account subset)
        RoleRoutingTab.tsx                      # Create: Triage / Prover / Reviewer / Rework cards, follow_role switch, ordered chain editor, slot badges, independence
        RoutingFeature.test.tsx                 # Create: comprehensive Vitest coverage across all 4 tabs
      github/
        GitHubPage.tsx                          # Create: upstream_repo banner + github_accounts table + CRUD & Test PAT dialog
        GitHubFeature.test.tsx                  # Create: Vitest coverage for GitHub pool management
      config/
        configFields.ts                         # Modify: remove all 20+ legacy agent/profile/quota/github fields
        ConfigPage.tsx                          # Modify: remove AgentProfilesEditor, FallbackChainEditor, and Sync All Tasks dialog/button
        AgentProfilesEditor.tsx                 # Delete
        AgentProfilesEditor.test.tsx            # Delete
        FallbackChainEditor.tsx                 # Delete
      tasks/
        PinTaskDialog.tsx                       # Create: optional debug Pin to Profile (+ optional Account) & Unpin action
        RebindAccountDialog.tsx                 # Delete
        TaskDetailPage.tsx                      # Modify: display Soft Affinity vs Pinned badge, wire PinTaskDialog
        AgentTracePane.tsx                      # Modify: display 6-bucket tokens (incl. 30m & 12h cache write) + $cost_usd per run & step
```

---

### Task 1: TypeScript DTO Contracts & Bilingual EN/ZH Dictionary Parity

**Files:**
- Modify: `src/types.ts`
- Modify: `src/i18n/messages/en.ts`
- Modify: `src/i18n/messages/zh.ts`
- Test: `src/app/ThemeAndI18n.test.tsx`

**Interfaces:**
- Produces in `src/types.ts`:
  - `ProviderKind = "subscription" | "metered_api"`
  - `WireProtocol = "agy" | "claude_sub" | "codex_sub" | "zai_sub" | "minimax_sub" | "openai_chat" | "openai_responses" | "anthropic_messages" | "gemini"`
  - `AuthMethod = "cli_oauth" | "coding_plan_key" | "api_key"`
  - `ReviewIndependence = "distinct_provider" | "distinct_model" | "none"`
  - `ProviderModelItem` (`provider_id`, `model_id`, `display_name`, `input_per_1m_usd: number | null`, `output_per_1m_usd: number | null`, `cache_hit_per_1m_usd: number | null`, `cache_miss_per_1m_usd: number | null`, `cache_write_30m_per_1m_usd: number | null`, `cache_write_12h_per_1m_usd: number | null`, `source`)
  - `ProviderItem`, `MeteredProviderPreset`, `RoutingCapabilitiesPayload`, `AccountSummary` (updated with `provider_id`, `provider_kind`, `auth_method`, no `roles`), `ProfileItem`, `RoleRouteItem`, `GitHubAccountItem`, and `cache_write_30m_tokens` / `cache_write_12h_tokens` / `cost_usd` on `CtxRunItem` & `CtxStepItem`.

- [ ] **Step 1: Write/extend failing i18n parity assertion in `src/app/ThemeAndI18n.test.tsx`**

Add assertions checking `en["nav.routing"] === "AI & Routing"`, `zh["nav.routing"] === "模型与路由"`, `en["nav.github"] === "GitHub"`, `en["routing.priceCacheWrite30m"]`, `en["routing.priceCacheWrite12h"]`, and `Object.keys(en).sort()` equals `Object.keys(zh).sort()`.

- [ ] **Step 2: Run test to verify it fails**

Run: `cd The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend && npx vitest run src/app/ThemeAndI18n.test.tsx`
Expected: FAIL (`en["nav.routing"]` is undefined).

- [ ] **Step 3: Update `src/types.ts`, `src/i18n/messages/en.ts`, and `src/i18n/messages/zh.ts`**

Add all Stage 3 types and complete `en` / `zh` message keys for the 4-tab `AI & Routing` workbench, 6-column pricing table, `GitHub` page, `PinTaskDialog`, and 6-bucket cache/cost trace labels.

- [ ] **Step 4: Run test to verify it passes**

Run: `cd The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend && npx vitest run src/app/ThemeAndI18n.test.tsx`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
cd The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend
git add src/types.ts src/i18n/messages/en.ts src/i18n/messages/zh.ts src/app/ThemeAndI18n.test.tsx
git commit -m "feat(types,i18n): add unified AI routing, 6-rate model pricing, and GitHub pool contracts"
```

---

### Task 2: `RoutingPage` Shell, Navigation Wiring & `ProvidersModelsTab` (6-Column Pricing & `/models` Discovery)

**Files:**
- Modify: `src/app/AppShell.tsx`
- Modify: `src/App.tsx`
- Create: `src/pages/Routing.tsx`
- Modify: `src/pages/Accounts.tsx`
- Create: `src/features/routing/RoutingPage.tsx`
- Create: `src/features/routing/ProvidersModelsTab.tsx`
- Create: `src/features/routing/RoutingFeature.test.tsx`

**Interfaces:**
- Produces:
  - `parseNullableRateInput(raw: string): number | null` (`""` -> `null`, `"0"` -> `0`, `"0.55"` -> `0.55`) and `formatNullableRateInput(val: number | null | undefined): string` (`null | undefined` -> `""`, `0` -> `"0"`, `n` -> `String(n)`).
  - `ProvidersModelsTab`: renders 5 built-in subscription cards + custom metered API provider cards, `+ Add API Provider` preset dialog, `Discover /models` action, and inline 6-rate model editor (`Input`, `Output`, `Cache Hit`, `Cache Miss`, `30m Cache Write`, `12h Cache Write`) + slash-safe model deletion.

- [ ] **Step 1: Write the failing test**

Create `src/features/routing/RoutingFeature.test.tsx` testing:
1. Creating a custom provider from the `DeepSeek` preset (`POST /api/v1/providers`).
2. Saving a model row on `openrouter` (`deepseek/deepseek-r1`) where `30m Cache Write` is explicitly `"0"` (`0`) and `Cache Miss` is left blank (`null`), asserting `PUT /api/v1/providers/openrouter/models` sends `{"provider_id":"openrouter","model_id":"deepseek/deepseek-r1","input_per_1m_usd":0.55,"output_per_1m_usd":2.19,"cache_hit_per_1m_usd":0.14,"cache_miss_per_1m_usd":null,"cache_write_30m_per_1m_usd":0,"cache_write_12h_per_1m_usd":0.55}`.
3. Deleting `deepseek/deepseek-r1` calls `DELETE /api/v1/providers/openrouter/models?model_id=deepseek%2Fdeepseek-r1`.

- [ ] **Step 2: Run test to verify it fails**

Run: `cd The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend && npx vitest run src/features/routing/RoutingFeature.test.tsx`
Expected: FAIL (`Cannot find module './RoutingPage'`).

- [ ] **Step 3: Implement `RoutingPage.tsx`, `ProvidersModelsTab.tsx`, and navigation updates**

Implement the 4-tab `RoutingPage` shell (`?tab=providers|accounts|profiles|roles` URL query sync + Redacted Topology Export/Import JSON toolbar), `ProvidersModelsTab.tsx`, and `AppShell.tsx` / `App.tsx` navigation (`#/routing`, with `#/accounts` forwarding cleanly to `tab=accounts`).

- [ ] **Step 4: Run test to verify it passes**

Run: `cd The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend && npx vitest run src/features/routing/RoutingFeature.test.tsx`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
cd The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend
git add src/app/AppShell.tsx src/App.tsx src/pages/Routing.tsx src/pages/Accounts.tsx src/features/routing/RoutingPage.tsx src/features/routing/ProvidersModelsTab.tsx src/features/routing/RoutingFeature.test.tsx
git commit -m "feat(routing): add AI & Routing workbench shell and Providers & 6-rate Models tab"
```

---

### Task 3: Inference-Only `AccountsTab` & `AccountFormDialog`

**Files:**
- Create: `src/features/routing/AccountsTab.tsx`
- Create: `src/features/routing/AccountFormDialog.tsx`
- Modify: `src/features/accounts/AccountDetailSheet.tsx`
- Modify: `src/features/routing/RoutingPage.tsx`
- Modify: `src/features/routing/RoutingFeature.test.tsx`

**Interfaces:**
- Produces:
  - `AccountsTab`: filters by `provider_id` and `status`, renders `Provider` + `Auth Method` + `Compatible CLIs`, active leases, subscription `5h/weekly` quota bars **or** metered `$day / $daily_budget` spend, and opens `AccountFormDialog` / `AccountDetailSheet`.
  - `AccountFormDialog`: dynamically switches by selected `Provider.kind`:
    - `subscription`: Headless CLI OAuth session terminal (for all 5 built-ins) **or** `Coding Plan Key` toggle (for `zai_sub` and `minimax_sub`) + `region` (`global`/`cn`) + optional `5h`/`weekly` floor overrides + daily/weekly token caps.
    - `metered_api`: `API Key`, `Test Connection`, `daily_budget_usd`, `weekly_budget_usd`, `daily_request_limit` — zero role checkboxes, zero model CSV, zero account-level pricing inputs.

- [ ] **Step 1: Extend `src/features/routing/RoutingFeature.test.tsx` with failing tests for `AccountsTab` and `AccountFormDialog`**

Test both `zai_sub` `coding_plan_key` creation (`POST /api/v1/accounts` with `auth_method: "coding_plan_key"`) and `deepseek` `metered_api` creation (`daily_budget_usd: 20` + `POST /api/v1/accounts/test-connection`), verifying no `roles`, `models`, or `pricing` inputs exist on the account form.

- [ ] **Step 2: Run test to verify it fails**

Run: `cd The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend && npx vitest run src/features/routing/RoutingFeature.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Implement `AccountsTab.tsx`, `AccountFormDialog.tsx`, and `AccountDetailSheet.tsx` cleanup**

Wire `AccountsTab` into Tab 2 of `RoutingPage.tsx` and remove legacy `AccountOnboardDialog.tsx` / `AccountLimitsDialog.tsx` once `AccountDetailSheet.tsx` uses `AccountFormDialog`.

- [ ] **Step 4: Run test to verify it passes**

Run: `cd The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend && npx vitest run src/features/routing/RoutingFeature.test.tsx`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
cd The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend
git add src/features/routing/ src/features/accounts/
git commit -m "feat(accounts-ui): streamline inference accounts tab with dual subscription and metered API forms"
```

---

### Task 4: `ProfilesTab` & `RoleRoutingTab` (`Triage`, `Prover`, `Reviewer`, `Rework`)

**Files:**
- Create: `src/features/routing/ProfilesTab.tsx`
- Create: `src/features/routing/RoleRoutingTab.tsx`
- Modify: `src/features/routing/RoutingPage.tsx`
- Modify: `src/features/routing/RoutingFeature.test.tsx`

**Interfaces:**
- Produces:
  - `ProfilesTab`: CRUD cards for `ProfileItem` with `CodingAgent` selector, `Provider` selector (auto-locked for `agy` / `claudecode` / `codex`), `Model` `<datalist>` / combobox populated from `provider.models` with `"New model will auto-register"` hint when typing an unlisted model ID, single `thinking_effort` dropdown (`Default (omit)` + native CLI enum, auto-disabled when `coding_agent === "agy"` and `agyModelHasTierSuffix(model_id)`), collapsible `Restrict to specific accounts` multi-select, and `Used by: <roles>` badges (disabling Delete while referenced).
  - `RoleRoutingTab`: 4 pipeline cards (`triage`, `prover`, `reviewer`, `rework`), `Follow Triage` switch on `rework`, ordered Primary + Fallback Profile chain editor with Up/Down reorder and live `available_slots` badge, `selection_policy`, `timeout_hours`, subscription `weekly_min` / `five_hour_min` percentage inputs, and `review.independence` (`distinct_provider` | `distinct_model` | `none`) selector on `reviewer`.

- [ ] **Step 1: Extend `src/features/routing/RoutingFeature.test.tsx` with failing tests for `ProfilesTab` and `RoleRoutingTab`**

Test creating profile `ds-prover` with an unlisted model name, verifying `agy` tier-suffix effort auto-lock without any `disable_thinking_effort` switch, reordering `prover` primary/fallback steps (`PUT /api/v1/roles/prover`), toggling `rework` `follow_role` (`"triage"` vs `null`), and updating `review.independence` (`PUT /api/v1/config` `{"review.independence": "distinct_model"}`).

- [ ] **Step 2: Run test to verify it fails**

Run: `cd The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend && npx vitest run src/features/routing/RoutingFeature.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Implement `ProfilesTab.tsx` and `RoleRoutingTab.tsx` and wire into `RoutingPage.tsx`**

Implement both tabs cleanly using existing `Card`, `Button`, `Switch`, and toast primitives.

- [ ] **Step 4: Run test to verify it passes**

Run: `cd The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend && npx vitest run src/features/routing/RoutingFeature.test.tsx`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
cd The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend
git add src/features/routing/
git commit -m "feat(routing-ui): add Profiles and 4-stage Role Routing tabs"
```

---

### Task 5: Dedicated `GitHubPage` (`#/github`)

**Files:**
- Create: `src/features/github/GitHubPage.tsx`
- Create: `src/pages/GitHub.tsx`
- Create: `src/features/github/GitHubFeature.test.tsx`
- Modify: `src/app/AppShell.tsx`
- Modify: `src/App.tsx`

**Interfaces:**
- Produces:
  - `GitHubPage`: displays configured `upstream_repo` (with quick jump to Protected Config if change needed), `github_accounts` table (`Name`, `GitHub ID`, `Fork Repo`, `Capabilities: Sync / Submit`, `Rate Limit (remaining / limit + reset)`, `Status`, `Test PAT`, `Edit`, `Enable/Disable`, `Remove`), and add/edit modal validating `fork_repo` is non-empty whenever `can_submit` is checked.

- [ ] **Step 1: Write the failing test**

Create `src/features/github/GitHubFeature.test.tsx` testing listing `github_accounts`, adding a `can_sync + can_submit` PAT (`POST /api/v1/github-accounts`), and running `Test PAT` (`POST /api/v1/github-accounts/test`).

- [ ] **Step 2: Run test to verify it fails**

Run: `cd The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend && npx vitest run src/features/github/GitHubFeature.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Implement `GitHubPage.tsx`, `src/pages/GitHub.tsx`, and wire `#/github` in `AppShell.tsx` & `App.tsx`**

Implement the dedicated GitHub credential pool view and modal.

- [ ] **Step 4: Run test to verify it passes**

Run: `cd The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend && npx vitest run src/features/github/GitHubFeature.test.tsx`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
cd The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend
git add src/features/github/ src/pages/GitHub.tsx src/app/AppShell.tsx src/App.tsx
git commit -m "feat(github-ui): add dedicated GitHub credential and fork pool management page"
```

---

### Task 6: Slimmed `ConfigPage`, Task Debug `PinTaskDialog` & 6-Bucket Cache/Cost Trace Display

**Files:**
- Modify: `src/features/config/configFields.ts`
- Modify: `src/features/config/ConfigPage.tsx`
- Delete: `src/features/config/AgentProfilesEditor.tsx`
- Delete: `src/features/config/AgentProfilesEditor.test.tsx`
- Delete: `src/features/config/FallbackChainEditor.tsx`
- Create: `src/features/tasks/PinTaskDialog.tsx`
- Delete: `src/features/tasks/RebindAccountDialog.tsx`
- Modify: `src/features/tasks/TaskDetailPage.tsx`
- Modify: `src/features/tasks/AgentTracePane.tsx`
- Modify: `src/features/overview/QuotaPanel.tsx`
- Modify: `src/features/config/ConfigFullCoverage.test.tsx`
- Modify: `src/features/tasks/TaskArtifactsAndTrace.test.tsx`

**Interfaces:**
- Produces:
  - Slimmed `ConfigPage` matching Stage 1/2 `config.json` schema (`Concurrency`, `Review Policy` (`mode`, `max_rounds`, `independence`), `Triage Batch Size`, `Submit / Polling / Rework`, `Account Timers`, and `Protected Isolation / Lean / Control`), with zero `AgentProfilesEditor`, zero `FallbackChainEditor`, and zero `Sync All Tasks`.
  - `PinTaskDialog` calling `POST /api/v1/tasks/<id>/pin` (`{profile_name, account_name}`) and `POST /api/v1/tasks/<id>/unpin`.
  - `AgentTracePane` rendering `Input`, `Output`, `Cache Hit`, `Cache Miss`, `30m Cache Write`, `12h Cache Write`, and `$cost_usd` (formatted to 4 decimal places when `< $1`, 2 decimal places when `>= $1`) on `AgentRun` headers and step pills.

- [ ] **Step 1: Update `ConfigFullCoverage.test.tsx` and `TaskArtifactsAndTrace.test.tsx` with failing assertions**

Assert `ConfigPage` no longer renders `Sync All Tasks` or `agent_profiles`, `TaskDetailPage` supports `Pin / Unpin` on paused tasks, and `AgentTracePane` renders `30m Cache Write`, `12h Cache Write`, and `$0.4250` run cost badges.

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend && npx vitest run src/features/config/ConfigFullCoverage.test.tsx src/features/tasks/TaskArtifactsAndTrace.test.tsx`
Expected: FAIL.

- [ ] **Step 3: Implement slimmed `configFields.ts`/`ConfigPage.tsx`, `PinTaskDialog.tsx`, `AgentTracePane.tsx` 6-bucket metrics, and `QuotaPanel.tsx` managed summary**

Delete obsolete components/tests (`AgentProfilesEditor*`, `FallbackChainEditor`, `RebindAccountDialog`) and update existing test mocks (`OverviewPage.test.tsx`, `Pages.test.tsx`, `App.test.tsx`) to match the unified routing payloads.

- [ ] **Step 4: Run full Web Frontend test suite & production build**

Run: `cd The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend && npm test && npm run build`
Expected: PASS (100% Vitest green + clean TypeScript/Vite `dist/` bundle).

- [ ] **Step 5: Commit submodule and root repo**

```bash
cd The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend
git add -A
git commit -m "feat(frontend): slim ConfigPage, add PinTaskDialog, and display 30m/12h cache-write & cost metrics"
cd ..
git add The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend
git commit -m "chore(submodule): bump Dashboard-Server-Frontend for unified AI routing workbench"
```
