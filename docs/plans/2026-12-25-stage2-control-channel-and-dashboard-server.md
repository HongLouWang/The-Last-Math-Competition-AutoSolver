# Stage 2 — Control Channel & Dashboard-Server Extensions Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Extend the AutoResolver Redis Streams control channel (`src/tlmc/control/`) and the Django `Dashboard-Server` facade/auth layer (`dashboard/`) to expose 7-daemon heartbeats & Redis watermarks, `sync_runs`, multi-account non-secret governance, `tasks.resume` & `tasks.rebind_account`, safe workspace & `.tar.zst` artifact inspection + chunked `report.pdf` streaming, `tlmc ctx` trace/search queries, `prs.list(has_rejection)`, and Dashboard SQLite `Session` & `AuditLog` APIs.

**Architecture:** All AutoResolver extensions register into `tlmc.control.registry.ACTIONS` via `tlmc.control.register_all()` and run inside the existing HMAC-SHA256 signed Redis Streams consumer (`tlmc run control`), preserving zero HTTP listeners on the resolver. `Dashboard-Server` expands `dashboard/facade.py`'s allow-listed route table, streams chunked PDF responses as `application/pdf`, and serves SQLite `Session` / `AuditLog` routes locally under `TokenAuthMiddleware`.

**Tech Stack:** Python 3.12, SQLAlchemy 2.0, Pydantic v2, Redis-py, Zstandard, Django >= 5.2, Pytest + Fakeredis, Django `TestCase`.

**Spec:** `docs/design/2026-12-25-dashboard-v2-fullstack-completion-design.md` (§2, §4.2)

## Global Constraints

- **No HTTP listener in AutoResolver**: Never add FastAPI/Flask/aiohttp/HTTP ports to `tlmc`.
- **Credential zero-exposure**: `Account.encrypted_credentials`, `credentials_sha256`, `credentials_version`, `SK/sk.json`, OAuth tokens, GitHub PATs, and `Session.token_digest` must never be serialized or logged. Project `Account.metadata_json` strictly to `{"github_id", "fork_repo", "auth_mode", "has_zai_api_key"}`.
- **Strict artifact boundary**: Workspace reads only under `Path(task.workspace_path).resolve()` (inside `runs_dir().resolve()`), rejecting symlinks pointing outside root and restricting paths to `submission/**` (no `.lake/**`, no `*.aux/*.log/*.fls/*.fdb_latexmk/*.synctex.gz`), `result.json`, `UNPROVABLE.md`, `problem/{ORIGINAL,HISTORY,REWORK}.md`, `.tlmc/reviews/round-*.json`. Never allow `.zcode`, `.gemini`, `.codex`, or `zcode-db*`.
- **`.tar.zst` arcname stripping**: `snapshot_workspace` archives entries under `<task_id>/<relpath>`. Always strip the leading `<task_id>/` segment before allowlist matching and accept regular files (`ti.isfile()`) only.
- **1 MiB control reply limit**: Cap text reads at `524_288` bytes (`512 KiB`) and PDF chunks at `524_288` bytes raw (`~699 KB` base64 JSON, safely below `1_048_576` bytes).
- **Safe defaults & at-most-once writes**: Never terminate running worker processes (`SIGKILL`); `tasks.resume` and `tasks.rebind_account` refuse `409` if `redis_state.is_alive(task_id)` is true. Every write adds `add_event(s, "ctl_<action>", ...)` in PostgreSQL and an `AuditLog` row in Django.

## File Structure

```text
The-Last-Math-Competition-AutoResolver/
  src/tlmc/
    redis_state.py                    # Modify: service_heartbeat(), read_service_heartbeats(), watermark inspection
    services/loop.py                  # Modify: optional heartbeat_name param calling rs.service_heartbeat
    cli.py                            # Modify: pass heartbeat_name in service runners; delegate task rebind-account
    task_ops.py                       # Modify: add resume_task(), rebind_task_account()
    control/
      __init__.py                     # Modify: import system_ops, accounts_ops, artifacts_ops, ctx_ops in register_all()
      queries.py                      # Modify: add has_rejection filter to PrsListBody & handle_prs_list
      actions.py                      # Modify: add tasks.resume & tasks.rebind_account
      system_ops.py                   # Create: system.health, sync_runs.list, optional supervisor XML-RPC probe
      accounts_ops.py                 # Create: accounts.list, accounts.get, enable, disable, refresh, set_limits, remove
      artifacts_ops.py                # Create: safe path/archive guards, artifacts.list/read_text/read_pdf_chunk, problems.unprovable_report
      ctx_ops.py                      # Create: ctx.runs, ctx.steps, ctx.search
  tests/
    test_control_system.py            # Create
    test_control_accounts.py          # Create
    test_control_task_ops.py          # Create
    test_control_artifacts.py         # Create
    test_control_ctx.py               # Create

The-Last-Math-Competition-AutoResolver-Dashboard-Server/
  dashboard/
    views_auth.py                     # Modify: sessions_list, session_revoke, sessions_revoke_others
    views_audit.py                    # Create: audit_logs_list (GET /api/v1/audit-logs)
    facade.py                         # Modify: add _BOOL_QUERY_KEYS, new ROUTES, handle_task_artifact_pdf chunk assembler
    urls.py                           # Modify: register session routes + /api/v1/audit-logs + /api/v1/tasks/<id>/artifacts/pdf
  dashboard/tests/
    test_sessions_and_audit.py        # Create
    test_facade_v2.py                 # Create
```

---

### Task 1 (AutoResolver): Service Heartbeats, `system.health`, and `sync_runs.list`

**Files:**
- Modify: `src/tlmc/redis_state.py`
- Modify: `src/tlmc/services/loop.py`
- Modify: `src/tlmc/services/account_manager.py`
- Modify: `src/tlmc/control/server.py`
- Modify: `src/tlmc/cli.py`
- Create: `src/tlmc/control/system_ops.py`
- Modify: `src/tlmc/control/__init__.py`
- Test: `tests/test_control_system.py`

**Interfaces:**
- Produces:
  - `RedisState.service_heartbeat(self, name: str, ttl: int = 180) -> None`
  - `RedisState.read_service_heartbeats(self, names: Iterable[str]) -> dict[str, dict[str, Any]]`
  - `RedisState.watermarks(self, settings: Settings) -> dict[str, Any]`
  - Control actions: `system.health` (`{}`) and `sync_runs.list` (`{limit=50, offset=0}`).

- [ ] **Step 1: Write the failing test**

