# Stage 1 — Pure-Frontend Existing API Completion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver every frontend capability already backed by the existing 19 `/api/v1/*` routes in `Dashboard-Server` without touching any Python code: global `Activity` event/audit stream (`GET /api/v1/events`), full `ConfigPage` schema & array coverage (`fallbacks`, `blocked_urls`, `extra_blocked_paths`), missing list filters (`max_triage`, `problem_id`), `ReworkPage` multi-page rejection aggregation + dirty-bar parity + per-problem limit editing, GitHub proof artifact deep-links, and 100% EN/ZH localization parity.

**Architecture:** Extends the modular React 19 + TypeScript + Tailwind v4 + Radix UI SPA inside `The-Last-Math-Competition-AutoResolver-Dashboard-Server-Frontend` using the existing `useResource` hook, `I18nProvider`, `ToastProvider`, and hash query router (`src/app/router.ts`).

**Tech Stack:** React 19, TypeScript ~5.7, Vite 6.2, Tailwind CSS v4, Radix UI, Lucide React, Vitest 3 + Testing Library.

**Spec:** `docs/design/2026-12-25-dashboard-v2-fullstack-completion-design.md` (§1.2 Tier A, §3.1, §3.2 #3, §4.1)

## Global Constraints

- **Zero backend modifications**: Work strictly inside `The-Last-Math-Competition-AutoResolver-Dashboard-Server-Frontend`.
- **Zero CDN dependencies**: Do not add external scripts, fonts, or stylesheets.
- **Backward test compatibility**: Keep all existing Vitest tests (`src/pages/Pages.test.tsx`, `src/features/config/ConfigAndRework.test.tsx`, `src/App.test.tsx`, `src/features/*`) passing without relaxing assertions. In particular:
  - Preserve the 5 editable domain group titles (`Concurrency & Pause`, `Triage`, `Models & Review Policy`, `Quota Thresholds`, `Submission & Polling`) and exact `aria-label`s.
  - Only include a field in `PUT /api/v1/config` `patch` when the user actually modified it relative to `cfg.data` (using deep JSON equality for array fields and ignoring untouched `undefined` fields in minimal test fixtures).
  - In `ReworkPage`, only fetch additional `prs` pages when `firstPage.total > firstPage.items.length`, and keep the table's direct `Unlock` button working without an extra blocking modal so existing `Pages.test.tsx` assertions pass.
- **Bilingual parity**: Every visible UI label, button, placeholder, and banner in `ConfigPage`, `UnsavedChangesBar`, `ReworkPage`, `ActivityPage`, and `PrDetailSheet` must resolve through `t(...)` in both `en.ts` and `zh.ts`.
- **Tabular numbers**: Apply `font-mono-tabular` to IDs, timestamps, cursor IDs, counts, and config keys.

## File Structure

```text
The-Last-Math-Competition-AutoResolver-Dashboard-Server-Frontend/
  src/
    types.ts                                  # Modify: EventItem, EventsListPayload, RoleFallbackSpec, ConfigData types
    utils/
      githubLinks.ts                          # Create: derive Main.lean / report.tex / report.pdf / commit GitHub URLs
      githubLinks.test.ts                     # Create: unit tests for fork_repo/upstream_repo URL derivation
    i18n/messages/
      en.ts                                   # Modify: Stage 1 keys (activity, filters, config advanced, github links, rework limit)
      zh.ts                                   # Modify: Stage 1 Chinese translations
    app/
      AppShell.tsx                            # Modify: add #/activity in Monitor nav group + breadcrumb
    App.tsx                                   # Modify: wire #/activity route
    features/
      activity/
        ActivityPage.tsx                      # Create: cursor-paged live-tail events stream with category & entity filters
        ActivityFeature.test.tsx              # Create: cursor pagination, live tail, category filter, Overview card tests
      overview/
        RecentActivityCard.tsx                # Create: latest 8 high-signal events summary for Overview Tier 4
        OverviewPage.tsx                      # Modify: mount RecentActivityCard below QuotaPanel
      config/
        configFields.ts                       # Create: full EDITABLE & PROTECTED field definitions (Common + Advanced)
        FallbackChainEditor.tsx               # Create: ordered array editor for {cli, model, reasoning_level, effort}
        StringListEditor.tsx                  # Create: ordered array editor for blocked_urls / extra_blocked_paths
        UnsavedChangesBar.tsx                 # Modify: localize "Unsaved changes" & "Preview diff", support array formatting
        RevisionDiffTable.tsx                 # Modify: format object/array diff pills cleanly
        ConfigPage.tsx                        # Modify: Common + Advanced disclosures, array editors, deep-equal diffing
        ConfigFullCoverage.test.tsx           # Create: tests for advanced fields, FallbackChainEditor, StringListEditor, i18n
      problems/
        ProblemsPage.tsx                      # Modify: add max_triage filter synced to URL query
      tasks/
        TasksPage.tsx                         # Modify: add problem_id filter synced to URL query
        TaskDetailPage.tsx                    # Modify: render GitHub deep-links when submission + config repos present
      prs/
        PullRequestsPage.tsx                  # Modify: add problem_id filter synced to URL query
      rework/
        ReworkPage.tsx                        # Modify: bounded multi-page PR scan, dirty indicators + UnsavedChangesBar, per-problem limit edit, full i18n
      stage1/
        FiltersAndLinks.test.tsx              # Create: tests for max_triage, problem_id filters, Rework multi-page + dirty bar, PrDetailSheet GitHub links
    components/domain/
      PrDetailSheet.tsx                       # Modify: GitHub deep-links section + custom unlock limit input
```

---

### Task 1: Type Contracts, GitHub Proof Deep-Link Utility, and Full Stage 1 EN/ZH Localization

**Files:**
- Modify: `src/types.ts`
- Create: `src/utils/githubLinks.ts`
- Create: `src/utils/githubLinks.test.ts`
- Modify: `src/i18n/messages/en.ts`
- Modify: `src/i18n/messages/zh.ts`

**Interfaces:**
- Consumes: Existing `src/types.ts`, `src/i18n/messages/{en,zh}.ts`.
- Produces:
  - `EventItem` (`{ id: number; task_id: string | null; problem_id: string | null; type: string; payload: Record<string, unknown>; ts: string | null }`), `EventsListPayload` (`{ items: EventItem[]; next_after_id: number }`), `RoleFallbackSpec` (`{ cli: "zcode" | "agy" | "codex"; model: string; reasoning_level?: string | null; effort?: string | null }`).
  - `buildGithubProofLinks(params: { forkRepo?: string | null; upstreamRepo?: string | null; prUrl?: string | null; branch?: string | null; commitSha?: string | null; submissionDir?: string | null; problemId?: string | null }): { repoSlug: string; ref: string; mainLeanUrl: string; reportTexUrl: string; reportPdfUrl: string; commitUrl: string | null } | null`.

- [ ] **Step 1: Write the failing test for `githubLinks` and `EventItem` types**

Create `src/utils/githubLinks.test.ts`:
```ts
import { describe, expect, it } from "vitest";
import type { EventItem, EventsListPayload, RoleFallbackSpec } from "../types";
import { buildGithubProofLinks } from "./githubLinks";

describe("buildGithubProofLinks & Stage 1 types", () => {
  it("derives Lean, LaTeX, PDF, and commit links from fork_repo and submission metadata", () => {
    const links = buildGithubProofLinks({
      forkRepo: "Alice/The-Last-Math-Competition",
      upstreamRepo: "RSI-Labs/The-Last-Math-Competition",
      prUrl: "https://github.com/RSI-Labs/The-Last-Math-Competition/pull/42",
      branch: "submission-00000000001",
      commitSha: "deadbeef1234",
      submissionDir: "submissions/00000000001",
      problemId: "00000000001",
    });

    expect(links).not.toBeNull();
    expect(links?.repoSlug).toBe("Alice/The-Last-Math-Competition");
    expect(links?.ref).toBe("deadbeef1234");
    expect(links?.mainLeanUrl).toBe(
      "https://github.com/Alice/The-Last-Math-Competition/blob/deadbeef1234/submissions/00000000001/lean/Main.lean"
    );
    expect(links?.reportTexUrl).toBe(
      "https://github.com/Alice/The-Last-Math-Competition/blob/deadbeef1234/submissions/00000000001/report.tex"
    );
    expect(links?.reportPdfUrl).toBe(
      "https://github.com/Alice/The-Last-Math-Competition/blob/deadbeef1234/submissions/00000000001/report.pdf"
    );
    expect(links?.commitUrl).toBe(
      "https://github.com/Alice/The-Last-Math-Competition/commit/deadbeef1234"
    );
  });

  it("falls back to branch and problemId when commitSha or submissionDir is absent, and returns null without repo or ref", () => {
    const branchOnly = buildGithubProofLinks({
      forkRepo: "https://github.com/Alice/TLMC-Fork.git",
      branch: "submission-00000000009",
      problemId: "00000000009",
    });
    expect(branchOnly?.mainLeanUrl).toBe(
      "https://github.com/Alice/TLMC-Fork/blob/submission-00000000009/submissions/00000000009/lean/Main.lean"
    );
    expect(branchOnly?.commitUrl).toBeNull();

    expect(buildGithubProofLinks({ branch: "main" })).toBeNull();

    const ev: EventItem = {
      id: 10,
      task_id: null,
      problem_id: "00000000001",
      type: "ctl_pause_set",
      payload: { level: "drain" },
      ts: "2026-12-25T00:00:00Z",
    };
    const list: EventsListPayload = { items: [ev], next_after_id: 10 };
    const spec: RoleFallbackSpec = { cli: "codex", model: "gpt-5.4", effort: "high" };
    expect(list.next_after_id).toBe(10);
    expect(spec.cli).toBe("codex");
  });
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `npx vitest run src/utils/githubLinks.test.ts`
Expected: FAIL (`Cannot find module './githubLinks'`).

- [ ] **Step 3: Update `src/types.ts`, create `src/utils/githubLinks.ts`, and update `en.ts` / `zh.ts`**

Append to `src/types.ts`:
```ts
export interface EventItem {
  id: number;
  task_id: string | null;
  problem_id: string | null;
  type: string;
  payload: Record<string, unknown>;
  ts: string | null;
}

export interface EventsListPayload {
  items: EventItem[];
  next_after_id: number;
}

export interface RoleFallbackSpec {
  cli: "zcode" | "agy" | "codex";
  model: string;
  reasoning_level?: string | null;
  effort?: string | null;
}
```

Create `src/utils/githubLinks.ts`:
```ts
export interface GithubProofLinkParams {
  forkRepo?: string | null;
  upstreamRepo?: string | null;
  prUrl?: string | null;
  branch?: string | null;
  commitSha?: string | null;
  submissionDir?: string | null;
  problemId?: string | null;
}

export interface GithubProofLinks {
  repoSlug: string;
  ref: string;
  mainLeanUrl: string;
  reportTexUrl: string;
  reportPdfUrl: string;
  commitUrl: string | null;
}

function normalizeRepoSlug(raw: string | null | undefined): string {
  if (!raw) return "";
  let cleaned = raw.trim();
  cleaned = cleaned.replace(/^https?:\/\/github\.com\//i, "");
  cleaned = cleaned.replace(/\.git$/i, "");
  cleaned = cleaned.replace(/^\/+|\/+$/g, "");
  if (!cleaned || cleaned.toLowerCase().includes("your-github-id")) return "";
  return /^[^/\s]+\/[^/\s]+$/.test(cleaned) ? cleaned : "";
}

function normalizeSubDir(submissionDir: string | null | undefined, problemId: string | null | undefined): string {
  const raw = (submissionDir || "").trim().replace(/^\/+|\/+$/g, "");
  if (raw) {
    const idx = raw.lastIndexOf("submissions/");
    if (idx !== -1) return raw.slice(idx);
    if (!raw.startsWith("var/")) return raw;
  }
  if (problemId) return `submissions/${problemId}`;
  return "";
}

export function buildGithubProofLinks(params: GithubProofLinkParams): GithubProofLinks | null {
  const repoSlug = normalizeRepoSlug(params.forkRepo) || normalizeRepoSlug(params.upstreamRepo);
  const ref = (params.commitSha || params.branch || "").trim();
  const subDir = normalizeSubDir(params.submissionDir, params.problemId);
  if (!repoSlug || !ref || !subDir) return null;

  const encodedRef = encodeURIComponent(ref);
  const baseBlob = `https://github.com/${repoSlug}/blob/${encodedRef}/${subDir}`;
  return {
    repoSlug,
    ref,
    mainLeanUrl: `${baseBlob}/lean/Main.lean`,
    reportTexUrl: `${baseBlob}/report.tex`,
    reportPdfUrl: `${baseBlob}/report.pdf`,
    commitUrl: params.commitSha ? `https://github.com/${repoSlug}/commit/${encodeURIComponent(params.commitSha)}` : null,
  };
}
```

Add all Stage 1 keys to `src/i18n/messages/en.ts` and `src/i18n/messages/zh.ts`:
- Navigation & Overview: `"nav.activity"`, `"overview.recentActivityTitle"`, `"overview.recentActivityViewAll"`, `"overview.recentActivityEmpty"`.
- Activity view: `"activity.title"`, `"activity.liveTailOn"`, `"activity.liveTailOff"`, `"activity.loadOlder"`, `"activity.filterCategory"`, `"activity.catAll"`, `"activity.catTransitions"`, `"activity.catAccounts"`, `"activity.catPrsSync"`, `"activity.catAuditCtl"`, `"activity.catErrors"`, `"activity.filterEntity"`, `"activity.empty"`.
- Missing filter labels: `"problems.filterMaxTriage"`, `"tasks.filterProblemId"`, `"prs.filterProblemId"`.
- Config advanced fields & arrays: `"config.advancedSettings"`, `"config.addFallback"`, `"config.addUrl"`, `"config.removeItem"`, `"config.moveUp"`, `"config.moveDown"`, `"config.emptyList"`, `"config.unsavedRegion"`, `"config.previewDiff"`, `"config.noChangesToSave"`, `"config.noProtectedChanges"`, `"config.savedWithRev"`, `"config.savedProtectedWithRev"`, `"config.schemaRulesSummary"`, `"config.lockedBadge"`, `"config.unlockedBadge"`, plus labels for `triage.cli`, `triage.model`, `triage.reasoning_level`, `triage.effort`, `triage.selection_policy`, `triage.fallbacks`, `prover.cli`, `prover.reasoning_level`, `prover.effort`, `prover.timeout_hours`, `prover.session_db_per_task`, `prover.selection_policy`, `prover.fallbacks`, `reviewer.cli`, `reviewer.reasoning_level`, `reviewer.effort`, `reviewer.timeout_hours`, `reviewer.isolated_project`, `reviewer.selection_policy`, `reviewer.fallbacks`, `review.require_distinct_provider`, `quota.cache_seconds`, `quota.triage.*`, `quota.prover.*`, `quota.reviewer.*`, `submit.recheck_upstream`, `resumer.max_crash_retries`, `resumer.unknown_reset_probe_minutes`, and all protected keys (`isolation.*`, `github_id`, `fork_repo`, `upstream_repo`, `lean.*`, `quota.glm_*`, `accounts.*`, `control.*`).
- Rework & PR links: `"rework.savedMsg"`, `"rework.unlockedMsg"`, `"rework.followSubmitMode"`, `"rework.editLimitTitle"`, `"rework.scanWarning"`, `"prSheet.proofFilesTitle"`, `"prSheet.viewMainLean"`, `"prSheet.viewReportTex"`, `"prSheet.viewReportPdf"`, `"prSheet.viewCommit"`, `"prSheet.unlockLimitPlaceholder"`.

- [ ] **Step 4: Run test to verify it passes**

Run: `npx vitest run src/utils/githubLinks.test.ts`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/types.ts src/utils/githubLinks.ts src/utils/githubLinks.test.ts src/i18n/messages/en.ts src/i18n/messages/zh.ts
git commit -m "feat(stage1): add event types, GitHub proof link builder, and Stage 1 i18n keys"
```

---

### Task 2: Global `ActivityPage` (`GET /api/v1/events`) & `Overview` Recent Activity Card

**Files:**
- Create: `src/features/activity/ActivityPage.tsx`
- Create: `src/features/overview/RecentActivityCard.tsx`
- Modify: `src/features/overview/OverviewPage.tsx`
- Modify: `src/app/AppShell.tsx`
- Modify: `src/App.tsx`
- Test: `src/features/activity/ActivityFeature.test.tsx`

**Interfaces:**
- Consumes: `GET /api/v1/events?after_id=<n>&limit=<n>`, `useHashRoute`, `StatusBadge`, `Card`, `Button`.
- Produces: `#/activity` route (`ActivityPage`), `RecentActivityCard` in `OverviewPage` (shows latest 8 events, link to `#/activity`).

- [ ] **Step 1: Write the failing test**

Create `src/features/activity/ActivityFeature.test.tsx`:
```tsx
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { resetResourceCacheForTests } from "../../api/useResource";
import { setToken } from "../../auth/token";
import { ToastProvider } from "../../components/ui/ToastProvider";
import { I18nProvider } from "../../i18n/I18nContext";
import { ActivityPage } from "./ActivityPage";

afterEach(() => {
  cleanup();
  resetResourceCacheForTests();
  window.localStorage.clear();
  window.location.hash = "";
  vi.restoreAllMocks();
});

describe("ActivityPage", () => {
  it("fetches events via cursor, classifies categories, filters by category and problem/task text, and appends incremental tail events", async () => {
    setToken("t1");
    let callCount = 0;
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes("/api/v1/events")) {
        callCount += 1;
        if (callCount === 1) {
          return new Response(
            JSON.stringify({
              items: [
                {
                  id: 101,
                  task_id: "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                  problem_id: "00000000001",
                  type: "transition",
                  payload: { from: "QUEUED", to: "PROVING" },
                  ts: "2026-12-25T02:00:00Z",
                },
                {
                  id: 102,
                  task_id: null,
                  problem_id: null,
                  type: "ctl_pause_set",
                  payload: { actor: "session-1", level: "drain" },
                  ts: "2026-12-25T02:01:00Z",
                },
              ],
              next_after_id: 102,
            }),
            { status: 200 }
          );
        }
        return new Response(
          JSON.stringify({
            items: [
              {
                id: 103,
                task_id: null,
                problem_id: null,
                type: "account_cooldown",
                payload: { account: "glm-1", seconds: 300 },
                ts: "2026-12-25T02:02:00Z",
              },
            ],
            next_after_id: 103,
          }),
          { status: 200 }
        );
      }
      return new Response(JSON.stringify({}), { status: 200 });
    });

    render(
      <I18nProvider>
        <ToastProvider>
          <ActivityPage />
        </ToastProvider>
      </I18nProvider>
    );

    await waitFor(() => expect(screen.getByText("ctl_pause_set")).toBeInTheDocument());
    expect(screen.getByText("00000000001")).toBeInTheDocument();

    // Filter to Control Audit category
    fireEvent.click(screen.getByRole("button", { name: "Control Audit" }));
    expect(screen.getByText("ctl_pause_set")).toBeInTheDocument();
    expect(screen.queryByText("transition")).not.toBeInTheDocument();

    // Reset to All and click Refresh to tail event #103
    fireEvent.click(screen.getByRole("button", { name: "All" }));
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(screen.getByText("account_cooldown")).toBeInTheDocument());
  });
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `npx vitest run src/features/activity/ActivityFeature.test.tsx`
Expected: FAIL (`Cannot find module './ActivityPage'`).

- [ ] **Step 3: Implement `ActivityPage.tsx`, `RecentActivityCard.tsx`, and wire routes**

Create `src/features/activity/ActivityPage.tsx`:
```tsx
import { Activity, Pause, Play, RefreshCw, Search } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, api } from "../../api/client";
import { useHashRoute } from "../../app/router";
import { Button } from "../../components/ui/Button";
import { Card } from "../../components/ui/Card";
import { Skeleton } from "../../components/ui/Skeleton";
import { useI18n } from "../../i18n/I18nContext";
import type { EventItem, EventsListPayload } from "../../types";

export type EventCategory = "all" | "transitions" | "accounts" | "prs_sync" | "audit_ctl" | "errors";

export function classifyEventCategory(type: string): Exclude<EventCategory, "all"> {
  if (type.startsWith("ctl_")) return "audit_ctl";
  if (type.startsWith("account_") || type === "resume_deferred" || type === "task_account_rebound") {
    return "accounts";
  }
  if (type.includes("failed") || type.includes("unparseable") || type === "unprovable") {
    return "errors";
  }
  if (type.startsWith("pr_") || type.startsWith("rework_") || type.startsWith("upstream_") || type.startsWith("statement_") || type.startsWith("triage_")) {
    return "prs_sync";
  }
  return "transitions";
}

function categoryTone(cat: Exclude<EventCategory, "all">): string {
  switch (cat) {
    case "audit_ctl":
      return "bg-[var(--status-info-bg)] text-[var(--status-info-fg)] border-[var(--status-info-fg)]/30";
    case "accounts":
      return "bg-[var(--status-warn-bg)] text-[var(--status-warn-fg)] border-[var(--status-warn-fg)]/30";
    case "errors":
      return "bg-[var(--status-err-bg)] text-[var(--status-err-fg)] border-[var(--status-err-fg)]/30";
    case "prs_sync":
      return "bg-[var(--status-ok-bg)] text-[var(--status-ok-fg)] border-[var(--status-ok-fg)]/30";
    default:
      return "bg-[var(--status-muted-bg)] text-[var(--status-muted-fg)] border-[var(--border-subtle)]";
  }
}

function formatTs(iso: string | null): string {
  if (!iso) return "-";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toISOString().replace("T", " ").slice(0, 19) + "Z";
}

function formatVal(v: unknown): string {
  if (v === null) return "null";
  if (v === undefined) return "undefined";
  if (typeof v === "string") return v.length > 64 ? `${v.slice(0, 61)}…` : v;
  if (typeof v === "number" || typeof v === "boolean") return String(v);
  const s = JSON.stringify(v);
  return s.length > 64 ? `${s.slice(0, 61)}…` : s;
}

const MAX_BUFFER = 500;

export function ActivityPage() {
  const { t } = useI18n();
  const { searchParams, setQueryParams } = useHashRoute();

  const initialCategory = (searchParams.get("cat") as EventCategory) || "all";
  const [category, setCategory] = useState<EventCategory>(initialCategory);
  const [entityQuery, setEntityQuery] = useState(searchParams.get("q") || "");
  const [liveTail, setLiveTail] = useState(true);
  const [events, setEvents] = useState<EventItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const cursorRef = useRef<number>(0);

  const fetchIncremental = useCallback(async (isInitial = false) => {
    if (isInitial) setLoading(true);
    else setRefreshing(true);
    try {
      const res = await api<EventsListPayload>(
        "GET",
        `events?after_id=${cursorRef.current}&limit=100`
      );
      setError(null);
      if (res.items.length > 0) {
        cursorRef.current = res.next_after_id;
        setEvents((prev) => {
          const seen = new Set(prev.map((e) => e.id));
          const merged = [...prev, ...res.items.filter((e) => !seen.has(e.id))];
          merged.sort((a, b) => b.id - a.id);
          return merged.slice(0, MAX_BUFFER);
        });
      }
    } catch (err) {
      const msg = err instanceof ApiError ? err.detail || err.code : String(err);
      setError(msg);
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void fetchIncremental(true);
  }, [fetchIncremental]);

  useEffect(() => {
    if (!liveTail) return;
    const id = window.setInterval(() => {
      if (!document.hidden) void fetchIncremental(false);
    }, 8_000);
    return () => window.clearInterval(id);
  }, [liveTail, fetchIncremental]);

  useEffect(() => {
    const onRefresh = () => void fetchIncremental(false);
    window.addEventListener("tlmc:refresh", onRefresh);
    return () => window.removeEventListener("tlmc:refresh", onRefresh);
  }, [fetchIncremental]);

  const filtered = useMemo(() => {
    const needle = entityQuery.trim().toLowerCase();
    return events.filter((ev) => {
      if (category !== "all" && classifyEventCategory(ev.type) !== category) return false;
      if (!needle) return true;
      return (
        ev.type.toLowerCase().includes(needle) ||
        (ev.problem_id || "").toLowerCase().includes(needle) ||
        (ev.task_id || "").toLowerCase().includes(needle) ||
        JSON.stringify(ev.payload).toLowerCase().includes(needle)
      );
    });
  }, [events, category, entityQuery]);

  const categories: Array<{ id: EventCategory; label: string }> = [
    { id: "all", label: t("common.all") },
    { id: "transitions", label: t("activity.catTransitions") },
    { id: "accounts", label: t("activity.catAccounts") },
    { id: "prs_sync", label: t("activity.catPrsSync") },
    { id: "audit_ctl", label: t("activity.catAuditCtl") },
    { id: "errors", label: t("activity.catErrors") },
  ];

  return (
    <section className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <Activity className="h-5 w-5 text-[var(--accent-info)]" />
          <h1 className="m-0 text-[20px] leading-7 font-semibold text-[var(--fg-primary)]">
            {t("activity.title")}
          </h1>
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant={liveTail ? "primary" : "secondary"}
            size="sm"
            onClick={() => setLiveTail((v) => !v)}
          >
            {liveTail ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
            {liveTail ? t("activity.liveTailOn") : t("activity.liveTailOff")}
          </Button>
          <Button variant="secondary" size="sm" onClick={() => void fetchIncremental(false)} disabled={refreshing}>
            <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`} />
            {t("telemetry.refresh")}
          </Button>
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label={t("activity.filterCategory")}>
          {categories.map((cat) => {
            const active = category === cat.id;
            return (
              <button
                key={cat.id}
                type="button"
                aria-pressed={active}
                onClick={() => {
                  setCategory(cat.id);
                  setQueryParams({ cat: cat.id === "all" ? null : cat.id }, true);
                }}
                className={[
                  "h-7 rounded-md border px-2.5 text-[12px] leading-4 font-medium transition-colors cursor-pointer",
                  active
                    ? "border-[var(--accent-info)] bg-[var(--status-info-bg)] text-[var(--status-info-fg)]"
                    : "border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[var(--fg-secondary)] hover:bg-[var(--bg-elevated)] hover:text-[var(--fg-primary)]",
                ].join(" ")}
              >
                {cat.label}
              </button>
            );
          })}
        </div>

        <div className="relative min-w-[220px] flex-1 max-w-xs">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--fg-muted)]" />
          <input
            type="search"
            aria-label={t("activity.filterEntity")}
            placeholder={t("activity.filterEntity")}
            value={entityQuery}
            onChange={(e) => {
              const v = e.target.value;
              setEntityQuery(v);
              setQueryParams({ q: v.trim() || null }, true);
            }}
            className="h-8 w-full rounded-md border border-[var(--border-subtle)] bg-[var(--bg-surface)] pl-8 pr-3 text-[13px] text-[var(--fg-primary)] placeholder:text-[var(--fg-muted)] focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[var(--accent-info)]"
          />
        </div>
      </div>

      {error ? (
        <div
          role="alert"
          className="rounded-lg border border-[var(--status-err-fg)]/35 bg-[var(--status-err-bg)] px-4 py-2.5 text-[13px] text-[var(--status-err-fg)]"
        >
          {error}
        </div>
      ) : null}

      {loading && events.length === 0 ? (
        <Card className="p-4 flex flex-col gap-2">
          <Skeleton className="h-10 w-full" />
          <Skeleton className="h-10 w-full" />
          <Skeleton className="h-10 w-full" />
        </Card>
      ) : (
        <Card className="overflow-hidden">
          {filtered.length === 0 ? (
            <div className="px-4 py-8 text-center text-[13px] text-[var(--fg-secondary)]">
              {t("activity.empty")}
            </div>
          ) : (
            <div className="divide-y divide-[var(--border-subtle)]">
              {filtered.map((ev) => {
                const cat = classifyEventCategory(ev.type);
                const entries = Object.entries(ev.payload ?? {});
                return (
                  <div key={ev.id} className="px-4 py-2.5 flex flex-col gap-1.5 hover:bg-[var(--bg-elevated)]/40">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono-tabular text-[11px] text-[var(--fg-muted)]">#{ev.id}</span>
                        <span className="font-mono-tabular text-[11px] text-[var(--fg-secondary)]">
                          {formatTs(ev.ts)}
                        </span>
                        <span
                          className={`inline-flex items-center rounded border px-1.5 py-0.5 text-[11px] leading-4 font-mono-tabular font-semibold ${categoryTone(cat)}`}
                        >
                          {ev.type}
                        </span>
                      </div>
                      <div className="flex items-center gap-2 font-mono-tabular text-[12px]">
                        {ev.problem_id ? (
                          <a href={`#/problems/${ev.problem_id}`} className="text-[var(--accent-info)] hover:underline no-underline">
                            {ev.problem_id}
                          </a>
                        ) : null}
                        {ev.task_id ? (
                          <a href={`#/tasks/${ev.task_id}`} className="text-[var(--accent-info)] hover:underline no-underline">
                            {ev.task_id.slice(0, 8)}
                          </a>
                        ) : null}
                      </div>
                    </div>
                    {entries.length > 0 ? (
                      <div className="flex flex-wrap gap-1.5">
                        {entries.map(([k, v]) => (
                          <span
                            key={k}
                            className="inline-flex items-center gap-1 rounded border border-[var(--border-subtle)] bg-[var(--bg-sidebar)] px-1.5 py-0.5 text-[11px] font-mono-tabular text-[var(--fg-secondary)]"
                          >
                            <span className="text-[var(--fg-muted)]">{k}=</span>
                            <span className="text-[var(--fg-primary)]">{formatVal(v)}</span>
                          </span>
                        ))}
                      </div>
                    ) : null}
                  </div>
                );
              })}
            </div>
          )}
        </Card>
      )}
    </section>
  );
}
```

Create `src/features/overview/RecentActivityCard.tsx` (fetches `events?after_id=0&limit=50`, slices latest 8 items sorted descending by `id`, renders compact list + `View all →` link to `#/activity`), mount it in `OverviewPage.tsx`, add `{ hash: "#/activity", pathname: "/activity", labelKey: "nav.activity", icon: Activity }` to `MONITOR_NAV` in `AppShell.tsx`, and wire `pathname === "/activity"` in `App.tsx`.

