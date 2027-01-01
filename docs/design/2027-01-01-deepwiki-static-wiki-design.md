# TLMC AutoSolver — DeepWiki-Open Static Bilingual Wiki & GitHub Pages Design Spec

[中文版](./2027-01-01-deepwiki-static-wiki-design.zh-CN.md)

- **Date:** 2027-01-01
- **Status:** Approved (In Implementation)
- **Builds On:**
  - `docs/design/2026-12-22-tlmc-autosolver-design.md`
  - `docs/design/2026-12-25-dashboard-v2-fullstack-completion-design.md`
  - `docs/design/2026-12-26-unified-ai-routing-and-account-design.md`
  - `docs/design/2026-12-27-dashboard-mcp-server-design.md`
  - `docs/design/2026-12-29-statistics-page-design.md`
- **Scope:**
  1. `The-Last-Math-Competition-AutoSolver` (reproducible secret-free DeepWiki-Open generation & validation scripts, `docs/wiki/` bilingual Markdown + Mermaid corpus covering the unified full-stack view and all 4 repositories, isolated VitePress static documentation site under `docs/wiki/`, `.github/workflows/wiki-pages.yml` GitHub Pages publication workflow, `tests/test_wiki_docs.py` integrity suite, and bilingual `README` navigation)
  2. `The-Last-Math-Competition-AutoSolver-Dashboard-Server` (bilingual `README.md` / `README.zh-CN.md` cross-links to its dedicated Wiki section and hosted site)
  3. `The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend` (bilingual `README.md` / `README.zh-CN.md` cross-links)
  4. `The-Last-Math-Competition-AutoSolver-Terminal` (bilingual `README.md` / `README.zh-CN.md` cross-links)

---

## 1. Purpose & Goals

`TLMC AutoSolver` spans four public repositories: the core proving/verification/routing engine (`tlmc`), the Django ASGI + Redis RPC + 77-tool `/mcp` backend (`Dashboard-Server`), the React + TypeScript + Vite web UI (`Dashboard-Server-Frontend`), and the cross-platform Rich + Textual TUI (`Terminal`). While `docs/design/` and `docs/operations.md` capture normative specifications and runbooks, newcomers and contributors lack a navigable, diagram-rich architectural Wiki that lets them explore both the **end-to-end full-stack topology** and **each individual repository** in English and Simplified Chinese.

### 1.1 Goals

1. **Authentic DeepWiki-Open RAG generation without permanent service overhead:** Run an ephemeral, loopback-bound (`127.0.0.1`) `AsyncFuncAI/deepwiki-open` backend container to index clean source snapshots with AdalFlow + FAISS (`text-embedding-3-small`) and generate Comprehensive (`comprehensive: true`) structured Wikis via its native `/wiki/tasks` + `/api/wiki_cache` + `/export/wiki` pipeline, then destroy the container and temporary volumes immediately upon completion.
2. **Full-stack unified view + 4 per-repository views (10 complete Wikis):** Produce 5 scopes (`fullstack`, `core`, `dashboard-server`, `dashboard-frontend`, `terminal`) across 2 languages (`en` and `zh`), materialized as clean, multi-page Markdown + Mermaid chapters under `docs/wiki/` in the main repository.
3. **Source-verified accuracy & 100% renderable Mermaid diagrams:** Audit generated chapters against actual source code to eliminate hallucinated file paths, stale pre-12-26 routing claims, or unquoted Mermaid node labels, and rewrite source file references into clickable GitHub links pointing to the exact repository (`HongLouWang/The-Last-Math-Competition-AutoSolver*`).
4. **Dual consumption (GitHub Markdown + VitePress GitHub Pages):** Make every chapter directly readable inside GitHub's native Markdown/Mermaid viewer under `docs/wiki/` while also publishing a static VitePress + `vitepress-plugin-mermaid` documentation site via GitHub Actions (`.github/workflows/wiki-pages.yml`) with zero LLM token usage in CI.
5. **Strict open-source security compliance:** Keep all credentials strictly in memory during ephemeral generation, never persist secrets or private/public server IPs to disk or Git, and satisfy every invariant enforced by `tests/test_ci_workflows.py` and `.gitleaks.toml`.