Create `tests/test_control_system.py`:
```python
from datetime import UTC, datetime
from types import SimpleNamespace

import fakeredis
import pytest
from sqlalchemy import create_engine

from tlmc.config import load_settings, repo_root
from tlmc.control import register_all
from tlmc.control.registry import ACTIONS
from tlmc.db.models import Base, SyncRun
from tlmc.db.session import session_scope
from tlmc.redis_state import RedisState


@pytest.fixture
def sys_ctx(tmp_path):
    register_all()
    engine = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})
    Base.metadata.create_all(engine)
    r = fakeredis.FakeRedis()
    rs = RedisState(r)
    settings = load_settings(repo_root() / "config.example.json")
    return SimpleNamespace(engine=engine, redis_state=rs, settings=settings, settings_fn=lambda: settings)


def test_system_health_and_sync_runs_list(sys_ctx):
    rs: RedisState = sys_ctx.redis_state
    rs.service_heartbeat("scheduler", ttl=180)
    rs.acquire_lock("scheduler", "host:1", 120)
    rs.r.lpush("tlmc:archive:queue", '{"agent_run_id": 1}')

    now = datetime.now(UTC)
    with session_scope(sys_ctx.engine) as s:
        s.add(SyncRun(started_at=now, finished_at=now, upstream_sha="abc1234", new_problems=3))

    health_act = ACTIONS["system.health"]
    health = health_act.handler(sys_ctx, health_act.model(), "session-1")
    by_name = {d["name"]: d for d in health["daemons"]}
    assert by_name["scheduler"]["alive"] is True
    assert by_name["scheduler"]["lock_held"] is True
    assert by_name["archiver"]["alive"] is False
    assert health["redis"]["archive_queue_len"] == 1
    assert health["redis"]["lake_slots_total"] == sys_ctx.settings.lean.build_semaphore

    sync_act = ACTIONS["sync_runs.list"]
    runs = sync_act.handler(sys_ctx, sync_act.model(limit=20, offset=0), "session-1")
    assert runs["total"] == 1
    assert runs["items"][0]["upstream_sha"] == "abc1234"
    assert runs["items"][0]["new_problems"] == 3
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_control_system.py -v`
Expected: FAIL (`AttributeError: 'RedisState' object has no attribute 'service_heartbeat'`).

- [ ] **Step 3: Implement `RedisState` heartbeat/watermark helpers, loop wiring, and `system_ops.py`**

Add to `src/tlmc/redis_state.py`:
```python
    # --- service heartbeats & watermarks -------------------------------------
    def service_heartbeat(self, name: str, ttl: int = 180) -> None:
        payload = json.dumps({"pid": os.getpid(), "ts": time.time(), "host": socket.gethostname()})
        self.r.set(f"{self.p}svc:hb:{name}", payload, ex=ttl)

    def read_service_heartbeats(self, names: list[str]) -> dict[str, dict[str, Any]]:
        now = time.time()
        out: dict[str, dict[str, Any]] = {}
        for name in names:
            raw = self.r.get(f"{self.p}svc:hb:{name}")
            if not raw:
                out[name] = {"alive": False, "ts": None, "pid": None, "host": None, "age_seconds": None}
                continue
            try:
                data = json.loads(raw)
                ts = float(data["ts"])
                out[name] = {
                    "alive": True,
                    "ts": ts,
                    "pid": data.get("pid"),
                    "host": data.get("host"),
                    "age_seconds": max(0, int(now - ts)),
                }
            except (ValueError, KeyError, TypeError):
                out[name] = {"alive": True, "ts": None, "pid": None, "host": None, "age_seconds": None}
        return out

    def watermarks(self, max_parallel: int, lake_limit: int, max_prs_per_hour: int) -> dict[str, Any]:
        now = time.time()
        lake_key = self.p + "sem:lake"
        self.r.zremrangebyscore(lake_key, "-inf", now - 14400)
        pr_key = self.p + "pr:rate"
        self.r.zremrangebyscore(pr_key, "-inf", now - 3600)
        return {
            "lake_slots_used": int(self.r.zcard(lake_key)),
            "lake_slots_total": lake_limit,
            "archive_queue_len": int(self.r.llen(self.p + "archive:queue")),
            "pr_rate_last_hour": int(self.r.zcard(pr_key)),
            "pr_rate_limit": max_prs_per_hour,
            "effective_concurrency": self.effective_concurrency(max_parallel),
            "max_parallel": max_parallel,
            "pause": str(self.get_pause()),
        }
```
(Import `os` and `socket` in `redis_state.py`.)

Update `src/tlmc/services/loop.py` `run_loop`: add optional `heartbeat_fn: Callable[[], None] | None = None`; call `heartbeat_fn()` inside the loop before `tick()` (catching exceptions cleanly). In `src/tlmc/cli.py` (`run_scheduler_cmd`, `run_resumer_cmd`, `run_pr_tracker_cmd`, `run_pr_rework_cmd`, `run_archiver_cmd`), pass `heartbeat_fn=lambda: ctx.redis_state.service_heartbeat("<name>")`; in `src/tlmc/services/account_manager.py`, pass `heartbeat_fn=lambda: rs.service_heartbeat("account-manager")` to `run_loop`; in `src/tlmc/control/server.py`, call `rs.service_heartbeat("control")` at loop start and on every lock refresh.

