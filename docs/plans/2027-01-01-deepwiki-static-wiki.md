# DeepWiki-Open Static Bilingual Wiki & GitHub Pages Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Generate, audit, validate, and publish a comprehensive bilingual (`en` + `zh`) architectural Wiki covering the unified full-stack topology and all four public `TLMC AutoSolver` repositories using an ephemeral loopback `AsyncFuncAI/deepwiki-open` backend container, materialized under `docs/wiki/` and hosted on GitHub Pages via VitePress + Mermaid.

**Architecture:** `scripts/wiki/generate_deepwiki.py` (wrapped by `scripts/generate-wiki.sh`) builds five clean `git ls-files` source snapshots (`fullstack`, `core`, `dashboard-server`, `dashboard-frontend`, `terminal`), drives an ephemeral `127.0.0.1`-bound `deepwiki-open` FastAPI/AdalFlow container (`text-embedding-3-small` + `gemini-3-flash-preview` with automatic model fallback), splits structured `WikiCacheData` into GitHub-linked multi-page Markdown + Mermaid chapters under `docs/wiki/` (English root + `zh/`), and unconditionally destroys the container and temporary caches. `scripts/wiki/validate_wiki.py` and `tests/test_wiki_docs.py` enforce bilingual parity, link integrity, Mermaid hygiene, and secret/IP safety; an isolated VitePress project inside `docs/wiki/` and `.github/workflows/wiki-pages.yml` publish the static site to GitHub Pages with zero LLM token consumption in CI.

**Tech Stack:** Python 3.12 (stdlib + `pytest` + `ruff`), Docker (`AsyncFuncAI/deepwiki-open` FastAPI + AdalFlow + FAISS), Node.js 24 (`vitepress` + `vitepress-plugin-mermaid` + `mermaid`), GitHub Actions (SHA-pinned Pages workflow).

**Spec:** `docs/design/2027-01-01-deepwiki-static-wiki-design.md` (and `.zh-CN.md`)

## Global Constraints

- Repository content (code, comments, commit messages, workflow YAML) in English; Simplified Chinese content lives in `docs/wiki/zh/**` and `*.zh-CN.md`.
- Never commit secrets, API keys, tokens, absolute home-directory paths, or non-allowlisted IPv4 addresses (`tests/test_ci_workflows.py` allowlists only `127.0.0.1`, `0.0.0.0`, `10.0.0.x`, `192.0.2.x`).
- Never call the z.ai `POST /api/v1/coding-plan/reset/status` endpoint.
- Safe defaults in `config.example.json` remain untouched (`dry_run: true`, `submit.mode: "manual"`).
- All GitHub Actions workflows must pin third-party actions to 40-char commit SHAs, forbid `deploy.yml` filename and `deploy:` job names, and forbid `${{ ... }}` interpolation inside `run:` blocks.
- Node.js / VitePress dependencies (`package.json`, `package-lock.json`, `node_modules`) remain strictly isolated under `docs/wiki/` and excluded in `.gitignore` and `.dockerignore`.
- The ephemeral DeepWiki-Open container must bind solely to `127.0.0.1` and be destroyed (`docker rm -f`) along with all temporary snapshot/index directories upon completion.

## File Map

