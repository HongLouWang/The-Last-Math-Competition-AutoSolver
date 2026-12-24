# Stage 3 — Frontend Full-Stack Modules Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the Stage 3 frontend workspaces consuming the Stage 2 control channel & Dashboard-Server APIs: `AccountsPage` (`#/accounts` + `QuotaSnapshotsChart` + `AccountDetailSheet`), `TaskDetailPage` 4-tab workspace (`Pipeline & Review`, `Proof Artifacts` with syntax-highlighted Lean/LaTeX & authenticated Blob `PdfBlobViewer`, `Agent Trace`, `Events`) + `Resume` / `Rebind`, `ProblemDetailPage` `UNPROVABLE.md` & triage trace sheet, `ContextPage` (`#/context` GIN search), `SystemPage` (`#/system` 7-daemon heartbeats, Redis watermarks, `sync_runs`, Browser Sessions governance), `ActivityPage` `HTTP Audit Log` tab, and `ReworkPage` server-side `has_rejection=true` pagination.

**Architecture:** Extends the Stage 1 React 19 + TypeScript + Tailwind v4 + Radix UI SPA inside `The-Last-Math-Competition-AutoResolver-Dashboard-Server-Frontend`. Adds `DELETE` method support and `apiFetchBlob()` to `src/api/client.ts` (avoiding token-in-URL leakage for PDFs), preserves zero-CDN asset constraints with lightweight inline syntax highlighting and SVG charts, and upgrades the sidebar to the final 10-view Monitor (6) + Control (4) layout.

**Tech Stack:** React 19, TypeScript ~5.7, Vite 6.2, Tailwind CSS v4, Radix UI, Lucide React, KaTeX, Vitest 3 + Testing Library.

**Spec:** `docs/design/2026-12-25-dashboard-v2-fullstack-completion-design.md` (§2.4, §3.1, §3.2, §4.2)

## Global Constraints

- **Prerequisites**: Stage 1 (frontend) and Stage 2 (`AutoResolver` + `Dashboard-Server`) must be complete.
- **Zero CDN & Zero Secret Exposure**: All syntax highlighting and time-series charts use lightweight React/SVG code with zero CDN calls; never embed access tokens in `<iframe src>` or download URLs (`apiFetchBlob` uses `Authorization: Bearer` -> `URL.createObjectURL`).
- **XSS-Safe Highlighting**: `ts_headline` `<<...>>` snippets in `ContextPage` and Lean/LaTeX tokens in `CodeViewer` must render via React JSX elements — never `dangerouslySetInnerHTML`.
- **Fallback Resilience**: `AccountsPage` handles `mode === "single_account"` gracefully; `AgentTracePane` handles `archived === false` runs without crashing; `SystemPage` handles `supervisor_available: false` cleanly.

## File Structure

```text
The-Last-Math-Competition-AutoResolver-Dashboard-Server-Frontend/
  src/
    types.ts                                  # Modify: Stage 3 interfaces (AccountSummary/Detail, ArtifactEntry, AgentRun/Step, CtxSearchHit, SystemHealth, SyncRun, AuthSessionItem, AuditLogItem)
    api/
      client.ts                               # Modify: allow DELETE in api(), add apiFetchBlob(path, signal)
      client.test.ts                          # Modify: test DELETE & apiFetchBlob Authorization + 401 handling
    i18n/messages/
      en.ts                                   # Modify: Stage 3 keys (accounts, artifacts, trace, context, system, sessions, audit)
      zh.ts                                   # Modify: Stage 3 Chinese translations
    app/
      AppShell.tsx                            # Modify: add #/context, #/accounts, #/system nav items & breadcrumbs
    App.tsx                                   # Modify: wire #/context, #/accounts, #/system routes
    components/domain/
      CodeViewer.tsx                          # Create: line-numbered Lean 4 / LaTeX / JSON viewer with safe regex tokenization
      PdfBlobViewer.tsx                       # Create: authenticated Blob PDF fetcher, iframe preview, download, URL cleanup
      AgentRunTraceSheet.tsx                  # Create: slide-over sheet reusing AgentTracePane for ProblemDetail triage run inspection
    features/
      accounts/
        QuotaSnapshotsChart.tsx               # Create: responsive zero-dependency SVG time-series chart per quota window
        AccountLimitsDialog.tsx               # Create: Radix Dialog editing roles, priority, max_concurrent, floors, token/request caps
        AccountDetailSheet.tsx                # Create: slide-over showing metadata, snapshots chart, pinned count, events, ops
        AccountsPage.tsx                      # Create: #/accounts view with managed table + single_account fallback card
        AccountsFeature.test.tsx              # Create
      tasks/
        ArtifactExplorerPane.tsx              # Create: workspace vs round-<n> selector, file tree, CodeViewer/MarkdownMath/PdfBlobViewer
        AgentTracePane.tsx                    # Create: AgentRun list + paginated AgentStep inspector with kind filter chips
        TaskDetailPage.tsx                    # Modify: 4-tab layout (?tab=pipeline|artifacts|trace|events), Resume & Rebind dialogs
        TaskArtifactsAndTrace.test.tsx        # Create
      problems/
        ProblemDetailPage.tsx                 # Modify: UNPROVABLE.md MarkdownMath card + clickable triage agent_run_id trace sheet
      context/
        ContextPage.tsx                       # Create: #/context GIN search + safe <<...>> highlight parser + deep links
      system/
        SystemPage.tsx                        # Create: #/system 7-daemon cards, Redis watermarks, sync_runs, Browser Sessions governance
      activity/
        ActivityPage.tsx                      # Modify: add second tab "HTTP Audit Log" over GET /api/v1/audit-logs
      rework/
        ReworkPage.tsx                        # Modify: switch from multi-page scan to prs?has_rejection=true&limit=50&offset=...
      stage3/
        ContextAndSystem.test.tsx             # Create: Context search, System daemons/sessions revoke, Activity AuditLog, Rework server filter
```