### 1.2 Non-Goals

- No permanently running DeepWiki-Open web service, public RAG chat endpoint, or Apache reverse-proxy exposure.
- No LLM or Embedding API calls inside GitHub Actions CI (`wiki-pages.yml` only compiles checked-in Markdown into static HTML/JS/CSS when `docs/wiki/**` changes).
- No modification to `tlmc` runtime Python packages (`src/tlmc/`), PostgreSQL schema, or Redis protocols.
- No Node.js toolchain pollution at the repository root (`package.json` and `node_modules` for VitePress remain strictly isolated inside `docs/wiki/`).

---

## 2. Architecture

```mermaid
flowchart TD
    subgraph Gen["On-Demand Generation Environment (Ephemeral, Loopback Only)"]
        Git["git ls-files Clean Snapshots<br/>(5 Scopes: fullstack + 4 repos)"] --> DW["Ephemeral DeepWiki-Open Backend<br/>127.0.0.1:18001 (Docker)"]
        Creds["In-Memory API Credentials<br/>(OPENAI_BASE_URL + API Key)"] -. "env-only injection" .-> DW
        DW -- "AdalFlow + FAISS<br/>text-embedding-3-small" --> Idx["Vector Index (Tmp Dir)"]
        DW -- "POST /wiki/tasks (en & zh)<br/>gemini-3-flash-preview + fallback" --> Cache["WikiCacheData JSON<br/>(/api/wiki_cache & /export/wiki)"]
    end

    subgraph Post["Materialization & Verification Pipeline"]
        Cache --> Mat["scripts/wiki/generate_deepwiki.py<br/>Chapter Splitter & GitHub Link Rewriter"]
        Mat --> Audit["Source-Level Fact Audit &<br/>scripts/wiki/validate_wiki.py"]
        Audit --> Corpus["docs/wiki/ (en root + zh/)<br/>Markdown + Mermaid Chapters"]
    end

    subgraph Pub["Zero-Token Static Hosting & Multi-Repo Entrypoints"]
        Corpus --> GHView["GitHub Native Markdown Reader"]
        Corpus --> GHA[".github/workflows/wiki-pages.yml<br/>(VitePress + Mermaid Static Build)"]
        GHA --> Pages["GitHub Pages Static Site<br/>Bilingual Nav + Search + Interactive Diagrams"]
        SubReadmes["Main + 3 Submodule READMEs<br/>(EN & zh-CN)"] --> Pages
        SubReadmes --> GHView
    end
```

### 2.1 Ephemeral DeepWiki-Open Execution Model

1. **Clean Snapshot Assembly (`git ls-files`):**
   Before starting the container, `scripts/wiki/generate_deepwiki.py` materializes five read-only staging trees under a temporary directory (`mkdtemp`, mode `0700`):
   - `tlmc-core`: tracked source, migrations, Docker/Compose definitions, templates, and core docs from `The-Last-Math-Competition-AutoSolver` (excluding `var/`, `SK/`, `The-Last-Math-Competition/`, `.venv/`, `build-artifacts/`, and `docs/wiki/` itself to avoid recursive self-indexing).
   - `tlmc-dashboard-server`: tracked files from `The-Last-Math-Competition-AutoSolver-Dashboard-Server`.
   - `tlmc-dashboard-frontend`: tracked files from `The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend` (excluding `package-lock.json`).
   - `tlmc-terminal`: tracked files from `The-Last-Math-Competition-AutoSolver-Terminal`.
   - `tlmc-fullstack`: a unified multi-component snapshot mounting the four clean trees under `core/`, `dashboard-server/`, `dashboard-frontend/`, and `terminal/` alongside a synthesized root `README.md` summarizing cross-repository boundaries (`tlmc` PostgreSQL schema, `tlmc:ctl:*` signed Redis Streams RPC, `/api/v1/*` facade, and `/mcp` 77-tool endpoint).