| Repository | File | Responsibility |
|---|---|---|
| AutoSolver | `.gitignore`, `.dockerignore` (modify) | Ignore `docs/wiki/node_modules/`, `docs/wiki/.vitepress/cache/`, `docs/wiki/.vitepress/dist/` |
| AutoSolver | `scripts/wiki/__init__.py`, `scripts/wiki/markdown_utils.py` (create) | Pure helpers: slugify, GitHub source-link rewriter across 4 repos, Mermaid label sanitizer & syntax validator, `WikiCacheData` → Markdown + `sidebar.json` materializer |
| AutoSolver | `scripts/wiki/generate_deepwiki.py`, `scripts/generate-wiki.sh` (create) | Secret-free reproducible driver: `git ls-files` snapshot builder, loopback `deepwiki-open` container lifecycle, `/wiki/tasks` + `/api/wiki_cache` + `/export/wiki` client with fallback & guaranteed teardown |
| AutoSolver | `scripts/wiki/validate_wiki.py` (create) | CLI & library quality gate: checks 5 scopes × 2 locales, link resolution, Mermaid fences, zero placeholders, and zero exposed IPs/secrets |
| AutoSolver | `tests/test_wiki_tooling.py`, `tests/test_wiki_docs.py` (create) | Unit tests for link rewriting, Mermaid sanitization, validator logic, and the committed `docs/wiki/` corpus |
| AutoSolver | `docs/wiki/**` (create) | Materialized & source-audited English + Simplified Chinese Markdown/Mermaid Wiki corpus + VitePress config (`package.json`, `.vitepress/config.mts`, `.vitepress/sidebar.json`, `.vitepress/theme/*`) |
| AutoSolver | `.github/workflows/wiki-pages.yml` (create) | SHA-pinned GitHub Pages build & publication workflow (`build-wiki` + `publish-pages`) |
| Dashboard-Server | `README.md`, `README.zh-CN.md` (modify) | Bilingual links to Dashboard Server Wiki section & hosted GitHub Pages |
| Dashboard-Frontend | `README.md`, `README.zh-CN.md` (modify) | Bilingual links to Dashboard Frontend Wiki section & hosted GitHub Pages |
| Terminal | `README.md`, `README.zh-CN.md` (modify) | Bilingual links to Terminal TUI Wiki section & hosted GitHub Pages |
| AutoSolver | `README.md`, `README.zh-CN.md`, `docs/design/*` (modify) | Main Wiki portal links, submodule pointers, spec status update (`Implemented (Current)`) |

---

### Task 1: Pure Materialization, GitHub Link Rewriting & Mermaid Sanitization Engine (TDD)

**Files:**
- Modify: `.gitignore`, `.dockerignore`
- Create: `scripts/wiki/__init__.py`
- Create: `scripts/wiki/markdown_utils.py`
- Create: `scripts/wiki/validate_wiki.py`
- Create: `tests/test_wiki_tooling.py`

**Interfaces:**
- Produces:
  - `SCOPES = ("fullstack", "core", "dashboard-server", "dashboard-frontend", "terminal")`
  - `REPO_URLS: dict[str, str]` mapping each scope (`core`, `dashboard-server`, `dashboard-frontend`, `terminal`) to its public GitHub repository URL.
  - `resolve_source_url(scope: str, raw_path: str) -> tuple[str, str]` returning `(display_path, github_blob_url)`.
  - `rewrite_source_citations(markdown_text: str, scope: str) -> str` converting DeepWiki citations (`[file.py:10-20]()`, `[core/src/tlmc/cli.py]()`, `/snapshots/...`) into canonical GitHub `#L10-L20` URLs.
  - `sanitize_mermaid_blocks(markdown_text: str) -> str` normalizing `<br>` tags and quoting unquoted Mermaid node labels containing `()`, `:`, `/`, or `@`.
  - `materialize_scope_wiki(wiki_root: Path, scope: str, locale: str, cache_data: dict) -> list[dict]` writing `index.md` + `<NN>-<slug>.md` chapters and returning VitePress sidebar items.
  - `validate_wiki_corpus(wiki_root: Path) -> list[str]` returning a list of violation strings (empty when clean).

- [ ] **Step 1: Write failing unit tests in `tests/test_wiki_tooling.py`**