- [ ] **Step 4: Run tests and build**

Run: `npx vitest run src/features/activity/ActivityFeature.test.tsx src/App.test.tsx src/features/overview/OverviewPage.test.tsx && npm run build`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/features/activity/ActivityPage.tsx src/features/activity/ActivityFeature.test.tsx src/features/overview/RecentActivityCard.tsx src/features/overview/OverviewPage.tsx src/app/AppShell.tsx src/App.tsx
git commit -m "feat(stage1): add global Activity event stream and Overview summary card"
```

---

### Task 3: Complete `ConfigPage` Schema Coverage (`configFields.ts`, `FallbackChainEditor`, `StringListEditor`, and Localized Diff Bar)

**Files:**
- Create: `src/features/config/configFields.ts`
- Create: `src/features/config/FallbackChainEditor.tsx`
- Create: `src/features/config/StringListEditor.tsx`
- Modify: `src/features/config/UnsavedChangesBar.tsx`
- Modify: `src/features/config/RevisionDiffTable.tsx`
- Modify: `src/features/config/ConfigPage.tsx`
- Test: `src/features/config/ConfigFullCoverage.test.tsx`

**Interfaces:**
- Consumes: `GET /api/v1/config`, `GET /api/v1/config/schema`, `PUT /api/v1/config`, `RoleFallbackSpec` (`src/types.ts`).
- Produces: Complete coverage of every `EDITABLE` and `PROTECTED` prefix from `tlmc/config_store.py` (`triage.*`, `prover.*`, `reviewer.*`, `review.*`, `quota.*`, `submit.*`, `pr_tracker.*`, `resumer.*`, `rework.*`, `dry_run`, `isolation.*`, `github_id`, `fork_repo`, `upstream_repo`, `lean.*`, `accounts.*`, `control.*`), with Common vs collapsible Advanced disclosures per card and deep equality diffing (`JSON.stringify`).

- [ ] **Step 1: Write the failing test**

Create `src/features/config/ConfigFullCoverage.test.tsx`:
```tsx
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { resetResourceCacheForTests } from "../../api/useResource";
import { setToken } from "../../auth/token";
import { ToastProvider } from "../../components/ui/ToastProvider";
import { I18nProvider } from "../../i18n/I18nContext";
import { ConfigPage } from "./ConfigPage";