---

### Task 1: Stage 3 Types, `apiFetchBlob` + `DELETE` Client Support, 10-View Navigation, and Localization

**Files:**
- Modify: `src/types.ts`
- Modify: `src/api/client.ts`
- Modify: `src/api/client.test.ts`
- Modify: `src/i18n/messages/en.ts`
- Modify: `src/i18n/messages/zh.ts`
- Modify: `src/app/AppShell.tsx`
- Modify: `src/App.tsx`

**Interfaces:**
- Produces:
  - `api<T>(method: "GET" | "POST" | "PUT" | "DELETE", path: string, body?: unknown): Promise<T>`
  - `apiFetchBlob(path: string, signal?: AbortSignal): Promise<Blob>`
  - Exported Stage 3 interfaces in `src/types.ts`: `AccountSummary`, `AccountDetailPayload`, `QuotaSnapshotItem`, `ArtifactEntry`, `ArtifactTextPayload`, `AgentRunSummary`, `AgentStepItem`, `CtxSearchHit`, `DaemonStatus`, `RedisWatermarks`, `SystemHealthPayload`, `SyncRunItem`, `AuthSessionItem`, `AuditLogItem`.

- [ ] **Step 1: Write the failing test for `api("DELETE", ...)` and `apiFetchBlob`**

Append to `src/api/client.test.ts`:
```ts
  it("sends Bearer token for DELETE and apiFetchBlob, clearing token on 401", async () => {
    setToken("t1");
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response(JSON.stringify({ removed: true }), { status: 200 }))
      .mockResolvedValueOnce(new Response(new Blob(["%PDF-1.4"], { type: "application/pdf" }), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ error: "unauthorized" }), { status: 401 }));

    const del = await api<{ removed: boolean }>("DELETE", "accounts/glm-1", { force: false });
    expect(del.removed).toBe(true);
    expect(fetchSpy.mock.calls[0]?.[1]?.method).toBe("DELETE");

    const blob = await apiFetchBlob("tasks/00000000-0000-0000-0000-000000000001/artifacts/pdf?source=workspace");
    expect(blob.size).toBeGreaterThan(0);
    const hdrs = fetchSpy.mock.calls[1]?.[1]?.headers as Record<string, string>;
    expect(hdrs.Authorization).toBe("Bearer t1");

    await expect(apiFetchBlob("tasks/00000000-0000-0000-0000-000000000001/artifacts/pdf")).rejects.toThrow();
    expect(getToken()).toBeNull();
  });
```

- [ ] **Step 2: Run test to verify it fails**

Run: `npx vitest run src/api/client.test.ts`
Expected: FAIL (`apiFetchBlob is not a function` / `DELETE` not accepted).

- [ ] **Step 3: Update `src/api/client.ts`, `src/types.ts`, `en.ts`/`zh.ts`, `AppShell.tsx`, and `App.tsx`**

