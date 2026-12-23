# Plan C — Dashboard Server (Django) and Frontend (React)

> **For agentic workers:** use subagent-driven-development (recommended) or executing-plans. Steps use `- [ ]` checkboxes. These tasks live in two **separate git repositories** (nested in the AutoResolver checkout): `The-Last-Math-Competition-AutoResolver-Dashboard-Server` (C1–C4) and `…-Dashboard-Server-Frontend` (C5–C8). Commit in the repository you changed. Requires Plan B (Redis control channel) for end-to-end use; C1–C4 are testable with `fakeredis` and a fake control server.

**Goal:** authenticated browser access (single access key → session token) to monitor and operate the resolver through the resolver's Redis control channel (no resolver HTTP server).

**Architecture:** Django adds (1) key-based login that issues opaque session tokens (only SHA-256 hashes stored in SQLite), rate limiting and an audit log, (2) a whitelisted `/api/v1/*` facade that turns each browser request into a signed Redis Streams RPC (`ControlClient`, design §10) and verifies the signed reply, and (3) CORS for the configured frontend origins. The React app stores the session token in `localStorage`, shows a key prompt when there is no valid token, and renders monitoring/config/rework pages.

**Tech Stack:** Django ≥5.2 (existing), `django-cors-headers`, `redis-py` (already present), SQLite; React 19, TypeScript, Vite, Vitest + Testing Library (existing).

**Spec:** `docs/design/2026-12-23-dashboard-control-and-pr-rework-design.md` (§2, §4)

## Global Constraints
- Plaintext key is never stored or logged; only a scrypt hash in `SK/sk.json` (`access_key_hash`).
- Session token: 32 random bytes (urlsafe), stored as SHA-256; TTL 30 days sliding; `POST /api/auth/logout` revokes.
- Login rate limit: 5 failed attempts / minute / IP, then HTTP 429 with `Retry-After`.
- Every endpoint except `/healthz` and `POST /api/auth/login` requires `Authorization: Bearer <session token>`.
- CORS allows only `cors_allowed_origins` from `SK/sk.json` / env `DJANGO_CORS_ALLOWED_ORIGINS`; never `*`.
- The facade accepts only allow-listed method+path routes mapped to a fixed action name; the browser's `Authorization` header is never sent to Redis; the signed `actor` is `session-<id>`; responses never contain tracebacks.
- Control channel: `SK/sk.json` keys `redis_url` (existing; recommended a dedicated ACL user limited to `tlmc:ctl:*`) and `control_hmac_key` (64 hex chars, same value as the resolver; env `TLMC_CONTROL_HMAC_KEY`). The Dashboard needs no `pg_url` and no access to `config.json`.
- Admin endpoint stays disabled (existing commit "disable dashboard admin endpoint").
- Existing commands: backend tests `.venv/bin/python manage.py test`; frontend `npm test`, `npm run build`.

## File Structure
**Server** (`dashboard/`): `auth.py` (hashing, tokens, rate limit), `models.py` (`Session`, `LoginAttempt`, `AuditLog`), `middleware.py` (`TokenAuthMiddleware`), `views_auth.py`, `control_client.py` (RPC client), `facade.py` (route table → actions), `management/commands/set_access_key.py`, `urls.py`, `tests/…`; `config/secrets.py`, `config/settings.py`, `requirements.txt`, `SK/sk.json.example`.
**Frontend** (`src/`): `api/client.ts`, `auth/AuthGate.tsx`, `auth/token.ts`, `App.tsx` (shell + hash routing), `pages/{Overview,Problems,ProblemDetail,Tasks,TaskDetail,PullRequests,Config,Rework}.tsx`, `components/{DataTable,StatusBadge,Pager}.tsx`, `types.ts`, tests beside files.

---

### Task C1: Secrets/settings and key hashing

**Files:** Modify `config/secrets.py`, `config/settings.py`, `requirements.txt`, `SK/sk.json.example`; Create `dashboard/auth.py`; Test `dashboard/tests/test_auth_core.py` (convert `dashboard/tests.py` into a package `dashboard/tests/__init__.py` + move existing tests to `test_basic.py` first, keeping them green)