const FULL_CONFIG = {
  max_parallel: 4,
  adaptive_concurrency: true,
  pause: "none",
  dry_run: true,
  github_id: "Alice",
  fork_repo: "Alice/TLMC",
  upstream_repo: "RSI-Labs/TLMC",
  triage: { enabled: true, batch_size: 20, cli: "zcode", model: "GLM-5.4", reasoning_level: "low", effort: null, selection_policy: null, fallbacks: [] },
  prover: { cli: "zcode", model: "GLM-5.4", reasoning_level: "max", effort: null, timeout_hours: 48, session_db_per_task: false, selection_policy: null, fallbacks: [{ cli: "codex", model: "gpt-5.4", reasoning_level: null, effort: "high" }] },
  reviewer: { cli: "agy", model: "gemini-4-carbon-high", effort: null, reasoning_level: null, timeout_hours: 6, isolated_project: true, selection_policy: null, fallbacks: [] },
  review: { mode: "layered_with_prior", max_rounds: 30, require_distinct_provider: true },
  quota: { weekly_min: 0.05, five_hour_min: 0.1, cache_seconds: 60, glm_token_source: "sk_json", glm_auth_header: "raw", glm_base_url: "https://api.z.ai", triage: { weekly_min: null, five_hour_min: null }, prover: { weekly_min: null, five_hour_min: null }, reviewer: { weekly_min: null, five_hour_min: null } },
  lean: { toolchain: "leanprover/lean:v4.14.0", mathlib_tag: "v4.14.0", build_semaphore: 3 },
  submit: { mode: "manual", recheck_upstream: true, max_prs_per_hour: 6 },
  pr_tracker: { poll_minutes: 10 },
  resumer: { interval_seconds: 60, max_crash_retries: 3, unknown_reset_probe_minutes: 15 },
  accounts: { selection_policy: "earliest_reset_balanced", refresh_interval_seconds: 300, refresh_lead_seconds: 900, rate_limit_cooldown_seconds: 300, rate_limit_max_cooldown_seconds: 3600, github_min_remaining: 0.05 },
  isolation: { enabled: true, triage: true, resolve: true, filesystem: true, network: true, block_configured_repos: true, blocked_urls: ["github.com/RSI-Labs/TLMC"], extra_blocked_paths: [] },
  control: { read_workers: 4, max_reply_bytes: 1048576, stream_maxlen: 10000, clock_skew_seconds: 60 },
};