```python
from pathlib import Path
from scripts.wiki.markdown_utils import (
    materialize_scope_wiki,
    resolve_source_url,
    rewrite_source_citations,
    sanitize_mermaid_blocks,
)
from scripts.wiki.validate_wiki import validate_wiki_corpus


def test_resolve_source_url_routes_fullstack_prefixes_to_public_repos() -> None:
    disp, url = resolve_source_url("fullstack", "dashboard-server/dashboard/facade.py")
    assert disp == "dashboard-server/dashboard/facade.py"
    assert url == "https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/facade.py"

    disp2, url2 = resolve_source_url("core", "/snapshots/tlmc-core/src/tlmc/cli.py")
    assert disp2 == "src/tlmc/cli.py"
    assert url2 == "https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/cli.py"


def test_rewrite_source_citations_converts_empty_and_line_range_links() -> None:
    raw = "See [core/src/tlmc/cli.py:12-30]() and [terminal/src/tlmc_terminal/app.py](file:///snapshots/tlmc-fullstack/terminal/src/tlmc_terminal/app.py#L5)."
    out = rewrite_source_citations(raw, "fullstack")
    assert "https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/cli.py#L12-L30" in out
    assert "https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/app.py#L5" in out
    assert "/snapshots/" not in out


def test_sanitize_mermaid_quotes_special_node_labels() -> None:
    md = "```mermaid\nflowchart TD\n    A[Worker (per task)] --> B[Redis tlmc:ctl:*]\n```\n"
    fixed = sanitize_mermaid_blocks(md)
    assert 'A["Worker (per task)"]' in fixed
    assert 'B["Redis tlmc:ctl:*"]' in fixed
```

- [ ] **Step 2: Run `pytest tests/test_wiki_tooling.py` to confirm failure**

Run: `.venv/bin/pytest tests/test_wiki_tooling.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'scripts'`).

- [ ] **Step 3: Implement `.gitignore`, `.dockerignore`, `scripts/wiki/markdown_utils.py`, and `scripts/wiki/validate_wiki.py`**

Implement the pure Python materializer, link rewriter, Mermaid sanitizer, and corpus validator. Ensure `pyproject.toml` or `sys.path` lets tests import `scripts.wiki.*` cleanly without polluting installed wheel packages.

- [ ] **Step 4: Run `pytest tests/test_wiki_tooling.py` and `ruff check` to verify pass**

Run: `.venv/bin/pytest tests/test_wiki_tooling.py -v && .venv/bin/ruff check scripts tests`
Expected: PASS.

---

### Task 2: Reproducible Secret-Free DeepWiki-Open Driver (`scripts/wiki/generate_deepwiki.py` & `scripts/generate-wiki.sh`)

**Files:**
- Create: `scripts/wiki/generate_deepwiki.py`
- Create: `scripts/generate-wiki.sh`
- Modify: `tests/test_wiki_tooling.py` (snapshot builder exclusion tests)

**Interfaces:**
- Consumes: `scripts.wiki.markdown_utils.materialize_scope_wiki`, `SCOPES`
- Produces:
  - `build_clean_snapshots(repo_root: Path, staging_dir: Path) -> dict[str, Path]` using `git ls-files` across main repo and 3 submodules, physically excluding `var/`, `SK/`, `The-Last-Math-Competition/`, `docs/wiki/`, `.venv/`, `package-lock.json`, and binary artifacts.
  - CLI `scripts/generate-wiki.sh` & `python3 scripts/wiki/generate_deepwiki.py` supporting `--scopes`, `--languages en,zh`, `--model gemini-3-flash-preview`, `--fallback-models gemini-3.1-flash-lite,gpt-6.3-astra`, `--embed-model text-embedding-3-small`, `--port 18001`, and automatic `finally` container/tempdir teardown.

- [ ] **Step 1: Add snapshot exclusion tests to `tests/test_wiki_tooling.py` and verify fail**
- [ ] **Step 2: Implement `scripts/wiki/generate_deepwiki.py` and executable `scripts/generate-wiki.sh`**
- [ ] **Step 3: Run unit tests, `ruff check`, and `tests/test_ci_workflows.py` IP/secret checks**
- [ ] **Step 4: Commit Tasks 1–2 tooling**