**Produces:** `auth.hash_key(key: str, *, salt: bytes | None = None) -> str` (format `scrypt$16384$8$1$<salt_hex>$<hash_hex>`), `auth.verify_key(key: str, stored: str) -> bool` (constant time, `False` on malformed), `auth.new_token() -> str`, `auth.token_digest(token: str) -> str`; `resolve_control_key(sk) -> bytes` (64-hex validated; `b""` when missing/placeholder), `resolve_cors_origins(sk) -> list[str]`, `resolve_access_key_hash(sk) -> str`; settings `TLMC_REDIS_URL` (existing), `CONTROL_HMAC_KEY`, `ACCESS_KEY_HASH`, `CORS_ALLOWED_ORIGINS`, `SESSION_TTL_DAYS = 30`.

- [ ] **Step 1: failing tests**
```python
from django.test import SimpleTestCase
from dashboard import auth

class KeyHashTests(SimpleTestCase):
    def test_roundtrip_and_wrong_key(self):
        h = auth.hash_key("correct horse")
        self.assertTrue(h.startswith("scrypt$"))
        self.assertTrue(auth.verify_key("correct horse", h))
        self.assertFalse(auth.verify_key("wrong", h))

    def test_malformed_hash_is_false(self):
        for bad in ("", "x", "scrypt$1$2", "md5$a$b$c$d$e"):
            self.assertFalse(auth.verify_key("k", bad))

    def test_tokens_are_unique_and_digested(self):
        a, b = auth.new_token(), auth.new_token()
        self.assertNotEqual(a, b)
        self.assertEqual(len(auth.token_digest(a)), 64)
```
  plus `SecretsResolutionTests` cases: placeholder (`CHANGE_ME…`) `access_key_hash` → `""`; `control_hmac_key` malformed (not 64 hex) → `b""`; CORS list from env string `"https://a.example, https://b.example"`.
- [ ] **Step 2:** `.venv/bin/python manage.py test dashboard.tests.test_auth_core` → FAIL.
- [ ] **Step 3: implement**
```python
# dashboard/auth.py
import hashlib, hmac, secrets
N, R, P = 16384, 8, 1

def hash_key(key: str, *, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.scrypt(key.encode(), salt=salt, n=N, r=R, p=P, dklen=32)
    return f"scrypt${N}${R}${P}${salt.hex()}${dk.hex()}"

def verify_key(key: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_hex, hash_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        dk = hashlib.scrypt(key.encode(), salt=bytes.fromhex(salt_hex), n=int(n), r=int(r), p=int(p), dklen=len(hash_hex) // 2)
        return hmac.compare_digest(dk.hex(), hash_hex)
    except (ValueError, TypeError):
        return False

def new_token() -> str: return secrets.token_urlsafe(32)
def token_digest(token: str) -> str: return hashlib.sha256(token.encode()).hexdigest()
```
  Add the resolvers in `secrets.py` (env override first, placeholders ignored via `is_placeholder`), wire into `settings.py` (`INSTALLED_APPS += ["corsheaders"]`, `MIDDLEWARE` gets `corsheaders.middleware.CorsMiddleware` first and, after C3, `dashboard.middleware.TokenAuthMiddleware`; `CORS_ALLOWED_ORIGINS = resolve_cors_origins(SK)`, keep the default allowed headers). Add `django-cors-headers>=4.4,<5` to `requirements.txt` and `fakeredis>=2.23` to a new `requirements-dev.txt`; add `"access_key_hash"`, `"control_hmac_key"`, `"cors_allowed_origins": []` to `SK/sk.json.example`.
- [ ] **Step 4:** tests PASS (all old tests still pass).
- [ ] **Step 5:** commit `feat(auth): key hashing and settings`.

---

### Task C2: Sessions, login/logout, rate limit, audit

**Files:** Modify `dashboard/models.py`, `dashboard/urls.py`, `config/urls.py`; Create `dashboard/views_auth.py`, `dashboard/middleware.py`, `dashboard/migrations/0001_initial.py` (via `makemigrations`); Test `dashboard/tests/test_login.py`

**Models:**
```python
class Session(models.Model):
    token_digest = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    ip = models.GenericIPAddressField(null=True)
    revoked = models.BooleanField(default=False)

class LoginAttempt(models.Model):
    ip = models.GenericIPAddressField(db_index=True)
    ts = models.DateTimeField(auto_now_add=True, db_index=True)
    ok = models.BooleanField()

class AuditLog(models.Model):
    ts = models.DateTimeField(auto_now_add=True, db_index=True)
    session = models.ForeignKey(Session, null=True, on_delete=models.SET_NULL)
    method = models.CharField(max_length=8); path = models.CharField(max_length=200)
    status = models.IntegerField(); detail = models.JSONField(default=dict)
```
**Produces:** `POST /api/auth/login {key}` → `200 {"token": str, "expires_at": iso}` | `401 {"error":"invalid_key"}` | `429 {"error":"rate_limited"}` + `Retry-After`; `POST /api/auth/logout` → `204`; `GET /api/auth/me` → `{"ok": true, "expires_at": iso}`; middleware sets `request.dashboard_session` for `/api/` paths other than login (401 `{"error":"unauthorized"}` otherwise) and slides `expires_at` forward (`now + 30d`) at most once per hour.

