# Plan B — Resolver: config store and Redis control channel (`tlmc run control`)

> **Revision 2** — replaces the HTTP/FastAPI Control API. The resolver opens **no network listener**; the Dashboard talks to it over signed Redis Streams RPC. Spec: `docs/design/2026-12-23-dashboard-control-and-pr-rework-design.md` (§2, §3, §10).
>
> **For agentic workers:** use subagent-driven-development (recommended) or executing-plans. Steps use `- [ ]` checkboxes. Requires Plan A tasks A1–A2 (schema + `ReworkCfg`); B5 also needs A3 (`rework.repo.unlock`).

**Goal:** let the Dashboard read resolver state and perform a limited set of audited writes (including whitelisted, versioned config edits) through Redis only.

**Architecture:** package `src/tlmc/control/`: `protocol.py` (signing/verification, pure), `registry.py` (action table: name → kind, pydantic body model, handler), `queries.py`/`actions.py` (handlers), `server.py` (Redis Streams consumer), `client.py` (RPC client used by tests and CLI `tlmc control call`). `tlmc run control` runs under supervisord with a Redis lock. The Dashboard re-implements only the ~60-line client side of `protocol.py`; a shared JSON test vector file keeps both sides identical.

**Tech Stack:** redis-py (already a dependency), pydantic, SQLAlchemy sessions from `AppContext`, `concurrent.futures.ThreadPoolExecutor`, pytest. **No new dependencies** (no FastAPI/uvicorn/httpx).

## Global Constraints
- No HTTP server, no listening port in the resolver.
- Messages follow design §10 exactly: keys `tlmc:ctl:req` (stream, group `control`, `MAXLEN ~ 10000`), `tlmc:ctl:rep:<id>` (list, TTL 60 s), `tlmc:ctl:nonce:<nonce>` (`SET NX EX 120`), `tlmc:ctl:lock`.
- Request signature: hex HMAC-SHA256 over `"\n".join([v, id, action, ts, nonce, actor, body])`; reply signature over `"\n".join([id, str(status), ts, canonical_json(payload)])`; `canonical_json = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)`.
- Accept only `|now − ts| ≤ 60 s`, unseen nonce, known action, valid body schema. Compare signatures with `hmac.compare_digest`.
- Writes: ack **before** executing (at-most-once); after a crash, pending entries are answered `503 interrupted`, never replayed.
- Reply > 1 MiB → `413 too_large`; list actions clamp `limit` to 1..200.
- Never return secrets, raw exception text, hostnames or credentials; errors are `{"code": ..., "detail": "<safe text>"}`.
- Config keys `dry_run`, `isolation.*`, `github_id`, `fork_repo`, `upstream_repo`, `lean.*`, `quota.glm_*`, `accounts.*`, `control.*` need `confirm: true` plus a non-empty `reason`.
- Every write adds an `events` row `ctl_<action>` with the signed `actor`. Never edit or expose `SK/sk.json`. Never call the z.ai `coding-plan/reset/status` endpoint.

## Action table
| Action | Kind | Body | Result `data` |
|---|---|---|---|
| `status` | read | `{}` | pause, problem/task counts, active tasks |
| `quota` | read | `{}` | per-role quota snapshot (errors per role, not global) |
| `problems.list` | read | `{local_status?, upstream_status?, min_triage?, max_triage?, q?, limit=50, offset=0}` | `{items, total}` |
| `problems.get` | read | `{id}` | statement, triage, tasks, submissions, rejections, effective rework limit |
| `tasks.list` / `tasks.get` | read | `{state?, limit, offset}` / `{id}` | tasks; task + rounds + recent events |
| `prs.list` / `prs.get` | read | `{state?, limit, offset}` / `{id}` | submissions with `pr_comments`, `attempt_no`, `rework_of_submission_id`, rejection |
| `events.list` | read | `{after_id=0, limit=100}` | ascending events (`id > after_id`) |
| `config.get` / `config.schema` / `config.revisions` | read | `{}` / `{}` / `{limit}` | settings dict / `config_store.schema()` / revisions |
| `rework.settings` | read | `{}` | `settings.rework` + rejection counts by status |
| `config.patch` | write | `{patch, confirm=false, reason=""}` | `{revision, changed}` |
| `pause.set` | write | `{level: none\|drain\|stop}` | `{level}` (setting `none` is the "resume": the resumer restarts paused tasks itself) |
| `problems.reset` | write | `{id}` | `{id}` |
| `submissions.approve` | write | `{task_id}` | `{result: dry_run\|already_running\|started}` |
| `rework.unlock` | write | `{problem_id, limit?}` | `{limit}` |
| `rework.set_limit` | write | `{problem_id, limit: int\|null}` | `{limit}` |