```bash
git add .gitignore .dockerignore scripts/ tests/test_wiki_tooling.py
git commit -m "feat(wiki): add secret-free DeepWiki-Open generation and validation tooling"
```

---

### Task 3: Ephemeral DeepWiki-Open Execution on Dev Server (`5 Scopes × 2 Locales = 10 Comprehensive Wikis`)

**Files:**
- Populate: `docs/wiki/{index.md,fullstack/,core/,dashboard-server/,dashboard-frontend/,terminal/}`
- Populate: `docs/wiki/zh/{index.md,fullstack/,core/,dashboard-server/,dashboard-frontend/,terminal/}`
- Populate: `docs/wiki/.vitepress/sidebar.json`

- [ ] **Step 1: Sync clean generator scripts to the dev server workspace (or isolated temp staging) and start ephemeral loopback DeepWiki-Open backend**
  - Decrypt `api-openlux-ai` credentials strictly in memory inside a one-liner Python wrapper on the server, pass `OPENAI_BASE_URL=https://api.openlux.ai/v1` and `OPENAI_API_KEY` via memory-only process environment, bind `deepwiki-open` solely to `127.0.0.1:18001`.
- [ ] **Step 2: Run DeepWiki-Open RAG indexing (`text-embedding-3-small`) and Comprehensive generation (`gemini-3-flash-preview` with fallback) across all 5 scopes × 2 languages (`en`, `zh`)**
  - Monitor `/wiki/tasks/{task_id}` progress until all 10 `WikiCacheData` payloads complete; pull materialized `docs/wiki/` Markdown tree back to local workspace.
- [ ] **Step 3: Unconditionally destroy ephemeral DeepWiki-Open container, temporary Docker image/volumes, and staging directories on the dev server, and verify `docker ps -a` shows zero leftover DeepWiki containers**

---

### Task 4: Source-Level Fact Audit, Mermaid Verification & Corpus Unit Test Suite (`tests/test_wiki_docs.py`)

**Files:**
- Create: `tests/test_wiki_docs.py`
- Audit & Refine: `docs/wiki/**/*.md`, `docs/wiki/index.md`, `docs/wiki/zh/index.md`

- [ ] **Step 1: Write `tests/test_wiki_docs.py` enforcing full corpus invariants**
  - Asserts all 5 scopes exist in both `en` and `zh` with >= 5 comprehensive chapters per scope.
  - Asserts `validate_wiki_corpus(repo_root() / "docs" / "wiki") == []` (valid internal links, valid GitHub repo links, balanced Mermaid fences, zero `/snapshots/` paths, zero `TBD`/`TODO`, zero non-allowlisted IPs).
- [ ] **Step 2: Run `scripts/wiki/validate_wiki.py` and `pytest tests/test_wiki_docs.py`, auditing every scope against ground-truth source code**
  - Cross-check Core (`supervisord` daemons, 4-layer PostgreSQL AI routing, 6-rate model pricing, deterministic Lean 4 / LaTeX checks, isolated reviewer, `tlmc stats`), Dashboard Server (`tlmc:ctl:*` HMAC-SHA256 RPC, 70+ facade routes, 77-tool `/mcp` endpoint), Dashboard Frontend (React/TS/Vite views, `/config.js`, zero-CDN assets), and Terminal TUI (Rich/Textual parity, TOFU TLS discovery, OS Keyring, PyInstaller builds).
  - Fix any inaccurate claims, broken relative links, or malformed Mermaid diagrams.
- [ ] **Step 3: Verify `pytest` passes 100%**

---

### Task 5: Isolated VitePress + Mermaid Static Site & GitHub Pages Workflow (`.github/workflows/wiki-pages.yml`)

**Files:**
- Create: `docs/wiki/.gitignore`
- Create: `docs/wiki/package.json`, `docs/wiki/package-lock.json`
- Create: `docs/wiki/.vitepress/config.mts`
- Create: `docs/wiki/.vitepress/theme/index.ts`, `docs/wiki/.vitepress/theme/custom.css`
- Create: `.github/workflows/wiki-pages.yml`