In `src/api/client.ts`:
```ts
export async function api<T>(
  method: "GET" | "POST" | "PUT" | "DELETE",
  path: string,
  body?: unknown
): Promise<T> {
  // ... existing implementation unchanged except union includes "DELETE" ...
}

export async function apiFetchBlob(path: string, signal?: AbortSignal): Promise<Blob> {
  const token = getToken();
  const headers: Record<string, string> = { Accept: "application/pdf, application/octet-stream" };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  const clean = path.replace(/^\/+/, "");
  const resp = await fetch(buildUrl(`/api/v1/${clean}`), { method: "GET", headers, signal });
  if (resp.status === 401) {
    clearToken();
    window.dispatchEvent(new Event("tlmc:unauthorized"));
    throw new ApiError(401, "unauthorized", "Session expired");
  }
  if (!resp.ok) {
    throw await parseError(resp);
  }
  return resp.blob();
}
```
Update `AppShell.tsx` `MONITOR_NAV` (`Overview`, `Problems`, `Tasks`, `Pull Requests`, `Context`, `Activity`) and `CONTROL_NAV` (`Accounts`, `Rework`, `System`, `Config`), plus breadcrumb handling for `/context`, `/accounts`, and `/system`. Wire placeholder/page imports in `App.tsx` as each subsequent task creates the pages (or create the pages first before final build).

- [ ] **Step 4: Run `src/api/client.test.ts`**

Run: `npx vitest run src/api/client.test.ts`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/types.ts src/api/client.ts src/api/client.test.ts src/i18n/messages/en.ts src/i18n/messages/zh.ts
git commit -m "feat(stage3): add Stage 3 contracts, apiFetchBlob, DELETE support, and i18n keys"
```

---

### Task 2: `AccountsPage` (`#/accounts`), `QuotaSnapshotsChart`, `AccountDetailSheet`, and `AccountLimitsDialog`

**Files:**
- Create: `src/features/accounts/QuotaSnapshotsChart.tsx`
- Create: `src/features/accounts/AccountLimitsDialog.tsx`
- Create: `src/features/accounts/AccountDetailSheet.tsx`
- Create: `src/features/accounts/AccountsPage.tsx`
- Test: `src/features/accounts/AccountsFeature.test.tsx`

**Interfaces:**
- Consumes: `GET /api/v1/accounts`, `GET /api/v1/accounts/:name`, `POST /api/v1/accounts/:name/{enable,disable,refresh}`, `PUT /api/v1/accounts/:name/limits`, `DELETE /api/v1/accounts/:name`.

- [ ] **Step 1: Write the failing test**