afterEach(() => {
  cleanup();
  resetResourceCacheForTests();
  window.localStorage.clear();
  vi.restoreAllMocks();
});

describe("ConfigPage full schema & array coverage", () => {
  it("edits advanced scalar and fallback chain fields and sends exact dotted patch", async () => {
    setToken("t1");
    const puts: Array<{ body: string }> = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith("/api/v1/config") && init?.method === "PUT") {
        puts.push({ body: String(init.body) });
        return new Response(JSON.stringify({ revision: 21, changed: {} }), { status: 200 });
      }
      if (url.endsWith("/api/v1/config/schema")) {
        return new Response(JSON.stringify({ editable: ["max_parallel", "prover."], protected: ["dry_run", "isolation."], settings_schema: {} }), { status: 200 });
      }
      if (url.endsWith("/api/v1/config/revisions")) {
        return new Response(JSON.stringify({ items: [] }), { status: 200 });
      }
      return new Response(JSON.stringify(FULL_CONFIG), { status: 200 });
    });

    render(
      <I18nProvider>
        <ToastProvider>
          <ConfigPage />
        </ToastProvider>
      </I18nProvider>
    );

    await waitFor(() => expect(screen.getByLabelText("Max Parallel Workers")).toHaveValue(4));

    // Expand Advanced Settings inside Models & Review Policy group
    const advToggles = screen.getAllByText("Advanced settings");
    fireEvent.click(advToggles[1]);

    // Add a fallback item to Prover Fallbacks
    const addBtns = screen.getAllByRole("button", { name: "Add fallback" });
    fireEvent.click(addBtns[0]);
    fireEvent.click(screen.getByRole("button", { name: "Save Changes" }));

    await waitFor(() => expect(puts.length).toBe(1));
    const sent = JSON.parse(puts[0].body) as { patch: Record<string, unknown> };
    expect(Array.isArray(sent.patch["prover.fallbacks"])).toBe(true);
    expect((sent.patch["prover.fallbacks"] as unknown[]).length).toBe(2);
  });
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `npx vitest run src/features/config/ConfigFullCoverage.test.tsx`
Expected: FAIL (`Unable to find an element with the text: Advanced settings`).