2. **Container Isolation & Provider Wiring:**
   - Official `AsyncFuncAI/deepwiki-open` backend image (`ghcr.io/asyncfuncai/deepwiki-open:latest`, falling back to building from a pinned upstream checkout if needed) runs detached with `--rm`, bound strictly to `127.0.0.1:<ephemeral_port>:8001`, running only `python -m api.main --port 8001` (skipping the unused Next.js server on port 3000).
   - Snapshot directories are bind-mounted read-only (`:ro`) at `/snapshots/<slug>` and explicitly listed in `DEEPWIKI_PUBLIC_LOCAL_REPOS`.
   - Custom `embedder.json` (`OpenAIClient`, `text-embedding-3-small`, `batch_size: 100` without unsupported `dimensions` overrides if rejected by upstream proxies) and `generator.json` (`openai` provider supporting `gemini-3-flash-preview`, `gemini-3.1-flash-lite`, and `gpt-6.3-astra` with 180 s client timeout) are mounted read-only into `/app/api/config/`.
   - `OPENAI_BASE_URL` and `OPENAI_API_KEY` are passed via transient stdin/env file stored on `tmpfs` (unlinked immediately after container start) or `docker run -e` without writing secrets to the repository or shell history.
   - A `try ... finally` / `trap` teardown handler unconditionally removes the container (`docker rm -f`), temporary `adalflow` cache, and staging snapshots on exit.

3. **Native Task Submission & Cache Extraction:**
   - For each `(scope, language)` pair (`5 × 2 = 10` runs), the driver invokes `POST /wiki/tasks`:
     ```json
     {
       "repo_url": "/snapshots/<slug>",
       "type": "local",
       "owner": "HongLouWang",
       "repo": "<slug>",
       "provider": "openai",
       "model": "gemini-3-flash-preview",
       "language": "<en|zh>",
       "comprehensive": true
     }
     ```
   - The driver polls `GET /wiki/tasks/{task_id}` (with per-task timeout and automatic fallback to `gemini-3.1-flash-lite` / `gpt-6.3-astra` on consecutive upstream timeouts or rate limits) until `status == "completed"`, then retrieves the structured `WikiCacheData` via `GET /api/wiki_cache` (and raw Markdown export via `POST /export/wiki` as an archival cross-check).
   - Notice an important nuance in `deepwiki-open`: its FAISS vector index is keyed by `(repo_type, owner, repo)` independent of `language`, so generating `en` first warms the FAISS embedding index once per scope, and the subsequent `zh` task reuses the warm vector index without re-embedding the codebase.

---

## 3. Repository Layout & Generated Corpus Structure

All static Wiki content and VitePress site configuration live inside `docs/wiki/` in the main repository:

```text
docs/wiki/
├── .gitignore                     # ignores node_modules/, .vitepress/cache/, .vitepress/dist/
├── package.json                   # isolated VitePress + vitepress-plugin-mermaid dependencies
├── package-lock.json
├── .vitepress/
│   ├── config.mts                 # bilingual (root EN + /zh/) config, search, Mermaid settings
│   ├── sidebar.json               # deterministic generated sidebar tree for EN & ZH
│   └── theme/
│       ├── index.ts               # default theme extension + wide Mermaid diagram styling
│       └── custom.css
├── index.md                       # English Wiki landing page (hero + 5-scope portal cards)
├── fullstack/
│   ├── index.md                   # Section overview, page map & architecture summary
│   └── <NN>-<page-slug>.md        # Comprehensive chapters with Mermaid diagrams & source links
├── core/
│   ├── index.md
│   └── <NN>-<page-slug>.md
├── dashboard-server/
│   ├── index.md
│   └── <NN>-<page-slug>.md
├── dashboard-frontend/
│   ├── index.md
│   └── <NN>-<page-slug>.md
├── terminal/
│   ├── index.md
│   └── <NN>-<page-slug>.md
└── zh/
    ├── index.md                   # Simplified Chinese landing page
    ├── fullstack/
    │   ├── index.md
    │   └── <NN>-<page-slug>.md
    ├── core/
    │   ├── index.md
    │   └── <NN>-<page-slug>.md
    ├── dashboard-server/
    │   ├── index.md
    │   └── <NN>-<page-slug>.md
    ├── dashboard-frontend/
    │   ├── index.md
    │   └── <NN>-<page-slug>.md
    └── terminal/
        ├── index.md
        └── <NN>-<page-slug>.md
```

