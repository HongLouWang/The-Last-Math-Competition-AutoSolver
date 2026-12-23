# Plan 2 — Agents and Pipeline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Everything needed to take one claimed problem from `QUEUED` to `READY_TO_SUBMIT` (or `UNPROVABLE` / `FAILED_BUDGET` / paused): quota gate, ZCode and agy runners, Lean template, task workspace and agent instruction templates, deterministic checker, independent reviewer, and the worker state machine.

**Architecture:** Agents are driven through the `AgentRunner` protocol (`ZCodeRunner`, `AgyRunner`, `FakeAgentRunner`). The `Worker` is a loop over the persisted task state that delegates to stage handlers; every side effect is persisted through `tlmc.db.repo.transition` before moving on, so a killed worker can always be resumed from `tasks.state` / `tasks.resume_stage`. Submission is a pluggable dependency (wired in Plan 3); without it the worker stops at `READY_TO_SUBMIT`.

**Tech Stack:** Python 3.12, httpx, sqlite3 (read-only access to ZCode's DB), pydantic 2, pytest, fakeredis.

**Spec:** `docs/superpowers/specs/2026-12-22-tlmc-autoresolver-design.md` (§5, §6.3–§6.6, §6.8, §7, §14)

## Global Constraints

- Prover: `zcode -p … --mode yolo --json`, model `GLM-5.4`, highest reasoning level (`prover.reasoning_level`, verified per run from ZCode's DB).
- Reviewer: `agy -p … --model gemini-4-carbon-high --output-format json --json-schema templates/review.schema.json --dangerously-skip-permissions`, new conversation each round, sandbox contains no ZCode memory/transcripts/`result.json`/`tlmc ctx` access.
- Quota gate per provider: weekly remaining ≥ `quota.weekly_min` (0.05) and 5-hour remaining ≥ `quota.five_hour_min` (0.10). Never call `POST /api/v1/coding-plan/reset/status`.
- ZCode quota codes `1308`/`1310` → `PAUSED_QUOTA`; `1302`/`1313` → adaptive concurrency back-off. Reset times in ZCode messages are UTC+8.
- Allowed axioms: `propext`, `Classical.choice`, `Quot.sound`. Forbidden tokens: `sorry`, `admit`, `native_decide`, `axiom`, `unsafe`, `implemented_by`, `extern`, `opaque`.
- `review.max_rounds` default 30; `prover.timeout_hours` 48; `reviewer.timeout_hours` 6.
- Review modes: `layered_with_prior` (default), `layered_fresh`, `gemini_only`.
- All agent-facing templates and prompts are English.

---

## File Structure

| File | Responsibility |
|---|---|
| `src/tlmc/quota/base.py` | `QuotaReading`, `QuotaStatus`, `evaluate`, `QuotaProbeError` |
| `src/tlmc/quota/glm.py` | z.ai quota API parsing/probe, ZCode log scanning, reset-time parsing |
| `src/tlmc/quota/gemini.py` | `agy usage --json` parsing/probe |
| `src/tlmc/quota/gate.py` | Cached gate + `quota_snapshots` persistence |
| `src/tlmc/agents/base.py` | `AgentRequest`, `AgentResult`, `FailureKind`, `AgentRunner` |
| `src/tlmc/agents/fake.py` | Scripted runner for tests |
| `src/tlmc/agents/zcode.py` | ZCode CLI runner, session discovery, failure classification, model verification |
| `src/tlmc/agents/agy.py` | agy CLI runner and result parsing |
| `src/tlmc/lean_template.py` | Shared Mathlib template and per-task project instantiation |
| `templates/AGENTS.task.md`, `templates/AGENTS.review.md`, `templates/review.schema.json`, `templates/report.tex`, `templates/submission_README.md` | Agent instructions and submission skeleton |
| `src/tlmc/workspace.py` | Task workspace, review sandbox, `result.json` contract |
| `src/tlmc/checker.py` | Deterministic checks |
| `src/tlmc/prompts.py` | Prover and reviewer prompts |
| `src/tlmc/reviewer.py` | `ReviewVerdict` parsing |
| `src/tlmc/worker.py` | Task state machine |
| `src/tlmc/wiring.py` | Builds real `WorkerDeps` from `AppContext` |
| `src/tlmc/cli.py` (modify) | `quota`, `worker`, `task show`, `task start` |

---

### Task 1: Quota parsing, probes and gate

**Files:**
- Create: `src/tlmc/quota/__init__.py`, `src/tlmc/quota/base.py`, `src/tlmc/quota/glm.py`, `src/tlmc/quota/gemini.py`, `src/tlmc/quota/gate.py`, `tests/test_quota.py`, `tests/fixtures/zcode_log/zcode-2026-12-17.jsonl`

**Interfaces:**
- Consumes: `RedisState.cache_get/cache_set`, `QuotaSnapshot`, `session_scope`, `run_cmd`, `Settings`.
- Produces:
  - `QuotaReading(provider: str, window: Literal["5h","weekly"], remaining: float, reset_at: datetime | None)` (frozen dataclass)
  - `QuotaStatus(provider: str, ok: bool, readings: list[QuotaReading], reason: str | None, resume_after: datetime | None)`
  - `evaluate(provider: str, readings: list[QuotaReading], weekly_min: float, five_hour_min: float) -> QuotaStatus`
  - `class QuotaProbeError(Exception)`
  - `glm.QUOTA_CODES = {"1308","1310","1005","2056","20097"}`, `glm.RATE_CODES = {"1302","1313"}`
  - `glm.parse_glm_quota(payload: dict) -> list[QuotaReading]`, `glm.parse_reset_time(message: str) -> datetime | None`, `glm.scan_zcode_failures(log_dir: Path, since: datetime, session_id: str | None = None) -> list[dict]`, `glm.latest_quota_block(log_dir: Path, now: datetime) -> datetime | None`, `glm.GlmQuotaProbe(token: str, auth_header: str, base_url: str, log_dir: Path, client: httpx.Client | None = None)`
  - `gemini.parse_agy_usage(payload: dict, group: str = "Gemini Models") -> list[QuotaReading]`, `gemini.GeminiQuotaProbe(runner: Runner = run_cmd)`
  - `gate.QuotaGate(probes: dict[str, QuotaProbe], settings_fn: Callable[[], Settings], redis_state: RedisState, engine: Engine | None)` with `check(provider: str) -> QuotaStatus` and `invalidate(provider: str) -> None`

- [ ] **Step 1: Create the ZCode log fixture**

Write `tests/fixtures/zcode_log/zcode-2026-12-17.jsonl` with these three lines (trimmed from a
real log; one failure for another session, one quota failure, one unrelated event):

```json
{"timestamp":"2026-12-17T20:00:00.000Z","level":"info","event":"turn.completed","sessionId":"sess_a","status":"completed"}
{"timestamp":"2026-12-17T21:01:47.596Z","level":"error","event":"turn.failed","sessionId":"sess_b8b384a7","status":"failed","error":{"name":"Error","message":"Turn execution failed","cause":{"name":"AiSdkModelAdapterError","message":"[1310][Weekly/Monthly Limit Exhausted. Your limit will reset at 2026-12-18 19:31:20][202612180501479471d4e65f174ba5]","code":"model_rate_limited","context":{"modelId":"GLM-5.4","providerCode":"1310"}}}}
{"timestamp":"2026-12-17T22:00:00.000Z","level":"error","event":"turn.failed","sessionId":"sess_other","status":"failed","error":{"name":"Error","message":"Turn execution failed","cause":{"name":"Error","message":"socket hang up","context":{}}}}
```

- [ ] **Step 2: Write the failing test**

```python
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import fakeredis

from tlmc.config import load_settings, repo_root
from tlmc.proc import CmdResult
from tlmc.quota.base import QuotaReading, evaluate
from tlmc.quota.gate import QuotaGate
from tlmc.quota.gemini import GeminiQuotaProbe, parse_agy_usage
from tlmc.quota.glm import latest_quota_block, parse_glm_quota, parse_reset_time, scan_zcode_failures
from tlmc.redis_state import RedisState

FIX = Path(__file__).parent / "fixtures"

GLM_SAMPLE = {
    "code": 200, "success": True,
    "data": {"level": "max", "limits": [
        {"type": "TOKENS_LIMIT", "unit": 3, "number": 5, "percentage": 95, "nextResetTime": 1797903000000},
        {"type": "TOKENS_LIMIT", "unit": 6, "percentage": 40, "nextResetTime": 1798000000000},
        {"type": "TIME_LIMIT", "unit": 5, "percentage": 0, "nextResetTime": 1799000000000},
    ]},
}

AGY_SAMPLE = {"command": {"data": {"groups": [
    {"name": "Gemini Models", "buckets": [
        {"id": "gemini-weekly", "window": "weekly", "remaining_fraction": 0.17, "reset_time": "2026-12-24T09:47:01Z"},
        {"id": "gemini-5h", "window": "5h", "remaining_fraction": 0.91, "reset_time": "2026-12-22T04:47:01Z"}]},
    {"name": "Claude and GPT models", "buckets": []}]}}}


def test_parse_glm_quota_windows():
    r = {x.window: x for x in parse_glm_quota(GLM_SAMPLE)}
    assert abs(r["5h"].remaining - 0.05) < 1e-9 and abs(r["weekly"].remaining - 0.60) < 1e-9
    assert r["5h"].reset_at == datetime.fromtimestamp(1797903000, UTC)


def test_glm_fixture_from_spike_parses_if_present():
    p = FIX / "glm_quota.json"
    if p.exists():
        assert {x.window for x in parse_glm_quota(json.loads(p.read_text()))} == {"5h", "weekly"}


def test_evaluate_thresholds():
    rs = parse_glm_quota(GLM_SAMPLE)
    st = evaluate("glm", rs, 0.05, 0.10)
    assert not st.ok and "5h" in st.reason
    assert st.resume_after == datetime.fromtimestamp(1797903000, UTC)
    assert evaluate("glm", rs, 0.05, 0.04).ok
    assert not evaluate("glm", [], 0.05, 0.10).ok


def test_parse_reset_time_is_utc_plus_8():
    msg = "[1310][Weekly/Monthly Limit Exhausted. Your limit will reset at 2026-12-18 19:31:20][x]"
    assert parse_reset_time(msg) == datetime(2026, 12, 18, 11, 31, 20, tzinfo=UTC)
    assert parse_reset_time("nothing") is None


def test_scan_zcode_failures_and_block():
    since = datetime(2026, 12, 17, 0, 0, tzinfo=UTC)
    allf = scan_zcode_failures(FIX / "zcode_log", since)
    assert [e["sessionId"] for e in allf] == ["sess_b8b384a7", "sess_other"]
    assert len(scan_zcode_failures(FIX / "zcode_log", since, session_id="sess_other")) == 1
    now = datetime(2026, 12, 18, 0, 0, tzinfo=UTC)
    assert latest_quota_block(FIX / "zcode_log", now) == datetime(2026, 12, 18, 11, 31, 20, tzinfo=UTC)
    assert latest_quota_block(FIX / "zcode_log", now + timedelta(days=1)) is None


def test_parse_agy_usage_and_probe():
    r = {x.window: x for x in parse_agy_usage(AGY_SAMPLE)}
    assert r["weekly"].remaining == 0.17 and r["5h"].remaining == 0.91

    def fake_runner(args, **kw):
        assert args == ["agy", "usage", "--json"]
        now = datetime.now(UTC)
        return CmdResult(args, 0, json.dumps(AGY_SAMPLE), "", False, False, now, now)

    assert len(GeminiQuotaProbe(runner=fake_runner).probe()) == 2


class CountingProbe:
    provider = "gemini"

    def __init__(self):
        self.calls = 0

    def probe(self):
        self.calls += 1
        return [QuotaReading("gemini", "weekly", 0.03, None), QuotaReading("gemini", "5h", 0.5, None)]


def test_gate_caches_and_blocks():
    probe = CountingProbe()
    settings = load_settings(repo_root() / "config.json")
    gate = QuotaGate({"gemini": probe}, lambda: settings, RedisState(fakeredis.FakeRedis()), engine=None)
    st1 = gate.check("gemini")
    st2 = gate.check("gemini")
    assert not st1.ok and not st2.ok and probe.calls == 1
    gate.invalidate("gemini")
    gate.check("gemini")
    assert probe.calls == 2
```

- [ ] **Step 3: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_quota.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tlmc.quota'`.

- [ ] **Step 4: Implement `src/tlmc/quota/base.py`** (`src/tlmc/quota/__init__.py` empty)

```python
"""Quota readings and threshold evaluation (spec §7)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol


class QuotaProbeError(Exception):
    pass


@dataclass(frozen=True)
class QuotaReading:
    provider: str
    window: Literal["5h", "weekly"]
    remaining: float
    reset_at: datetime | None


@dataclass
class QuotaStatus:
    provider: str
    ok: bool
    readings: list[QuotaReading]
    reason: str | None
    resume_after: datetime | None


class QuotaProbe(Protocol):
    provider: str

    def probe(self) -> list[QuotaReading]: ...


def evaluate(provider: str, readings: list[QuotaReading], weekly_min: float, five_hour_min: float) -> QuotaStatus:
    windows = {r.window: r for r in readings}
    missing = {"5h", "weekly"} - set(windows)
    if missing:
        return QuotaStatus(provider, False, readings, f"missing windows: {sorted(missing)}", None)
    failing = [r for r in readings if r.remaining < (weekly_min if r.window == "weekly" else five_hour_min)]
    if not failing:
        return QuotaStatus(provider, True, readings, None, None)
    reason = ", ".join(f"{r.window} remaining {r.remaining:.1%}" for r in failing)
    resets = [r.reset_at for r in failing]
    resume = max(resets) if all(resets) else None
    return QuotaStatus(provider, False, readings, reason, resume)
```

- [ ] **Step 5: Implement `src/tlmc/quota/glm.py`**

```python
"""GLM Coding Plan quota: z.ai monitor API with ZCode-log fallback."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import httpx

from tlmc.quota.base import QuotaProbeError, QuotaReading

QUOTA_CODES = {"1308", "1310", "1005", "2056", "20097"}
RATE_CODES = {"1302", "1313"}
RESET_RE = re.compile(r"reset at (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")
CN_TZ = timezone(timedelta(hours=8))
QUOTA_PATH = "/api/monitor/usage/quota/limit"


def parse_glm_quota(payload: dict) -> list[QuotaReading]:
    if not payload.get("success"):
        raise QuotaProbeError(f"quota API error: {payload.get('msg')}")
    out: list[QuotaReading] = []
    for lim in payload["data"]["limits"]:
        if lim.get("type") not in ("TOKENS_LIMIT", "CREDIT_LIMIT"):  # spike S2: this account reports CREDIT_LIMIT
            continue
        if lim.get("unit") == 3:
            window = "5h"
        elif lim.get("unit") == 6:
            window = "weekly"
        else:
            continue
        reset = lim.get("nextResetTime")
        if lim.get("usage") and lim.get("remaining") is not None:  # exact fraction beats the rounded percentage
            remaining = max(0.0, min(1.0, lim["remaining"] / lim["usage"]))
        else:
            remaining = max(0.0, 100 - float(lim.get("percentage", 0))) / 100
        out.append(QuotaReading(
            "glm", window, remaining,
            datetime.fromtimestamp(reset / 1000, UTC) if reset else None,
        ))
    return out


def parse_reset_time(message: str) -> datetime | None:
    m = RESET_RE.search(message or "")
    if not m:
        return None
    return datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").replace(tzinfo=CN_TZ).astimezone(UTC)


def failure_code(event: dict) -> str | None:
    return (((event.get("error") or {}).get("cause") or {}).get("context") or {}).get("providerCode")


def failure_message(event: dict) -> str:
    err = event.get("error") or {}
    return (err.get("cause") or {}).get("message") or err.get("message") or ""


def scan_zcode_failures(log_dir: Path, since: datetime, session_id: str | None = None) -> list[dict]:
    out: list[dict] = []
    day = since.astimezone(UTC).date()
    today = datetime.now(UTC).date()
    days = [day + timedelta(days=i) for i in range((max(today, day) - day).days + 1)]
    for d in days:
        f = log_dir / f"zcode-{d.isoformat()}.jsonl"
        if not f.exists():
            continue
        with f.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if '"turn.failed"' not in line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                ts = datetime.fromisoformat(ev["timestamp"].replace("Z", "+00:00"))
                if ts >= since and (session_id is None or ev.get("sessionId") == session_id):
                    out.append(ev)
    return out


def latest_quota_block(log_dir: Path, now: datetime) -> datetime | None:
    resets = [
        r for ev in scan_zcode_failures(log_dir, now - timedelta(days=8))
        if failure_code(ev) in QUOTA_CODES and (r := parse_reset_time(failure_message(ev))) and r > now
    ]
    return max(resets) if resets else None


class GlmQuotaProbe:
    provider = "glm"

    def __init__(self, token: str, auth_header: str, base_url: str, log_dir: Path,
                 client: httpx.Client | None = None):
        self._token = token
        self._auth = token if auth_header == "raw" else f"Bearer {token}"
        self._url = base_url.rstrip("/") + QUOTA_PATH
        self._log_dir = log_dir
        self._client = client or httpx.Client(timeout=20)

    def probe(self) -> list[QuotaReading]:
        try:
            resp = self._client.get(self._url, headers={"Authorization": self._auth,
                                                        "Content-Type": "application/json"})
            resp.raise_for_status()
            return parse_glm_quota(resp.json())
        except (httpx.HTTPError, ValueError, KeyError, QuotaProbeError) as exc:
            blocked = latest_quota_block(self._log_dir, datetime.now(UTC))
            if blocked:
                return [QuotaReading("glm", "5h", 0.0, blocked), QuotaReading("glm", "weekly", 0.0, blocked)]
            raise QuotaProbeError(f"GLM quota unavailable: {type(exc).__name__}") from exc
```

- [ ] **Step 6: Implement `src/tlmc/quota/gemini.py`**

```python
"""Gemini quota via `agy usage --json`."""

from __future__ import annotations

import json
from datetime import datetime

from tlmc.proc import Runner, run_cmd
from tlmc.quota.base import QuotaProbeError, QuotaReading


def parse_agy_usage(payload: dict, group: str = "Gemini Models") -> list[QuotaReading]:
    groups = payload["command"]["data"]["groups"]
    g = next((x for x in groups if x.get("name") == group), None)
    if g is None:
        raise QuotaProbeError(f"usage group {group!r} not found")
    out = []
    for b in g.get("buckets", []):
        if b.get("window") not in ("5h", "weekly"):
            continue
        reset = b.get("reset_time")
        out.append(QuotaReading("gemini", b["window"], float(b["remaining_fraction"]),
                                datetime.fromisoformat(reset.replace("Z", "+00:00")) if reset else None))
    return out


class GeminiQuotaProbe:
    provider = "gemini"

    def __init__(self, runner: Runner = run_cmd):
        self._run = runner

    def probe(self) -> list[QuotaReading]:
        r = self._run(["agy", "usage", "--json"], timeout_s=90)
        if r.returncode != 0:
            raise QuotaProbeError(f"agy usage failed: {r.stderr.strip()[:300]}")
        try:
            return parse_agy_usage(json.loads(r.stdout))
        except (ValueError, KeyError) as exc:
            raise QuotaProbeError(f"cannot parse agy usage: {exc}") from exc
```

- [ ] **Step 7: Implement `src/tlmc/quota/gate.py`**

```python
"""Cached quota gate. Unknown quota (probe failure without a known block) is allowed and logged;
an actual exhaustion is then caught by the agent runner and turns into PAUSED_QUOTA."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime

from sqlalchemy import Engine

from tlmc.config import Settings
from tlmc.db.models import QuotaSnapshot
from tlmc.db.session import session_scope
from tlmc.quota.base import QuotaProbe, QuotaProbeError, QuotaReading, QuotaStatus, evaluate
from tlmc.redis_state import RedisState

log = logging.getLogger(__name__)


def _dump(rs: list[QuotaReading]) -> dict:
    return {"readings": [{"provider": r.provider, "window": r.window, "remaining": r.remaining,
                          "reset_at": r.reset_at.isoformat() if r.reset_at else None} for r in rs]}


def _load(d: dict) -> list[QuotaReading]:
    return [QuotaReading(x["provider"], x["window"], x["remaining"],
                         datetime.fromisoformat(x["reset_at"]) if x["reset_at"] else None) for x in d["readings"]]


class QuotaGate:
    def __init__(self, probes: dict[str, QuotaProbe], settings_fn: Callable[[], Settings],
                 redis_state: RedisState, engine: Engine | None):
        self._probes = probes
        self._settings_fn = settings_fn
        self._rs = redis_state
        self._engine = engine

    def invalidate(self, provider: str) -> None:
        self._rs.r.delete(f"tlmc:cache:quota:{provider}")

    def check(self, provider: str) -> QuotaStatus:
        cfg = self._settings_fn().quota
        cached = self._rs.cache_get(f"quota:{provider}")
        if cached is not None:
            readings = _load(cached)
        else:
            try:
                readings = self._probes[provider].probe()
            except QuotaProbeError as exc:
                log.warning("quota probe failed for %s: %s", provider, exc)
                return QuotaStatus(provider, True, [], f"unknown: {exc}", None)
            self._rs.cache_set(f"quota:{provider}", _dump(readings), cfg.cache_seconds)
            if self._engine is not None:
                with session_scope(self._engine) as s:
                    s.add_all(QuotaSnapshot(provider=r.provider, window=r.window,
                                            remaining_fraction=r.remaining, reset_at=r.reset_at) for r in readings)
        return evaluate(provider, readings, cfg.weekly_min, cfg.five_hour_min)
```

- [ ] **Step 8: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_quota.py -v`
Expected: 8 passed.

- [ ] **Step 9: Commit**

```bash
git add src/tlmc/quota tests/test_quota.py tests/fixtures/zcode_log
git commit -m "feat: add GLM and Gemini quota probes with cached gate"
```

---

### Task 2: Agent runner protocol, fake runner, ZCode runner

**Files:**
- Create: `src/tlmc/agents/__init__.py`, `src/tlmc/agents/base.py`, `src/tlmc/agents/fake.py`, `src/tlmc/agents/zcode.py`, `tests/test_agent_zcode.py`

**Interfaces:**
- Consumes: `run_cmd`, `CmdResult`, `ProverCfg`, `glm.scan_zcode_failures/failure_code/failure_message/parse_reset_time/QUOTA_CODES/RATE_CODES`.
- Produces:
  - `FailureKind(StrEnum)`: `quota`, `rate_limit`, `timeout`, `interrupted`, `crash`
  - `AgentRequest(role: str, prompt: str, cwd: Path, timeout_s: float, resume_session: str | None = None, cancel: threading.Event | None = None, log_dir: Path | None = None)`
  - `AgentResult(agent: str, command: list[str], exit_code: int, session_id: str | None, failure: FailureKind | None, failure_code: str | None, reset_at: datetime | None, output_text: str, started_at: datetime, ended_at: datetime, input_tokens: int | None = None, output_tokens: int | None = None)` with property `ok: bool`
  - `AgentRunner` protocol: attribute `name: str`, method `run(req: AgentRequest) -> AgentResult`
  - `FakeAgentRunner(name: str, steps: list[Callable[[AgentRequest], AgentResult]])` with `.requests: list[AgentRequest]`; helpers `ok_result(agent: str, session_id: str = "sess_fake", text: str = "") -> AgentResult`, `fail_result(agent: str, kind: FailureKind, code: str | None = None, reset_at: datetime | None = None) -> AgentResult`
  - `ZCodeRunner(cfg: ProverCfg, runner: Runner = run_cmd, db_path: Path = ZCODE_DB, log_dir: Path = ZCODE_LOG_DIR, reasoning_level: str | None = None)`; module functions `find_session_for_cwd(db: Path, cwd: Path, since: datetime) -> str | None`, `read_model_selection(db: Path, session_id: str) -> dict | None`, `sum_tokens(db: Path, session_id: str, since: datetime) -> tuple[int, int]`, `classify_zcode(res: CmdResult, failures: list[dict]) -> tuple[FailureKind | None, str | None, datetime | None]`

- [ ] **Step 1: Write the failing test**

```python
import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from tlmc.agents.base import AgentRequest, FailureKind
from tlmc.agents.zcode import ZCodeRunner, classify_zcode, find_session_for_cwd, read_model_selection, sum_tokens
from tlmc.config import ProverCfg
from tlmc.proc import CmdResult

NOW = datetime(2026, 12, 22, 2, 0, tzinfo=UTC)


def make_db(path: Path, cwd: str, level: str = "max") -> None:
    c = sqlite3.connect(path)
    c.execute("create table session (id text, directory text, time_created int, time_updated int)")
    c.execute("create table message (id text, session_id text, time_created int, data text)")
    c.execute("create table part (id text, message_id text, session_id text, time_created int, data text)")
    ms = int(NOW.timestamp() * 1000)
    c.execute("insert into session values ('sess_old', ?, ?, ?)", (cwd, ms - 10**7, ms - 10**7))
    c.execute("insert into session values ('sess_new', ?, ?, ?)", (cwd, ms + 1000, ms + 5000))
    sel = {"providerId": "account:zai-individual-coding-plan", "modelId": "GLM-5.4", "options": {"reasoningLevel": level}}
    c.execute("insert into message values ('m1', 'sess_new', ?, ?)", (ms + 1000, json.dumps({"role": "user", "modelSelection": sel})))
    c.execute("insert into part values ('p1', 'm2', 'sess_new', ?, ?)",
              (ms + 2000, json.dumps({"type": "step-finish", "tokens": {"input": 100, "output": 7}})))
    c.commit()
    c.close()


def cmd(rc=0, timed_out=False, interrupted=False):
    return CmdResult(["zcode"], rc, "{}", "", timed_out, interrupted, NOW, NOW + timedelta(seconds=5))


def test_session_discovery_model_and_tokens(tmp_path: Path):
    db = tmp_path / "db.sqlite"
    make_db(db, "/ws")
    assert find_session_for_cwd(db, Path("/ws"), NOW) == "sess_new"
    assert read_model_selection(db, "sess_new")["options"]["reasoningLevel"] == "max"
    assert sum_tokens(db, "sess_new", NOW) == (100, 7)


def test_classify_quota_rate_and_crash():
    quota = {"error": {"cause": {"message": "Your limit will reset at 2026-12-22 18:00:00", "context": {"providerCode": "1310"}}}}
    rate = {"error": {"cause": {"message": "slow down", "context": {"providerCode": "1313"}}}}
    other = {"error": {"cause": {"message": "socket hang up", "context": {}}}}
    assert classify_zcode(cmd(), [quota])[:2] == (FailureKind.quota, "1310")
    assert classify_zcode(cmd(), [quota])[2] == datetime(2026, 12, 22, 10, 0, tzinfo=UTC)
    assert classify_zcode(cmd(), [rate])[:2] == (FailureKind.rate_limit, "1313")
    assert classify_zcode(cmd(), [other])[0] == FailureKind.crash
    assert classify_zcode(cmd(rc=2), [])[:2] == (FailureKind.crash, "exit_2")
    assert classify_zcode(cmd(timed_out=True), [quota])[0] == FailureKind.timeout
    assert classify_zcode(cmd(interrupted=True), [])[0] == FailureKind.interrupted
    assert classify_zcode(cmd(), []) == (None, None, None)


def test_runner_builds_command_and_detects_model_mismatch(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    db = tmp_path / "db.sqlite"
    make_db(db, str(ws), level="high")
    seen = {}

    def fake_run(args, **kw):
        seen["args"], seen["env"] = args, kw["env"]
        return cmd()

    log_dir = tmp_path / "log"
    log_dir.mkdir()
    r = ZCodeRunner(ProverCfg(), runner=fake_run, db_path=db, log_dir=log_dir)
    res = r.run(AgentRequest("prover", "do it", ws, 60, resume_session="sess_new"))
    assert seen["args"][:4] == ["zcode", "-p", "do it", "--cwd"] and "--resume" in seen["args"]
    assert res.session_id == "sess_new"
    assert (res.failure, res.failure_code) == (FailureKind.crash, "model_mismatch")


def test_per_task_db_sets_env(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    seen = {}

    def fake_run(args, **kw):
        seen["env"] = kw["env"]
        return cmd()

    (tmp_path / "log").mkdir()
    r = ZCodeRunner(ProverCfg(session_db_per_task=True), runner=fake_run, db_path=tmp_path / "x.sqlite",
                    log_dir=tmp_path / "log")
    r.run(AgentRequest("prover", "p", ws, 60))
    assert seen["env"]["ZCODE_SESSION_DB_PATH"] == str(ws / ".tlmc" / "zcode-db.sqlite")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_agent_zcode.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tlmc.agents'`.

- [ ] **Step 3: Implement `src/tlmc/agents/base.py`** (`src/tlmc/agents/__init__.py` empty)

```python
"""Agent runner protocol shared by ZCode, agy and the fake runner."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Protocol


class FailureKind(StrEnum):
    quota = "quota"
    rate_limit = "rate_limit"
    timeout = "timeout"
    interrupted = "interrupted"
    crash = "crash"


@dataclass
class AgentRequest:
    role: str
    prompt: str
    cwd: Path
    timeout_s: float
    resume_session: str | None = None
    cancel: threading.Event | None = None
    log_dir: Path | None = None


@dataclass
class AgentResult:
    agent: str
    command: list[str]
    exit_code: int
    session_id: str | None
    failure: FailureKind | None
    failure_code: str | None
    reset_at: datetime | None
    output_text: str
    started_at: datetime
    ended_at: datetime
    input_tokens: int | None = None
    output_tokens: int | None = None

    @property
    def ok(self) -> bool:
        return self.failure is None


class AgentRunner(Protocol):
    name: str

    def run(self, req: AgentRequest) -> AgentResult: ...
```

- [ ] **Step 4: Implement `src/tlmc/agents/fake.py`**

```python
"""Scripted agent runner for tests."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from tlmc.agents.base import AgentRequest, AgentResult, FailureKind
from tlmc.db.session import utcnow


def ok_result(agent: str, session_id: str = "sess_fake", text: str = "") -> AgentResult:
    now = utcnow()
    return AgentResult(agent, [agent], 0, session_id, None, None, None, text, now, now)


def fail_result(agent: str, kind: FailureKind, code: str | None = None,
                reset_at: datetime | None = None) -> AgentResult:
    now = utcnow()
    return AgentResult(agent, [agent], 1, "sess_fake", kind, code, reset_at, "", now, now)


class FakeAgentRunner:
    def __init__(self, name: str, steps: list[Callable[[AgentRequest], AgentResult]]):
        self.name = name
        self._steps = list(steps)
        self.requests: list[AgentRequest] = []

    def run(self, req: AgentRequest) -> AgentResult:
        self.requests.append(req)
        if not self._steps:
            raise AssertionError(f"{self.name}: unexpected extra run for role {req.role}")
        return self._steps.pop(0)(req)
```

- [ ] **Step 5: Implement `src/tlmc/agents/zcode.py`**

```python
"""ZCode CLI runner (headless `zcode -p`)."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from tlmc.agents.base import AgentRequest, AgentResult, FailureKind
from tlmc.config import ProverCfg
from tlmc.proc import CmdResult, Runner, run_cmd
from tlmc.quota.glm import QUOTA_CODES, RATE_CODES, failure_code, failure_message, parse_reset_time, scan_zcode_failures

ZCODE_HOME = Path(os.environ.get("ZCODE_HOME", str(Path.home() / ".zcode")))
ZCODE_DB = ZCODE_HOME / "cli" / "db" / "db.sqlite"
ZCODE_LOG_DIR = ZCODE_HOME / "cli" / "log"


def _ro(db: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)


def _ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def find_session_for_cwd(db: Path, cwd: Path, since: datetime) -> str | None:
    if not db.exists():
        return None
    with _ro(db) as c:
        row = c.execute(
            "select id from session where directory = ? and time_updated >= ? order by time_updated desc limit 1",
            (str(cwd), _ms(since) - 60_000),
        ).fetchone()
    return row[0] if row else None


def read_model_selection(db: Path, session_id: str) -> dict | None:
    with _ro(db) as c:
        rows = c.execute("select data from message where session_id = ? order by time_created desc",
                         (session_id,)).fetchall()
    for (data,) in rows:
        m = json.loads(data)
        if m.get("role") == "user" and m.get("modelSelection"):
            return m["modelSelection"]
    return None


def sum_tokens(db: Path, session_id: str, since: datetime) -> tuple[int, int]:
    tin = tout = 0
    with _ro(db) as c:
        for (data,) in c.execute("select data from part where session_id = ? and time_created >= ?",
                                 (session_id, _ms(since))):
            p = json.loads(data)
            if p.get("type") == "step-finish":
                tok = p.get("tokens") or {}
                tin += int(tok.get("input") or 0)
                tout += int(tok.get("output") or 0)
    return tin, tout


def classify_zcode(res: CmdResult, failures: list[dict]) -> tuple[FailureKind | None, str | None, datetime | None]:
    if res.interrupted:
        return FailureKind.interrupted, None, None
    if res.timed_out:
        return FailureKind.timeout, None, None
    for ev in reversed(failures):
        code = failure_code(ev)
        if code in QUOTA_CODES:
            return FailureKind.quota, code, parse_reset_time(failure_message(ev))
        if code in RATE_CODES:
            return FailureKind.rate_limit, code, None
    if failures:
        return FailureKind.crash, failure_code(failures[-1]) or "turn_failed", None
    if res.returncode != 0:
        return FailureKind.crash, f"exit_{res.returncode}", None
    return None, None, None


class ZCodeRunner:
    name = "zcode"

    def __init__(self, cfg: ProverCfg, runner: Runner = run_cmd, db_path: Path = ZCODE_DB,
                 log_dir: Path = ZCODE_LOG_DIR, reasoning_level: str | None = None):
        self.cfg = cfg
        self._run = runner
        self._db = db_path
        self._log_dir = log_dir
        self._level = reasoning_level or cfg.reasoning_level

    def db_for(self, cwd: Path) -> Path:
        return cwd / ".tlmc" / "zcode-db.sqlite" if self.cfg.session_db_per_task else self._db

    def build_command(self, req: AgentRequest) -> list[str]:
        args = ["zcode", "-p", req.prompt, "--cwd", str(req.cwd), "--mode", "yolo", "--json"]
        if req.resume_session:
            args += ["--resume", req.resume_session]
        return args

    def run(self, req: AgentRequest) -> AgentResult:
        env = os.environ.copy()
        db = self.db_for(req.cwd)
        if self.cfg.session_db_per_task:
            db.parent.mkdir(parents=True, exist_ok=True)
            env["ZCODE_SESSION_DB_PATH"] = str(db)
        args = self.build_command(req)
        log_dir = req.log_dir or (req.cwd / ".tlmc" / "logs")
        log_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
        res = self._run(args, cwd=req.cwd, env=env, timeout_s=req.timeout_s, cancel=req.cancel,
                        stdout_path=log_dir / f"zcode-{req.role}-{stamp}.out",
                        stderr_path=log_dir / f"zcode-{req.role}-{stamp}.err")
        session = req.resume_session or find_session_for_cwd(db, req.cwd, res.started_at)
        failures = scan_zcode_failures(self._log_dir, res.started_at - timedelta(seconds=5), session) if session else []
        kind, code, reset = classify_zcode(res, failures)
        tin = tout = None
        if session and db.exists():
            sel = read_model_selection(db, session) or {}
            level = (sel.get("options") or {}).get("reasoningLevel")
            if kind is None and (sel.get("modelId") != self.cfg.model or level != self._level):
                kind, code = FailureKind.crash, "model_mismatch"
            tin, tout = sum_tokens(db, session, res.started_at)
        return AgentResult(self.name, args, res.returncode, session, kind, code, reset,
                           res.stdout, res.started_at, res.ended_at, tin, tout)
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_agent_zcode.py -v`
Expected: 4 passed.

- [ ] **Step 7: Commit**

```bash
git add src/tlmc/agents tests/test_agent_zcode.py
git commit -m "feat: add agent runner protocol, fake runner and ZCode runner"
```

---

### Task 3: agy runner

**Files:**
- Create: `src/tlmc/agents/agy.py`, `tests/test_agent_agy.py`

**Interfaces:**
- Consumes: `AgentRequest`, `AgentResult`, `FailureKind`, `ReviewerCfg`, `GeminiQuotaProbe`, `run_cmd`.
- Produces: `AgyRunner(cfg: ReviewerCfg, schema_path: Path, runner: Runner = run_cmd, quota_probe: GeminiQuotaProbe | None = None)`; `parse_print_result(stdout: str) -> dict | None`; `response_text(parsed: dict) -> str`; `transcript_path(conversation_id: str) -> Path | None`; constant `AGY_HOME`.

- [ ] **Step 1: Write the failing test**

```python
import json
from datetime import UTC, datetime
from pathlib import Path

from tlmc.agents.agy import AgyRunner, parse_print_result, response_text
from tlmc.agents.base import AgentRequest, FailureKind
from tlmc.config import ReviewerCfg
from tlmc.proc import CmdResult
from tlmc.quota.base import QuotaReading

NOW = datetime(2026, 12, 22, tzinfo=UTC)
OK = {"conversation_id": "c-1", "status": "SUCCESS", "response": "{\"pass\": true}",
      "usage": {"input_tokens": 10, "output_tokens": 3}}


def fake(stdout, rc=0, stderr=""):
    def run(args, **kw):
        run.args = args
        return CmdResult(args, rc, stdout, stderr, False, False, NOW, NOW)
    return run


def test_parse_print_result_variants():
    assert parse_print_result(json.dumps(OK))["conversation_id"] == "c-1"
    assert parse_print_result("noise\n" + json.dumps(OK))["status"] == "SUCCESS"
    assert parse_print_result("garbage") is None
    assert response_text({"response": {"pass": True}}) == "{\"pass\": true}"


def test_success_and_command(tmp_path: Path):
    run = fake(json.dumps(OK))
    r = AgyRunner(ReviewerCfg(isolated_project=True), tmp_path / "schema.json", runner=run)
    res = r.run(AgentRequest("reviewer", "review", tmp_path, 3600))
    assert res.ok and res.session_id == "c-1" and res.output_text == "{\"pass\": true}"
    assert (res.input_tokens, res.output_tokens) == (10, 3)
    a = run.args
    assert a[a.index("--model") + 1] == "gemini-4-carbon-high" and "--effort" not in a
    assert a[a.index("--print-timeout") + 1] == "3600s" and "--project" in a


class Probe:
    def probe(self):
        return [QuotaReading("gemini", "weekly", 0.0, datetime(2026, 12, 24, tzinfo=UTC)),
                QuotaReading("gemini", "5h", 0.5, datetime(2026, 12, 22, 5, tzinfo=UTC))]


def test_quota_failure_uses_probe_reset(tmp_path: Path):
    run = fake("", rc=1, stderr="Error: RESOURCE_EXHAUSTED: quota exceeded")
    res = AgyRunner(ReviewerCfg(), tmp_path / "s.json", runner=run, quota_probe=Probe()).run(
        AgentRequest("reviewer", "r", tmp_path, 60))
    assert res.failure == FailureKind.quota and res.reset_at == datetime(2026, 12, 24, tzinfo=UTC)


def test_other_failure_is_crash(tmp_path: Path):
    res = AgyRunner(ReviewerCfg(), tmp_path / "s.json", runner=fake("", rc=1, stderr="boom")).run(
        AgentRequest("reviewer", "r", tmp_path, 60))
    assert res.failure == FailureKind.crash
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_agent_agy.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tlmc.agents.agy'`.

- [ ] **Step 3: Implement `src/tlmc/agents/agy.py`**

```python
"""Antigravity CLI runner (headless `agy -p`, JSON output)."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path

from tlmc.agents.base import AgentRequest, AgentResult, FailureKind
from tlmc.config import ReviewerCfg
from tlmc.proc import Runner, run_cmd
from tlmc.quota.base import QuotaProbeError

AGY_HOME = Path(os.environ.get("TLMC_AGY_HOME", str(Path.home() / ".gemini")))
QUOTA_RE = re.compile(r"RESOURCE_EXHAUSTED|quota|limit (?:reached|exceeded|exhausted)|rate.?limit", re.I)


def parse_print_result(stdout: str) -> dict | None:
    text = stdout.strip()
    candidates = [text] + [ln for ln in reversed(text.splitlines()) if ln.lstrip().startswith("{")]
    for c in candidates:
        try:
            obj = json.loads(c)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and "status" in obj:
            return obj
    return None


def response_text(parsed: dict) -> str:
    if isinstance(parsed.get("structured_output"), dict):  # spike S4: preferred, already parsed
        return json.dumps(parsed["structured_output"])
    r = parsed.get("response")
    return r if isinstance(r, str) else json.dumps(r)


def transcript_path(conversation_id: str) -> Path | None:
    for base in ("antigravity", "antigravity-cli"):
        p = AGY_HOME / base / "brain" / conversation_id / ".system_generated" / "logs" / "transcript_full.jsonl"
        if p.exists():
            return p
    return None


class AgyRunner:
    name = "agy"

    def __init__(self, cfg: ReviewerCfg, schema_path: Path, runner: Runner = run_cmd, quota_probe=None):
        self.cfg = cfg
        self._schema = schema_path
        self._run = runner
        self._probe = quota_probe

    def build_command(self, req: AgentRequest) -> list[str]:
        args = ["agy", "-p", req.prompt, "--model", self.cfg.model]
        if self.cfg.effort:  # spike S4: never combine --effort with a tier-suffixed model id
            args += ["--effort", self.cfg.effort]
        args += ["--output-format", "json", "--json-schema", str(self._schema),
                "--print-timeout", f"{int(req.timeout_s)}s", "--dangerously-skip-permissions"]
        if self.cfg.isolated_project:
            args += ["--project", "tlmc-review"]
        return args

    def _reset_from_probe(self) -> datetime | None:
        if self._probe is None:
            return None
        try:
            readings = self._probe.probe()
        except QuotaProbeError:
            return None
        exhausted = [r.reset_at for r in readings if r.remaining <= 0.01 and r.reset_at]
        return max(exhausted) if exhausted else None

    def run(self, req: AgentRequest) -> AgentResult:
        args = self.build_command(req)
        log_dir = req.log_dir or (req.cwd / ".tlmc-logs")
        log_dir.mkdir(parents=True, exist_ok=True)
        res = self._run(args, cwd=req.cwd, timeout_s=req.timeout_s + 300, cancel=req.cancel,
                        stdout_path=log_dir / "agy.out", stderr_path=log_dir / "agy.err")
        parsed = parse_print_result(res.stdout)
        session = parsed.get("conversation_id") if parsed else None
        usage = (parsed or {}).get("usage") or {}
        kind = code = reset = None
        if res.interrupted:
            kind = FailureKind.interrupted
        elif res.timed_out:
            kind = FailureKind.timeout
        elif not (parsed and parsed.get("status") == "SUCCESS" and res.returncode == 0):
            blob = f"{res.stdout}\n{res.stderr}"
            if QUOTA_RE.search(blob):
                kind, code, reset = FailureKind.quota, "gemini_quota", self._reset_from_probe()
            else:
                kind, code = FailureKind.crash, f"exit_{res.returncode}"
        return AgentResult(self.name, args, res.returncode, session, kind, code, reset,
                           response_text(parsed) if parsed else "", res.started_at, res.ended_at,
                           usage.get("input_tokens"), usage.get("output_tokens"))
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_agent_agy.py -v`
Expected: 4 passed.

- [ ] **Step 5: Commit**

```bash
git add src/tlmc/agents/agy.py tests/test_agent_agy.py
git commit -m "feat: add agy reviewer runner"
```

---

### Task 4: Lean template manager

**Files:**
- Create: `src/tlmc/lean_template.py`, `tests/test_lean_template.py`

**Interfaces:**
- Consumes: `LeanCfg`, `run_cmd`, `paths.lean_template_dir`.
- Produces: `PACKAGE_NAME = "TlmcSubmission"`; `render_lakefile(mathlib_tag: str) -> str`; `ensure_template(cfg: LeanCfg, root: Path | None = None, runner: Runner = run_cmd) -> Path`; `instantiate_lean_project(dst: Path, template: Path) -> None`; `link_packages(dst: Path, template: Path) -> None`; `class LeanTemplateError(Exception)`.

- [ ] **Step 1: Write the failing test**

```python
from pathlib import Path

from tlmc.config import LeanCfg
from tlmc.lean_template import (PACKAGE_NAME, ensure_template, instantiate_lean_project, render_lakefile)
from tlmc.proc import CmdResult
from tlmc.db.session import utcnow


def test_render_lakefile_pins_mathlib():
    text = render_lakefile("v4.99.0")
    assert f'name = "{PACKAGE_NAME}"' in text and 'rev = "v4.99.0"' in text


def test_ensure_template_runs_lake_steps_once(tmp_path: Path):
    calls = []

    def fake_run(args, cwd=None, **kw):
        calls.append(args)
        if args[:2] == ["lake", "update"]:
            (cwd / ".lake" / "packages" / "mathlib").mkdir(parents=True)
            (cwd / "lake-manifest.json").write_text("{}")
        return CmdResult(args, 0, "", "", False, False, utcnow(), utcnow())

    cfg = LeanCfg(toolchain="leanprover/lean4:v4.99.0", mathlib_tag="v4.99.0")
    root = tmp_path / "tpl"
    ensure_template(cfg, root=root, runner=fake_run)
    ensure_template(cfg, root=root, runner=fake_run)
    assert [c[:3] for c in calls] == [["lake", "update"], ["lake", "exe", "cache"], ["lake", "build"]]
    assert (root / "lean-toolchain").read_text().strip() == "leanprover/lean4:v4.99.0"


def test_instantiate_hardlinks_packages(tmp_path: Path):
    tpl = tmp_path / "tpl"
    pkg = tpl / ".lake" / "packages" / "mathlib"
    pkg.mkdir(parents=True)
    (pkg / "f.olean").write_text("x")
    for name in ("lean-toolchain", "lake-manifest.json", "lakefile.toml"):
        (tpl / name).write_text(name)
    dst = tmp_path / "proj"
    instantiate_lean_project(dst, tpl)
    linked = dst / ".lake" / "packages" / "mathlib" / "f.olean"
    assert linked.exists() and linked.stat().st_ino == (pkg / "f.olean").stat().st_ino
    assert (dst / "Main.lean").exists() and (dst / ".gitignore").read_text().strip() == ".lake/"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_lean_template.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tlmc.lean_template'`.

- [ ] **Step 3: Implement `src/tlmc/lean_template.py`**

```python
"""Shared, prebuilt Mathlib template; task projects hard-link its .lake/packages."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from tlmc.config import LeanCfg
from tlmc.paths import lean_template_dir
from tlmc.proc import Runner, run_cmd

PACKAGE_NAME = "TlmcSubmission"
COPIED = ("lean-toolchain", "lake-manifest.json", "lakefile.toml")
MAIN_PLACEHOLDER = "import Mathlib\n\n-- Main theorem goes here. Main.lean must import every module of the proof.\n"


class LeanTemplateError(Exception):
    pass


def render_lakefile(mathlib_tag: str) -> str:
    return (
        f'name = "{PACKAGE_NAME}"\n'
        'defaultTargets = ["Main"]\n\n'
        "[[require]]\n"
        'name = "mathlib"\n'
        'git = "https://github.com/leanprover-community/mathlib4.git"\n'
        f'rev = "{mathlib_tag}"\n\n'
        "[[lean_lib]]\n"
        'name = "Main"\n'
    )


def _step(runner: Runner, args: list[str], cwd: Path, timeout: float) -> None:
    r = runner(args, cwd=cwd, timeout_s=timeout)
    if r.returncode != 0:
        raise LeanTemplateError(f"{' '.join(args)} failed: {r.stderr.strip()[-800:]}")


def ensure_template(cfg: LeanCfg, root: Path | None = None, runner: Runner = run_cmd) -> Path:
    root = root or lean_template_dir()
    stamp = root / ".tlmc-stamp"
    want = f"{cfg.toolchain} {cfg.mathlib_tag}"
    if stamp.exists() and stamp.read_text().strip() == want and (root / ".lake" / "packages" / "mathlib").exists():
        return root
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    (root / "lean-toolchain").write_text(cfg.toolchain + "\n")
    (root / "lakefile.toml").write_text(render_lakefile(cfg.mathlib_tag))
    (root / "Main.lean").write_text("import Mathlib\n")
    _step(runner, ["lake", "update"], root, 3600)
    _step(runner, ["lake", "exe", "cache", "get"], root, 3600)
    _step(runner, ["lake", "build"], root, 7200)
    stamp.write_text(want + "\n")
    return root


def link_packages(dst: Path, template: Path) -> None:
    target = dst / ".lake" / "packages"
    if target.exists():
        shutil.rmtree(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["cp", "-al", str(template / ".lake" / "packages"), str(target)], check=True)


def instantiate_lean_project(dst: Path, template: Path) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    for name in COPIED:
        shutil.copy2(template / name, dst / name)
    if not (dst / "Main.lean").exists():
        (dst / "Main.lean").write_text(MAIN_PLACEHOLDER)
    (dst / ".gitignore").write_text(".lake/\n")
    link_packages(dst, template)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_lean_template.py -v`
Expected: 3 passed.

- [ ] **Step 5: Build the real template in the container**

Run: `ssh -p <ssh-port> root@your-server.example 'cd /The-Last-Math-Competition-AutoResolver && git pull && .venv/bin/python -c "from tlmc.config import load_settings; from tlmc.lean_template import ensure_template; print(ensure_template(load_settings().lean))"'`
Expected: prints `/The-Last-Math-Competition-AutoResolver/var/lean-template` after `lake build` finishes (Mathlib cache download, minutes).

- [ ] **Step 6: Commit**

```bash
git add src/tlmc/lean_template.py tests/test_lean_template.py
git commit -m "feat: add shared Mathlib template with hard-linked task projects"
```

---

### Task 5: Agent templates and task workspace

**Files:**
- Create: `templates/AGENTS.task.md`, `templates/AGENTS.review.md`, `templates/review.schema.json`, `templates/report.tex`, `templates/submission_README.md`, `src/tlmc/workspace.py`, `tests/test_workspace.py`

**Interfaces:**
- Consumes: `instantiate_lean_project`, `link_packages`, `UnprovableCategory`, `Settings`, `paths.templates_dir`.
- Produces:
  - `ProverResult` (pydantic): `verdict: Literal["proved","disproved","unprovable"]`, `main_theorem: str | None`, `formalization_notes: str`, `unprovable_category: UnprovableCategory | None`
  - `class ContractError(Exception)`
  - `rules_excerpt(readme_md: str) -> str`
  - `create_task_workspace(base: Path, problem_id: str, task_id: str, statement_md: str, rules_md: str, settings: Settings, template: Path) -> Path`
  - `read_result(ws: Path) -> ProverResult`
  - `create_review_sandbox(base: Path, ws: Path, task_id: str, round_n: int, template: Path, prior_report: Path | None) -> Path`
  - `UNPROVABLE_MIN_CHARS = 800`

- [ ] **Step 1: Write `templates/AGENTS.task.md`**

```markdown
# Task: The Last Math Competition — conjecture {problem_id}

You are the **prover** for task `{task_id}`. Work only inside this directory.

## Goal

Decide whether conjecture {problem_id} (see `problem/ORIGINAL.md`) is true or false and produce a
complete, machine-checked **proof** or **disproof**. A disproof (the Lean statement proves the
negation, typically via an explicit counterexample) counts exactly as much as a proof.

## Deliverables (all inside `submission/`)

1. `lean/` — a Lean 4 + Mathlib project (already initialized; Mathlib is prebuilt, do not run
   `lake update`). `lean/Main.lean` must import every module of your proof. The main theorem must
   state the conjecture (or its negation) faithfully and be fully qualified, e.g.
   `TLMC.P{problem_id}.main`. Forbidden anywhere: `sorry`, `admit`, `native_decide`, `axiom`,
   `unsafe`, `implemented_by`, `extern`, `opaque`. Only the axioms `propext`, `Classical.choice`,
   `Quot.sound` may appear in `#print axioms`.
2. `report.tex` — a complete LaTeX report (English) that states the conjecture, explains how the
   Lean statement encodes it, and gives the full mathematical argument. It must compile with
   `latexmk -pdf`.
3. `README.md` — how to build and verify (`cd lean && lake build`).
4. `scripts/` — optional auxiliary code (e.g. Python search for counterexamples). If you add an
   executable `scripts/verify`, it must exit 0 when the computation checks out.

Do not add `.lake/`, build outputs, or anything outside `submission/` to the deliverables.

## Output contract (required)

When you finish a round, write `result.json` in this directory:

```json
{{"verdict": "proved | disproved | unprovable",
 "main_theorem": "TLMC.P{problem_id}.main",
 "formalization_notes": "How the Lean statement encodes the conjecture or its negation.",
 "unprovable_category": null}}
```

Only if you cannot prove **or** disprove it: set `"verdict": "unprovable"`, set
`unprovable_category` to one of `ill_defined`, `equivalent_to_open_problem`,
`missing_mathlib_infra`, `beyond_budget`, `other`, and write `UNPROVABLE.md` (at least a
page) explaining every route you tried, exactly where each failed, and why you judge the
statement unprovable (quote ambiguous definitions; cite the open problem it reduces to).

## Review loop

Your work is checked by deterministic tools and then by an independent reviewer who sees
only the conjecture, the rules and `submission/`. Rejections come back to you as feedback in
this same session. You have at most {max_rounds} rounds.

## Your memory and past context

All past agent runs are archived and indexed. Use these commands (run from any directory):

- `tlmc ctx history {problem_id}` — every previous attempt on this conjecture: verdicts,
  reviewer rejections, unprovable reports. **Run this at the start of every round.**
- `tlmc ctx search "<words>" --problem {problem_id}` — full-text search over past reasoning,
  outputs and tool calls (add `--kind thinking` to search only reasoning).
- `tlmc ctx show <agent_run_id> --steps 0..50` — read a past run step by step.
- `tlmc ctx files <task_id>` — list archived files (old Lean/LaTeX versions, logs).

Rules of the competition are in `RULES.md`.
```

- [ ] **Step 2: Write `templates/AGENTS.review.md`**

```markdown
# Independent review — conjecture {problem_id}

You are an **independent reviewer**. Judge only what is in this directory:
`ORIGINAL.md` (the conjecture), `RULES.md` (competition rules) and `submission/`
(the candidate proof or disproof). Do not read files outside this directory and do not look
for other agents' notes or memories.

{prior_section}

## What to verify

1. **Compilation:** `cd submission/lean && lake build` succeeds (Mathlib is prebuilt; do not
   run `lake update`). Run `#print axioms` on the main theorem; only `propext`,
   `Classical.choice`, `Quot.sound` are allowed. No `sorry`, `admit`, `native_decide`,
   `axiom`, `unsafe`, `implemented_by`, `extern`, `opaque`.
2. **Semantic match (most important):** the Lean main theorem states exactly the conjecture or
   exactly its negation — same quantifiers, domains, definitions and conditions. Weakened,
   trivialized, or vacuous statements must be rejected.
3. **Report:** `submission/report.tex` compiles with `latexmk -pdf`, is complete, matches the
   Lean development, and is written in English.
4. **Format:** files follow `RULES.md` (LaTeX source + PDF + Lean project; auxiliary code
   runs and reproduces the claimed computations).

## Output

Return only the JSON object required by the schema: `pass`, `compiled`, `semantic_match`,
`format_ok`, `issues` (each with `severity` blocker|major|minor, `location`, `description`,
`fix_hint`) and `summary`. Set `pass` to true only if there are no blocker or major issues.
```

- [ ] **Step 3: Write `templates/review.schema.json`**

```json
{
  "type": "object",
  "properties": {
    "pass": {"type": "boolean"},
    "compiled": {"type": "boolean"},
    "semantic_match": {"type": "boolean"},
    "format_ok": {"type": "boolean"},
    "issues": {
      "type": "array",
      "items": {
        "type": "object",
        "properties": {
          "severity": {"type": "string", "enum": ["blocker", "major", "minor"]},
          "location": {"type": "string"},
          "description": {"type": "string"},
          "fix_hint": {"type": "string"}
        },
        "required": ["severity", "location", "description", "fix_hint"]
      }
    },
    "summary": {"type": "string"}
  },
  "required": ["pass", "compiled", "semantic_match", "format_ok", "issues", "summary"]
}
```

- [ ] **Step 4: Write `templates/report.tex` and `templates/submission_README.md`**

`templates/report.tex`:

```latex
\documentclass[11pt]{article}
\usepackage{amsmath,amssymb,amsthm}
\usepackage[margin=1in]{geometry}
\usepackage{hyperref}
\newtheorem{theorem}{Theorem}
\newtheorem{lemma}[theorem]{Lemma}
\theoremstyle{definition}
\newtheorem{definition}[theorem]{Definition}
\title{Conjecture {problem_id}: [proof | disproof]}
\author{{github_id}}
\date{\today}
\begin{document}
\maketitle
\section{Statement}
% Restate the conjecture exactly as in ORIGINAL.md.
\section{Formalization}
% Explain how the Lean main theorem encodes the conjecture or its negation.
\section{Proof}
% Complete mathematical argument.
\end{document}
```

`templates/submission_README.md`:

```markdown
# Conjecture {problem_id}

Verdict: see `report.pdf`.

## Verify

    cd lean
    lake exe cache get
    lake build

The main theorem and its axioms are listed in `report.pdf`, section "Formalization".
```

- [ ] **Step 5: Write the failing test `tests/test_workspace.py`**

```python
import json
from pathlib import Path

import pytest

from tlmc.config import load_settings, repo_root
from tlmc.workspace import (ContractError, create_review_sandbox, create_task_workspace, read_result,
                            rules_excerpt)

README = "# T\n\n## Rules\n\n### Rules for Problem Solvers\n1. Do it.\n\n## Leaderboard\n| x |\n"


@pytest.fixture
def template(tmp_path: Path) -> Path:
    tpl = tmp_path / "tpl"
    (tpl / ".lake" / "packages" / "mathlib").mkdir(parents=True)
    for n in ("lean-toolchain", "lake-manifest.json", "lakefile.toml"):
        (tpl / n).write_text(n)
    return tpl


def test_rules_excerpt():
    ex = rules_excerpt(README)
    assert ex.startswith("## Rules") and "Leaderboard" not in ex


def test_workspace_layout_and_contract(tmp_path: Path, template: Path):
    s = load_settings(repo_root() / "config.json")
    ws = create_task_workspace(tmp_path / "runs", "00000000001", "t-1", "# 00000000001\nstmt", "## Rules", s, template)
    assert (ws / "problem" / "ORIGINAL.md").read_text().startswith("# 00000000001")
    agents = (ws / "AGENTS.md").read_text()
    assert "tlmc ctx history 00000000001" in agents and "{" not in agents.split("```json")[0]
    assert (ws / "submission" / "lean" / "Main.lean").exists()
    assert "00000000001" in (ws / "submission" / "report.tex").read_text()
    with pytest.raises(ContractError):
        read_result(ws)
    (ws / "result.json").write_text(json.dumps({"verdict": "disproved"}))
    with pytest.raises(ContractError):
        read_result(ws)  # main_theorem missing
    (ws / "result.json").write_text(json.dumps({"verdict": "disproved", "main_theorem": "TLMC.P1.main"}))
    assert read_result(ws).main_theorem == "TLMC.P1.main"
    (ws / "result.json").write_text(json.dumps({"verdict": "unprovable", "unprovable_category": "ill_defined"}))
    with pytest.raises(ContractError):
        read_result(ws)  # UNPROVABLE.md missing
    (ws / "UNPROVABLE.md").write_text("x" * 900)
    assert read_result(ws).verdict == "unprovable"


def test_review_sandbox_is_isolated(tmp_path: Path, template: Path):
    s = load_settings(repo_root() / "config.json")
    ws = create_task_workspace(tmp_path / "runs", "00000000001", "t-1", "# 1", "## Rules", s, template)
    (ws / "result.json").write_text("{}")
    (ws / ".tlmc").mkdir(exist_ok=True)
    prior = tmp_path / "prior.json"
    prior.write_text("{\"pass\": false}")
    sb = create_review_sandbox(tmp_path / "reviews", ws, "t-1", 2, template, prior)
    names = {p.name for p in sb.iterdir()}
    assert names == {"ORIGINAL.md", "RULES.md", "AGENTS.md", "submission", "PRIOR_REVIEW.json"}
    assert "tlmc ctx" not in (sb / "AGENTS.md").read_text()
    assert "PRIOR_REVIEW.json" in (sb / "AGENTS.md").read_text()
    assert (sb / "submission" / "lean" / ".lake" / "packages" / "mathlib").exists()
    sb2 = create_review_sandbox(tmp_path / "reviews", ws, "t-1", 3, template, None)
    assert "PRIOR_REVIEW.json" not in {p.name for p in sb2.iterdir()}
```

- [ ] **Step 6: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_workspace.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tlmc.workspace'`.

- [ ] **Step 7: Implement `src/tlmc/workspace.py`**

```python
"""Task workspace, review sandbox and the prover output contract (spec §6.3, §6.6)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ValidationError, model_validator

from tlmc.config import Settings
from tlmc.lean_template import instantiate_lean_project, link_packages
from tlmc.paths import templates_dir
from tlmc.states import UnprovableCategory

UNPROVABLE_MIN_CHARS = 800
PRIOR_SECTION = (
    "## Previous review\n\n`PRIOR_REVIEW.json` is your own verdict from the previous round. Check whether "
    "each listed issue is now fixed, but review the whole submission again from scratch."
)


class ContractError(Exception):
    pass


class ProverResult(BaseModel):
    verdict: Literal["proved", "disproved", "unprovable"]
    main_theorem: str | None = None
    formalization_notes: str = ""
    unprovable_category: UnprovableCategory | None = None

    @model_validator(mode="after")
    def _consistent(self) -> "ProverResult":
        if self.verdict == "unprovable" and self.unprovable_category is None:
            raise ValueError("unprovable_category is required when verdict is unprovable")
        if self.verdict != "unprovable" and not self.main_theorem:
            raise ValueError("main_theorem is required for proved/disproved")
        return self


def _render(name: str, **values: str) -> str:
    return (templates_dir() / name).read_text(encoding="utf-8").format(**values)


def _render_latex(name: str, **values: str) -> str:
    text = (templates_dir() / name).read_text(encoding="utf-8")
    for k, v in values.items():
        text = text.replace("{" + k + "}", v)
    return text


def rules_excerpt(readme_md: str) -> str:
    start = readme_md.find("## Rules")
    end = readme_md.find("\n## ", start + 1)
    return readme_md[start:end if end != -1 else None].strip() + "\n"


def create_task_workspace(base: Path, problem_id: str, task_id: str, statement_md: str, rules_md: str,
                          settings: Settings, template: Path) -> Path:
    ws = base / problem_id / task_id
    for d in ("problem", "submission/scripts", ".tlmc/logs", ".tlmc/reviews"):
        (ws / d).mkdir(parents=True, exist_ok=True)
    (ws / "problem" / "ORIGINAL.md").write_text(statement_md, encoding="utf-8")
    (ws / "RULES.md").write_text(rules_md, encoding="utf-8")
    (ws / "AGENTS.md").write_text(_render("AGENTS.task.md", problem_id=problem_id, task_id=task_id,
                                          max_rounds=str(settings.review.max_rounds)), encoding="utf-8")
    (ws / "submission" / "report.tex").write_text(
        _render_latex("report.tex", problem_id=problem_id, github_id=settings.github_id), encoding="utf-8")
    (ws / "submission" / "README.md").write_text(_render_latex("submission_README.md", problem_id=problem_id),
                                                 encoding="utf-8")
    zcode_cfg = templates_dir() / "zcode.workspace.json"
    if zcode_cfg.exists():
        (ws / ".zcode").mkdir(exist_ok=True)
        shutil.copy2(zcode_cfg, ws / ".zcode" / "config.json")
    instantiate_lean_project(ws / "submission" / "lean", template)
    return ws


def read_result(ws: Path) -> ProverResult:
    p = ws / "result.json"
    if not p.exists():
        raise ContractError("result.json is missing")
    try:
        res = ProverResult.model_validate(json.loads(p.read_text(encoding="utf-8")))
    except (ValueError, ValidationError) as exc:
        raise ContractError(f"result.json is invalid: {exc}") from exc
    if res.verdict == "unprovable":
        report = ws / "UNPROVABLE.md"
        if not report.exists() or len(report.read_text(encoding="utf-8")) < UNPROVABLE_MIN_CHARS:
            raise ContractError(f"UNPROVABLE.md must exist and be at least {UNPROVABLE_MIN_CHARS} characters")
    return res


def create_review_sandbox(base: Path, ws: Path, task_id: str, round_n: int, template: Path,
                          prior_report: Path | None) -> Path:
    sb = base / task_id / f"round-{round_n}"
    if sb.exists():
        shutil.rmtree(sb)
    sb.mkdir(parents=True)
    problem_id = ws.parent.name
    shutil.copy2(ws / "problem" / "ORIGINAL.md", sb / "ORIGINAL.md")
    shutil.copy2(ws / "RULES.md", sb / "RULES.md")
    shutil.copytree(ws / "submission", sb / "submission",
                    ignore=shutil.ignore_patterns(".lake", "*.aux", "*.log", "*.fls", "*.fdb_latexmk"))
    link_packages(sb / "submission" / "lean", template)
    if prior_report is not None:
        shutil.copy2(prior_report, sb / "PRIOR_REVIEW.json")
    (sb / "AGENTS.md").write_text(
        _render("AGENTS.review.md", problem_id=problem_id, prior_section=PRIOR_SECTION if prior_report else ""),
        encoding="utf-8")
    return sb
```

- [ ] **Step 8: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_workspace.py -v`
Expected: 3 passed.

- [ ] **Step 9: Commit**

```bash
git add templates src/tlmc/workspace.py tests/test_workspace.py
git commit -m "feat: add agent templates, task workspace and review sandbox"
```

---

### Task 6: Deterministic checker

**Files:**
- Create: `src/tlmc/checker.py`, `tests/test_checker.py`

**Interfaces:**
- Consumes: `RedisState.lake_slot`, `Settings`, `run_cmd`.
- Produces: `FORBIDDEN`, `ALLOWED_AXIOMS`; `CheckItem(name: str, ok: bool, detail: str)`; `CheckResult(items: list[CheckItem])` with `ok: bool` property, `to_dict() -> dict`, `feedback() -> str`; `strip_comments(src: str) -> str`; `scan_forbidden(lean_dir: Path) -> list[str]`; `parse_axioms(output: str) -> set[str] | None`; `check_layout(sub: Path) -> list[str]`; `run_checks(ws: Path, main_theorem: str, settings: Settings, redis_state: RedisState, runner: Runner = run_cmd) -> CheckResult`.

- [ ] **Step 1: Write the failing test**

```python
from pathlib import Path

import fakeredis

from tlmc.checker import check_layout, parse_axioms, run_checks, scan_forbidden, strip_comments
from tlmc.config import load_settings, repo_root
from tlmc.db.session import utcnow
from tlmc.proc import CmdResult
from tlmc.redis_state import RedisState


def test_strip_comments_and_forbidden_scan(tmp_path: Path):
    src = "-- sorry in comment\n/- block sorry -/\ntheorem t : True := by\n  native_decide\n#print axioms t\n"
    assert "sorry" not in strip_comments(src)
    (tmp_path / "Main.lean").write_text(src)
    (tmp_path / ".lake" / "x").mkdir(parents=True)
    (tmp_path / ".lake" / "x" / "Dep.lean").write_text("theorem d : True := sorry")
    hits = scan_forbidden(tmp_path)
    assert hits == ["Main.lean:4: native_decide"]


def test_parse_axioms():
    assert parse_axioms("'TLMC.main' depends on axioms: [propext, Classical.choice, Quot.sound]") == {
        "propext", "Classical.choice", "Quot.sound"}
    assert parse_axioms("'TLMC.main' does not depend on any axioms") == set()
    assert parse_axioms("error: unknown constant") is None


def test_check_layout(tmp_path: Path):
    sub = tmp_path / "submission"
    (sub / "lean").mkdir(parents=True)
    assert "report.tex missing" in check_layout(sub)
    for f in ("report.tex", "report.pdf", "README.md"):
        (sub / f).write_text("x")
    for f in ("lean-toolchain", "lakefile.toml", "Main.lean"):
        (sub / "lean" / f).write_text("x")
    assert check_layout(sub) == []


def test_run_checks_all_green(tmp_path: Path):
    ws = tmp_path / "ws"
    sub = ws / "submission"
    (sub / "lean").mkdir(parents=True)
    for f in ("lean-toolchain", "lakefile.toml"):
        (sub / "lean" / f).write_text("x")
    (sub / "lean" / "Main.lean").write_text("theorem TLMC.main : True := trivial\n")
    (sub / "report.tex").write_text("x")
    (sub / "README.md").write_text("x")

    def fake_run(args, cwd=None, **kw):
        out = ""
        if args[:2] == ["latexmk", "-pdf"]:
            (cwd / "report.pdf").write_text("%PDF")
        if args[:3] == ["lake", "env", "lean"]:
            out = "'TLMC.main' depends on axioms: [propext]"
        return CmdResult(args, 0, out, "", False, False, utcnow(), utcnow())

    s = load_settings(repo_root() / "config.json")
    res = run_checks(ws, "TLMC.main", s, RedisState(fakeredis.FakeRedis()), runner=fake_run)
    assert res.ok, res.feedback()
    assert [i.name for i in res.items] == ["forbidden_tokens", "lake_build", "axioms", "latex", "layout", "scripts"]


def test_run_checks_reports_bad_axiom(tmp_path: Path):
    ws = tmp_path / "ws"
    (ws / "submission" / "lean").mkdir(parents=True)
    (ws / "submission" / "lean" / "Main.lean").write_text("theorem m : True := trivial\n")

    def fake_run(args, cwd=None, **kw):
        out = "'m' depends on axioms: [propext, sorryAx]" if args[:3] == ["lake", "env", "lean"] else ""
        return CmdResult(args, 0, out, "", False, False, utcnow(), utcnow())

    s = load_settings(repo_root() / "config.json")
    res = run_checks(ws, "m", s, RedisState(fakeredis.FakeRedis()), runner=fake_run)
    assert not res.ok and "sorryAx" in res.feedback()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_checker.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tlmc.checker'`.

- [ ] **Step 3: Implement `src/tlmc/checker.py`**

```python
"""Deterministic submission checks (spec §6.5). No model quota is used here."""

from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from tlmc.config import Settings
from tlmc.proc import Runner, run_cmd
from tlmc.redis_state import RedisState

FORBIDDEN = ("sorry", "admit", "native_decide", "axiom", "unsafe", "implemented_by", "extern", "opaque")
ALLOWED_AXIOMS = {"propext", "Classical.choice", "Quot.sound"}
TOKEN_RE = re.compile(r"(?<![\w.'])(" + "|".join(FORBIDDEN) + r")(?![\w'])")
AXIOMS_RE = re.compile(r"depends on axioms: \[([^\]]*)\]")
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_TOTAL_BYTES = 60 * 1024 * 1024


@dataclass
class CheckItem:
    name: str
    ok: bool
    detail: str = ""


@dataclass
class CheckResult:
    items: list[CheckItem] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(i.ok for i in self.items)

    def to_dict(self) -> dict:
        return {"ok": self.ok, "items": [asdict(i) for i in self.items]}

    def feedback(self) -> str:
        failed = [i for i in self.items if not i.ok]
        return "\n\n".join(f"[{i.name}] FAILED\n{i.detail[-4000:]}" for i in failed) or "all checks passed"


def strip_comments(src: str) -> str:
    out, i, depth, n = [], 0, 0, len(src)
    while i < n:
        if src.startswith("/-", i):
            depth += 1
            i += 2
        elif depth and src.startswith("-/", i):
            depth -= 1
            i += 2
        elif depth:
            out.append("\n" if src[i] == "\n" else " ")
            i += 1
        elif src.startswith("--", i):
            j = src.find("\n", i)
            i = n if j == -1 else j
        else:
            out.append(src[i])
            i += 1
    return "".join(out)


def _lean_files(lean_dir: Path) -> list[Path]:
    return sorted(p for p in lean_dir.rglob("*.lean") if ".lake" not in p.relative_to(lean_dir).parts)


def scan_forbidden(lean_dir: Path) -> list[str]:
    hits = []
    for f in _lean_files(lean_dir):
        for lineno, line in enumerate(strip_comments(f.read_text(encoding="utf-8")).splitlines(), 1):
            if line.lstrip().startswith("#print axioms"):
                continue
            for m in TOKEN_RE.finditer(line):
                hits.append(f"{f.relative_to(lean_dir)}:{lineno}: {m.group(1)}")
    return hits


def parse_axioms(output: str) -> set[str] | None:
    if "does not depend on any axioms" in output:
        return set()
    m = AXIOMS_RE.search(output)
    if not m:
        return None
    return {a.strip() for a in m.group(1).split(",") if a.strip()}


def check_layout(sub: Path) -> list[str]:
    problems = []
    for rel in ("report.tex", "report.pdf", "README.md", "lean/lean-toolchain", "lean/Main.lean"):
        if not (sub / rel).exists():
            problems.append(f"{rel} missing")
    if not ((sub / "lean" / "lakefile.toml").exists() or (sub / "lean" / "lakefile.lean").exists()):
        problems.append("lean/lakefile.toml (or lakefile.lean) missing")
    total = 0
    for p in sub.rglob("*"):
        if p.is_file() and ".lake" not in p.relative_to(sub).parts:
            size = p.stat().st_size
            total += size
            if size > MAX_FILE_BYTES:
                problems.append(f"{p.relative_to(sub)} is larger than 20 MB")
    if total > MAX_TOTAL_BYTES:
        problems.append("submission is larger than 60 MB (excluding .lake)")
    return problems


def _tail(r) -> str:
    return (r.stdout + "\n" + r.stderr).strip()[-4000:]


def run_checks(ws: Path, main_theorem: str, settings: Settings, redis_state: RedisState,
               runner: Runner = run_cmd) -> CheckResult:
    sub, lean = ws / "submission", ws / "submission" / "lean"
    res = CheckResult()
    hits = scan_forbidden(lean)
    res.items.append(CheckItem("forbidden_tokens", not hits, "\n".join(hits)))
    with redis_state.lake_slot(settings.lean.build_semaphore):
        b = runner(["lake", "build"], cwd=lean, timeout_s=7200)
        res.items.append(CheckItem("lake_build", b.returncode == 0 and not b.timed_out, _tail(b)))
        if b.returncode == 0:
            probe_dir = ws / ".tlmc"
            probe_dir.mkdir(exist_ok=True)
            probe = probe_dir / "CheckAxioms.lean"
            probe.write_text(f"import Main\n#print axioms {main_theorem}\n", encoding="utf-8")
            a = runner(["lake", "env", "lean", str(probe)], cwd=lean, timeout_s=1800)
            axioms = parse_axioms(a.stdout + a.stderr)
            if axioms is None:
                res.items.append(CheckItem("axioms", False, f"could not read axioms of {main_theorem}:\n{_tail(a)}"))
            else:
                extra = sorted(axioms - ALLOWED_AXIOMS)
                res.items.append(CheckItem("axioms", not extra,
                                           f"disallowed axioms: {extra}" if extra else f"axioms: {sorted(axioms)}"))
        else:
            res.items.append(CheckItem("axioms", False, "skipped because lake build failed"))
    t = runner(["latexmk", "-pdf", "-interaction=nonstopmode", "-halt-on-error", "report.tex"], cwd=sub,
               timeout_s=900)
    res.items.append(CheckItem("latex", t.returncode == 0 and (sub / "report.pdf").exists(), _tail(t)))
    runner(["latexmk", "-c"], cwd=sub, timeout_s=120)
    layout = check_layout(sub)
    res.items.append(CheckItem("layout", not layout, "\n".join(layout)))
    verify = sub / "scripts" / "verify"
    if verify.exists() and os.access(verify, os.X_OK):
        v = runner([str(verify)], cwd=sub, timeout_s=1800)
        res.items.append(CheckItem("scripts", v.returncode == 0, _tail(v)))
    else:
        res.items.append(CheckItem("scripts", True, "no scripts/verify"))
    return res
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_checker.py -v`
Expected: 5 passed.

- [ ] **Step 5: Commit**

```bash
git add src/tlmc/checker.py tests/test_checker.py
git commit -m "feat: add deterministic submission checker"
```

---

### Task 7: Prompts and review verdict

**Files:**
- Create: `src/tlmc/prompts.py`, `src/tlmc/reviewer.py`, `tests/test_prompts_reviewer.py`

**Interfaces:**
- Produces:
  - `prover_initial_prompt(problem_id: str, max_rounds: int) -> str`
  - `prover_feedback_prompt(round_n: int, max_rounds: int, feedback: str) -> str`
  - `prover_resume_prompt(round_n: int) -> str`
  - `review_prompt(problem_id: str, has_prior: bool) -> str`
  - `ReviewIssue`, `ReviewVerdict` (pydantic; field `passed` aliased to JSON `pass`; property `accepted: bool`)
  - `parse_verdict(text: str) -> ReviewVerdict` (raises `ValueError`)

- [ ] **Step 1: Write the failing test**

```python
import json

import pytest

from tlmc.prompts import prover_feedback_prompt, prover_initial_prompt, prover_resume_prompt, review_prompt
from tlmc.reviewer import parse_verdict

GOOD = {"pass": True, "compiled": True, "semantic_match": True, "format_ok": True, "issues": [], "summary": "ok"}


def test_prompts_mention_contract_and_rounds():
    p = prover_initial_prompt("00000000001", 30)
    assert "AGENTS.md" in p and "result.json" in p and "30" in p
    f = prover_feedback_prompt(3, 30, "[review]\n{...}")
    assert "round 3 of 30" in f and "[review]" in f
    assert "result.json" in prover_resume_prompt(2)
    assert "PRIOR_REVIEW.json" in review_prompt("00000000001", True)
    assert "PRIOR_REVIEW.json" not in review_prompt("00000000001", False)


def test_parse_verdict_accept_and_reject():
    assert parse_verdict(json.dumps(GOOD)).accepted
    bad = dict(GOOD, issues=[{"severity": "major", "location": "Main.lean", "description": "weak", "fix_hint": "x"}])
    assert not parse_verdict(json.dumps(bad)).accepted
    minor = dict(GOOD, issues=[{"severity": "minor", "location": "report", "description": "typo", "fix_hint": ""}])
    assert parse_verdict("```json\n" + json.dumps(minor) + "\n```").accepted
    assert not parse_verdict(json.dumps(dict(GOOD, semantic_match=False))).accepted
    with pytest.raises(ValueError):
        parse_verdict("not json")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_prompts_reviewer.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tlmc.prompts'`.

- [ ] **Step 3: Implement `src/tlmc/prompts.py`**

```python
"""Prompts sent to the prover and the reviewer. Detailed rules live in the AGENTS.md templates."""


def prover_initial_prompt(problem_id: str, max_rounds: int) -> str:
    return (
        f"Read AGENTS.md in the current directory and follow it exactly. Your task is conjecture {problem_id} "
        "(problem/ORIGINAL.md). First run `tlmc ctx history " + problem_id + "` to learn from earlier attempts. "
        "Decide whether the conjecture is true or false, then produce the Lean 4 project, report.tex and README.md "
        "in submission/, and finally write result.json as specified. Prefer an explicit counterexample when the "
        f"statement is false. This is round 1 of {max_rounds}. Work autonomously; nobody will answer questions."
    )


def prover_feedback_prompt(round_n: int, max_rounds: int, feedback: str) -> str:
    return (
        f"Your previous submission was rejected. This is round {round_n} of {max_rounds}. "
        "Fix every issue below (or change direction if the reviewer shows the verdict is wrong), keep AGENTS.md "
        "requirements, and rewrite result.json when done.\n\n--- FEEDBACK ---\n" + feedback
    )


def prover_resume_prompt(round_n: int) -> str:
    return (
        f"You were interrupted (quota, pause or crash) during round {round_n}. Inspect the current state of "
        "submission/ and continue where you stopped. Follow AGENTS.md and write result.json when done."
    )


def review_prompt(problem_id: str, has_prior: bool) -> str:
    prior = (" PRIOR_REVIEW.json contains your previous verdict; check each listed issue, but review everything "
             "again.") if has_prior else ""
    return (
        f"Read AGENTS.md in the current directory and perform an independent review of the submission for "
        f"conjecture {problem_id}. Build the Lean project, check axioms, compile the report, and verify that the "
        f"main theorem states exactly the conjecture or its negation.{prior} Return only the JSON verdict."
    )
```

- [ ] **Step 4: Implement `src/tlmc/reviewer.py`**

```python
"""Reviewer verdict schema and parsing (templates/review.schema.json)."""

from __future__ import annotations

import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*\})\s*```", re.S)


class ReviewIssue(BaseModel):
    severity: Literal["blocker", "major", "minor"]
    location: str
    description: str
    fix_hint: str = ""


class ReviewVerdict(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    passed: bool = Field(alias="pass")
    compiled: bool
    semantic_match: bool
    format_ok: bool
    issues: list[ReviewIssue] = []
    summary: str = ""

    @property
    def accepted(self) -> bool:
        serious = any(i.severity in ("blocker", "major") for i in self.issues)
        return self.passed and self.compiled and self.semantic_match and self.format_ok and not serious


def parse_verdict(text: str) -> ReviewVerdict:
    candidate = text.strip()
    m = FENCE_RE.search(candidate)
    if m:
        candidate = m.group(1)
    try:
        return ReviewVerdict.model_validate(json.loads(candidate))
    except (json.JSONDecodeError, ValidationError) as exc:
        raise ValueError(f"invalid review verdict: {exc}") from exc
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_prompts_reviewer.py -v`
Expected: 2 passed.

- [ ] **Step 6: Commit**

```bash
git add src/tlmc/prompts.py src/tlmc/reviewer.py tests/test_prompts_reviewer.py
git commit -m "feat: add prover/reviewer prompts and review verdict parsing"
```

---

### Task 8: Worker state machine

**Files:**
- Create: `src/tlmc/worker.py`, `tests/test_worker.py`

**Interfaces:**
- Consumes: `repo.transition/create_task/set_unprovable/add_event`, models, `AgentRunner`, `AgentRequest`, `FailureKind`, `QuotaStatus`, `CheckResult`, `workspace.*`, `prompts.*`, `reviewer.parse_verdict`, `RedisState`, `effective_pause`, `paths.archive_dir`.
- Produces:
  - `class Submitter(Protocol): def submit(self, task_id: uuid.UUID) -> TaskState`
  - `@dataclass WorkerDeps(engine, settings_fn: Callable[[], Settings], redis_state: RedisState, prover: AgentRunner, reviewer: AgentRunner, quota, checker: Callable[[Path, str], CheckResult], submitter: Submitter | None, lean_template: Path, runs_base: Path, reviews_base: Path, archive_base: Path, rules_md: str, heartbeat_s: float = 30.0)`
  - `class Worker(task_id: uuid.UUID, deps: WorkerDeps)` with `run() -> TaskState`
  - Constants `QUOTA_RETRY = timedelta(minutes=15)`, `RATE_RETRY = timedelta(minutes=10)`

- [ ] **Step 1: Write the failing test**

```python
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

import fakeredis
import pytest

from tlmc.agents.base import FailureKind
from tlmc.agents.fake import FakeAgentRunner, fail_result, ok_result
from tlmc.checker import CheckItem, CheckResult
from tlmc.config import load_settings, repo_root
from tlmc.db.models import AgentRun, Problem, Round, Task
from tlmc.db.repo import ProblemSnapshot, create_task, upsert_problems
from tlmc.db.session import session_scope, utcnow
from tlmc.quota.base import QuotaStatus
from tlmc.redis_state import RedisState
from tlmc.states import Pause, TaskState
from tlmc.worker import Worker, WorkerDeps

pytestmark = pytest.mark.integration
GOOD = {"pass": True, "compiled": True, "semantic_match": True, "format_ok": True, "issues": [], "summary": "ok"}
BAD = dict(GOOD, issues=[{"severity": "major", "location": "Main.lean", "description": "weak", "fix_hint": "x"}])


class Gate:
    def __init__(self, blocked=()):
        self.blocked = set(blocked)

    def check(self, provider):
        if provider in self.blocked:
            return QuotaStatus(provider, False, [], "weekly remaining 1%", datetime(2030, 1, 1, tzinfo=UTC))
        return QuotaStatus(provider, True, [], None, None)


def writes_result(verdict="disproved", unprovable_text=None):
    def step(req):
        data = {"verdict": verdict, "main_theorem": "TLMC.P1.main"}
        if verdict == "unprovable":
            data = {"verdict": "unprovable", "unprovable_category": "ill_defined"}
            (req.cwd / "UNPROVABLE.md").write_text(unprovable_text or "y" * 900)
        (req.cwd / "result.json").write_text(json.dumps(data))
        return ok_result("zcode", session_id="sess_1")
    return step


def review(verdict):
    return lambda req: ok_result("agy", session_id=f"conv-{uuid.uuid4().hex[:4]}", text=json.dumps(verdict))


@pytest.fixture
def setup(engine, tmp_path: Path):
    tpl = tmp_path / "tpl"
    (tpl / ".lake" / "packages" / "mathlib").mkdir(parents=True)
    for n in ("lean-toolchain", "lake-manifest.json", "lakefile.toml"):
        (tpl / n).write_text(n)
    with session_scope(engine) as s:
        upsert_problems(s, [ProblemSnapshot("00000000001", "# 00000000001", "a" * 64, "open", None, [])], utcnow())
        tid = create_task(s, "00000000001").id
    settings = load_settings(repo_root() / "config.json").model_copy(update={"dry_run": True})

    def make(prover_steps, reviewer_steps, checks=None, gate=None, settings_obj=None):
        checks = list(checks or [CheckResult([CheckItem("lake_build", True)])])
        deps = WorkerDeps(
            engine=engine, settings_fn=lambda: settings_obj or settings,
            redis_state=RedisState(fakeredis.FakeRedis()),
            prover=FakeAgentRunner("zcode", prover_steps), reviewer=FakeAgentRunner("agy", reviewer_steps),
            quota=gate or Gate(), checker=lambda ws, thm: checks.pop(0), submitter=None,
            lean_template=tpl, runs_base=tmp_path / "runs", reviews_base=tmp_path / "reviews",
            archive_base=tmp_path / "archive", rules_md="## Rules\n", heartbeat_s=0.05,
        )
        return Worker(tid, deps)

    return tid, make, settings


def test_happy_path_reaches_ready_to_submit(setup, engine):
    tid, make, _ = setup
    assert make([writes_result()], [review(GOOD)]).run() == TaskState.READY_TO_SUBMIT
    with session_scope(engine) as s:
        t = s.get(Task, tid)
        assert (t.outcome, t.zcode_session_id) == ("disproved", "sess_1")
        assert s.get(Problem, "00000000001").local_status == "ready_to_submit"
        assert s.query(AgentRun).filter_by(task_id=tid).count() == 2


def test_check_failure_then_review_rejection_then_pass(setup, engine):
    tid, make, _ = setup
    w = make([writes_result(), writes_result(), writes_result()], [review(BAD), review(GOOD)],
             checks=[CheckResult([CheckItem("lake_build", False, "error: x")]),
                     CheckResult([CheckItem("lake_build", True)]), CheckResult([CheckItem("lake_build", True)])])
    assert w.run() == TaskState.READY_TO_SUBMIT
    reqs = w.deps.prover.requests
    assert "[check]" in reqs[1].prompt and "[review]" in reqs[2].prompt and reqs[1].resume_session == "sess_1"
    sb_prior = w.deps.reviewer.requests[1].cwd / "PRIOR_REVIEW.json"
    assert sb_prior.exists()
    with session_scope(engine) as s:
        assert s.get(Task, tid).round == 3
        assert s.query(Round).filter_by(task_id=tid).count() == 3


def test_unprovable_records_report(setup, engine):
    tid, make, _ = setup
    assert make([writes_result("unprovable")], []).run() == TaskState.UNPROVABLE
    with session_scope(engine) as s:
        p = s.get(Problem, "00000000001")
        assert p.local_status == "unprovable" and p.unprovable_category == "ill_defined"
        assert Path(p.unprovable_report_path).read_text() == "y" * 900


def test_round_budget_exhaustion(setup, engine):
    tid, make, settings = setup
    tight = settings.model_copy(update={"review": settings.review.model_copy(update={"max_rounds": 2})})
    w = make([writes_result(), writes_result()], [],
             checks=[CheckResult([CheckItem("lake_build", False, "e")]), CheckResult([CheckItem("lake_build", False, "e")])],
             settings_obj=tight)
    assert w.run() == TaskState.FAILED_BUDGET
    with session_scope(engine) as s:
        assert s.get(Problem, "00000000001").unprovable_category == "beyond_budget"


def test_quota_pause_from_gate_and_from_agent(setup, engine):
    tid, make, _ = setup
    assert make([], [], gate=Gate({"glm"})).run() == TaskState.PAUSED_QUOTA
    with session_scope(engine) as s:
        t = s.get(Task, tid)
        assert (t.resume_stage, t.resume_after.year) == ("PROVING", 2030)
    reset = datetime(2031, 1, 1, tzinfo=UTC)
    w = make([lambda r: fail_result("zcode", FailureKind.quota, "1310", reset)], [])
    assert w.run() == TaskState.PAUSED_QUOTA  # worker resumes PAUSED_QUOTA -> PROVING first
    with session_scope(engine) as s:
        assert s.get(Task, tid).resume_after == reset


def test_crash_increments_counter(setup, engine):
    tid, make, _ = setup
    assert make([lambda r: fail_result("zcode", FailureKind.crash, "exit_1")], []).run() == TaskState.CRASHED
    with session_scope(engine) as s:
        assert s.get(Task, tid).crash_count == 1


def test_stop_pause_interrupts(setup, engine):
    tid, make, _ = setup
    w = make([], [])
    w.deps.redis_state.set_pause(Pause.stop)
    assert w.run() == TaskState.PAUSED_MANUAL


def test_upstream_solved_aborts(setup, engine):
    tid, make, _ = setup
    with session_scope(engine) as s:
        s.get(Problem, "00000000001").upstream_status = "disproven"
    assert make([], []).run() == TaskState.ABORTED
    with session_scope(engine) as s:
        assert s.get(Problem, "00000000001").local_status == "solved_upstream"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `TLMC_TEST_PG_URL='<pg_url>' .venv/bin/pytest -m integration tests/test_worker.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tlmc.worker'`.

- [ ] **Step 3: Implement `src/tlmc/worker.py`**

```python
"""Per-task worker: drives one task through the state machine (spec §5, §6)."""

from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Protocol

from sqlalchemy import Engine, select

from tlmc.agents.base import AgentRequest, AgentResult, AgentRunner, FailureKind
from tlmc.checker import CheckResult
from tlmc.config import Settings
from tlmc.db.models import AgentRun, Problem, Round, Task
from tlmc.db.repo import add_event, set_unprovable, transition
from tlmc.db.session import session_scope, utcnow
from tlmc.pause import effective_pause
from tlmc.prompts import prover_feedback_prompt, prover_initial_prompt, prover_resume_prompt, review_prompt
from tlmc.redis_state import RedisState
from tlmc.reviewer import parse_verdict
from tlmc.states import (COMPLETED_STATES, PAUSED_STATES, LocalStatus, Pause, TaskState as S,
                         UnprovableCategory, UpstreamStatus)
from tlmc.workspace import ContractError, create_review_sandbox, create_task_workspace, read_result

log = logging.getLogger(__name__)
QUOTA_RETRY = timedelta(minutes=15)
RATE_RETRY = timedelta(minutes=10)


class Submitter(Protocol):
    def submit(self, task_id: uuid.UUID) -> S: ...


@dataclass
class WorkerDeps:
    engine: Engine
    settings_fn: Callable[[], Settings]
    redis_state: RedisState
    prover: AgentRunner
    reviewer: AgentRunner
    quota: object
    checker: Callable[[Path, str], CheckResult]
    submitter: Submitter | None
    lean_template: Path
    runs_base: Path
    reviews_base: Path
    archive_base: Path
    rules_md: str
    heartbeat_s: float = 30.0


class Worker:
    def __init__(self, task_id: uuid.UUID, deps: WorkerDeps):
        self.task_id = task_id
        self.deps = deps
        self.cancel = threading.Event()
        self._stop_bg = threading.Event()

    # ---------------------------------------------------------------- helpers
    def _settings(self) -> Settings:
        return self.deps.settings_fn()

    def _task(self) -> Task:
        with session_scope(self.deps.engine) as s:
            return s.get(Task, self.task_id)

    def _move(self, dst: S, local_status: str | None = None, **fields) -> None:
        with session_scope(self.deps.engine) as s:
            t = transition(s, self.task_id, dst, **fields)
            if local_status:
                s.get(Problem, t.problem_id).local_status = local_status

    def _pause_level(self) -> Pause:
        return effective_pause(self._settings().pause, self.deps.redis_state.get_pause())

    def _background(self) -> None:
        rs, tid = self.deps.redis_state, str(self.task_id)
        while not self._stop_bg.is_set():
            rs.heartbeat(tid, ttl=max(90, int(self.deps.heartbeat_s * 3)))
            if self._pause_level() == Pause.stop:
                self.cancel.set()
            self._stop_bg.wait(self.deps.heartbeat_s)

    def _round(self, s, task: Task) -> Round:
        r = s.scalar(select(Round).where(Round.task_id == task.id, Round.n == task.round))
        if r is None:
            r = Round(task_id=task.id, n=task.round, status="proving")
            s.add(r)
            s.flush()
        return r

    def _record_run(self, task: Task, role: str, req: AgentRequest, res: AgentResult) -> int:
        with session_scope(self.deps.engine) as s:
            run = AgentRun(task_id=task.id, round_n=task.round, agent=res.agent, role=role,
                           session_id=res.session_id, command=res.command, cwd=str(req.cwd),
                           exit_code=res.exit_code, timed_out=res.failure == FailureKind.timeout,
                           failure_kind=res.failure, failure_code=res.failure_code,
                           input_tokens=res.input_tokens, output_tokens=res.output_tokens,
                           started_at=res.started_at, ended_at=res.ended_at)
            s.add(run)
            s.flush()
            run_id = run.id
        self.deps.redis_state.archive_enqueue({"agent_run_id": run_id})
        return run_id

    # ---------------------------------------------------------------- main loop
    def run(self) -> S:
        with session_scope(self.deps.engine) as s:
            s.get(Task, self.task_id).pid = os.getpid()
        bg = threading.Thread(target=self._background, daemon=True)
        bg.start()
        try:
            while True:
                task = self._task()
                state = S(task.state)
                if state in COMPLETED_STATES:
                    return state
                if state in PAUSED_STATES:
                    if getattr(self, "_entered", False):
                        return state
                    if state == S.PAUSED_MANUAL and self._pause_level() != Pause.none:
                        return state
                    self._move(S(task.resume_stage or S.PROVING), pause_reason=None, resume_after=None)
                    continue
                self._entered = True
                if self._pause_level() == Pause.stop:
                    self._move(S.PAUSED_MANUAL, resume_stage=S.PROVING if state == S.QUEUED else state,
                               pause_reason="global stop")
                    continue
                if self._upstream_solved(task):
                    self._move(S.ABORTED, local_status=LocalStatus.solved_upstream, pause_reason="solved upstream")
                    continue
                handler = {S.QUEUED: self._start, S.PROVING: self._prove, S.CHECKING: self._check,
                           S.REVIEWING: self._review, S.READY_TO_SUBMIT: self._submit}[state]
                if handler(task) == "wait":
                    return state
        finally:
            self._stop_bg.set()
            self.deps.redis_state.clear_heartbeat(str(self.task_id))

    def _upstream_solved(self, task: Task) -> bool:
        with session_scope(self.deps.engine) as s:
            return s.get(Problem, task.problem_id).upstream_status != UpstreamStatus.open

    # ---------------------------------------------------------------- stages
    def _start(self, task: Task) -> None:
        with session_scope(self.deps.engine) as s:
            statement = s.get(Problem, task.problem_id).statement_md
        ws = create_task_workspace(self.deps.runs_base, task.problem_id, str(task.id), statement,
                                   self.deps.rules_md, self._settings(), self.deps.lean_template)
        self._move(S.PROVING, workspace_path=str(ws))

    def _gate(self, provider: str, stage: S) -> bool:
        st = self.deps.quota.check(provider)
        if st.ok:
            return True
        self._move(S.PAUSED_QUOTA, resume_stage=stage, pause_reason=f"{provider} quota: {st.reason}",
                   resume_after=st.resume_after or utcnow() + QUOTA_RETRY)
        return False

    def _failure(self, res: AgentResult, stage: S, task: Task) -> None:
        settings = self._settings()
        reason = f"{res.agent} {res.failure} {res.failure_code or ''}".strip()
        if res.failure == FailureKind.quota:
            self._move(S.PAUSED_QUOTA, resume_stage=stage, pause_reason=reason,
                       resume_after=res.reset_at or utcnow() + QUOTA_RETRY)
        elif res.failure == FailureKind.rate_limit:
            if settings.adaptive_concurrency:
                self.deps.redis_state.on_rate_limited(settings.max_parallel, utcnow().timestamp())
            self._move(S.PAUSED_QUOTA, resume_stage=stage, pause_reason=reason, resume_after=utcnow() + RATE_RETRY)
        elif res.failure == FailureKind.interrupted:
            self._move(S.PAUSED_MANUAL, resume_stage=stage, pause_reason=reason)
        elif res.failure == FailureKind.timeout and stage == S.PROVING:
            self._budget_exhausted(task, f"prover timeout after {settings.prover.timeout_hours} h")
        else:
            self._move(S.CRASHED, resume_stage=stage, pause_reason=reason, crash_count=task.crash_count + 1)

    def _budget_exhausted(self, task: Task, why: str) -> None:
        with session_scope(self.deps.engine) as s:
            transition(s, task.id, S.FAILED_BUDGET, pause_reason=why)
            set_unprovable(s, task.problem_id, UnprovableCategory.beyond_budget, None)

    def _send_back(self, task: Task, source: str, feedback: str) -> None:
        if task.round + 1 > self._settings().review.max_rounds:
            self._budget_exhausted(task, f"round budget exhausted after {source} rejection")
            return
        with session_scope(self.deps.engine) as s:
            r = self._round(s, task)
            r.status, r.finished_at = f"rejected_{source}", utcnow()
            transition(s, task.id, S.PROVING, round=task.round + 1, last_feedback=f"[{source}]\n{feedback}")

    def _prove(self, task: Task) -> None:
        settings = self._settings()
        if not self._gate("glm", S.PROVING):
            return
        ws = Path(task.workspace_path)
        if task.zcode_session_id is None:
            prompt = prover_initial_prompt(task.problem_id, settings.review.max_rounds)
        elif task.last_feedback:
            prompt = prover_feedback_prompt(task.round, settings.review.max_rounds, task.last_feedback)
        else:
            prompt = prover_resume_prompt(task.round)
        with session_scope(self.deps.engine) as s:
            self._round(s, task)
        (ws / "result.json").unlink(missing_ok=True)
        req = AgentRequest("prover", prompt, ws, settings.prover.timeout_hours * 3600,
                           resume_session=task.zcode_session_id, cancel=self.cancel, log_dir=ws / ".tlmc" / "logs")
        res = self.deps.prover.run(req)
        self._record_run(task, "prover", req, res)
        if res.session_id and res.session_id != task.zcode_session_id:
            with session_scope(self.deps.engine) as s:
                s.get(Task, task.id).zcode_session_id = res.session_id
        if not res.ok:
            self._failure(res, S.PROVING, self._task())
            return
        task = self._task()
        try:
            result = read_result(ws)
        except ContractError as exc:
            self._send_back(task, "contract", str(exc))
            return
        if result.verdict == "unprovable":
            dst = self.deps.archive_base / task.problem_id / str(task.id) / "UNPROVABLE.md"
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ws / "UNPROVABLE.md", dst)
            with session_scope(self.deps.engine) as s:
                transition(s, task.id, S.UNPROVABLE, outcome="unprovable", last_feedback=None)
                set_unprovable(s, task.problem_id, result.unprovable_category, str(dst))
            return
        nxt = S.REVIEWING if settings.review.mode == "gemini_only" else S.CHECKING
        self._move(nxt, outcome=result.verdict, last_feedback=None)

    def _check(self, task: Task) -> None:
        ws = Path(task.workspace_path)
        result = self.deps.checker(ws, read_result(ws).main_theorem)
        with session_scope(self.deps.engine) as s:
            self._round(s, task).check_result = result.to_dict()
        if result.ok:
            self._move(S.REVIEWING)
        else:
            self._send_back(task, "check", result.feedback())

    def _review(self, task: Task) -> None:
        settings = self._settings()
        if not self._gate("gemini", S.REVIEWING):
            return
        ws = Path(task.workspace_path)
        prior = None
        if settings.review.mode == "layered_with_prior" and task.round > 1:
            candidate = ws / ".tlmc" / "reviews" / f"round-{task.round - 1}.json"
            prior = candidate if candidate.exists() else None
        sb = create_review_sandbox(self.deps.reviews_base, ws, str(task.id), task.round,
                                   self.deps.lean_template, prior)
        req = AgentRequest("reviewer", review_prompt(task.problem_id, prior is not None), sb,
                           settings.reviewer.timeout_hours * 3600, cancel=self.cancel, log_dir=sb.parent / f"logs-{task.round}")
        res = self.deps.reviewer.run(req)
        self._record_run(task, "reviewer", req, res)
        if not res.ok:
            self._failure(res, S.REVIEWING, self._task())
            return
        try:
            verdict = parse_verdict(res.output_text)
        except ValueError as exc:
            with session_scope(self.deps.engine) as s:
                add_event(s, "review_unparseable", {"error": str(exc)[:500]}, task_id=task.id)
            self._move(S.CRASHED, resume_stage=S.REVIEWING, pause_reason="unparseable review",
                       crash_count=task.crash_count + 1)
            return
        report = ws / ".tlmc" / "reviews" / f"round-{task.round}.json"
        report.write_text(json.dumps(verdict.model_dump(by_alias=True), indent=2), encoding="utf-8")
        with session_scope(self.deps.engine) as s:
            r = self._round(s, task)
            r.gemini_conversation_id, r.review_verdict, r.review_report_path = (
                res.session_id, verdict.model_dump(by_alias=True), str(report))
        if verdict.accepted:
            with session_scope(self.deps.engine) as s:
                r = self._round(s, task)
                r.status, r.finished_at = "accepted", utcnow()
            self._move(S.READY_TO_SUBMIT, local_status=LocalStatus.ready_to_submit)
        else:
            self._send_back(task, "review", report.read_text(encoding="utf-8"))

    def _submit(self, task: Task) -> str | None:
        settings = self._settings()
        if settings.dry_run or self.deps.submitter is None:
            return "wait"
        if settings.submit.mode == "manual" and not task.submit_approved:
            return "wait"
        final = self.deps.submitter.submit(task.id)
        return "wait" if final == S.READY_TO_SUBMIT else None
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `TLMC_TEST_PG_URL='<pg_url>' .venv/bin/pytest -m integration tests/test_worker.py -v`
Expected: 8 passed.

Note on `test_quota_pause_from_gate_and_from_agent`: the second worker starts from
`PAUSED_QUOTA` (left by the first run), resumes to `PROVING` because `_entered` is not yet
set, and then pauses again on the agent's quota failure — returning on the next loop.

- [ ] **Step 5: Commit**

```bash
git add src/tlmc/worker.py tests/test_worker.py
git commit -m "feat: add worker state machine"
```

---

### Task 9: Wiring and CLI (`quota`, `worker`, `task show`, `task start`) + live smoke test

**Files:**
- Create: `src/tlmc/wiring.py`, `tests/test_wiring.py`
- Modify: `src/tlmc/cli.py` (append commands)

**Interfaces:**
- Consumes: `AppContext`, all Plan 2 modules.
- Produces: `build_quota_gate(ctx: AppContext) -> QuotaGate`; `build_worker_deps(ctx: AppContext, submitter: Submitter | None = None) -> WorkerDeps`; CLI commands `tlmc quota`, `tlmc worker TASK_ID`, `tlmc task show TASK_ID`, `tlmc task start PROBLEM_ID`.

- [ ] **Step 1: Write the failing test**

```python
import fakeredis

from tlmc.config import load_settings, repo_root
from tlmc.context import AppContext
from tlmc.redis_state import RedisState
from tlmc.wiring import build_quota_gate


def test_build_quota_gate_has_both_providers():
    ctx = AppContext(load_settings(repo_root() / "config.json"), None, None,
                     RedisState(fakeredis.FakeRedis()), None, None)
    gate = build_quota_gate(ctx)
    assert set(gate._probes) == {"glm", "gemini"}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_wiring.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tlmc.wiring'`.

- [ ] **Step 3: Implement `src/tlmc/wiring.py`**

```python
"""Builds real dependencies from the AppContext."""

from __future__ import annotations

from functools import partial

from tlmc.agents.agy import AgyRunner
from tlmc.agents.zcode import ZCODE_LOG_DIR, ZCodeRunner
from tlmc.checker import run_checks
from tlmc.config import load_settings
from tlmc.context import AppContext
from tlmc.lean_template import ensure_template
from tlmc.paths import archive_dir, mirror_dir, reviews_dir, runs_dir, templates_dir
from tlmc.quota.gate import QuotaGate
from tlmc.quota.gemini import GeminiQuotaProbe
from tlmc.quota.glm import GlmQuotaProbe
from tlmc.workspace import rules_excerpt
from tlmc.worker import Submitter, WorkerDeps


def build_quota_gate(ctx: AppContext) -> QuotaGate:
    q = ctx.settings.quota
    token = ctx.secrets.zai_oauth_token.get_secret_value() if ctx.secrets and ctx.secrets.zai_oauth_token else ""
    probes = {
        "glm": GlmQuotaProbe(token, q.glm_auth_header, q.glm_base_url, ZCODE_LOG_DIR),
        "gemini": GeminiQuotaProbe(),
    }
    return QuotaGate(probes, load_settings, ctx.redis_state, ctx.engine)


def build_worker_deps(ctx: AppContext, submitter: Submitter | None = None) -> WorkerDeps:
    s = ctx.settings
    template = ensure_template(s.lean)
    readme = (mirror_dir() / "README.md").read_text(encoding="utf-8")
    return WorkerDeps(
        engine=ctx.engine,
        settings_fn=load_settings,
        redis_state=ctx.redis_state,
        prover=ZCodeRunner(s.prover),
        reviewer=AgyRunner(s.reviewer, templates_dir() / "review.schema.json", quota_probe=GeminiQuotaProbe()),
        quota=build_quota_gate(ctx),
        checker=lambda ws, thm: run_checks(ws, thm, load_settings(), ctx.redis_state),
        submitter=submitter,
        lean_template=template,
        runs_base=runs_dir(),
        reviews_base=reviews_dir(),
        archive_base=archive_dir(),
        rules_md=rules_excerpt(readme),
    )
```

- [ ] **Step 4: Append CLI commands to `src/tlmc/cli.py`** (insert above `if __name__ == "__main__":`)

```python
@app.command("quota")
def quota() -> None:
    """Show GLM and Gemini quota against the configured thresholds."""
    from tlmc.wiring import build_quota_gate

    gate = build_quota_gate(build_context())
    for provider in ("glm", "gemini"):
        gate.invalidate(provider)
        st = gate.check(provider)
        windows = ", ".join(f"{r.window}={r.remaining:.0%} (reset {r.reset_at:%Y-%m-%d %H:%M}Z)" if r.reset_at
                            else f"{r.window}={r.remaining:.0%}" for r in st.readings)
        typer.echo(f"{provider}: {'OK' if st.ok else 'BLOCKED'} {windows} {st.reason or ''}")


@app.command("worker", hidden=True)
def worker(task_id: str) -> None:
    """Run the worker for one task (spawned by the scheduler/resumer)."""
    import uuid

    from tlmc.services.submit_wiring import maybe_submitter
    from tlmc.wiring import build_worker_deps
    from tlmc.worker import Worker

    ctx = build_context()
    final = Worker(uuid.UUID(task_id), build_worker_deps(ctx, maybe_submitter(ctx))).run()
    typer.echo(f"task {task_id} -> {final}")


@task_app.command("show")
def task_show(task_id: str) -> None:
    import uuid

    from tlmc.db.models import Event, Round

    c = build_context()
    with session_scope(c.engine) as s:
        t = s.get(Task, uuid.UUID(task_id))
        if t is None:
            raise typer.Exit(code=1)
        typer.echo(f"task {t.id}\nproblem {t.problem_id}\nstate {t.state} (resume {t.resume_stage})\n"
                   f"round {t.round}\noutcome {t.outcome}\nzcode session {t.zcode_session_id}\n"
                   f"workspace {t.workspace_path}\npause {t.pause_reason} until {t.resume_after}")
        for r in s.scalars(select(Round).where(Round.task_id == t.id).order_by(Round.n)):
            typer.echo(f"  round {r.n}: {r.status} check_ok={(r.check_result or {}).get('ok')} "
                       f"review={r.review_report_path}")
        for e in s.scalars(select(Event).where(Event.task_id == t.id).order_by(Event.id)):
            typer.echo(f"  {e.ts:%Y-%m-%d %H:%M:%S} {e.type} {e.payload}")


@task_app.command("start")
def task_start(problem_id: str) -> None:
    """Create a task for one problem and run it in the foreground (smoke testing)."""
    from tlmc.db.repo import create_task

    with session_scope(build_context().engine) as s:
        tid = create_task(s, problem_id).id
    typer.echo(f"created task {tid}")
    worker(str(tid))
```

Create `src/tlmc/services/__init__.py` (empty) and `src/tlmc/services/submit_wiring.py` so the
worker command works before Plan 3 adds the real submitter:

```python
"""Returns the submitter for the worker. Plan 3 replaces the body with the real Submitter."""

from tlmc.context import AppContext


def maybe_submitter(ctx: AppContext):
    return None
```

- [ ] **Step 5: Run unit tests**

Run: `.venv/bin/pytest -v`
Expected: all unit tests pass.

- [ ] **Step 6: Live smoke test in the container (dry run, one problem)**

Set `"dry_run": true` in `config.json`, commit, push, then pick an open, triage-free problem
with a short statement:

```bash
ssh -p <ssh-port> root@your-server.example 'cd /The-Last-Math-Competition-AutoResolver && git pull && \
  .venv/bin/tlmc quota && \
  PID=$(.venv/bin/python -c "
from tlmc.context import build_context
from tlmc.db.repo import select_candidates
from tlmc.db.session import session_scope
with session_scope(build_context().engine) as s: print(select_candidates(s, 1, \"id\")[0])") && \
  echo "problem $PID" && nohup .venv/bin/tlmc task start $PID > var/smoke-$PID.log 2>&1 &'
```

Expected: `tlmc quota` prints both providers. Within hours the log ends with
`task <id> -> READY_TO_SUBMIT`, `UNPROVABLE`, `PAUSED_QUOTA`, or `FAILED_BUDGET`; `tlmc task
show <id>` lists rounds and events; the workspace under `var/runs/<problem>/<task>/` holds
`submission/`, `result.json`, and `.tlmc/reviews/round-*.json`. Record the outcome in the
spike results document under a new heading "Plan 2 smoke test".

- [ ] **Step 7: Commit**

```bash
git add src/tlmc/wiring.py src/tlmc/services src/tlmc/cli.py tests/test_wiring.py config.json docs/superpowers/spikes/2026-12-22-spike-results.md
git commit -m "feat: wire real runners and add quota, worker and task CLI commands"
```

---

## Exit criteria

- Unit and integration suites pass.
- One real problem ran end to end in the container in dry-run mode, with its rounds, agent
  runs and events visible through `tlmc task show`.