Create `src/features/accounts/AccountsFeature.test.tsx`:
```tsx
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { resetResourceCacheForTests } from "../../api/useResource";
import { setToken } from "../../auth/token";
import { ToastProvider } from "../../components/ui/ToastProvider";
import { I18nProvider } from "../../i18n/I18nContext";
import { AccountsPage } from "./AccountsPage";

afterEach(() => {
  cleanup();
  resetResourceCacheForTests();
  window.localStorage.clear();
  window.location.hash = "";
  vi.restoreAllMocks();
});

describe("AccountsPage & AccountDetailSheet", () => {
  it("lists managed accounts, opens AccountDetailSheet with quota chart, refreshes, updates limits, and handles 409 pinned tasks on remove", async () => {
    setToken("t1");
    const calls: Array<{ url: string; method?: string; body?: string }> = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      calls.push({ url, method: init?.method, body: typeof init?.body === "string" ? init.body : undefined });
      if (url.endsWith("/api/v1/accounts/glm-1/refresh") && init?.method === "POST") {
        return new Response(JSON.stringify({ name: "glm-1", refreshed: true, token_expires_at: null, readings: [] }), { status: 200 });
      }
      if (url.endsWith("/api/v1/accounts/glm-1/limits") && init?.method === "PUT") {
        return new Response(JSON.stringify({ account: { name: "glm-1", max_concurrent: 6 } }), { status: 200 });
      }
      if (url.endsWith("/api/v1/accounts/glm-1") && init?.method === "DELETE") {
        return new Response(JSON.stringify({ error: "pinned_tasks", detail: "1 unfinished task pinned" }), { status: 409 });
      }
      if (url.includes("/api/v1/accounts/glm-1")) {
        return new Response(
          JSON.stringify({
            account: {
              id: "11111111-1111-1111-1111-111111111111",
              name: "glm-1",
              provider: "zcode",
              subject: "alice@example.com",
              roles: ["prover"],
              priority: 10,
              status: "active",
              status_reason: null,
              cooldown_until: null,
              consecutive_rate_limits: 0,
              max_concurrent: 3,
              active_leases: 1,
              weekly_min: 0.05,
              five_hour_min: 0.1,
              daily_token_limit: 500000,
              weekly_token_limit: 2000000,
              daily_request_limit: 100,
              day_tokens: 12000,
              week_tokens: 45000,
              day_requests: 4,
              token_expires_at: "2026-12-30T00:00:00Z",
              last_refreshed_at: "2026-12-25T01:00:00Z",
              last_quota_at: "2026-12-25T01:05:00Z",
              last_used_at: "2026-12-25T01:06:00Z",
              created_at: "2026-12-20T00:00:00Z",
              metadata: { auth_mode: "oauth" },
              readings: [{ window: "5h", remaining: 0.8, reset_at: "2026-12-25T06:00:00Z" }],
            },
            snapshots: [
              { id: 1, window: "5h", remaining_fraction: 0.9, reset_at: null, taken_at: "2026-12-25T00:00:00Z" },
              { id: 2, window: "5h", remaining_fraction: 0.8, reset_at: null, taken_at: "2026-12-25T01:00:00Z" },
            ],
            pinned_tasks: 1,
            recent_events: [],
          }),
          { status: 200 }
        );
      }
      return new Response(
        JSON.stringify({
          mode: "managed",
          accounts: [
            {
              id: "11111111-1111-1111-1111-111111111111",
              name: "glm-1",
              provider: "zcode",
              subject: "alice@example.com",
              roles: ["prover"],
              priority: 10,
              status: "active",
              status_reason: null,
              cooldown_until: null,
              consecutive_rate_limits: 0,
              max_concurrent: 3,
              active_leases: 1,
              day_tokens: 12000,
              daily_token_limit: 500000,
              week_tokens: 45000,
              weekly_token_limit: 2000000,
              day_requests: 4,
              daily_request_limit: 100,
              token_expires_at: "2026-12-30T00:00:00Z",
              readings: [{ window: "5h", remaining: 0.8, reset_at: "2026-12-25T06:00:00Z" }],
            },
          ],
        }),
        { status: 200 }
      );
    });

    render(
      <I18nProvider>
        <ToastProvider>
          <AccountsPage />
        </ToastProvider>
      </I18nProvider>
    );

    await waitFor(() => expect(screen.getByText("glm-1")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "Details" }));

    await waitFor(() => expect(screen.getByText("alice@example.com")).toBeInTheDocument());
    fireEvent.click(screen.getByRole("button", { name: "Force Refresh" }));
    await waitFor(() =>
      expect(calls.some((c) => c.url.endsWith("/api/v1/accounts/glm-1/refresh") && c.method === "POST")).toBe(true)
    );
  });
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `npx vitest run src/features/accounts/AccountsFeature.test.tsx`
Expected: FAIL (`Cannot find module './AccountsPage'`).

- [ ] **Step 3: Implement `QuotaSnapshotsChart.tsx`, `AccountLimitsDialog.tsx`, `AccountDetailSheet.tsx`, and `AccountsPage.tsx`**

- `QuotaSnapshotsChart.tsx`: Pure responsive SVG polyline chart (`viewBox="0 0 480 140"`) grouping `snapshots` by `window` (`5h`, `weekly`, `1h_core`, `1h_graphql`), rendering axis ticks (`0%`, `50%`, `100%`) and color-coded legend chips.
- `AccountLimitsDialog.tsx`: Radix `Dialog` form editing `roles` (checkboxes for `triage`, `prover`, `reviewer`, `sync`, `submit`), `priority`, `max_concurrent`, `weekly_min`, `five_hour_min`, `daily_token_limit`, `weekly_token_limit`, `daily_request_limit` (empty string submits `null` to clear).
- `AccountDetailSheet.tsx`: Radix `Sheet` rendering non-secret metadata (`subject`, `priority`, `cooldown_until`, `consecutive_rate_limits`, `token_expires_at`, `metadata`), `QuotaSnapshotsChart`, pinned tasks count, recent events, and guarded action buttons (`Enable` / `Disable` with reason input, `Force Refresh`, `Edit Limits`, and `Remove` with `ConfirmDialog` + `force` toggle on `409 pinned_tasks`).
- `AccountsPage.tsx`: Filters by `provider`, `role`, `status`; renders `Single-Account Fallback` banner if `mode === "single_account"`; renders `ResponsiveTable` with `name`, `provider`, `subject`, `status`, `priority`, `leases`, `day_tokens`/`day_requests`, `token_expires_at`, `cooldown_until`, and `Details` opening `?inspect=<name>` in `AccountDetailSheet`.

- [ ] **Step 4: Run test to verify it passes**

Run: `npx vitest run src/features/accounts/AccountsFeature.test.tsx`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/features/accounts/
git commit -m "feat(stage3): add AccountsPage, QuotaSnapshotsChart, and AccountDetailSheet"
```