### 3.1 Chapter Formatting & Source Link Rewriting

Each materialized chapter `<NN>-<page-slug>.md` includes:
1. Clean YAML frontmatter (`title`, `outline: deep`).
2. A **Relevant Source Files** collapsible `<details>` block mapping every file in `WikiPage.filePaths` to its canonical public GitHub URL on `main`:
   - `core` files → `https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/<path>`
   - `dashboard-server` files → `https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/<path>`
   - `dashboard-frontend` files → `https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/blob/main/<path>`
   - `terminal` files → `https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/<path>`
   - `fullstack` prefixed paths (`core/...`, `dashboard-server/...`, `dashboard-frontend/...`, `terminal/...`) are automatically resolved to the corresponding public GitHub repository URL.
3. Inline local citation links emitted by DeepWiki-Open (such as `[path/to/file.py:L10-L25]()`) normalized into valid `https://github.com/HongLouWang/.../blob/main/path/to/file.py#L10-L25` links so neither GitHub Markdown nor VitePress dead-link checks fail.
4. Related-page footer links pointing to sibling chapters within the same locale and scope.

---

## 4. Quality Gate, Fact Audit & Mermaid Sanitization

LLM-generated documentation frequently exhibits subtle defects: unquoted special characters in Mermaid labels (`()`, `[]`, `:`, `/`, `@`), `<br>` vs `<br/>` incompatibilities, outdated claims from superseded specs, or broken relative links. We enforce a two-stage verification gate:

1. **Automated Structural & Security Validator (`scripts/wiki/validate_wiki.py`):**
   - **Completeness & Bilingual Parity:** Verifies all 5 scopes exist under both `docs/wiki/<scope>/` and `docs/wiki/zh/<scope>/`, with non-empty `index.md` and chapter files, zero `TBD`/`TODO` placeholders, and matching `sidebar.json` entries.
   - **Code Fence & Mermaid Hygiene:** Ensures all fenced blocks are balanced, restricts Mermaid blocks to supported diagram types (`flowchart`, `graph`, `sequenceDiagram`, `stateDiagram-v2`, `stateDiagram`, `classDiagram`, `erDiagram`), checks bracket/quote balance, and verifies real rendering during VitePress build + headless Chromium smoke check.
   - **Link Integrity:** Validates every internal relative Markdown link resolves to an existing `.md` file in `docs/wiki/` and every rewritten GitHub source link targets one of the 4 canonical repositories without local filesystem paths (`/snapshots/...`, `/Volumes/...`).
   - **Zero Leak & Policy Compliance:** Scans all `docs/wiki/**` and `scripts/**` files against the IPv4 allow-list (`127.0.0.1`, `0.0.0.0`, `10.0.0.x`, `192.0.2.x`) and secret patterns.

2. **Source-Code Fact Verification Pass:**
   After raw DeepWiki-Open export, every scope is cross-checked against canonical ground truth:
   - **Core (`tlmc`):** 8 supervisord daemons + per-task `worker` + `triage-batch`; unified 4-layer PostgreSQL AI routing (`providers`, `provider_models`, `accounts`, `agent_profiles`, `profile_accounts`, `role_routes`, `role_route_steps`, `github_accounts`, `routing_revisions`); 6-rate USD pricing (`input`, `output`, `cache_hit`, `cache_miss`, `cache_write_30m`, `cache_write_12h`); deterministic checker gates (`sorry`, `admit`, `native_decide`, custom `axiom`, `unsafe`, `implemented_by`, `extern`, `opaque`, `lake build`, `#print axioms`, `latexmk`); isolated reviewer sandbox (`review.independence`).
   - **Dashboard Server:** Django + Uvicorn ASGI, scrypt access key + 30-day sliding Bearer sessions, HMAC-SHA256 signed Redis Streams RPC (`tlmc:ctl:*`), 70+ `/api/v1/*` facade routes (`stats` included), stateless Streamable HTTP `/mcp` server (77 1:1 tools + `tlmc://*` resources), redacted `AuditLog`.
   - **Dashboard Frontend:** React + TypeScript + Vite, Nginx unprivileged container, runtime `/config.js`, `Statistics` / `AI & Routing` / `GitHub` / `Tasks` / `Problems` / `Context` views, 3-state theme & EN/ZH localization, zero external CDN dependencies.
   - **Terminal TUI:** Python Rich + Textual, 100% parity across all endpoints, smart `IP:Port` discovery with TOFU SHA-256 TLS pinning, native OS Keyring (`macOS Keychain`, `WinVault`, `SecretService`) with headless in-memory fallback, PyInstaller macOS/Windows/Linux single-file binaries.