- [ ] **Step 3: Implement `configFields.ts`, `FallbackChainEditor.tsx`, `StringListEditor.tsx`, and update `ConfigPage.tsx`, `UnsavedChangesBar.tsx`, `RevisionDiffTable.tsx`**

- `src/features/config/configFields.ts`: Defines `FieldDef` (`type: "number" | "nullable_number" | "boolean" | "string" | "enum" | "nullable_enum" | "fallbacks" | "string_list"`, `advanced?: boolean`, `options?: string[]`, `nullable?: boolean`) across all 5 preserved `DOMAIN_GROUPS` (`Concurrency & Pause`, `Triage`, `Models & Review Policy`, `Quota Thresholds`, `Submission & Polling`) plus `PROTECTED_FIELDS` (`dry_run`, `isolation.enabled` as common; `isolation.*`, `github_id`, `fork_repo`, `upstream_repo`, `lean.*`, `quota.glm_*`, `accounts.*`, `control.*` as advanced).
- `src/features/config/FallbackChainEditor.tsx`: Renders ordered list of `{ cli, model, reasoning_level, effort }` rows with `Move Up`, `Move Down`, `Remove`, and `Add fallback` buttons, strictly preserving `RoleFallbackSpec` shape (`null` for empty optional `reasoning_level`/`effort`).
- `src/features/config/StringListEditor.tsx`: Renders ordered string list (`blocked_urls`, `extra_blocked_paths`) with text input + `Add`, `Remove`, and reorder buttons.
- `src/features/config/ConfigPage.tsx`:
  - Uses `isEqualValue(a, b)` comparing `JSON.stringify(a ?? null) === JSON.stringify(b ?? null)` (handling `null` / `undefined` equivalence when optional keys are omitted in minimal fixtures).
  - Keeps Common fields always visible; wraps `advanced: true` fields in `<details>` labeled `t("config.advancedSettings")`.
  - Updates `UnsavedChangesBar.tsx` and `RevisionDiffTable.tsx` to replace hardcoded `"Unsaved changes"` and `"Preview diff"` with `t("config.unsavedRegion")` and `t("config.previewDiff")` and clean JSON truncation for array diffs.