- [ ] **Step 1: failing tests** (`TestCase` with `override_settings(ACCESS_KEY_HASH=hash_key("k1"))`):
  - login with right key returns a token; `GET /api/auth/me` with `Authorization: Bearer <token>` → 200; without → 401; wrong token → 401.
  - wrong key → 401 and a `LoginAttempt(ok=False)`; 5 failures from the same `REMOTE_ADDR` within a minute → the 6th attempt (even with the right key) → 429 with `Retry-After`.
  - logout revokes: subsequent `/me` → 401.
  - expired session (`expires_at` in the past) → 401; a session seen >1h ago gets `expires_at` extended.
  - when `ACCESS_KEY_HASH == ""` login always returns `503 {"error":"not_configured"}`.
  - `/healthz` stays open; the DB never contains the plaintext token (assert `token not in` any stored field).
- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3: implement** `views_auth.login`: parse JSON (invalid → 400), compute failures `LoginAttempt.objects.filter(ip=ip, ok=False, ts__gte=now-60s).count()`; `>= 5` → 429; verify with `auth.verify_key`; record attempt; on success create `Session(token_digest=token_digest(tok), last_seen_at=now, expires_at=now+30d, ip=ip)` and return the raw token once. Client IP: `REMOTE_ADDR` (document that Apache must set it correctly; trust `X-Forwarded-For` only when `TRUST_PROXY_HEADERS=1`). Middleware:
```python
class TokenAuthMiddleware:
    OPEN = {"/healthz", "/api/auth/login"}
    def __init__(self, get_response): self.get_response = get_response
    def __call__(self, request):
        p = request.path
        if p.startswith("/api/") and p not in self.OPEN and request.method != "OPTIONS":
            sess = self._session(request)
            if sess is None:
                return JsonResponse({"error": "unauthorized"}, status=401)
            request.dashboard_session = sess
        return self.get_response(request)
```
  `_session` hashes the bearer token, looks up `Session(revoked=False, expires_at__gt=now)`, slides expiry. All `/api/` views are `csrf_exempt` (no cookies are used for auth, so CSRF does not apply) — implement via a decorator on the views, not by removing `CsrfViewMiddleware`.
- [ ] **Step 4:** tests PASS; `manage.py check` clean; `makemigrations --check` clean.
- [ ] **Step 5:** commit `feat(auth): login, sessions, rate limit`.

---

### Task C3: Access-key management command

**Files:** Create `dashboard/management/__init__.py`, `management/commands/__init__.py`, `management/commands/set_access_key.py`; Test `dashboard/tests/test_set_access_key.py`

**Behaviour:** `manage.py set_access_key [--key KEY] [--sk-file PATH]`: without `--key` generates `secrets.token_urlsafe(24)`; writes `access_key_hash` into the SK file atomically (temp + `os.replace`, preserve other keys, keep mode `0640` if the file existed); prints the plaintext **once** to stdout; revokes all sessions (`Session.objects.update(revoked=True)`). Also serves as the rotation command.

- [ ] **Step 1: failing test:** run `call_command("set_access_key", key="abc123456789", sk_file=tmp)` with a temp JSON containing `{"Django_Secret_Key": "x"}`; assert the file keeps `Django_Secret_Key`, `verify_key("abc123456789", data["access_key_hash"])` is true, existing `Session` rows are `revoked=True`, and the plaintext is in the captured stdout but not in the file.
- [ ] **Step 2–4:** implement and run → PASS. Reject keys shorter than 12 chars with `CommandError`.
- [ ] **Step 5:** commit `feat(auth): set_access_key command (also used for rotation)`.

---

### Task C4: Redis RPC client and `/api/v1` facade