Create `src/tlmc/control/system_ops.py`:
```python
"""System daemon heartbeats, Redis watermarks, and sync_runs control queries."""

from __future__ import annotations

import http.client
import os
import socket
import xmlrpc.client
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from tlmc.config import load_settings
from tlmc.control.registry import register
from tlmc.db.models import SyncRun
from tlmc.db.session import session_scope

DAEMONS: tuple[tuple[str, str | None], ...] = (
    ("account-manager", "account_manager"),
    ("scheduler", "scheduler"),
    ("resumer", None),
    ("pr-tracker", "pr_tracker"),
    ("pr-rework", "pr_rework"),
    ("control", "ctl:lock"),
    ("archiver", None),
)


class _StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EmptyBody(_StrictBody):
    pass


class SyncRunsListBody(_StrictBody):
    limit: int = Field(50, ge=1, le=200)
    offset: int = Field(0, ge=0)


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, socket_path: str, timeout: float = 1.5):
        super().__init__("localhost", timeout=timeout)
        self.socket_path = socket_path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self.socket_path)
        self.sock = sock


class _UnixTransport(xmlrpc.client.Transport):
    def __init__(self, socket_path: str):
        super().__init__()
        self.socket_path = socket_path

    def make_connection(self, host: Any) -> _UnixHTTPConnection:
        return _UnixHTTPConnection(self.socket_path)


def _probe_supervisor(sock_path: str = "/tmp/tlmc-supervisor.sock") -> tuple[bool, dict[str, dict[str, Any]]]:
    if not os.path.exists(sock_path):
        return False, {}
    try:
        proxy = xmlrpc.client.ServerProxy("http://localhost/RPC2", transport=_UnixTransport(sock_path))
        infos = proxy.supervisor.getAllProcessInfo()
        out = {
            str(item.get("name")): {
                "statename": item.get("statename"),
                "pid": item.get("pid"),
                "description": item.get("description"),
            }
            for item in infos
            if isinstance(item, dict) and item.get("name")
        }
        return True, out
    except Exception:  # noqa: BLE001 - graceful fallback when supervisor sock is unreachable
        return False, {}


def _iso(val: Any) -> Any:
    return val.isoformat() if isinstance(val, datetime) else val


def _settings_for(ctx: Any):
    fn = getattr(ctx, "settings_fn", None)
    if callable(fn):
        return fn()
    try:
        return load_settings()
    except FileNotFoundError:
        return ctx.settings


@register("system.health", "read", EmptyBody)
def handle_system_health(ctx: Any, _body: EmptyBody, _actor: str) -> dict[str, Any]:
    settings = _settings_for(ctx)
    names = [name for name, _ in DAEMONS]
    hbs = ctx.redis_state.read_service_heartbeats(names)
    sup_ok, sup_info = _probe_supervisor()

    daemons: list[dict[str, Any]] = []
    for name, lock_name in DAEMONS:
        hb = hbs[name]
        sup = sup_info.get(name)
        daemons.append(
            {
                "name": name,
                "alive": bool(hb["alive"]) or (sup is not None and sup.get("statename") == "RUNNING"),
                "heartbeat_ts": hb["ts"],
                "age_seconds": hb["age_seconds"],
                "pid": hb["pid"] or (sup.get("pid") if sup else None),
                "host": hb["host"],
                "lock_held": ctx.redis_state.lock_held(lock_name) if lock_name else None,
                "supervisor_state": sup.get("statename") if sup else None,
            }
        )

    redis_watermarks = ctx.redis_state.watermarks(
        settings.max_parallel, settings.lean.build_semaphore, settings.submit.max_prs_per_hour
    )
    return {
        "supervisor_available": sup_ok,
        "daemons": daemons,
        "redis": redis_watermarks,
    }


@register("sync_runs.list", "read", SyncRunsListBody)
def handle_sync_runs_list(ctx: Any, body: SyncRunsListBody, _actor: str) -> dict[str, Any]:
    with session_scope(ctx.engine) as s:
        total = s.scalar(select(func.count()).select_from(SyncRun)) or 0
        rows = list(s.scalars(select(SyncRun).order_by(SyncRun.id.desc()).limit(body.limit).offset(body.offset)))
        items = [
            {
                "id": r.id,
                "started_at": _iso(r.started_at),
                "finished_at": _iso(r.finished_at),
                "upstream_sha": r.upstream_sha,
                "new_problems": r.new_problems,
                "newly_solved": r.newly_solved,
                "statement_changed": r.statement_changed,
                "foreign_pr_problems": r.foreign_pr_problems,
                "error": r.error,
            }
            for r in rows
        ]
    return {"items": items, "total": total, "limit": body.limit, "offset": body.offset}
```

Update `src/tlmc/control/__init__.py` `register_all()` to import `system_ops`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_control_system.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tlmc/redis_state.py src/tlmc/services/loop.py src/tlmc/services/account_manager.py src/tlmc/control/server.py src/tlmc/cli.py src/tlmc/control/system_ops.py src/tlmc/control/__init__.py tests/test_control_system.py
git commit -m "feat(control): add daemon heartbeats, system.health, and sync_runs.list"
```

---

### Task 2 (AutoResolver): Multi-Account Non-Secret Governance Actions (`accounts.*`)

**Files:**
- Create: `src/tlmc/control/accounts_ops.py`
- Modify: `src/tlmc/control/__init__.py`
- Test: `tests/test_control_accounts.py`

**Interfaces:**
- Produces: `accounts.list`, `accounts.get`, `accounts.enable`, `accounts.disable`, `accounts.refresh`, `accounts.set_limits`, `accounts.remove`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_control_accounts.py`:
```python
import json
import uuid
from types import SimpleNamespace

import fakeredis
import pytest
from sqlalchemy import create_engine

from tlmc.config import load_settings, repo_root
from tlmc.control import register_all
from tlmc.control.registry import ACTIONS, ControlError
from tlmc.db.models import Account, Base, Problem, Task
from tlmc.db.session import session_scope, utcnow
from tlmc.redis_state import RedisState
from tlmc.states import LocalStatus, TaskState


@pytest.fixture
def acct_ctx():
    register_all()
    engine = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})
    Base.metadata.create_all(engine)
    r = fakeredis.FakeRedis()
    rs = RedisState(r)
    settings = load_settings(repo_root() / "config.example.json")
    return SimpleNamespace(engine=engine, redis_state=rs, settings=settings, settings_fn=lambda: settings, secrets=None)


def _seed_account(engine, name="glm-1", provider="zcode", status="active"):
    aid = uuid.uuid4()
    with session_scope(engine) as s:
        s.add(
            Account(
                id=aid,
                name=name,
                provider=provider,
                subject="user@example.com",
                roles=["prover"],
                priority=10,
                status=status,
                max_concurrent=2,
                encrypted_credentials="v1:default:nonce:secret_blob_never_expose",
                credentials_sha256="0" * 64,
                metadata_json={"auth_mode": "oauth", "raw_internal_secret": "must_be_filtered"},
            )
        )
    return aid


def test_accounts_list_get_never_expose_secrets_and_support_lifecycle(acct_ctx):
    aid = _seed_account(acct_ctx.engine)

    res_list = ACTIONS["accounts.list"].handler(acct_ctx, ACTIONS["accounts.list"].model(), "session-1")
    assert res_list["mode"] == "managed"
    assert len(res_list["accounts"]) == 1
    dumped = json.dumps(res_list)
    assert "secret_blob_never_expose" not in dumped
    assert "must_be_filtered" not in dumped

    res_get = ACTIONS["accounts.get"].handler(acct_ctx, ACTIONS["accounts.get"].model(name="glm-1"), "session-1")
    assert res_get["account"]["metadata"]["auth_mode"] == "oauth"
    assert "secret_blob_never_expose" not in json.dumps(res_get)

    ACTIONS["accounts.disable"].handler(
        acct_ctx, ACTIONS["accounts.disable"].model(name="glm-1", reason="maintenance"), "session-1"
    )
    res_get2 = ACTIONS["accounts.get"].handler(acct_ctx, ACTIONS["accounts.get"].model(name="glm-1"), "session-1")
    assert res_get2["account"]["status"] == "disabled"

    ACTIONS["accounts.enable"].handler(acct_ctx, ACTIONS["accounts.enable"].model(name="glm-1"), "session-1")
    upd = ACTIONS["accounts.set_limits"].handler(
        acct_ctx,
        ACTIONS["accounts.set_limits"].model(name="glm-1", priority=5, max_concurrent=4, daily_token_limit=100000),
        "session-1",
    )
    assert upd["account"]["priority"] == 5
    assert upd["account"]["max_concurrent"] == 4
    assert upd["account"]["daily_token_limit"] == 100000

    # Pinned unfinished task blocks remove unless force=True
    with session_scope(acct_ctx.engine) as s:
        s.add(Problem(id="00000000001", statement_md="x", statement_sha256="a" * 64, local_status=LocalStatus.in_progress, last_synced_at=utcnow()))
        s.add(Task(id=uuid.uuid4(), problem_id="00000000001", state=TaskState.PROVING, prover_account_id=aid))

    with pytest.raises(ControlError) as exc:
        ACTIONS["accounts.remove"].handler(acct_ctx, ACTIONS["accounts.remove"].model(name="glm-1"), "session-1")
    assert exc.value.status == 409
    assert exc.value.code == "pinned_tasks"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_control_accounts.py -v`