## File Structure
| File | Responsibility |
|---|---|
| `src/tlmc/config.py` (modify) | `ControlCfg`, `Settings.control`, `Secrets.control_hmac_key` |
| `src/tlmc/config_store.py` (create) | whitelist, patch, validate, atomic write, revisions |
| `src/tlmc/control/protocol.py` (create) | `sign_request`, `verify_request`, `sign_reply`, `verify_reply`, `canonical_json` |
| `src/tlmc/control/registry.py`, `queries.py`, `actions.py` (create) | action table + handlers |
| `src/tlmc/control/server.py`, `client.py` (create) | consumer loop; RPC client |
| `src/tlmc/task_ops.py` (create) | `approve_submission` extracted from `tlmc submit` |
| `tests/fixtures/control_vectors.json` (create) | shared signing test vectors (copied into the Dashboard repo) |
| `docker/supervisord.conf`, `config.example.json`, `SK/sk.json.example`, `docs/*` (modify) | wiring and docs |

---

### Task B1: Settings, secret and config store

**Files:** Modify `src/tlmc/config.py`, `config.example.json`, `SK/sk.json.example`; Create `src/tlmc/config_store.py`; Test `tests/test_config_store.py`

**Produces:**
- `ControlCfg(read_workers: int = 4 (1..16), max_reply_bytes: int = 1048576, stream_maxlen: int = 10000, clock_skew_seconds: int = 60)`; `Settings.control`; `Secrets.control_hmac_key: SecretStr | None` (env `TLMC_CONTROL_HMAC_KEY`).
- `config_store.EDITABLE`, `PROTECTED` (dotted-path prefixes), `schema() -> dict` (`{"editable", "protected", "settings_schema"}`), `read(path=None) -> dict`.
- `config_store.apply_patch(engine, patch: dict[str, Any], actor: str, confirm: bool = False, reason: str = "", path: Path | None = None) -> dict` → `{"revision": int | None, "changed": {dotted: [old, new]}}`; raises `ConfigError(code, detail)` with codes `not_editable`, `confirm_required`, `invalid`.

- [ ] **Step 1: failing tests** (`tests/test_config_store.py`; `cfg` fixture copies `config.example.json` to `tmp_path`)
```python
import json, shutil
import pytest
from tlmc import config_store as cs

@pytest.fixture
def cfg(tmp_path):
    p = tmp_path / "config.json"
    shutil.copy("config.example.json", p)
    return p

def test_edit_whitelisted_and_validated(cfg):
    out = cs.apply_patch(None, {"max_parallel": 6, "rework.max_submissions_per_problem": 4}, "t", path=cfg)
    assert out["changed"]["max_parallel"] == [4, 6]
    data = json.loads(cfg.read_text())
    assert data["max_parallel"] == 6 and data["rework"]["max_submissions_per_problem"] == 4

def test_invalid_value_rejected_and_file_untouched(cfg):
    before = cfg.read_text()
    with pytest.raises(cs.ConfigError) as e:
        cs.apply_patch(None, {"max_parallel": 0}, "t", path=cfg)
    assert e.value.code == "invalid" and cfg.read_text() == before

def test_unknown_and_protected_paths(cfg):
    with pytest.raises(cs.ConfigError) as e:
        cs.apply_patch(None, {"github_id": "x"}, "t", path=cfg)
    assert e.value.code == "confirm_required"
    with pytest.raises(cs.ConfigError) as e:
        cs.apply_patch(None, {"nope.thing": 1}, "t", path=cfg)
    assert e.value.code == "not_editable"
    cs.apply_patch(None, {"dry_run": False}, "t", confirm=True, reason="going live", path=cfg)
    assert json.loads(cfg.read_text())["dry_run"] is False
```
  and (integration, `engine` fixture) `apply_patch(engine, ...)` inserts one `ConfigRevision` whose `diff == changed` and `snapshot ==` the new file contents, plus an `events` row `ctl_config_patch`.