- [ ] **Step 4: Run all Config tests and build**

Run: `npx vitest run src/features/config/ConfigFullCoverage.test.tsx src/features/config/ConfigAndRework.test.tsx src/pages/Pages.test.tsx && npm run build`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/features/config/ src/i18n/messages/en.ts src/i18n/messages/zh.ts
git commit -m "feat(stage1): complete schema-driven ConfigPage, array editors, and localized diff bar"
```

---

### Task 4: List Filters, `ReworkPage` Pagination & Dirty-Bar Parity, and `PrDetailSheet` GitHub Proof Links

**Files:**
- Modify: `src/features/problems/ProblemsPage.tsx` (`max_triage`)
- Modify: `src/features/tasks/TasksPage.tsx` (`problem_id`)
- Modify: `src/features/prs/PullRequestsPage.tsx` (`problem_id`)
- Modify: `src/features/rework/ReworkPage.tsx` (bounded multi-page `prs` fetch when `total > items.length`, dirty-field tracking + `UnsavedChangesBar`, inline per-problem limit input, localized banners)
- Modify: `src/components/domain/PrDetailSheet.tsx` (GitHub proof deep-links from `config` + custom unlock limit input)
- Modify: `src/features/tasks/TaskDetailPage.tsx` (GitHub proof deep-links when `data.submission` present)
- Test: `src/features/stage1/FiltersAndLinks.test.tsx`

**Interfaces:**
- Consumes: `buildGithubProofLinks`, `useResource`, `UnsavedChangesBar`, `GET /api/v1/config`, `PUT /api/v1/problems/:id/rework/limit`, `POST /api/v1/problems/:id/rework/unlock`.

- [ ] **Step 1: Write the failing test**

Create `src/features/stage1/FiltersAndLinks.test.tsx`:
```tsx
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { resetResourceCacheForTests } from "../../api/useResource";
import { setToken } from "../../auth/token";
import { ToastProvider } from "../../components/ui/ToastProvider";
import { I18nProvider } from "../../i18n/I18nContext";
import { ProblemsPage } from "../problems/ProblemsPage";
import { PullRequestsPage } from "../prs/PullRequestsPage";
import { ReworkPage } from "../rework/ReworkPage";
import { TasksPage } from "../tasks/TasksPage";

