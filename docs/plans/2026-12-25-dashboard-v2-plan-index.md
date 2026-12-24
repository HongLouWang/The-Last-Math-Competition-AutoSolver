# Dashboard v2 Full-Stack Completion — Implementation Plan Index

**Design Spec:** `docs/design/2026-12-25-dashboard-v2-fullstack-completion-design.md`

| Stage | Plan File | Target Repository | Dependencies |
|---|---|---|---|
| **Stage 1** | [Pure-Frontend Existing API Completion](2026-12-25-stage1-frontend-existing-api-completion.md) | `The-Last-Math-Competition-AutoResolver-Dashboard-Server-Frontend` | None (works immediately against deployed backend) |
| **Stage 2** | [Control Channel & Dashboard-Server Extensions](2026-12-25-stage2-control-channel-and-dashboard-server.md) | `The-Last-Math-Competition-AutoResolver` + `The-Last-Math-Competition-AutoResolver-Dashboard-Server` | None (can proceed in parallel with Stage 1) |
| **Stage 3** | [Frontend Full-Stack Modules](2026-12-25-stage3-frontend-fullstack-modules.md) | `The-Last-Math-Competition-AutoResolver-Dashboard-Server-Frontend` | Stage 1 + Stage 2 |

## Execution Order & Git Submodule Workflow

1. **Stage 1** (`Dashboard-Server-Frontend`): Delivers `#/activity` (`events.list`), full `ConfigPage` schema & array editors (`fallbacks`, `blocked_urls`, `extra_blocked_paths`), missing list filters (`max_triage`, `problem_id`), `ReworkPage` pagination + dirty-bar + limit editing, GitHub proof deep-links, and 100% EN/ZH localization parity.
2. **Stage 2** (`AutoResolver` then `Dashboard-Server`):
   - Part A (`AutoResolver`): Implement Redis service heartbeats, `system.health`, `sync_runs.list`, `accounts.*`, `tasks.resume`, `tasks.rebind_account`, `prs.list(has_rejection)`, `artifacts.*`, `problems.unprovable_report`, and `ctx.*`.
   - Part B (`Dashboard-Server`): Implement SQLite `Session` governance endpoints, `GET /api/v1/audit-logs`, expanded `facade.py` allow-listed `ROUTES`, and streaming PDF chunk assembly (`GET /api/v1/tasks/<uuid>/artifacts/pdf`).
3. **Stage 3** (`Dashboard-Server-Frontend`): Consumes Stage 2 endpoints to deliver `#/accounts`, `#/system`, `#/context`, `TaskDetailPage` 4-tab workspace (`Pipeline & Review`, `Proof Artifacts` + `PdfBlobViewer`, `Agent Trace`, `Events`) + `Resume` / `Rebind`, `ProblemDetailPage` `UNPROVABLE.md` & triage run trace, `ActivityPage` `HTTP Audit Log` tab, and `ReworkPage` server-side `has_rejection=true` pagination.
4. **Submodule Pointer Sync**: Commit inside each submodule first (`The-Last-Math-Competition-AutoResolver-Dashboard-Server` and `The-Last-Math-Competition-AutoResolver-Dashboard-Server-Frontend`), then update submodule gitlinks in the root `The-Last-Math-Competition-AutoResolver` repository.

## Cross-Stage Contract Invariants

- **Stage 1 <-> Stage 3 compatibility**: `ActivityPage` is created in Stage 1 (`Resolver Events` tab) and extended in Stage 3 (`HTTP Audit Log` tab). `ReworkPage` switches from Stage 1 bounded multi-page `prs` scanning to Stage 3 `prs?has_rejection=true` server filtering.
- **Stage 2 <-> Stage 3 exact route & action alignment**: Every route in `Dashboard-Server/dashboard/facade.py` maps 1:1 to a Pydantic-validated handler in `tlmc/control/` (`system_ops.py`, `accounts_ops.py`, `artifacts_ops.py`, `ctx_ops.py`, `actions.py`, `queries.py`).
- **Zero secrets in browser/Redis**: `Account.encrypted_credentials`, `credentials_sha256`, `SK/sk.json`, OAuth tokens, and GitHub PATs are never serialized; `Session.token_digest` is never exposed.

## Verification Checklist Across All Repositories

```bash
# AutoResolver
ruff check src tests
.venv/bin/pytest
TLMC_TEST_PG_URL=postgresql://tlmc:tlmc@localhost:5435/tlmc .venv/bin/pytest -m integration
gitleaks detect --config .gitleaks.toml --no-banner

# Dashboard-Server
cd The-Last-Math-Competition-AutoResolver-Dashboard-Server
ruff check .
.venv/bin/python manage.py check
.venv/bin/python manage.py makemigrations --check --dry-run
.venv/bin/python manage.py test
gitleaks detect --config .gitleaks.toml --no-banner

# Dashboard-Server-Frontend
cd ../The-Last-Math-Competition-AutoResolver-Dashboard-Server-Frontend
npm test
npm run build
gitleaks detect --config .gitleaks.toml --no-banner
```