- [ ] **Step 2:** `.venv/bin/pytest tests/test_config_store.py -v` → FAIL.
- [ ] **Step 3: implement**
```python
EDITABLE = ("max_parallel", "adaptive_concurrency", "pause", "triage.", "prover.", "reviewer.", "review.",
            "quota.weekly_min", "quota.five_hour_min", "quota.triage.", "quota.prover.", "quota.reviewer.",
            "quota.cache_seconds", "submit.", "pr_tracker.", "resumer.", "rework.")
PROTECTED = ("dry_run", "isolation.", "github_id", "fork_repo", "upstream_repo", "lean.", "quota.glm_",
             "accounts.", "control.")

class ConfigError(Exception):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code, self.detail = code, detail

def _match(path: str, prefixes: tuple[str, ...]) -> bool:
    return any(path == p or (p.endswith(".") and path.startswith(p)) for p in prefixes)

def _set(d: dict, dotted: str, value):
    cur = d
    *head, last = dotted.split(".")
    for k in head:
        cur = cur.setdefault(k, {})
        if not isinstance(cur, dict):
            raise ConfigError("invalid", f"{k} is not an object")
    old = cur.get(last)
    cur[last] = value
    return old

def apply_patch(engine, patch, actor, confirm=False, reason="", path=None):
    for key in patch:
        if _match(key, PROTECTED):
            if not (confirm and reason.strip()):
                raise ConfigError("confirm_required", f"{key} requires confirm=true and a reason")
        elif not _match(key, EDITABLE):
            raise ConfigError("not_editable", f"{key} is not editable")
    p = settings_path(path)
    data = json.loads(p.read_text(encoding="utf-8"))
    changed = {k: [None, v] for k, v in patch.items()}
    for k, v in patch.items():
        changed[k][0] = _set(data, k, v)
    try:
        Settings.model_validate(data)
    except ValidationError as exc:
        raise ConfigError("invalid", "; ".join(
            f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())) from exc
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, p)
    rev = None
    if engine is not None:
        with session_scope(engine) as s:
            row = ConfigRevision(actor=actor, diff=changed, snapshot=data)
            s.add(row)
            s.flush()
            rev = row.id
            add_event(s, "ctl_config_patch", {"actor": actor, "keys": sorted(patch), "reason": reason})
    return {"revision": rev, "changed": changed}
```
  Add `ControlCfg` and `Settings.control` to `config.py`; `Secrets.control_hmac_key` + `("TLMC_CONTROL_HMAC_KEY", "control_hmac_key")` in `_ENV_SECRET_MAP`; `config.example.json` gets `"control": { "read_workers": 4, "max_reply_bytes": 1048576, "stream_maxlen": 10000, "clock_skew_seconds": 60 }`; `SK/sk.json.example` gets `"control_hmac_key": "CHANGE_ME_RANDOM_64_HEX"`.
- [ ] **Step 4:** tests PASS; `tests/test_config.py` still passes.
- [ ] **Step 5:** commit `feat(config): control settings and versioned config store`.

---

### Task B2: Signing protocol and shared test vectors

**Files:** Create `src/tlmc/control/__init__.py`, `protocol.py`, `tests/fixtures/control_vectors.json`; Test `tests/test_control_protocol.py`