afterEach(() => {
  cleanup();
  resetResourceCacheForTests();
  window.localStorage.clear();
  window.location.hash = "";
  vi.restoreAllMocks();
});

describe("Stage 1 filters, Rework multi-page scan & dirty bar, and GitHub proof links", () => {
  it("syncs max_triage on ProblemsPage and problem_id on TasksPage and PullRequestsPage", async () => {
    setToken("t1");
    const urls: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      urls.push(String(input));
      return new Response(JSON.stringify({ items: [], total: 0, limit: 50, offset: 0 }), { status: 200 });
    });

    const wrap = (node: React.ReactNode) => (
      <I18nProvider>
        <ToastProvider>{node}</ToastProvider>
      </I18nProvider>
    );

    const pRender = render(wrap(<ProblemsPage />));
    fireEvent.change(screen.getByLabelText("Max triage"), { target: { value: "0.7" } });
    await waitFor(() => expect(urls.some((u) => u.includes("max_triage=0.7"))).toBe(true));
    pRender.unmount();

    const tRender = render(wrap(<TasksPage />));
    fireEvent.change(screen.getByLabelText("Problem ID"), { target: { value: "00000000042" } });
    await waitFor(() => expect(urls.some((u) => u.includes("problem_id=00000000042"))).toBe(true));
    tRender.unmount();

    render(wrap(<PullRequestsPage />));
    fireEvent.change(screen.getByLabelText("Problem ID"), { target: { value: "00000000099" } });
    await waitFor(() => expect(urls.some((u) => u.includes("problem_id=00000000099"))).toBe(true));
  });

  it("loads additional PR pages on ReworkPage when total > 50 and shows UnsavedChangesBar on edit", async () => {
    setToken("t1");
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes("/api/v1/rework/settings")) {
        return new Response(
          JSON.stringify({
            settings: {
              enabled: true,
              mode: "manual",
              detect: "closed",
              resubmit_strategy: "new_pr",
              max_submissions_per_problem: 10,
              poll_minutes: 10,
            },
            rejections: { pending: 1 },
          }),
          { status: 200 }
        );
      }
      if (url.includes("offset=50")) {
        return new Response(
          JSON.stringify({
            items: [
              {
                id: 51,
                task_id: "00000000-0000-0000-0000-000000000051",
                problem_id: "00000000051",
                branch: "submission-00000000051",
                pr_number: 510,
                pr_url: "https://github.com/org/repo/pull/510",
                pr_state: "closed",
                attempt_no: 2,
                rework_of_submission_id: null,
                created_at: null,
                rejection: { id: 9, kind: "closed", category: "proof_gap", summary: "page 2 rejection", action_items: [], status: "pending", detected_at: null },
              },
            ],
            total: 51,
            limit: 50,
            offset: 50,
          }),
          { status: 200 }
        );
      }
      return new Response(
        JSON.stringify({ items: [], total: 51, limit: 50, offset: 0 }),
        { status: 200 }
      );
    });

    render(
      <I18nProvider>
        <ToastProvider>
          <ReworkPage />
        </ToastProvider>
      </I18nProvider>
    );

    await waitFor(() => expect(screen.getByText("page 2 rejection")).toBeInTheDocument());

    fireEvent.change(screen.getByLabelText("Max submissions per problem"), { target: { value: "15" } });
    expect(screen.getByText(/1 unsaved change/i)).toBeInTheDocument();
  });
});
```

- [ ] **Step 2: Run test to verify it fails**

Run: `npx vitest run src/features/stage1/FiltersAndLinks.test.tsx`
Expected: FAIL (`Unable to find a label with the text of: Max triage`).

- [ ] **Step 3: Implement filter inputs, `ReworkPage` multi-page loader + dirty tracking, and `PrDetailSheet` / `TaskDetailPage` GitHub links**

- `ProblemsPage.tsx`: add `maxTriage` (`searchParams.get("max_triage") || ""`) input (`aria-label={t("problems.filterMaxTriage")}`) and include `if (maxTriage) params.set("max_triage", maxTriage);`.
- `TasksPage.tsx` & `PullRequestsPage.tsx`: add `problemId` (`searchParams.get("problem_id") || ""`) debounced search input (`aria-label={t("tasks.filterProblemId")}` / `t("prs.filterProblemId")`) and include `if (problemId) p.set("problem_id", problemId);`.
- `ReworkPage.tsx`:
  - Fetch `prs?limit=200&offset=0`; if `page.total > page.items.length`, loop up to `Math.min(Math.ceil(page.total / 200), 10)` pages (`offset += 200`) and expose `truncatedScan` banner if `page.total > 2000`. Note: when `offset=0` returns `total <= items.length` (e.g. `total === 1` in existing tests), only 1 HTTP call is made.
  - Track dirty state against `rework.data.settings`, highlight modified rows with amber border + `was <value>` + revert button, mount `UnsavedChangesBar`, and use `t("rework.savedMsg")` / `t("rework.unlockedMsg")` instead of hardcoded English strings.
  - Add inline `Set Limit` popover/row action in the tracked rejections table calling `PUT /api/v1/problems/:id/rework/limit`.
- `PrDetailSheet.tsx` & `TaskDetailPage.tsx`:
  - Read cached `config` via `useResource<Record<string, unknown>>(submissionId !== null ? "config" : null)` and compute `buildGithubProofLinks(...)`; render 3–4 compact chips (`Main.lean ↗`, `report.tex ↗`, `report.pdf ↗`, `Commit ↗`).
  - In `PrDetailSheet.tsx`, when `rejection.status === "exhausted"`, add an optional numeric `limit` input next to `Unlock Rework` so operators can pass `{ limit: Number(...) }` or `{}`.

- [ ] **Step 4: Run full Frontend test suite & production build**

Run: `npm test && npm run build && gitleaks detect --config .gitleaks.toml --no-banner`
Expected: All Vitest suites PASS, `tsc -b && vite build` PASS, `gitleaks` reports no leaks.

- [ ] **Step 5: Commit**

```bash
git add src/features/ src/components/domain/PrDetailSheet.tsx
git commit -m "feat(stage1): add missing list filters, Rework multi-page scan + dirty bar, and GitHub proof links"
```