---

## 5. GitHub Pages Workflow & CI Safety Boundaries

A new workflow `.github/workflows/wiki-pages.yml` builds and publishes the VitePress site to GitHub Pages while complying with every constraint in `tests/test_ci_workflows.py`:

- **File & Job Naming:** Named `.github/workflows/wiki-pages.yml` (not `deploy.yml`), with jobs `build-wiki` and `publish-pages` (never `deploy:`).
- **Triggers:**
  - `push` to `main` filtered to `paths: ['docs/wiki/**', '.github/workflows/wiki-pages.yml']`
  - `pull_request` filtered to the same paths (`build-wiki` runs on PRs to verify static build & link checks; `publish-pages` runs strictly on `github.event_name != 'pull_request' && github.ref == 'refs/heads/main'`)
  - `workflow_dispatch` for manual rebuilds
- **Permissions:** Top-level `permissions: contents: read`; `publish-pages` job scopes `permissions: { pages: write, id-token: write }`.
- **Action SHA Pinning & Safe `run:` Blocks:** Every GitHub Action (`actions/checkout`, `actions/setup-node`, `actions/configure-pages`, `actions/upload-pages-artifact`, `actions/deploy-pages`) is pinned to its full 40-character commit SHA, and no `${{ ... }}` expression appears inside any `run:` block.
- **Root `.gitignore` & `.dockerignore` Isolation:** `docs/wiki/node_modules/`, `docs/wiki/.vitepress/dist/`, and `docs/wiki/.vitepress/cache/` are ignored by Git and excluded from Docker build contexts so Python packaging and Docker images stay lean.
- **Existing `ci.yml` Compatibility:** `.github/workflows/ci.yml` already skips `docker-smoke` when changes are confined to `docs/` or `*.md`; `tests/test_wiki_docs.py` runs inside the fast `unit-tests` job without requiring Node.js or network access.

---

## 6. Multi-Repository Navigation Updates

1. **Main Repository (`README.md` & `README.zh-CN.md`):** Add a prominent **Project Wiki (DeepWiki)** entry under Top Links / Documentation pointing both to the live GitHub Pages site (`https://honglouwang.github.io/The-Last-Math-Competition-AutoSolver/`) and the in-repo Markdown index ([`docs/wiki/index.md`](../wiki/index.md) / [`docs/wiki/zh/index.md`](../wiki/zh/index.md)). Set the GitHub repository `homepageUrl` to the live GitHub Pages URL.
2. **Three Companion Submodules (`Dashboard-Server`, `Dashboard-Server-Frontend`, `Terminal`):** Add a concise bilingual **Architecture Wiki** link in each submodule's `README.md` and `README.zh-CN.md` pointing directly to its dedicated section on the hosted GitHub Pages Wiki and main-repo `docs/wiki/` directory, commit & push each submodule on `main`, and update submodule pointers in the main repository.

---

## 7. Reproducible Regeneration Workflow

Operators can refresh the entire Wiki after major architectural evolutions with a single command on any host with Docker and an OpenAI-compatible LLM + Embedding endpoint:

```bash
# Using standard environment variables (secrets stay in env, never on disk):
OPENAI_BASE_URL="https://api.example.com/v1" \
OPENAI_API_KEY="..." \
./scripts/generate-wiki.sh --model gemini-3-flash-preview --embed-model text-embedding-3-small

# Validate structure, Mermaid syntax, links, and security invariants:
.venv/bin/python scripts/wiki/validate_wiki.py
.venv/bin/pytest tests/test_wiki_docs.py tests/test_ci_workflows.py

# Preview or build the static VitePress site locally:
npm --prefix docs/wiki ci
npm --prefix docs/wiki run build
```