**Produces:**
```python
def canonical_json(obj) -> str
def sign_request(key: bytes, *, id: str, action: str, ts: int, nonce: str, actor: str, body: str, v: str = "1") -> str
def verify_request(key: bytes, fields: dict[str, str]) -> bool        # fields as read from the stream
def sign_reply(key: bytes, *, id: str, status: int, ts: int, payload: dict) -> str
def verify_reply(key: bytes, reply: dict) -> bool                     # reply = {id,status,ts,data|error,sig}
class ProtocolError(Exception): code: str                              # bad_signature | stale | replay | malformed
def check_freshness(ts_ms: int, now_ms: int, skew_s: int) -> None     # raises ProtocolError("stale")
```
- [ ] **Step 1: failing tests**
```python
import json, pathlib
import pytest
from tlmc.control import protocol as P

KEY = bytes.fromhex("00" * 32)

def test_request_roundtrip_and_tamper():
    f = dict(id="i1", action="status", ts="1000", nonce="n1", actor="session-1", body="{}")
    sig = P.sign_request(KEY, id="i1", action="status", ts=1000, nonce="n1", actor="session-1", body="{}")
    assert P.verify_request(KEY, {**f, "v": "1", "sig": sig})
    assert not P.verify_request(KEY, {**f, "v": "1", "sig": sig, "action": "pause.set"})
    assert not P.verify_request(KEY, {**f, "v": "1", "sig": sig, "actor": "session-2"})
    assert not P.verify_request(b"\x01" * 32, {**f, "v": "1", "sig": sig})
    assert not P.verify_request(KEY, {**f, "v": "1"})               # missing sig

def test_reply_roundtrip():
    payload = {"data": {"b": 1, "a": [1, 2]}}
    sig = P.sign_reply(KEY, id="i1", status=200, ts=5, payload=payload)
    assert P.verify_reply(KEY, {"id": "i1", "status": 200, "ts": 5, "sig": sig, **payload})
    assert not P.verify_reply(KEY, {"id": "i1", "status": 500, "ts": 5, "sig": sig, **payload})

def test_freshness():
    P.check_freshness(1_000_000, 1_030_000, 60)
    with pytest.raises(P.ProtocolError) as e:
        P.check_freshness(1_000_000, 1_061_000, 60)
    assert e.value.code == "stale"

def test_shared_vectors_match():
    vec = json.loads((pathlib.Path(__file__).parent / "fixtures" / "control_vectors.json").read_text())
    for v in vec["requests"]:
        assert P.sign_request(bytes.fromhex(vec["key_hex"]), **v["fields"]) == v["sig"]
    for v in vec["replies"]:
        assert P.sign_reply(bytes.fromhex(vec["key_hex"]), **v["fields"]) == v["sig"]
```
  Generate `control_vectors.json` once with a throw-away script that signs 3 request cases (empty body, unicode body, body containing `\n`) and 2 reply cases (data, error) using key `bytes.fromhex("11"*32)` and commits the printed JSON; the Dashboard repo (Plan C, C4) copies this file and runs the same assertions against its own implementation.
- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3: implement** (`canonical_json` as in Global Constraints; HMAC via `hmac.new(key, msg.encode("utf-8"), hashlib.sha256).hexdigest()`; `verify_*` return `False` on any missing field/`ValueError`, comparing with `hmac.compare_digest`; request message = `"\n".join([v, id, action, str(ts), nonce, actor, body])`, reply message = `"\n".join([id, str(status), str(ts), canonical_json(payload)])` where `payload` is `{"data": ...}` or `{"error": {...}}`).
- [ ] **Step 4:** tests PASS.
- [ ] **Step 5:** commit `feat(control): signed message protocol`.

---

### Task B3: Registry, dispatcher and consumer loop

**Files:** Create `src/tlmc/control/registry.py`, `server.py`, `client.py`; Modify `src/tlmc/cli.py` (`run control`, `control call`); Test `tests/test_control_server.py`

**Produces:**
```python
# registry.py
@dataclass(frozen=True)
class Action:
    name: str
    kind: Literal["read", "write"]
    model: type[BaseModel]
    handler: Callable[[ControlContext, BaseModel, str], dict]   # (ctx, body, actor) -> data
class ControlError(Exception):                                   # handler-raised, safe to show
    def __init__(self, status: int, code: str, detail: str): ...
ACTIONS: dict[str, Action]                                       # populated by queries.py / actions.py via @register

# server.py
class ControlServer:
    def __init__(self, ctx, key: bytes, *, clock=time.time, consumer: str | None = None): ...
    def recover_pending(self) -> int        # answers 503 interrupted, acks; returns count
    def poll_once(self, block_ms: int = 1000) -> int   # reads <=10 entries, dispatches; returns handled count
    def run(self, stop: threading.Event) -> None

# client.py
class ControlClient:
    def __init__(self, redis_client, key: bytes, *, clock=time.time): ...
    def call(self, action: str, body: dict | None = None, *, actor: str, timeout_s: float = 10) -> dict
        # returns data; raises ControlCallError(status, code, detail) incl. status 504 "timeout" and 502 "bad_reply_signature"
```
Server behaviour per entry (in this order): parse fields → `verify_request` (else reply `401 bad_signature`; if no valid `id`, just ack and log) → `check_freshness` (`408 stale`) → `SET tlmc:ctl:nonce:<nonce> 1 NX EX 120` (`409 replay`) → look up action (`404 unknown_action`) → validate body with the action model (`422 invalid_body`, detail from pydantic, no values) → **ack** (`XACK`) → execute: reads via `ThreadPoolExecutor(settings.control.read_workers)`, writes inline → build reply `{id, status, ts, data|error, sig}`, `RPUSH tlmc:ctl:rep:<id>` + `EXPIRE 60`; reply JSON larger than `max_reply_bytes` → `413 too_large`; `ControlError` → its status/code; any other exception → `500 internal` (logged with traceback, never returned).
Redis setup: `XGROUP CREATE tlmc:ctl:req control $ MKSTREAM` ignoring `BUSYGROUP`; `XADD`s are trimmed by the client with `MAXLEN ~ stream_maxlen`; `run` takes `tlmc:ctl:lock` (reuse the lock helper used by `run_scheduler_cmd`) and exits if held.