Expected: FAIL (`KeyError: 'accounts.list'`).

- [ ] **Step 3: Implement `src/tlmc/control/accounts_ops.py` and register in `__init__.py`**

Create `src/tlmc/control/accounts_ops.py`:
- Safe metadata filter: `_SAFE_META_KEYS = ("github_id", "fork_repo", "auth_mode", "has_zai_api_key")`.
- `_serialize_account(a: Account, pool: AccountPool, now: datetime) -> dict[str, Any]` returns only non-secret fields: `id`, `name`, `provider`, `subject`, `roles`, `priority`, `status`, `status_reason`, `cooldown_until`, `consecutive_rate_limits`, `max_concurrent`, `active_leases`, `weekly_min`, `five_hour_min`, `daily_token_limit`, `weekly_token_limit`, `daily_request_limit`, `day_tokens`, `week_tokens`, `day_requests`, `token_expires_at`, `last_refreshed_at`, `last_quota_at`, `last_used_at`, `created_at`, `metadata`, `readings`.
- `accounts.list`: if `pool.is_managed_mode()` is False and no `Account` rows exist, returns `{"mode": "single_account", "accounts": []}` (works even when `keyring is None` by inspecting `Account` rows directly).
- `accounts.get`: fetches `Account` by `name`, `QuotaSnapshot` (latest `snapshots_limit` descending), pinned unfinished task count, and recent `Event` rows referencing `account == name` or pinned tasks.
- `accounts.enable` / `accounts.disable` / `accounts.set_limits` / `accounts.remove`: mirror `tlmc/cli.py` validation and write `add_event(s, "ctl_accounts_<op>", {"actor": actor, "account": name, ...})`. `accounts.set_limits` uses Pydantic `model_fields_set` so explicit `null` clears nullable fields (`weekly_min`, `five_hour_min`, `daily_token_limit`, `weekly_token_limit`, `daily_request_limit`) while omitted keys remain untouched.
- `accounts.refresh`: acquires keyring via `build_account_pool(ctx)`; raises `ControlError(409, "no_keyring", ...)` if `pool.keyring is None`, runs `adapter.refresh_if_needed(..., force=True)` and `pool.get_quota_readings(rec, force=True)`, logs `ctl_accounts_refresh` event.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_control_accounts.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tlmc/control/accounts_ops.py src/tlmc/control/__init__.py tests/test_control_accounts.py
git commit -m "feat(control): add non-secret multi-account management actions"
```

---

### Task 3 (AutoResolver): `tasks.resume`, `tasks.rebind_account`, and `prs.list(has_rejection)`

**Files:**
- Modify: `src/tlmc/task_ops.py`
- Modify: `src/tlmc/control/actions.py`
- Modify: `src/tlmc/control/queries.py`
- Modify: `src/tlmc/cli.py`
- Test: `tests/test_control_task_ops.py`

**Interfaces:**
- Produces:
  - `task_ops.resume_task(ctx, spawner, task_id: uuid.UUID) -> tuple[str, str]` (`(state, "already_running" | "started")`)
  - `task_ops.rebind_task_account(ctx, task_id: uuid.UUID, account: str | None = None, auto: bool = False) -> dict[str, Any]`
  - Control actions: `tasks.resume`, `tasks.rebind_account`
  - Extended `PrsListBody`: `has_rejection: bool | None = None`

- [ ] **Step 1: Write the failing test**

Create `tests/test_control_task_ops.py`:
```python
import uuid
from types import SimpleNamespace

import fakeredis
import pytest
from sqlalchemy import create_engine

from tlmc.config import load_settings, repo_root
from tlmc.control import register_all
from tlmc.control.registry import ACTIONS, ControlError
from tlmc.db.models import Account, Base, Problem, Rejection, Submission, Task
from tlmc.db.session import session_scope, utcnow
from tlmc.redis_state import RedisState
from tlmc.states import LocalStatus, TaskState


class _FakeSpawner:
    def __init__(self):
        self.spawned: list[str] = []

    def spawn_worker(self, task_id: str) -> int:
        self.spawned.append(task_id)
        return 4242


@pytest.fixture
def ops_ctx():
    register_all()
    engine = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})
    Base.metadata.create_all(engine)
    r = fakeredis.FakeRedis()
    rs = RedisState(r)
    settings = load_settings(repo_root() / "config.example.json")
    spawner = _FakeSpawner()
    return SimpleNamespace(engine=engine, redis_state=rs, settings=settings, settings_fn=lambda: settings, spawner=spawner)