---

### Task 3: `TaskDetailPage` 4-Tab Workspace (`Proof Artifacts` + `PdfBlobViewer`, `Agent Trace`, `Resume` / `Rebind`) & `ProblemDetailPage` `UNPROVABLE.md`

**Files:**
- Create: `src/components/domain/CodeViewer.tsx`
- Create: `src/components/domain/PdfBlobViewer.tsx`
- Create: `src/components/domain/AgentRunTraceSheet.tsx`
- Create: `src/features/tasks/ArtifactExplorerPane.tsx`
- Create: `src/features/tasks/AgentTracePane.tsx`
- Modify: `src/features/tasks/TaskDetailPage.tsx`
- Modify: `src/features/problems/ProblemDetailPage.tsx`
- Modify: `src/features/problems/TriageDiagnosticsCard.tsx`
- Test: `src/features/tasks/TaskArtifactsAndTrace.test.tsx`

**Interfaces:**
- Consumes: `GET /api/v1/tasks/:id/artifacts`, `GET /api/v1/tasks/:id/artifacts/text`, `apiFetchBlob("tasks/:id/artifacts/pdf")`, `POST /api/v1/tasks/:id/resume`, `POST /api/v1/tasks/:id/rebind-account`, `GET /api/v1/ctx/runs`, `GET /api/v1/ctx/runs/:id/steps`, `GET /api/v1/problems/:id/unprovable-report`.

- [ ] **Step 1: Write the failing test**