**Files:** Create `dashboard/control_client.py`, `dashboard/facade.py`, `dashboard/tests/fixtures/control_vectors.json` (copy of the resolver's `tests/fixtures/control_vectors.json`); Modify `dashboard/urls.py`; Test `dashboard/tests/test_control_client.py`, `dashboard/tests/test_facade.py`

**Produces (`control_client.py`, ~80 lines, no dependency on the `tlmc` package):** `canonical_json`, `sign_request`, `verify_reply` exactly as in design §10 / Plan B2, and
```python
class ControlCallError(Exception):
    def __init__(self, status: int, code: str, detail: str): ...
class ControlClient:
    def __init__(self, redis_client, key: bytes, *, clock=time.time): ...
    def call(self, action: str, body: dict | None = None, *, actor: str, timeout_s: float = 10) -> dict: ...
```
`call`: build fields (`v="1"`, `id=uuid4`, `ts=int(clock()*1000)`, `nonce=token_hex(16)`, `body=canonical_json(body or {})`), `XADD tlmc:ctl:req ... MAXLEN ~ 10000`, `BLPOP tlmc:ctl:rep:<id> timeout`; `None` → `ControlCallError(504, "timeout", ...)`; verify the reply signature (failure → `ControlCallError(502, "bad_reply_signature", ...)`); `status != 200` → `ControlCallError(status, error.code, error.detail)`; return `data`. Redis connection errors → `ControlCallError(503, "redis_unavailable", ...)`.

**Route table (`facade.py`)** — browser route → action (reads timeout 10 s, writes 30 s; query-string params become the body, path ids are validated by regex and put in the body):

| Method + path | Action |
|---|---|
| `GET status`, `GET quota`, `GET events` | `status`, `quota`, `events.list` |
| `GET problems` / `GET problems/<11 digits>` | `problems.list` / `problems.get` |
| `GET tasks` / `GET tasks/<uuid>` | `tasks.list` / `tasks.get` |
| `GET prs` / `GET prs/<int>` | `prs.list` / `prs.get` |
| `GET config`, `GET config/schema`, `GET config/revisions` | `config.get`, `config.schema`, `config.revisions` |
| `GET rework/settings` | `rework.settings` |
| `PUT config` | `config.patch` |
| `POST pause` | `pause.set` |
| `POST problems/<11 digits>/reset` | `problems.reset` |
| `POST problems/<11 digits>/rework/unlock` | `rework.unlock` |
| `PUT problems/<11 digits>/rework/limit` | `rework.set_limit` |
| `POST submissions/<uuid>/approve` | `submissions.approve` |

Responses: `200` with the action `data` returned directly (not wrapped); errors `{ "error": code, "detail": detail }` with the action's status; unknown route → 404 `{"error":"not_found"}`; wrong method → 405. Writes create an `AuditLog` row (`detail` = body keys only for `config.patch`, full body otherwise, `reason` kept) with the HTTP status returned. The facade builds the Redis client once from `settings.TLMC_REDIS_URL` (`socket_timeout` greater than the longest RPC timeout) and returns `503 {"error":"control_not_configured"}` when `CONTROL_HMAC_KEY` or the Redis URL is empty.

- [ ] **Step 1: failing tests**
  - `control_client`: the shared vectors from `fixtures/control_vectors.json` produce signatures identical to the stored values; with `fakeredis` and a tiny fake server thread (reads one entry, replies via `RPUSH` with a correctly signed reply) `call("status", actor="session-1")` returns the data; a reply signed with another key → `ControlCallError(502, "bad_reply_signature")`; no server → `504 timeout` (use `timeout_s=0.2`); a `status 409` reply → `ControlCallError(409, "illegal_state", ...)`; the XADD'd entry contains the actor and a 32-hex nonce, and two calls never reuse a nonce or id.
  - `facade` (Django `TestCase`, authenticated session, `ControlClient` patched with a recording fake): an allowed GET maps to the right action with query params in the body and the path id validated; `GET /api/v1/problems/abc` → 404 and nothing sent; `DELETE /api/v1/problems/00000000001` → 405; a write creates `AuditLog`; `ControlCallError(504, ...)` → HTTP 504 `{"error":"timeout"}`; body > 1 MiB → 413; non-JSON write body → 400; unauthenticated → 401 (middleware); the browser `Authorization` value never appears in any recorded call.
- [ ] **Step 2:** run `.venv/bin/python manage.py test dashboard.tests.test_control_client dashboard.tests.test_facade` → FAIL.
- [ ] **Step 3: implement** per the table above; `urls.py`: `path("api/v1/<path:path>", facade.handle)` plus the three auth routes from C2.
- [ ] **Step 4:** tests PASS; run the full suite `manage.py test`.
- [ ] **Step 5:** commit `feat(api): Redis RPC client and authenticated facade`; update `README.md` (new `SK/sk.json` keys, `set_access_key`, CORS, Redis ACL user, Apache must forward `/api/` and set the real client IP) and `deploy/apache/*.example` / `compose*.yaml` environment (`DJANGO_CORS_ALLOWED_ORIGINS`, `TLMC_REDIS_URL`, `TLMC_CONTROL_HMAC_KEY` via the mounted secrets file).

---

### Task C5: Frontend API client and auth gate

**Repo:** Frontend. **Files:** Create `src/auth/token.ts`, `src/api/client.ts`, `src/auth/AuthGate.tsx`, `src/types.ts`; Modify `src/main.tsx`, `src/App.tsx` (keep the existing landing content as the Overview card section for now); Test `src/auth/AuthGate.test.tsx`, `src/api/client.test.ts`

**Produces:**
```ts
// token.ts
export const TOKEN_KEY = "tlmc.session";
export const getToken = (): string | null => localStorage.getItem(TOKEN_KEY);
export const setToken = (t: string) => localStorage.setItem(TOKEN_KEY, t);
export const clearToken = () => localStorage.removeItem(TOKEN_KEY);

// client.ts
export class ApiError extends Error { constructor(public status: number, public code: string) { super(code); } }
export const API_BASE: string = import.meta.env.VITE_API_BASE ?? "";
export async function login(key: string): Promise<void>;          // POST /api/auth/login → setToken
export async function logout(): Promise<void>;                    // POST /api/auth/logout → clearToken
export async function api<T>(method: "GET"|"POST"|"PUT", path: string, body?: unknown): Promise<T>; // /api/v1/<path>, Bearer token; on 401 → clearToken + dispatch window event "tlmc:unauthorized"
```
`AuthGate` renders children only when a token exists **and** `GET /api/auth/me` succeeds; otherwise a key form (`<input type="password" aria-label="Access key">`, submit button "Unlock"); shows "Invalid key", "Too many attempts, retry later" (429) or "Server not configured" (503) messages; listens for `tlmc:unauthorized` to return to the form.

- [ ] **Step 1: failing tests** (Vitest + Testing Library, `fetch` stubbed with `vi.stubGlobal`):
  - no token → form visible, children hidden; correct key (fetch returns `{token:"t1"}`) → token saved in `localStorage` and children shown; wrong key (401) → "Invalid key" and no token saved; 429 message.
  - stored token + `/me` 200 → children shown without prompting; stored token + `/me` 401 → token cleared and form shown.
  - `api("GET","status")` sends `Authorization: Bearer t1` to `${API_BASE}/api/v1/status`; a 401 clears the token and fires `tlmc:unauthorized`; non-2xx throws `ApiError(status, body.error)`.
- [ ] **Step 2:** `npm test` → FAIL.
- [ ] **Step 3: implement** per the interfaces above; `.env.example` documents `VITE_API_BASE=https://dashboard-api.example.com`; `vite.config.ts` dev proxy already forwards `/api`.
- [ ] **Step 4:** `npm test && npm run build` PASS.
- [ ] **Step 5:** commit `feat(frontend): access-key gate and API client`.

---

### Task C6: Monitoring pages (Overview, Problems, Tasks, Pull Requests)

**Files:** Create `src/components/{DataTable,StatusBadge,Pager}.tsx`, `src/pages/{Overview,Problems,ProblemDetail,Tasks,TaskDetail,PullRequests}.tsx`, `src/useApi.ts`; Modify `src/App.tsx` (shell with nav + `window.location.hash` routing: `#/`, `#/problems`, `#/problems/<id>`, `#/tasks`, `#/tasks/<id>`, `#/prs`, `#/config`, `#/rework`, "Log out" button); Test one `*.test.tsx` per page

**Produces:** `useApi<T>(path: string, deps: unknown[] = [], pollMs?: number): { data: T | null; error: ApiError | null; loading: boolean; reload(): void }` (polling pauses when `document.hidden`); `DataTable<T>({columns, rows, empty})`; `Pager({offset, limit, total, onChange})`.

Page contents:
- **Overview:** pause level, problem/task counts, active tasks (auto-refresh 10 s), quota per role, backend health from `/healthz`.
- **Problems:** filters (local status, upstream status, min triage, text), table with triage score; row → **ProblemDetail**: statement (rendered as `<pre>`), triage notes JSON, tasks, submissions/PR links, rejections, effective rework limit and the actions *Reset*, *Unlock rework*, *Set limit* (confirm dialog).
- **Tasks:** state filter; **TaskDetail**: rounds with `review_verdict`, `check_result`, recent events, *Approve submission* button when `READY_TO_SUBMIT`.
- **Pull Requests:** state filter; shows `pr_state`, `attempt_no`, link, comments count, rejection category/summary; expandable raw comments.

- [ ] **Step 1: failing tests** (`fetch` stubbed per route): each page renders rows from fixture JSON; filters change the query string (`?local_status=submitted`); loading/empty/error states (`role="alert"` on error); ProblemDetail *Reset* calls `POST problems/<id>/reset` only after confirming; Approve button only visible for `READY_TO_SUBMIT`.
- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3:** implement components and pages (plain CSS added to `src/styles.css`; no new runtime dependencies).
- [ ] **Step 4:** `npm test && npm run build` PASS.
- [ ] **Step 5:** commit `feat(frontend): monitoring pages`.

---

### Task C7: Config and Rework pages

**Files:** Create `src/pages/Config.tsx`, `src/pages/Rework.tsx`; Test `src/pages/Config.test.tsx`, `src/pages/Rework.test.tsx`

- **Config:** loads `config`, `config/schema`; renders editable keys as typed inputs (number/boolean/enum from `settings_schema`, dotted paths from `editable` prefixes); *Save* sends `PUT config {patch}` with only changed keys; shows server validation errors (`error: invalid`, `detail`); protected keys are shown read-only with an "Edit…" action that requires typing a reason and ticking a confirmation, sending `{confirm:true, reason}`; revision list (`config/revisions`) with actor/time/diff.
- **Rework:** shows `rework/settings`, editable fields (`enabled`, `mode`, `detect`, `resubmit_strategy`, `max_submissions_per_problem`, `poll_minutes`) saved through the same `PUT config`; table of rejections by status (from `/prs?state=` data) with *Unlock* for `exhausted` ones and per-problem limit editing.

- [ ] **Step 1: failing tests:** changing `max_parallel` to 6 and saving sends exactly `{"patch":{"max_parallel":6}}`; a 400 `{"error":"invalid","detail":"max_parallel: …"}` is displayed and the form keeps the edited value; protected key requires reason (Save disabled until provided) and then sends `confirm:true`; Rework page *Unlock* posts to `problems/<id>/rework/unlock`; strategy/detect `<select>`s list exactly the enum values.
- [ ] **Step 2–4:** implement; `npm test && npm run build` PASS.
- [ ] **Step 5:** commit `feat(frontend): config and rework settings pages`.

---

### Task C8: Deployment, docs, end-to-end check

**Files:** Modify frontend `README.md`, `deploy/docker/nginx.conf` (SPA fallback; `Cache-Control: no-store` for `index.html`), `Dockerfile` (build arg `VITE_API_BASE`), `deploy/apache/*.example`; server `README.md`

- [ ] **Step 1:** document: generating `control_hmac_key` (identical in both `SK/sk.json` files; Redis ACL user for the Dashboard), `manage.py set_access_key`, CORS origin list, `VITE_API_BASE`, that Redis must stay on a private network (the Dashboard's ACL user is limited to `tlmc:ctl:*`).
- [ ] **Step 2: manual end-to-end** (record the outputs in the PR description): start `tlmc run control` against a scratch DB (`tlmc demo` schema) and Redis, start Django with `DJANGO_DEBUG=1`, run `set_access_key`, open the frontend dev server, verify: key prompt on first visit → pages load → edit `max_parallel` (appears in `config/revisions` and `config.json`) → logout → prompt again → wrong key ×6 → 429.
- [ ] **Step 3:** `manage.py test`, `npm test`, `npm run build` all green; run `gitleaks detect` using each repo's `.gitleaks.toml` (no secrets committed).
- [ ] **Step 4:** commit `docs: deployment and operations for access key and control API` in each repo.

## Self-review against spec
- §4 key/session/rate-limit/rotation/CORS → C1–C3; Redis RPC facade + audit → C4; first-visit gate with localStorage → C5; monitoring (config, task state, problem triage, PR status) → C6–C7.