def test_resume_rebind_and_prs_has_rejection(ops_ctx):
    tid = uuid.uuid4()
    aid = uuid.uuid4()
    with session_scope(ops_ctx.engine) as s:
        s.add(Problem(id="00000000001", statement_md="x", statement_sha256="a" * 64, local_status=LocalStatus.in_progress, last_synced_at=utcnow()))
        s.add(Account(id=aid, name="codex-2", provider="codex", roles=["prover"], encrypted_credentials="enc", credentials_sha256="0" * 64))
        s.add(Task(id=tid, problem_id="00000000001", state=TaskState.PAUSED_MANUAL, resume_stage=TaskState.PROVING))
        sub1 = Submission(task_id=tid, problem_id="00000000001", branch="b1", submission_dir="submissions/1", pr_state="closed", attempt_no=1)
        s.add(sub1)
        s.flush()
        s.add(Rejection(submission_id=sub1.id, problem_id="00000000001", kind="closed", status="pending"))

    # Rebind to codex-2
    rebound = ACTIONS["tasks.rebind_account"].handler(
        ops_ctx, ACTIONS["tasks.rebind_account"].model(task_id=str(tid), account="codex-2", auto=False), "session-1"
    )
    assert rebound["account"] == "codex-2"
    assert rebound["prover_provider"] == "codex"

    # Resume paused task spawns worker
    res = ACTIONS["tasks.resume"].handler(ops_ctx, ACTIONS["tasks.resume"].model(task_id=str(tid)), "session-1")
    assert res["result"] == "started"
    assert ops_ctx.spawner.spawned == [str(tid)]

    # Live task refuses resume/rebind with 409
    ops_ctx.redis_state.heartbeat(str(tid))
    with pytest.raises(ControlError) as exc:
        ACTIONS["tasks.rebind_account"].handler(
            ops_ctx, ACTIONS["tasks.rebind_account"].model(task_id=str(tid), auto=True), "session-1"
        )
    assert exc.value.status == 409

    # prs.list has_rejection filter
    rej_prs = ACTIONS["prs.list"].handler(ops_ctx, ACTIONS["prs.list"].model(has_rejection=True), "session-1")
    assert rej_prs["total"] == 1
    no_rej = ACTIONS["prs.list"].handler(ops_ctx, ACTIONS["prs.list"].model(has_rejection=False), "session-1")
    assert no_rej["total"] == 0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_control_task_ops.py -v`
Expected: FAIL (`KeyError: 'tasks.rebind_account'`).

- [ ] **Step 3: Implement `resume_task`, `rebind_task_account`, control handlers, and `has_rejection` filter**

- `src/tlmc/task_ops.py`:
  - `RESUMABLE_STATES = (TaskState.PAUSED_QUOTA, TaskState.PAUSED_MANUAL, TaskState.CRASHED)`
  - `resume_task(ctx, spawner, task_id)`: lock `Task` (`with_for_update`), validate `TaskState(t.state) in RESUMABLE_STATES` (else raise `ValueError`), clear `t.resume_after = None`, check `ctx.redis_state.is_alive(str(task_id))` (return `(t.state, "already_running")`), else spawn worker, store `t.pid = pid` if returned, return `(t.state, "started")`.
  - `rebind_task_account(ctx, task_id, account=None, auto=False)`: require `bool(account) != bool(auto)`; lock `Task`; refuse if `t.finished_at is not None` or `ctx.redis_state.is_alive(str(task_id))`; update `prover_account_id`, `prover_provider`, `prover_model` (clear when `auto=True`), clear `prover_session_id`, `zcode_session_id`, `resume_after`; emit `task_account_rebound` event.
- `src/tlmc/control/actions.py`: register `tasks.resume` and `tasks.rebind_account` (converting `LookupError` -> `404`, `ValueError` -> `409` or `422`).
- `src/tlmc/cli.py`: have `task_rebind_account` delegate to `rebind_task_account`.
- `src/tlmc/control/queries.py`: add `has_rejection: bool | None = None` to `PrsListBody` and filter with `Submission.id.in_(select(Rejection.submission_id))` when `True` or `~Submission.id.in_(...)` when `False`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_control_task_ops.py tests/test_control_handlers.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tlmc/task_ops.py src/tlmc/control/actions.py src/tlmc/control/queries.py src/tlmc/cli.py tests/test_control_task_ops.py
git commit -m "feat(control): add tasks.resume, tasks.rebind_account, and prs.list has_rejection filter"
```

---

### Task 4 (AutoResolver): Safe Artifact Inspection, `.tar.zst` Round Snapshots & Chunked PDF Streaming

**Files:**
- Create: `src/tlmc/control/artifacts_ops.py`
- Modify: `src/tlmc/control/__init__.py`
- Test: `tests/test_control_artifacts.py`

**Interfaces:**
- Produces: `artifacts.list`, `artifacts.read_text`, `artifacts.read_pdf_chunk`, `problems.unprovable_report`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_control_artifacts.py`:
```python
import base64
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine

from tlmc.archiver.sources import snapshot_workspace
from tlmc.config import load_settings, repo_root
from tlmc.control import register_all
from tlmc.control.registry import ACTIONS, ControlError
from tlmc.db.models import AgentRun, Artifact, Base, Problem, Task
from tlmc.db.session import session_scope, utcnow
from tlmc.states import LocalStatus, TaskState


@pytest.fixture
def art_ctx(tmp_path, monkeypatch):
    register_all()
    var_dir = tmp_path / "var"
    monkeypatch.setenv("TLMC_VAR_DIR", str(var_dir))
    engine = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})
    Base.metadata.create_all(engine)
    settings = load_settings(repo_root() / "config.example.json")
    return SimpleNamespace(engine=engine, settings=settings, settings_fn=lambda: settings, var_dir=var_dir)