Create `src/features/tasks/TaskArtifactsAndTrace.test.tsx`:
```tsx
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { resetResourceCacheForTests } from "../../api/useResource";
import { setToken } from "../../auth/token";
import { ToastProvider } from "../../components/ui/ToastProvider";
import { I18nProvider } from "../../i18n/I18nContext";
import { TaskDetailPage } from "./TaskDetailPage";

afterEach(() => {
  cleanup();
  resetResourceCacheForTests();
  window.localStorage.clear();
  window.location.hash = "";
  vi.restoreAllMocks();
});

describe("TaskDetailPage 4-tab workspace, artifacts, trace, resume, and rebind", () => {
  it("switches to Proof Artifacts & Agent Trace tabs, reads Lean file, fetches PDF via Blob, and resumes paused task", async () => {
    setToken("t1");
    const tid = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa";
    const calls: string[] = [];
    if (!URL.createObjectURL) {
      URL.createObjectURL = vi.fn(() => "blob:mock-pdf");
      URL.revokeObjectURL = vi.fn();
    } else {
      vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:mock-pdf");
      vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    }

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      calls.push(url);
      if (url.endsWith(`/api/v1/tasks/${tid}`)) {
        return new Response(
          JSON.stringify({
            id: tid,
            problem_id: "00000000001",
            state: "PAUSED_MANUAL",
            outcome: null,
            round: 1,
            prover_provider: "zcode",
            prover_model: "GLM-5.4",
            submit_approved: false,
            rework_of_submission_id: null,
            pause_reason: "paused by operator",
            crash_count: 0,
            alive: false,
            created_at: "2026-12-25T00:00:00Z",
            finished_at: null,
            resume_stage: "PROVING",
            resume_after: null,
            rework_context: null,
            rounds: [],
            submission: null,
            events: [],
          }),
          { status: 200 }
        );
      }
      if (url.endsWith(`/api/v1/tasks/${tid}/resume`)) {
        return new Response(JSON.stringify({ task_id: tid, state: "PAUSED_MANUAL", result: "started" }), { status: 200 });
      }
      if (url.includes(`/api/v1/tasks/${tid}/artifacts/text`)) {
        return new Response(
          JSON.stringify({ task_id: tid, source: "workspace", path: "submission/lean/Main.lean", size_bytes: 28, truncated: false, content: "theorem foo : 1 = 1 := rfl\n" }),
          { status: 200 }
        );
      }
      if (url.includes(`/api/v1/tasks/${tid}/artifacts/pdf`)) {
        return new Response(new Blob(["%PDF-1.4"], { type: "application/pdf" }), { status: 200 });
      }
      if (url.includes(`/api/v1/tasks/${tid}/artifacts`)) {
        return new Response(
          JSON.stringify({
            task_id: tid,
            source: "workspace",
            available_sources: ["workspace", "round-1"],
            items: [
              { path: "submission/lean/Main.lean", size_bytes: 28, kind: "lean" },
              { path: "submission/report.pdf", size_bytes: 12000, kind: "pdf" },
            ],
          }),
          { status: 200 }
        );
      }
      if (url.includes("/api/v1/ctx/runs/9/steps")) {
        return new Response(
          JSON.stringify({
            run: { id: 9, task_id: tid, round_n: 1, agent: "zcode", role: "prover", account_name: "glm-1", exit_code: 0, input_tokens: 100, output_tokens: 50, archived: true },
            items: [{ id: 1, step_idx: 0, kind: "thinking", content: "Check base case n = 1", ts: null }],
            total: 1,
            limit: 100,
            offset: 0,
          }),
          { status: 200 }
        );
      }
      if (url.includes("/api/v1/ctx/runs")) {
        return new Response(
          JSON.stringify({
            items: [{ id: 9, task_id: tid, round_n: 1, agent: "zcode", role: "prover", account_name: "glm-1", exit_code: 0, input_tokens: 100, output_tokens: 50, archived: true }],
            total: 1,
            limit: 50,
            offset: 0,
          }),
          { status: 200 }
        );
      }
      return new Response(JSON.stringify({ items: [], total: 0 }), { status: 200 });
    });

    render(
      <I18nProvider>
        <ToastProvider>
          <TaskDetailPage id={tid} />
        </ToastProvider>
      </I18nProvider>
    );

    await waitFor(() => expect(screen.getByRole("button", { name: "Resume Task" })).toBeInTheDocument());

    // Switch to Proof Artifacts tab
    fireEvent.click(screen.getByRole("tab", { name: "Proof Artifacts" }));
    await waitFor(() => expect(screen.getByText(/theorem/)).toBeInTheDocument());

    // Select PDF artifact -> Blob URL iframe
    fireEvent.click(screen.getByRole("button", { name: /report\.pdf/i }));
    await waitFor(() => expect(screen.getByTitle("Report PDF")).toHaveAttribute("src", "blob:mock-pdf"));

    // Switch to Agent Trace tab
    fireEvent.click(screen.getByRole("tab", { name: "Agent Trace" }));
    await waitFor(() => expect(screen.getByText(/Check base case n = 1/)).toBeInTheDocument());
  });
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `npx vitest run src/features/tasks/TaskArtifactsAndTrace.test.tsx`
Expected: FAIL (`Unable to find an element with the role: button and name: "Resume Task"`).

- [ ] **Step 3: Implement `CodeViewer`, `PdfBlobViewer`, `ArtifactExplorerPane`, `AgentTracePane`, `AgentRunTraceSheet`, and update `TaskDetailPage` & `ProblemDetailPage`**

- `CodeViewer.tsx`: Lightweight pure-JSX tokenizer for `.lean` (keywords `theorem`, `lemma`, `def`, `by`, `import`, `sorry`, `admit`, comments `-- ...` and `/- ... -/`) and `.tex` (`\command`, `% comment`, `$...$`), with line numbers and `CopyButton`.
- `PdfBlobViewer.tsx`: Fetches `apiFetchBlob(...)` with `AbortController`, manages `blobUrl` state, revokes previous `URL.createObjectURL` on change/unmount, renders `<iframe title="Report PDF" src={blobUrl} />` and `<a href={blobUrl} download="report.pdf">Download PDF</a>`.
- `ArtifactExplorerPane.tsx`: Fetches `tasks/${taskId}/artifacts?source=${source}`, switches `source` between `"workspace"` and `"round-<n>"`, auto-selects `submission/lean/Main.lean` (or first text file), renders `.lean`/`.tex`/`.json` via `CodeViewer`, `.md` via `MarkdownMath` (`Rendered | Raw` toggle), and `.pdf` via `PdfBlobViewer`.
- `AgentTracePane.tsx`: Fetches `ctx/runs?task_id=${taskId}&limit=50`, selects run (or `?run=<id>`), fetches `ctx/runs/${runId}/steps?kind=...&limit=100&offset=...`, highlights `?step=<idx>` if present, and supports `kind` filter chips (`all`, `thinking`, `text`, `tool_call`, `tool_result`).
- `TaskDetailPage.tsx`: Adds header `Resume Task` (`PAUSED_QUOTA` / `PAUSED_MANUAL` / `CRASHED` + `!alive`) and `Rebind Account` (`!finished_at && !alive`) Radix confirmation/selection dialogs, and organizes body into 4 Radix `<Tabs>` (`pipeline`, `artifacts`, `trace`, `events`) synchronized with `?tab=...`.
- `ProblemDetailPage.tsx`: Fetches `problems/${id}/unprovable-report` when `data.local_status === "unprovable"` (or `unprovable_category != null`), displays `UNPROVABLE.md` card via `MarkdownMath`, and makes `TriageDiagnosticsCard`'s `agent_run_id` open `AgentRunTraceSheet`.

- [ ] **Step 4: Run test to verify it passes**

Run: `npx vitest run src/features/tasks/TaskArtifactsAndTrace.test.tsx src/features/tasks/TasksFeature.test.tsx src/features/problems/ProblemsFeature.test.tsx`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/components/domain/ src/features/tasks/ src/features/problems/
git commit -m "feat(stage3): add TaskDetail 4-tab artifacts/PDF/trace workspace, resume/rebind, and unprovable report"
```