- [ ] **Step 1: failing tests** using `fakeredis` (add `fakeredis>=2.23` to the `dev` extra) with a registered test action `echo` (read) and `inc` (write) and a signed `ControlClient`:
  1. happy path read/write round trip returns data; reply signature verifies; reply list gets a TTL ≤ 60.
  2. wrong key → client sees `401 bad_signature` (server key differs); tampered `action` field (XADD by hand) → `401`.
  3. stale `ts` (clock +120 s) → `408 stale`; reused nonce (XADD same fields twice) → second gets `409 replay`.
  4. unknown action → `404`; bad body → `422 invalid_body` and the detail does not echo the submitted value.
  5. handler raising `ControlError(409, "illegal_state", "x")` → status 409; handler raising `RuntimeError("secret")` → `500 internal` and `"secret"` not in the reply.
  6. oversized reply → `413 too_large`.
  7. crash recovery: write an entry, simulate a consumer that read it (XREADGROUP) but never acked; a new `ControlServer.recover_pending()` replies `503 interrupted`, acks, and the handler is **not** executed (counter stays 0).
  8. reads run concurrently (two slow `sleep` read handlers finish in ≈ one sleep) while a write issued meanwhile runs only on the main thread (assert thread names).
  9. client timeout with no server → `ControlCallError(504, "timeout")`.
- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3:** implement as specified. CLI additions in `cli.py`:
```python
@run_app.command("control")
def run_control_cmd() -> None:
    from tlmc.control.server import ControlServer
    ctx = build_context()
    key = ctx.secrets.control_hmac_key
    if key is None or len(key.get_secret_value()) < 32:
        raise typer.BadParameter("control_hmac_key must be set (>= 32 chars) in SK/sk.json")
    stop = threading.Event()
    install_stop_handlers(stop)
    ControlServer(ctx, bytes.fromhex(key.get_secret_value())).run(stop)

@control_app.command("call")      # operator debugging: tlmc control call status '{}' --actor cli
def control_call(action: str, body: str = "{}", actor: str = "cli") -> None: ...
```
  (`control_app = typer.Typer(help="Control channel tools")`, registered as `control`; `control call` builds a `ControlClient` from the same key and prints the JSON `data`.) Key format: 64 hex characters; `bytes.fromhex` failure → clear error.
- [ ] **Step 4:** tests PASS (`.venv/bin/pytest tests/test_control_server.py -v`; full unit suite green).
- [ ] **Step 5:** commit `feat(control): redis streams consumer, dispatcher and client`.

---

### Task B4: Read actions

**Files:** Create `src/tlmc/control/queries.py`; Test `tests/test_control_read.py` (integration; seeded via `tests/helpers.py`, executed through `ControlServer.poll_once` + `ControlClient` over fakeredis, or by calling `ACTIONS[name].handler` directly)

Implement every **read** action in the Action table with plain SQLAlchemy `select`; a `_row(obj, fields)` helper converts `datetime` → ISO string and `UUID` → `str`. Never serialize `Account.encrypted_credentials` or any secret; `q` matches `Problem.id` or `statement_md` with `ILIKE` after escaping `%` and `_`; `limit = min(max(limit, 1), 200)`; missing id → `ControlError(404, "not_found", ...)`. `quota` reuses the logic of `tlmc quota` (`build_quota_gate`), catching exceptions per role. `status` reuses the aggregation in `cli.status` (extract the query part into `tlmc/control/queries.py::status_data` and have the CLI call it, keeping `tests/test_cli.py` green).