def test_workspace_and_archive_artifacts_allowlist_and_pdf_chunks(art_ctx):
    tid = uuid.uuid4()
    ws = art_ctx.var_dir / "runs" / "00000000001" / str(tid)
    (ws / "submission" / "lean" / ".lake").mkdir(parents=True)
    (ws / ".zcode").mkdir(parents=True)
    (ws / "submission" / "lean" / "Main.lean").write_text("theorem t : 1 = 1 := rfl\n", encoding="utf-8")
    (ws / "submission" / "lean" / ".lake" / "cached.olean").write_bytes(b"ignore")
    (ws / ".zcode" / "config.json").write_text("{}", encoding="utf-8")
    pdf_bytes = b"%PDF-1.4\n" + (b"A" * 700_000) + b"\n%%EOF"
    (ws / "submission" / "report.pdf").write_bytes(pdf_bytes)

    snap = art_ctx.var_dir / "archive" / "00000000001" / str(tid) / "round-1" / "workspace" / "run-1.tar.zst"
    snapshot_workspace(ws, snap)

    # Mutate live workspace after snapshot to verify round-1 snapshot reads historical content
    (ws / "submission" / "lean" / "Main.lean").write_text("theorem t : 2 = 2 := rfl\n", encoding="utf-8")

    unprovable_path = art_ctx.var_dir / "archive" / "00000000001" / str(tid) / "UNPROVABLE.md"
    unprovable_path.write_text("# Unprovable\nProof blocked.\n", encoding="utf-8")

    with session_scope(art_ctx.engine) as s:
        s.add(
            Problem(
                id="00000000001",
                statement_md="s",
                statement_sha256="a" * 64,
                local_status=LocalStatus.unprovable,
                unprovable_report_path=str(unprovable_path),
                last_synced_at=utcnow(),
            )
        )
        s.add(Task(id=tid, problem_id="00000000001", state=TaskState.UNPROVABLE, workspace_path=str(ws)))
        run = AgentRun(id=1, task_id=tid, round_n=1, agent="zcode", role="prover", command=[], started_at=utcnow(), archived=True)
        s.add(run)
        s.flush()
        s.add(Artifact(task_id=tid, agent_run_id=1, kind="workspace_snapshot", path=str(snap), sha256="0" * 64, bytes=snap.stat().st_size))

    listed = ACTIONS["artifacts.list"].handler(art_ctx, ACTIONS["artifacts.list"].model(task_id=str(tid), source="workspace"), "session-1")
    paths = {item["path"] for item in listed["items"]}
    assert "submission/lean/Main.lean" in paths
    assert "submission/report.pdf" in paths
    assert ".zcode/config.json" not in paths
    assert not any(".lake" in p for p in paths)
    assert "round-1" in listed["available_sources"]

    # Historical snapshot read returns original theorem text
    old_lean = ACTIONS["artifacts.read_text"].handler(
        art_ctx, ACTIONS["artifacts.read_text"].model(task_id=str(tid), source="round-1", path="submission/lean/Main.lean"), "session-1"
    )
    assert "1 = 1" in old_lean["content"]

    # Traversal and blocked secret paths rejected with 403
    for bad in ("../escape.txt", ".zcode/config.json", "submission/lean/.lake/cached.olean"):
        with pytest.raises(ControlError) as exc:
            ACTIONS["artifacts.read_text"].handler(
                art_ctx, ACTIONS["artifacts.read_text"].model(task_id=str(tid), source="workspace", path=bad), "session-1"
            )
        assert exc.value.status == 403

    # Multi-chunk PDF assembly matches exact bytes
    assembled = bytearray()
    offset = 0
    while True:
        chunk = ACTIONS["artifacts.read_pdf_chunk"].handler(
            art_ctx, ACTIONS["artifacts.read_pdf_chunk"].model(task_id=str(tid), source="workspace", offset=offset, chunk_bytes=524288), "session-1"
        )
        assembled.extend(base64.b64decode(chunk["b64"]))
        if chunk["eof"]:
            break
        offset = chunk["next_offset"]
    assert bytes(assembled) == pdf_bytes

    # Unprovable report endpoint
    rep = ACTIONS["problems.unprovable_report"].handler(
        art_ctx, ACTIONS["problems.unprovable_report"].model(id="00000000001"), "session-1"
    )
    assert "Proof blocked." in rep["content"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_control_artifacts.py -v`
Expected: FAIL (`KeyError: 'artifacts.list'`).

- [ ] **Step 3: Implement `src/tlmc/control/artifacts_ops.py` and register in `__init__.py`**

Key details in `artifacts_ops.py`:
- `MAX_TEXT_BYTES = 524_288`, `MAX_PDF_BYTES = 20 * 1024 * 1024`, `DEFAULT_CHUNK_BYTES = 524_288`.
- `is_allowed_relpath(rel: str) -> bool`:
  - Rejects empty string, leading `/`, `\`, `\x00`, or `..` segments.
  - Rejects any path with `.lake` segment or suffixes `{".aux", ".log", ".fls", ".fdb_latexmk", ".synctex.gz"}`.
  - Allows `result.json`, `UNPROVABLE.md`, `problem/ORIGINAL.md`, `problem/HISTORY.md`, `problem/REWORK.md`, `.tlmc/reviews/round-*.json` (strictly `round-\d+\.json`), and `submission/...`.
- Live workspace validation checks `ws_root = Path(task.workspace_path).resolve()` is within `runs_dir().resolve()`, walks components verifying `not p.is_symlink()`, and ensures `target.resolve().is_relative_to(ws_root)`.
- Snapshot validation resolves `Artifact(kind="workspace_snapshot")` for `(task_id, round_n)` within `archive_dir().resolve()`, decompresses via `zstandard.ZstdDecompressor().stream_reader(fh)` + `tarfile.open(..., mode="r|")`, strips the leading `<task_id>/` segment (`parts[0] == str(task.id)` or `parts[0] == Path(task.workspace_path).name`), skips non-regular files, and reads bounded bytes.
- `problems.unprovable_report` validates `Problem.unprovable_report_path` is inside `archive_dir().resolve()` or `runs_dir().resolve()` without symlinks escaping root, returning `{problem_id, path, content, truncated}`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_control_artifacts.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tlmc/control/artifacts_ops.py src/tlmc/control/__init__.py tests/test_control_artifacts.py
git commit -m "feat(control): add allow-listed artifact inspection, snapshot reading, and chunked PDF streaming"
```

---

### Task 5 (AutoResolver): `tlmc ctx` Trace & Full-Text Search Control Actions (`ctx.*`)

**Files:**
- Create: `src/tlmc/control/ctx_ops.py`
- Modify: `src/tlmc/control/__init__.py`
- Test: `tests/test_control_ctx.py`

**Interfaces:**
- Produces: `ctx.runs`, `ctx.steps`, `ctx.search`.

- [ ] **Step 1: Write the failing test**

Create `tests/test_control_ctx.py`:
```python
import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine

from tlmc.config import load_settings, repo_root
from tlmc.control import register_all
from tlmc.control.registry import ACTIONS
from tlmc.db.models import Account, AgentRun, AgentStep, Base, Problem, Task
from tlmc.db.session import session_scope, utcnow
from tlmc.states import LocalStatus, TaskState


@pytest.fixture
def ctx_env():
    register_all()
    engine = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})
    # AgentStep uses a PostgreSQL Computed TSVECTOR column; skip tsv in sqlite memory test if dialect is sqlite
    for table in Base.metadata.sorted_tables:
        if table.name == "agent_steps":
            for col in list(table.columns):
                if col.name == "tsv":
                    col.server_default = None
                    col.computed = None
    Base.metadata.create_all(engine)
    settings = load_settings(repo_root() / "config.example.json")
    return SimpleNamespace(engine=engine, settings=settings, settings_fn=lambda: settings)


def test_ctx_runs_steps_and_search(ctx_env):
    tid = uuid.uuid4()
    aid = uuid.uuid4()
    with session_scope(ctx_env.engine) as s:
        s.add(Problem(id="00000000001", statement_md="x", statement_sha256="a" * 64, local_status=LocalStatus.in_progress, last_synced_at=utcnow()))
        s.add(Account(id=aid, name="glm-1", provider="zcode", roles=["prover"], encrypted_credentials="enc", credentials_sha256="0" * 64))
        s.add(Task(id=tid, problem_id="00000000001", state=TaskState.PROVING))
        run = AgentRun(id=7, task_id=tid, round_n=1, account_id=aid, agent="zcode", role="prover", command=["zcode"], exit_code=0, input_tokens=100, output_tokens=50, started_at=utcnow(), ended_at=utcnow(), archived=True)
        s.add(run)
        s.flush()
        s.add(AgentStep(id=1, agent_run_id=7, step_idx=0, kind="thinking", content="Applying Schur inequality on symmetric sums", tsv="schur"))
        s.add(AgentStep(id=2, agent_run_id=7, step_idx=1, kind="tool_call", content="lake build", tsv="lake"))

    runs = ACTIONS["ctx.runs"].handler(ctx_env, ACTIONS["ctx.runs"].model(task_id=str(tid)), "session-1")
    assert runs["total"] == 1
    assert runs["items"][0]["account_name"] == "glm-1"

    steps = ACTIONS["ctx.steps"].handler(ctx_env, ACTIONS["ctx.steps"].model(run_id=7, kind="thinking"), "session-1")
    assert steps["total"] == 1
    assert "Schur" in steps["items"][0]["content"]

    hits = ACTIONS["ctx.search"].handler(ctx_env, ACTIONS["ctx.search"].model(q="Schur", problem_id="00000000001"), "session-1")
    assert len(hits["items"]) == 1
    assert hits["items"][0]["run_id"] == 7
    assert hits["items"][0]["step_idx"] == 0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_control_ctx.py -v`
Expected: FAIL (`KeyError: 'ctx.runs'`).

- [ ] **Step 3: Implement `src/tlmc/control/ctx_ops.py` and register in `__init__.py`**

In `ctx_ops.py`:
- `ctx.runs`: queries `AgentRun` outer-joined with `Account.name` and `Task.problem_id`, filtered by `task_id`, `problem_id`, `role`, `agent`, returning `{items, total, limit, offset}` (including `step_count` subquery or count).
- `ctx.steps`: fetches `AgentRun` (`404` if missing), paginates `AgentStep` ordered by `step_idx` with optional `kind` filter, truncates individual step content > 64 KiB safely so replies stay well within 1 MiB.
- `ctx.search`: on PostgreSQL (`s.bind.dialect.name == "postgresql"`), delegates directly to `tlmc.ctx.search(...)` using GIN `plainto_tsquery` + `ts_headline`; on SQLite unit tests, falls back cleanly to case-insensitive `ILIKE` token matching returning identical `Hit` dict shape (`run_id`, `step_idx`, `kind`, `agent`, `role`, `problem_id`, `task_id`, `round_n`, `snippet` with `<<...>>` markers).

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_control_ctx.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tlmc/control/ctx_ops.py src/tlmc/control/__init__.py tests/test_control_ctx.py
git commit -m "feat(control): add ctx.runs, ctx.steps, and ctx.search read actions"
```

---

### Task 6 (Dashboard-Server): Session Governance & `AuditLog` Endpoints

**Files:**
- Modify: `The-Last-Math-Competition-AutoResolver-Dashboard-Server/dashboard/views_auth.py`
- Create: `The-Last-Math-Competition-AutoResolver-Dashboard-Server/dashboard/views_audit.py`
- Modify: `The-Last-Math-Competition-AutoResolver-Dashboard-Server/dashboard/urls.py`
- Test: `The-Last-Math-Competition-AutoResolver-Dashboard-Server/dashboard/tests/test_sessions_and_audit.py`

**Interfaces:**
- Produces:
  - `GET /api/auth/sessions` -> `{"items": [{id, created_at, last_seen_at, expires_at, ip, revoked, is_current}]}`
  - `POST /api/auth/sessions/<int:session_id>/revoke` -> `{"id": session_id, "revoked": true}`
  - `POST /api/auth/sessions/revoke-others` -> `{"revoked_count": n}`
  - `GET /api/v1/audit-logs?limit=&offset=&method=&status=&session_id=&q=` -> `{"items": [...], "total": n, "limit": l, "offset": o}`

- [ ] **Step 1: Write the failing test**

Create `dashboard/tests/test_sessions_and_audit.py`:
```python
from __future__ import annotations

from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from dashboard.auth import new_token, token_digest
from dashboard.models import AuditLog, Session


class SessionsAndAuditTests(TestCase):
    def setUp(self) -> None:
        now = timezone.now()
        self.tok1 = new_token()
        self.tok2 = new_token()
        self.s1 = Session.objects.create(
            token_digest=token_digest(self.tok1), last_seen_at=now, expires_at=now + timedelta(days=10), ip="10.0.0.1"
        )
        self.s2 = Session.objects.create(
            token_digest=token_digest(self.tok2), last_seen_at=now, expires_at=now + timedelta(days=10), ip="10.0.0.2"
        )
        AuditLog.objects.create(session=self.s1, method="POST", path="/api/v1/pause", status=200, detail={"action": "pause.set"})
        self.auth1 = {"HTTP_AUTHORIZATION": f"Bearer {self.tok1}"}

    def test_list_and_revoke_sessions_never_leak_token_digest(self) -> None:
        r = self.client.get("/api/auth/sessions", **self.auth1)
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(len(body["items"]), 2)
        cur = next(item for item in body["items"] if item["id"] == self.s1.pk)
        self.assertTrue(cur["is_current"])
        self.assertNotIn("token_digest", cur)

        rev = self.client.post(f"/api/auth/sessions/{self.s2.pk}/revoke", **self.auth1)
        self.assertEqual(rev.status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me", HTTP_AUTHORIZATION=f"Bearer {self.tok2}").status_code, 401)

    def test_revoke_others_keeps_current_session(self) -> None:
        tok3 = new_token()
        now = timezone.now()
        Session.objects.create(token_digest=token_digest(tok3), last_seen_at=now, expires_at=now + timedelta(days=10))
        r = self.client.post("/api/auth/sessions/revoke-others", **self.auth1)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["revoked_count"], 2)
        self.assertEqual(self.client.get("/api/auth/me", **self.auth1).status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me", HTTP_AUTHORIZATION=f"Bearer {tok3}").status_code, 401)

    def test_audit_logs_list_filters_locally_without_redis(self) -> None:
        r = self.client.get("/api/v1/audit-logs?method=POST&status=200", **self.auth1)
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["items"][0]["path"], "/api/v1/pause")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python manage.py test dashboard.tests.test_sessions_and_audit`
Expected: FAIL (`404` on `/api/auth/sessions` and `/api/v1/audit-logs`).

- [ ] **Step 3: Implement `views_auth.py` session routes, `views_audit.py`, and `urls.py`**

- In `views_auth.py`: add `@require_GET sessions_list`, `@csrf_exempt @require_POST session_revoke`, and `@csrf_exempt @require_POST sessions_revoke_others`, recording `AuditLog` entries on revocations.
- Create `dashboard/views_audit.py`: `@require_GET audit_logs_list` parsing `limit` (`1..200`, default `50`), `offset` (`>= 0`), `method`, `status` (int), `session_id` (int), `q` (case-insensitive substring match against `path` or `detail`), returning `{items, total, limit, offset}`.
- In `dashboard/urls.py`: register `api/auth/sessions`, `api/auth/sessions/<int:session_id>/revoke`, `api/auth/sessions/revoke-others`, and `api/v1/audit-logs` **before** `path("api/v1/<path:path>", facade.handle)`.

- [ ] **Step 4: Run tests**

Run: `.venv/bin/python manage.py test dashboard.tests.test_sessions_and_audit`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add dashboard/views_auth.py dashboard/views_audit.py dashboard/urls.py dashboard/tests/test_sessions_and_audit.py
git commit -m "feat(auth,audit): add session governance and local AuditLog query endpoints"
```

---

### Task 7 (Dashboard-Server): Expand `facade.py` Allowlist & Streaming PDF Endpoint

**Files:**
- Modify: `The-Last-Math-Competition-AutoResolver-Dashboard-Server/dashboard/facade.py`
- Modify: `The-Last-Math-Competition-AutoResolver-Dashboard-Server/dashboard/urls.py`
- Test: `The-Last-Math-Competition-AutoResolver-Dashboard-Server/dashboard/tests/test_facade_v2.py`

**Interfaces:**
- Produces: Allow-listed `ROUTES` entries for all Stage 2 control actions, `_BOOL_QUERY_KEYS = frozenset({"has_rejection"})`, and `handle_task_artifact_pdf(request, task_id)` assembling sequential `artifacts.read_pdf_chunk` calls into `HttpResponse(..., content_type="application/pdf")`.

- [ ] **Step 1: Write the failing test**

Create `dashboard/tests/test_facade_v2.py`:
```python
from __future__ import annotations

import base64
from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from dashboard.auth import new_token, token_digest
from dashboard.models import AuditLog, Session


class _SeqPdfClient:
    def __init__(self, payload: bytes):
        self.payload = payload
        self.calls: list[tuple[str, dict]] = []

    def call(self, action: str, body: dict | None = None, *, actor: str, timeout_s: float = 10.0):
        b = dict(body or {})
        self.calls.append((action, b))
        if action == "artifacts.read_pdf_chunk":
            off = int(b.get("offset", 0))
            chunk_size = int(b.get("chunk_bytes", 524288))
            part = self.payload[off : off + chunk_size]
            nxt = off + len(part)
            eof = nxt >= len(self.payload)
            return {
                "task_id": b["task_id"],
                "source": b.get("source", "workspace"),
                "path": "submission/report.pdf",
                "total_bytes": len(self.payload),
                "sha256": "a" * 64,
                "offset": off,
                "next_offset": None if eof else nxt,
                "eof": eof,
                "b64": base64.b64encode(part).decode("ascii"),
            }
        return {"ok": True}


class FacadeV2Tests(TestCase):
    def setUp(self) -> None:
        self.raw_token = new_token()
        now = timezone.now()
        self.session = Session.objects.create(
            token_digest=token_digest(self.raw_token), last_seen_at=now, expires_at=now + timedelta(days=10)
        )
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {self.raw_token}"}

    def test_new_routes_and_bool_query_coercion(self) -> None:
        fake = _SeqPdfClient(b"")
        tid = "00000000-0000-0000-0000-000000000001"
        with patch("dashboard.facade.get_control_client", return_value=fake):
            self.assertEqual(self.client.get("/api/v1/system/health", **self.auth).status_code, 200)
            self.assertEqual(self.client.get("/api/v1/prs?has_rejection=true", **self.auth).status_code, 200)
            self.assertEqual(self.client.post(f"/api/v1/tasks/{tid}/resume", data="{}", content_type="application/json", **self.auth).status_code, 200)
            self.assertEqual(self.client.delete("/api/v1/accounts/glm-1", **self.auth).status_code, 200)

        self.assertEqual(fake.calls[0][0], "system.health")
        self.assertEqual(fake.calls[1], ("prs.list", {"has_rejection": True}))
        self.assertEqual(fake.calls[2], ("tasks.resume", {"task_id": tid}))
        self.assertEqual(fake.calls[3], ("accounts.remove", {"name": "glm-1"}))
        self.assertTrue(AuditLog.objects.filter(path=f"/api/v1/tasks/{tid}/resume").exists())

    def test_pdf_endpoint_reassembles_chunks(self) -> None:
        pdf_bytes = b"%PDF-1.4\n" + (b"Z" * 600_000) + b"\n%%EOF"
        fake = _SeqPdfClient(pdf_bytes)
        tid = "00000000-0000-0000-0000-000000000001"
        with patch("dashboard.facade.get_control_client", return_value=fake):
            resp = self.client.get(f"/api/v1/tasks/{tid}/artifacts/pdf?source=workspace", **self.auth)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertEqual(resp.content, pdf_bytes)
        self.assertEqual(len(fake.calls), 2)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/python manage.py test dashboard.tests.test_facade_v2`
Expected: FAIL (`404` on `/api/v1/system/health`).

- [ ] **Step 3: Update `dashboard/facade.py` and `dashboard/urls.py`**

- Add `_BOOL_QUERY_KEYS = frozenset({"has_rejection"})` and parse `"true"/"1"` -> `True`, `"false"/"0"` -> `False` (raising `ValueError` otherwise).
- Add `_INT_QUERY_KEYS` additions: `snapshots_limit`, `run_id`, `chunk_bytes`, `offset`, `limit`.
- Add all Stage 2 `ROUTES` to `facade.py` (`system/health`, `sync-runs`, `accounts`, `accounts/<name>`, `accounts/<name>/{enable,disable,refresh,limits}`, `DELETE accounts/<name>`, `tasks/<uuid>/{resume,rebind-account,artifacts,artifacts/text}`, `problems/<11>/unprovable-report`, `ctx/runs`, `ctx/runs/<id>/steps`, `ctx/search`). Note: for `DELETE` requests with empty body, skip JSON parsing cleanly; if non-empty JSON body is sent, merge into `body`.
- Register `path("api/v1/tasks/<uuid:task_id>/artifacts/pdf", facade.handle_task_artifact_pdf, name="api-v1-artifact-pdf")` in `urls.py` **before** `api/v1/<path:path>`, implementing `handle_task_artifact_pdf` with sequential `artifacts.read_pdf_chunk` calls (max 40 iterations) returning `HttpResponse(bytes(buf), content_type="application/pdf")` with `Cache-Control: no-store`.

- [ ] **Step 4: Run full AutoResolver & Dashboard-Server test suites + lint + gitleaks**

Run:
```bash
# In AutoResolver root
ruff check src tests && .venv/bin/pytest && gitleaks detect --config .gitleaks.toml --no-banner

# In Dashboard-Server
cd The-Last-Math-Competition-AutoResolver-Dashboard-Server
ruff check . && .venv/bin/python manage.py check && .venv/bin/python manage.py makemigrations --check --dry-run && .venv/bin/python manage.py test && gitleaks detect --config .gitleaks.toml --no-banner
```
Expected: All checks PASS.

- [ ] **Step 5: Commit in `Dashboard-Server` (and update submodule pointer in root repo after verifying)**

```bash
cd The-Last-Math-Competition-AutoResolver-Dashboard-Server
git add dashboard/facade.py dashboard/urls.py dashboard/tests/test_facade_v2.py
git commit -m "feat(facade): expose Stage 2 control routes and chunked PDF streaming"
```