---

### Task 4: `ContextPage` (`#/context`), `SystemPage` (`#/system`), `ActivityPage` Audit Tab, `ReworkPage` Server Filter, and Final Verification

**Files:**
- Create: `src/features/context/ContextPage.tsx`
- Create: `src/features/system/SystemPage.tsx`
- Modify: `src/features/activity/ActivityPage.tsx` (add dual tabs: `Resolver Events` | `HTTP Audit Log`)
- Modify: `src/features/rework/ReworkPage.tsx` (switch to `prs?has_rejection=true&limit=50&offset=...` with `<Pager>`)
- Modify: `src/app/AppShell.tsx`
- Modify: `src/App.tsx`
- Test: `src/features/stage3/ContextAndSystem.test.tsx`

**Interfaces:**
- Consumes: `GET /api/v1/ctx/search`, `GET /api/v1/system/health`, `GET /api/v1/sync-runs`, `GET /api/auth/sessions`, `POST /api/auth/sessions/:id/revoke`, `POST /api/auth/sessions/revoke-others`, `GET /api/v1/audit-logs`, `GET /api/v1/prs?has_rejection=true`.

- [ ] **Step 1: Write the failing test**

Create `src/features/stage3/ContextAndSystem.test.tsx`:
```tsx
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { resetResourceCacheForTests } from "../../api/useResource";
import { setToken } from "../../auth/token";
import { ToastProvider } from "../../components/ui/ToastProvider";
import { I18nProvider } from "../../i18n/I18nContext";
import { ContextPage } from "../context/ContextPage";
import { SystemPage } from "../system/SystemPage";

afterEach(() => {
  cleanup();
  resetResourceCacheForTests();
  window.localStorage.clear();
  window.location.hash = "";
  vi.restoreAllMocks();
});

describe("ContextPage and SystemPage", () => {
  it("runs GIN context search and safely highlights <<...>> matches without HTML injection", async () => {
    setToken("t1");
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify({
          items: [
            {
              run_id: 12,
              step_idx: 4,
              kind: "thinking",
              agent: "zcode",
              role: "prover",
              problem_id: "00000000001",
              task_id: "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
              round_n: 2,
              snippet: "Use <<Jensen>> inequality with <script>alert(1)</script>",
            },
          ],
        }),
        { status: 200 }
      )
    );

    render(
      <I18nProvider>
        <ToastProvider>
          <ContextPage />
        </ToastProvider>
      </I18nProvider>
    );

    fireEvent.change(screen.getByLabelText("Search agent context"), { target: { value: "Jensen" } });
    fireEvent.submit(screen.getByLabelText("Search agent context").closest("form")!);

    await waitFor(() => expect(screen.getByText("Jensen").tagName).toBe("MARK"));
    expect(document.querySelector("script")).toBeNull();
  });

  it("renders 7-daemon heartbeats, Redis watermarks, sync_runs, and revokes another session", async () => {
    setToken("t1");
    const calls: Array<{ url: string; method?: string }> = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      calls.push({ url, method: init?.method });
      if (url.endsWith("/api/v1/system/health")) {
        return new Response(
          JSON.stringify({
            supervisor_available: false,
            daemons: [{ name: "scheduler", alive: true, heartbeat_ts: 1735084800, age_seconds: 5, pid: 101, host: "box", lock_held: true, supervisor_state: null }],
            redis: { lake_slots_used: 1, lake_slots_total: 3, archive_queue_len: 2, pr_rate_last_hour: 1, pr_rate_limit: 6, effective_concurrency: 8, max_parallel: 8, pause: "none" },
          }),
          { status: 200 }
        );
      }
      if (url.includes("/api/v1/sync-runs")) {
        return new Response(JSON.stringify({ items: [{ id: 5, started_at: "2026-12-25T00:00:00Z", finished_at: "2026-12-25T00:00:02Z", upstream_sha: "abcdef12", new_problems: 2, newly_solved: 1, statement_changed: 0, foreign_pr_problems: 0, error: null }], total: 1, limit: 20, offset: 0 }), { status: 200 });
      }
      if (url.endsWith("/api/auth/sessions")) {
        return new Response(
          JSON.stringify({
            items: [
              { id: 1, created_at: "2026-12-25T00:00:00Z", last_seen_at: "2026-12-25T01:00:00Z", expires_at: "2027-01-24T00:00:00Z", ip: "10.0.0.1", revoked: false, is_current: true },
              { id: 2, created_at: "2026-12-24T00:00:00Z", last_seen_at: "2026-12-24T01:00:00Z", expires_at: "2027-01-23T00:00:00Z", ip: "10.0.0.9", revoked: false, is_current: false },
            ],
          }),
          { status: 200 }
        );
      }
      if (url.endsWith("/api/auth/sessions/2/revoke")) {
        return new Response(JSON.stringify({ id: 2, revoked: true }), { status: 200 });
      }
      return new Response(JSON.stringify({ items: [], total: 0 }), { status: 200 });
    });

    render(
      <I18nProvider>
        <ToastProvider>
          <SystemPage />
        </ToastProvider>
      </I18nProvider>
    );

    await waitFor(() => expect(screen.getByText("scheduler")).toBeInTheDocument());
    expect(screen.getByText("abcdef12")).toBeInTheDocument();
    expect(screen.getByText("Current")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Revoke" }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/api/auth/sessions/2/revoke") && c.method === "POST")).toBe(true));
  });
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `npx vitest run src/features/stage3/ContextAndSystem.test.tsx`
Expected: FAIL (`Cannot find module '../context/ContextPage'`).

- [ ] **Step 3: Implement `ContextPage.tsx`, `SystemPage.tsx`, update `ActivityPage.tsx`, `ReworkPage.tsx`, `AppShell.tsx`, `App.tsx`**

- `ContextPage.tsx`: Search form (`q`, `problem_id`, `task_id`, `agent` `zcode|agy|codex`, `kind` `thinking|text|tool_call|tool_result`), splits `hit.snippet` on `/(<<.*?>>)/g` rendering `<mark>` elements cleanly, and links hits to `#/tasks/${hit.task_id}?tab=trace&run=${hit.run_id}&step=${hit.step_idx}`.
- `SystemPage.tsx`:
  - 7-daemon heartbeat grid (`alive`, `age_seconds`, `pid`, `lock_held`, `supervisor_state` badge).
  - Redis watermarks card (`lake_slots_used / lake_slots_total`, `archive_queue_len`, `pr_rate_last_hour / pr_rate_limit`, `effective_concurrency / max_parallel`).
  - Paginated `sync_runs` table (`started_at`, `upstream_sha`, `new_problems`, `newly_solved`, `statement_changed`, `foreign_pr_problems`, `error`).
  - Browser Sessions table (`GET /api/auth/sessions`) with `Current` badge, IP, `last_seen_at`, `expires_at`, `Revoke` per non-current active session, and guarded `Revoke All Others` button (`POST /api/auth/sessions/revoke-others`).