- [ ] **Step 1: failing tests:** seed three problems (one with triage 0.8 + notes, one submitted with a PR, one with a `Rejection`): `problems.list` filter `min_triage=0.5` → 1 item; `total` ignores pagination; `prs.get` includes rejection; `events.list after_id` cursor is strictly ascending; `config.get` contains no key named like `token|secret|password|key`; limit clamp; unknown id → 404; a `problems.get` for an 11-digit id with a 5 MB statement is truncated to 100 000 chars with `statement_truncated: true`.
- [ ] **Step 2–4:** run → FAIL, implement, PASS.
- [ ] **Step 5:** commit `feat(control): read actions`.

---

### Task B5: Write actions

**Files:** Create `src/tlmc/task_ops.py`, `src/tlmc/control/actions.py`; Modify `src/tlmc/cli.py` (`submit` delegates to `task_ops`); Test `tests/test_control_write.py`, `tests/test_cli.py`

- `task_ops.approve_submission(ctx, spawner, task_id: uuid.UUID) -> str` = body of `tlmc submit` (`cli.py` L425-L450): `LookupError` when missing, `ValueError` when not `READY_TO_SUBMIT`, returns `"dry_run"`, `"already_running"` or `"started"`. The CLI prints the same messages as before from the return value.
- Handlers: `config.patch` → `config_store.apply_patch` (`ConfigError` → `ControlError(400 if code != "invalid" else 422, code, detail)`); `pause.set` → `redis_state.set_pause(Pause(level))`; `problems.reset` → `reset_problem` (missing → 404); `submissions.approve` → `approve_submission` with `tlmc.services.runtime.build_spawner()` (`ValueError` → 409 `illegal_state`, `LookupError` → 404); `rework.unlock` → `tlmc.rework.repo.unlock`; `rework.set_limit` → set `Problem.rework_max_submissions` (`None` clears; `< 1` → 422). Each handler adds `add_event(s, f"ctl_{action}", {"actor": actor, ...})` in the same transaction as the change.

- [ ] **Step 1: failing tests:** each write happy path + error path as in the table (invalid pause level → 422 `invalid_body`; approve on a non-`READY_TO_SUBMIT` task → 409; unknown problem → 404; limit `0` → 422); each success adds an `events` row `ctl_<action>` carrying the signed actor; `config.patch` of a protected key without confirm → 400 and the file is unchanged; two concurrent `config.patch` calls are applied sequentially (writes are serialized), final file contains both keys.
- [ ] **Step 2–4:** run → FAIL, implement, PASS (`pytest -q` plus integration).
- [ ] **Step 5:** commit `feat(control): audited write actions`.

---

### Task B6: Deployment wiring and docs

**Files:** Modify `docker/supervisord.conf`, `docs/operations.md`, `docs/threat-model.md`, `tests/test_docker_configs.py`, `tests/test_cli_services.py`

- [ ] **Step 1: failing tests:** `[group:tlmc]` contains `control` and `[program:control]` runs `tlmc run control`; no compose file or supervisor entry maps a resolver HTTP port (`grep -E "8021"` finds nothing); `tests/test_cli_services.py` includes `control` in the service names.
- [ ] **Step 2–4:** add `[program:control]` (copy the `pr-tracker` section, log `control.log`) and to the group; document: generating the key (`python3 -c "import secrets; print(secrets.token_hex(32))"`), identical `control_hmac_key` on both hosts, the Redis ACL line for the Dashboard user (`user tlmc_dashboard on >PASSWORD ~tlmc:ctl:* -@all +xadd +blpop +ping`, plus `+eval` is **not** needed), the Redis network-isolation requirement, the action table and protected config keys, and that PR tracking/rework stay entirely inside the resolver.
- [ ] **Step 5:** commit `chore(control): supervisord entry and docs`.

## Self-review against spec
- §3 actions → B4/B5; config whitelist/protected/revisions/hot-load → B1 (services call `load_settings()` each tick); §10 protocol, replay, crash semantics, size limits → B2/B3; §7 audit/safety → B3/B5/B6.