- [ ] **Step 1: Configure isolated VitePress + `vitepress-plugin-mermaid` in `docs/wiki/`**
  - Configure `base: "/The-Last-Math-Competition-AutoSolver/"` (overridable via `VITEPRESS_BASE`), bilingual `locales` (`root` English + `zh` Simplified Chinese), local MiniSearch full-text search, dark/light theme support, social link to GitHub, and strict dead-link checking (`ignoreDeadLinks: false`).
- [ ] **Step 2: Install & build locally (`npm --prefix docs/wiki install && npm --prefix docs/wiki run build`) and verify zero build errors or dead links**
  - Also render generated static HTML in headless browser / Playwright to confirm Mermaid SVG diagrams render cleanly without `Syntax error in text`.
- [ ] **Step 3: Author `.github/workflows/wiki-pages.yml` with SHA-pinned Actions**
  - Pin `actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1`, `actions/setup-node@49933ea5288caeca8642d1e84afbd3f7d6820020`, `actions/configure-pages@983d7736d9b0ae728b81ab479565c72886d7745b`, `actions/upload-pages-artifact@56afc609e74202658d3ffba0e8f6dda462b719fa`, `actions/deploy-pages@d6db90164ac5ed86f2b6aed7e0febac5b3c0c03e`.
  - Jobs named `build-wiki` and `publish-pages`; zero `${{ ... }}` inside `run:`.
- [ ] **Step 4: Run `.venv/bin/pytest` (including `test_ci_workflows.py` and `test_wiki_docs.py`) and `ruff check`**

---

### Task 6: Four-Repository Bilingual README Navigation & Spec Status Finalization

**Files:**
- Modify: `The-Last-Math-Competition-AutoSolver-Dashboard-Server/README.md` & `README.zh-CN.md`
- Modify: `The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/README.md` & `README.zh-CN.md`
- Modify: `The-Last-Math-Competition-AutoSolver-Terminal/README.md` & `README.zh-CN.md`
- Modify: `README.md` & `README.zh-CN.md`
- Modify: `docs/design/2027-01-01-deepwiki-static-wiki-design.md`, `docs/design/2027-01-01-deepwiki-static-wiki-design.zh-CN.md`, `docs/design/README.md`, `docs/design/README.zh-CN.md`

- [ ] **Step 1: Add bilingual Project Wiki links to all three companion submodules, run each submodule's local lint/tests where applicable, commit, and push each submodule `main`**
- [ ] **Step 2: Update main repository `README.md`, `README.zh-CN.md`, design spec status (`Implemented (Current)`), and submodule pointers**
- [ ] **Step 3: Run full local verification suite (`ruff check src tests scripts`, `pytest`, `npm --prefix docs/wiki run build`, Gitleaks / IP check) and commit**

---

### Task 7: GitHub Push, GitHub Pages Activation & Live End-to-End Verification

- [ ] **Step 1: Enable GitHub Pages (`build_type=workflow`) on `HongLouWang/The-Last-Math-Competition-AutoSolver` via `gh api` and set repository `homepageUrl` to `https://honglouwang.github.io/The-Last-Math-Competition-AutoSolver/`**
- [ ] **Step 2: Push `main` to `HongLouWang/The-Last-Math-Competition-AutoSolver`**
- [ ] **Step 3: Watch GitHub Actions runs across all 4 repositories (`CI` + `Wiki Pages`) to completion (`conclusion == "success"`)**
- [ ] **Step 4: Probe live GitHub Pages URLs (`/`, `/zh/`, `/fullstack/`, `/zh/fullstack/`, `/core/`, `/dashboard-server/`, `/dashboard-frontend/`, `/terminal/`) for `HTTP 200` and verify dev server cleanliness**