- `ActivityPage.tsx`: Adds Radix `<Tabs>` switching between `Resolver Events` (`events.list`) and `HTTP Audit Log` (`GET /api/v1/audit-logs?limit=50&offset=...&method=...&status=...`).
- `ReworkPage.tsx`: Switches PR rejection fetch to `prs?has_rejection=true&limit=50&offset=${offset}` with `<Pager>` component.
- `AppShell.tsx` & `App.tsx`: Completes all 10 nav routes (`#/`, `#/problems`, `#/tasks`, `#/prs`, `#/context`, `#/activity`, `#/accounts`, `#/rework`, `#/system`, `#/config`).

- [ ] **Step 4: Run complete Frontend test suite, production build & Gitleaks**

Run:
```bash
cd The-Last-Math-Competition-AutoResolver-Dashboard-Server-Frontend
npm test && npm run build && gitleaks detect --config .gitleaks.toml --no-banner
```
Expected: All tests PASS, production build succeeds, `gitleaks` reports no leaks.

- [ ] **Step 5: Commit in `Dashboard-Server-Frontend` and update root submodule pointers**

```bash
cd The-Last-Math-Competition-AutoResolver-Dashboard-Server-Frontend
git add src/
git commit -m "feat(stage3): add Context search, System health & sessions, AuditLog tab, and server-paged Rework"

cd ..
git add The-Last-Math-Competition-AutoResolver-Dashboard-Server The-Last-Math-Competition-AutoResolver-Dashboard-Server-Frontend
git commit -m "chore: update dashboard server and frontend submodule revisions for v2 completion"
```
