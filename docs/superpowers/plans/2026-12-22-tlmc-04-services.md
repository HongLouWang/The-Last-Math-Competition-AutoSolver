# Plan 3 — Services Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the single-task pipeline from Plan 2 into an autonomous system: PR submission, context archive with full-text search (`tlmc ctx`), optional triage, scheduler, resumer, PR tracker with empty hooks, supervisord deployment, agent memory docs, and an end-to-end run in the container.

**Architecture:** Four long-running services (`scheduler`, `resumer`, `pr-tracker`, `archiver`) run under supervisord and communicate only through PostgreSQL and Redis. Workers and triage batches are detached child processes (`start_new_session=True`) so restarting a service never kills them. Every service exposes a pure `tick()` that is unit/integration tested with fakes; `run_loop` adds signal handling and error back-off.

**Tech Stack:** Python 3.12, SQLAlchemy 2, redis-py, zstandard, tarfile, sqlite3 (read-only), Typer, supervisor, pytest, fakeredis.

**Spec:** `docs/superpowers/specs/2026-12-22-tlmc-autoresolver-design.md` (§3, §6.1, §6.2, §6.7, §8, §9, §10, §13, §14)

## Global Constraints

- Code, comments, docstrings, commits, PR titles/bodies: English.
- Branch per problem: `submission-<id>` from `upstream/main`, pushed to `HongLouWang/The-Last-Math-Competition`; PR to `RSI-Labs/The-Last-Math-Competition` base `main`. Submission dir `solutions/<id>/HongLouWang_submission_<UTC yyyymmddHHMMSS>/`. Commit message `Add submission for conjecture <id> (<proof|disproof>)`.
- `submit.max_prs_per_hour` (6) is enforced with `RedisState.pr_rate_allow`; git/gh failures retry 3× with back-off and otherwise leave the task in `READY_TO_SUBMIT` with `resume_after` set.
- Opening a real PR is externally visible: the first real PR (Task 11) needs explicit user confirmation.
- Archive layout `var/archive/<problem>/<task>/round-<n>/{zcode,agy,workspace,checks}/run-<agent_run_id>`; triage runs under `var/archive/triage/run-<id>/`. ZCode/agy storage is only read, never modified.
- `agent_steps.content` is capped at 200 000 characters (PostgreSQL `tsvector` limit is 1 MB) and NUL bytes are stripped.
- `tlmc ctx` is read-only. The reviewer sandbox never gets ctx access (already enforced by Plan 2 templates).
- Services never kill workers: children are spawned with `start_new_session=True`; supervisord uses `stopasgroup=false`, `killasgroup=false`.
- Never call `POST /api/v1/coding-plan/reset/status`.
- Spec §14 "workers retry state writes during a PostgreSQL outage" is simplified in v1: a worker that loses PostgreSQL crashes, its heartbeat expires, and the resumer resumes it from the persisted stage (ZCode session and workspace survive).

---

## File Structure

| File | Responsibility |
|---|---|
| `src/tlmc/submitter.py` | `PrSubmitter`: recheck upstream, rate limit, branch/copy/commit/push, `gh pr create`, `submissions` row |
| `templates/pr_body.md` | English PR body template |
| `src/tlmc/services/submit_wiring.py` (replace) | Returns the real `PrSubmitter` for workers |
| `src/tlmc/archiver/sources.py` | Read-only export from ZCode DB/rollout/memory and agy brain/conversations; workspace `tar.zst` snapshot |
| `src/tlmc/archiver/steps.py` | Transcript → `Step(kind, content, ts)` parsing |
| `src/tlmc/archiver/service.py` | `archive_run`, `backfill`, `archiver_tick`, `ArchiveRoots` |
| `src/tlmc/ctx.py` | `search`, `show`, `history`, `files` queries |
| `src/tlmc/triage.py`, `templates/AGENTS.triage.md` | Triage batches and their instructions |
| `src/tlmc/redis_state.py` (modify) | `lock_held(name)` |
| `src/tlmc/services/procs.py` | `pid_alive`, `child_env`, `Spawner` |
| `src/tlmc/services/loop.py` | `run_loop`, `install_stop_handlers` |
| `src/tlmc/services/common.py` | `ACTIVE_STATES`, `concurrency_limit`, `count_active`, `resumable_tasks` |
| `src/tlmc/services/scheduler.py` | `Scheduler.tick`, `run_scheduler` |
| `src/tlmc/services/resumer.py` | `Resumer.tick` |
| `src/tlmc/services/pr_tracker.py`, `src/tlmc/hooks.py` | PR polling and empty merge/close hooks |
| `src/tlmc/services/runtime.py` | Builds real services from `AppContext` |
| `src/tlmc/cli.py` (modify) | `ctx …`, `submit`, `triage-batch` (hidden), `run scheduler|resumer|pr-tracker|archiver` |
| `deploy/supervisord.conf`, `deploy/entrypoint.snippet.sh` | Process supervision in the container |
| `AGENTS.md` (modify) | System section for coding agents |
| `tests/helpers.py` | Shared fakes and DB seeding helpers |

---

### Task 1: Test helpers and PR submitter

**Files:**
- Create: `tests/helpers.py`, `templates/pr_body.md`, `src/tlmc/submitter.py`, `tests/test_submitter.py`
- Replace: `src/tlmc/services/submit_wiring.py`

**Interfaces:**
- Consumes: `GitMirror` (`ensure`, `fetch_upstream`, `start_branch`, `commit_all`, `push`, `path`), `mirror_lock`, `GhClient.list_open_prs/pr_create`, `RedisState.pr_rate_allow`, `repo.transition/add_event`, `workspace.read_result`, `run_sync`.
- Produces:
  - `PrSubmitter(engine, settings_fn, redis_state, mirror, gh, sync_fn: Callable[[], object] | None, clock=utcnow, sleep=time.sleep, retry_delay_s: float = 30.0)` with `submit(task_id: uuid.UUID) -> TaskState` (satisfies Plan 2's `Submitter` protocol)
  - `render_pr_body(**values: str) -> str`, `axioms_from_check(check_result: dict | None) -> str`, `copy_submission(src: Path, dst: Path) -> None`
  - `maybe_submitter(ctx: AppContext) -> PrSubmitter | None`
  - `tests/helpers.py`: `Gate`, `FakeSpawner`, `seed_problems`, `new_task`, `ready_task`, `force_state`, `make_zcode_home`, `make_agy_home`

- [ ] **Step 1: Write `tests/helpers.py`**

```python
"""Shared fakes and seeding helpers for integration tests."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import update

from tlmc.db.models import Problem, Round, Task
from tlmc.db.repo import ProblemSnapshot, create_task, transition, upsert_problems
from tlmc.db.session import session_scope, utcnow
from tlmc.quota.base import QuotaStatus
from tlmc.states import LocalStatus, TaskState as S


class Gate:
    """Quota gate fake: providers in `blocked` fail with a reset in 2030."""

    def __init__(self, blocked=()):
        self.blocked = set(blocked)
        self.calls: list[str] = []

    def check(self, provider: str) -> QuotaStatus:
        self.calls.append(provider)
        if provider in self.blocked:
            return QuotaStatus(provider, False, [], "weekly remaining 1%", datetime(2030, 1, 1, tzinfo=UTC))
        return QuotaStatus(provider, True, [], None, None)


class FakeSpawner:
    def __init__(self):
        self.workers: list[str] = []
        self.triage = 0

    def spawn_worker(self, task_id: str) -> int:
        self.workers.append(task_id)
        return 4242

    def spawn_triage(self) -> int:
        self.triage += 1
        return 4343

    def reap(self) -> None:
        pass


def seed_problems(engine, ids: list[str], foreign: dict[str, list] | None = None) -> None:
    foreign = foreign or {}
    with session_scope(engine) as s:
        upsert_problems(s, [ProblemSnapshot(pid, f"# {pid}", "a" * 64, "open", None, foreign.get(pid, []))
                            for pid in ids], utcnow())


def new_task(engine, problem_id: str) -> uuid.UUID:
    with session_scope(engine) as s:
        return create_task(s, problem_id).id


def ready_task(engine, ws: Path, problem_id: str) -> uuid.UUID:
    """Create a task for an already seeded problem and walk it to READY_TO_SUBMIT."""
    with session_scope(engine) as s:
        tid = create_task(s, problem_id).id
        for st in (S.PROVING, S.CHECKING, S.REVIEWING):
            transition(s, tid, st)
        transition(s, tid, S.READY_TO_SUBMIT, workspace_path=str(ws), outcome="disproved")
        s.add(Round(task_id=tid, n=1, status="accepted", check_result={
            "ok": True, "items": [{"name": "axioms", "ok": True, "detail": "axioms: ['Classical.choice', 'propext']"}]}))
        s.get(Problem, problem_id).local_status = LocalStatus.ready_to_submit
    return tid


def force_state(engine, task_id: uuid.UUID, state: str, updated_ago: timedelta | None = None, **fields) -> None:
    """Test-only: write task columns directly, bypassing the state machine."""
    values = {"state": state, "updated_at": utcnow() - (updated_ago or timedelta(0)), **fields}
    with session_scope(engine) as s:
        s.execute(update(Task).where(Task.id == task_id).values(**values))


def make_zcode_home(root: Path, session_id: str, cwd: Path, start: datetime) -> Path:
    """Build a fake `~/.zcode/cli` tree; returns the `cli` directory."""
    cli = root / "cli"
    (cli / "db").mkdir(parents=True)
    c = sqlite3.connect(cli / "db" / "db.sqlite")
    c.execute("create table message (id text, session_id text, time_created int, data text)")
    c.execute("create table part (id text, message_id text, session_id text, time_created int, data text)")
    ms = int(start.timestamp() * 1000)
    c.execute("insert into message values ('m0', ?, ?, ?)", (session_id, ms - 3_600_000, json.dumps({"role": "user"})))
    c.execute("insert into part values ('p0', 'm0', ?, ?, ?)",
              (session_id, ms - 3_600_000, json.dumps({"type": "text", "text": "an earlier round"})))
    c.execute("insert into message values ('m1', ?, ?, ?)", (session_id, ms + 1000, json.dumps({"role": "user"})))
    c.execute("insert into message values ('m2', ?, ?, ?)", (session_id, ms + 2000, json.dumps({"role": "assistant"})))
    rows = [
        ("p1", "m1", ms + 1000, {"type": "text", "text": "Prove conjecture 1"}),
        ("p2", "m2", ms + 2000, {"type": "reasoning", "text": "Try a counterexample with n = 7"}),
        ("p3", "m2", ms + 3000, {"type": "tool", "tool": "Bash",
                                 "state": {"status": "completed", "input": {"command": "lake build"},
                                           "output": "Build completed"}}),
        ("p4", "m2", ms + 4000, {"type": "text", "text": "Counterexample found"}),
        ("p5", "m2", ms + 5000, {"type": "step-finish", "tokens": {"input": 10, "output": 5}}),
    ]
    for pid, mid, ts, data in rows:
        c.execute("insert into part values (?, ?, ?, ?, ?)", (pid, mid, session_id, ts, json.dumps(data)))
    c.commit()
    c.close()
    (cli / "rollout").mkdir()
    (cli / "rollout" / f"model-io-{session_id}.jsonl").write_text('{"request": 1}\n')
    mem = cli / "memories" / "projects" / f"{cwd.name}-0123456789abcdef"
    mem.mkdir(parents=True)
    (mem / "MEMORY.md").write_text("# memory\n")
    (cli / "agents" / session_id).mkdir(parents=True)
    (cli / "agents" / session_id / "agent.json").write_text("{}")
    return cli


def make_agy_home(root: Path, conversation_id: str) -> Path:
    """Build a fake `~/.gemini` tree with one conversation; returns `root`."""
    logs = root / "antigravity" / "brain" / conversation_id / ".system_generated" / "logs"
    logs.mkdir(parents=True)
    lines = [
        {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-22T01:00:00Z", "content": "Review conjecture 1"},
        {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-12-22T01:00:05Z",
         "thinking": "Check the semantic match", "content": "",
         "tool_calls": [{"name": "run_command", "args": {"CommandLine": "lake build"}}]},
        {"step_index": 2, "type": "GENERIC", "created_at": "2026-12-22T01:00:09Z", "content": "Build completed"},
        {"step_index": 3, "type": "PLANNER_RESPONSE", "created_at": "2026-12-22T01:00:20Z",
         "thinking": "", "content": "{\"pass\": true}"},
    ]
    (logs / "transcript_full.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n")
    conv = root / "antigravity" / "conversations"
    conv.mkdir(parents=True)
    (conv / f"{conversation_id}.db").write_bytes(b"SQLite format 3\x00")
    return root
```

- [ ] **Step 2: Write the failing test `tests/test_submitter.py`**

```python
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import fakeredis
import pytest

from tests.helpers import ready_task, seed_problems
from tlmc.config import load_settings, repo_root
from tlmc.db.models import Event, Problem, Submission, Task
from tlmc.db.session import session_scope
from tlmc.git_mirror import GitError, GitMirror
from tlmc.redis_state import RedisState
from tlmc.states import TaskState
from tlmc.submitter import PrSubmitter

pytestmark = pytest.mark.integration
PID = "00000000001"
NOW = datetime(2026, 12, 22, 1, 2, 3, tzinfo=UTC)


def _git(cwd, *a) -> str:
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout


class FakeGh:
    def __init__(self, open_prs=()):
        self.open_prs = list(open_prs)
        self.created: list[dict] = []

    def list_open_prs(self, repo):
        return self.open_prs

    def pr_create(self, repo, head, base, title, body):
        self.created.append({"repo": repo, "head": head, "base": base, "title": title, "body": body})
        return 42, "https://github.com/RSI-Labs/The-Last-Math-Competition/pull/42"


class BrokenMirror:
    def __init__(self, path: Path):
        self.path = path

    def ensure(self):
        pass

    def fetch_upstream(self):
        return "f" * 40

    def start_branch(self, branch):
        pass

    def commit_all(self, message, author):
        return "c" * 40

    def push(self, branch):
        raise GitError("network down")


def make_workspace(tmp_path: Path, pid: str) -> Path:
    ws = tmp_path / "runs" / pid / "task"
    lean = ws / "submission" / "lean"
    (lean / ".lake" / "build").mkdir(parents=True)
    (lean / ".lake" / "build" / "junk.olean").write_text("x")
    (lean / "Main.lean").write_text("theorem main : True := trivial\n")
    for name, body in (("report.tex", "\\documentclass{article}"), ("report.pdf", "%PDF"),
                       ("README.md", "# r"), ("report.aux", "aux")):
        (ws / "submission" / name).write_text(body)
    (ws / "result.json").write_text(f'{{"verdict": "disproved", "main_theorem": "TLMC.P{pid}.main"}}')
    return ws


def bare_repos(tmp_path: Path) -> tuple[Path, Path]:
    up, fork, seed = tmp_path / "up.git", tmp_path / "fork.git", tmp_path / "seed"
    for bare in (up, fork):
        _git(tmp_path, "init", "--bare", "-b", "main", str(bare))
    seed.mkdir()
    _git(seed, "init", "-b", "main")
    (seed / "metadata.csv").write_text("id\n")
    _git(seed, "add", ".")
    _git(seed, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "init")
    _git(seed, "push", str(up), "main")
    return up, fork


def settings(**submit):
    s = load_settings(repo_root() / "config.json").model_copy(update={"dry_run": False})
    return s.model_copy(update={"submit": s.submit.model_copy(update=submit)}) if submit else s


def make_submitter(engine, mirror, gh, settings_obj=None, rs=None) -> PrSubmitter:
    return PrSubmitter(engine, lambda: settings_obj or settings(), rs or RedisState(fakeredis.FakeRedis()),
                       mirror, gh, sync_fn=lambda: None, clock=lambda: NOW, sleep=lambda s: None)


def test_submit_pushes_branch_and_records_pr(engine, tmp_path: Path):
    up, fork = bare_repos(tmp_path)
    mirror = GitMirror(tmp_path / "mirror", "fork", "up", "tok",
                       url_for=lambda r: str(up) if r == "up" else str(fork))
    seed_problems(engine, [PID])
    tid = ready_task(engine, make_workspace(tmp_path, PID), PID)
    gh = FakeGh()
    assert make_submitter(engine, mirror, gh).submit(tid) == TaskState.SUBMITTED
    files = _git(tmp_path, "--git-dir", str(fork), "ls-tree", "-r", "--name-only", f"submission-{PID}").split()
    base = f"solutions/{PID}/HongLouWang_submission_20261222010203"
    assert f"{base}/lean/Main.lean" in files and f"{base}/report.pdf" in files
    assert not any(".lake" in f or f.endswith("report.aux") or f.endswith("result.json") for f in files)
    msg = _git(tmp_path, "--git-dir", str(fork), "log", "-1", "--format=%s", f"submission-{PID}").strip()
    assert msg == f"Add submission for conjecture {PID} (disproof)"
    pr = gh.created[0]
    assert (pr["head"], pr["base"]) == (f"HongLouWang:submission-{PID}", "main")
    assert pr["title"] == f"Disproof of conjecture {PID}"
    assert f"TLMC.P{PID}.main" in pr["body"] and "propext" in pr["body"] and base in pr["body"]
    with session_scope(engine) as s:
        sub = s.query(Submission).filter_by(task_id=tid).one()
        assert (sub.pr_number, sub.branch, sub.submission_dir, sub.pr_state) == (42, f"submission-{PID}", base, "open")
        assert s.get(Problem, PID).local_status == "submitted"
        assert s.get(Task, tid).state == "SUBMITTED"


def test_submit_reuses_existing_own_pr(engine, tmp_path: Path):
    up, fork = bare_repos(tmp_path)
    mirror = GitMirror(tmp_path / "mirror", "fork", "up", "tok",
                       url_for=lambda r: str(up) if r == "up" else str(fork))
    seed_problems(engine, [PID])
    tid = ready_task(engine, make_workspace(tmp_path, PID), PID)
    gh = FakeGh(open_prs=[{"number": 7, "url": "u7", "headRefName": f"submission-{PID}",
                           "author": {"login": "HongLouWang"}}])
    assert make_submitter(engine, mirror, gh).submit(tid) == TaskState.SUBMITTED
    assert gh.created == []
    with session_scope(engine) as s:
        assert s.query(Submission).filter_by(task_id=tid).one().pr_number == 7


def test_submit_aborts_when_solved_or_foreign_pr(engine, tmp_path: Path):
    pid2 = "00000000002"
    seed_problems(engine, [PID, pid2], foreign={pid2: [{"number": 3, "url": "u3", "author": "bob"}]})
    t1 = ready_task(engine, make_workspace(tmp_path, PID), PID)
    t2 = ready_task(engine, make_workspace(tmp_path, pid2), pid2)
    with session_scope(engine) as s:
        s.get(Problem, PID).upstream_status = "proven"
    assert make_submitter(engine, None, FakeGh()).submit(t1) == TaskState.ABORTED
    assert make_submitter(engine, None, FakeGh()).submit(t2) == TaskState.ABORTED
    with session_scope(engine) as s:
        assert s.get(Problem, PID).local_status == "solved_upstream"
        assert s.get(Problem, pid2).local_status == "available"


def test_submit_defers_on_rate_limit_and_push_failure(engine, tmp_path: Path):
    seed_problems(engine, [PID])
    tid = ready_task(engine, make_workspace(tmp_path, PID), PID)
    rs = RedisState(fakeredis.FakeRedis())
    rs.pr_rate_allow(1, NOW.timestamp())
    limited = make_submitter(engine, BrokenMirror(tmp_path / "m"), FakeGh(), settings(max_prs_per_hour=1), rs)
    assert limited.submit(tid) == TaskState.READY_TO_SUBMIT
    assert make_submitter(engine, BrokenMirror(tmp_path / "m"), FakeGh()).submit(tid) == TaskState.READY_TO_SUBMIT
    with session_scope(engine) as s:
        types = {e.type for e in s.query(Event).filter_by(task_id=tid)}
        assert {"pr_rate_limited", "submit_failed"} <= types
        t = s.get(Task, tid)
        assert t.state == "READY_TO_SUBMIT" and t.resume_after is not None
```

- [ ] **Step 3: Run test to verify it fails**

Run: `TLMC_TEST_PG_URL='<pg_url>' .venv/bin/pytest -m integration tests/test_submitter.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tlmc.submitter'`.

- [ ] **Step 4: Write `templates/pr_body.md`**

````markdown
## Summary

{kind_title} of conjecture `{problem_id}` from The Last Math Competition.

- Verdict: **{verdict}**
- Main theorem (Lean 4): `{main_theorem}`
- Submission directory: `{submission_dir}`

## How to verify

```bash
cd {submission_dir}/lean
lake exe cache get   # optional: download prebuilt Mathlib
lake build
```

Output of `#print axioms {main_theorem}`:

```
{axioms}
```

The LaTeX report is `{submission_dir}/report.tex` (compiled: `report.pdf`).

## Disclosure

This submission was produced autonomously. The Lean proof and the report were written by
{prover_model} (via the ZCode CLI) and independently reviewed by {reviewer_model} (via the
Antigravity CLI) over {rounds} round(s). Deterministic checks (`lake build`, forbidden-token
scan, axiom audit, `latexmk`) passed before submission.
````

- [ ] **Step 5: Implement `src/tlmc/submitter.py`**

```python
"""Opens a PR for a task that passed review (spec §6.7)."""

from __future__ import annotations

import logging
import shutil
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import Engine, select

from tlmc.config import Settings
from tlmc.db.models import Problem, Round, Submission, Task
from tlmc.db.repo import add_event, transition
from tlmc.db.session import session_scope, utcnow
from tlmc.gh import GhError
from tlmc.git_mirror import GitError, mirror_lock
from tlmc.paths import templates_dir
from tlmc.redis_state import RedisState
from tlmc.states import LocalStatus, TaskState as S, UpstreamStatus
from tlmc.workspace import read_result

log = logging.getLogger(__name__)
COPY_IGNORE = shutil.ignore_patterns(".lake", "result.json", "*.aux", "*.log", "*.fls", "*.fdb_latexmk",
                                     "*.out", "*.toc", "*.synctex.gz", "__pycache__")
RETRY_LATER = timedelta(minutes=15)
RATE_RETRY_LATER = timedelta(minutes=10)
ATTEMPTS = 3


def render_pr_body(**values: str) -> str:
    text = (templates_dir() / "pr_body.md").read_text(encoding="utf-8")
    for key, value in values.items():
        text = text.replace("{" + key + "}", value)
    return text


def axioms_from_check(check_result: dict | None) -> str:
    for item in (check_result or {}).get("items", []):
        if item.get("name") == "axioms":
            return item.get("detail", "")
    return "not recorded"


def copy_submission(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=COPY_IGNORE)


class PrSubmitter:
    def __init__(self, engine: Engine, settings_fn: Callable[[], Settings], redis_state: RedisState, mirror, gh,
                 sync_fn: Callable[[], object] | None, clock: Callable[[], datetime] = utcnow,
                 sleep: Callable[[float], None] = time.sleep, retry_delay_s: float = 30.0):
        self.engine = engine
        self._settings_fn = settings_fn
        self.redis_state = redis_state
        self.mirror = mirror
        self.gh = gh
        self._sync_fn = sync_fn
        self._clock = clock
        self._sleep = sleep
        self._delay = retry_delay_s

    def _retry(self, what: str, fn: Callable[[], object]):
        for attempt in range(ATTEMPTS):
            try:
                return fn()
            except (GitError, GhError) as exc:
                log.warning("%s failed (attempt %d/%d): %s", what, attempt + 1, ATTEMPTS, exc)
                if attempt == ATTEMPTS - 1:
                    raise
                self._sleep(self._delay * (2 ** attempt))
        raise AssertionError("unreachable")

    def _defer(self, task_id: uuid.UUID, event: str, payload: dict, delay: timedelta) -> S:
        with session_scope(self.engine) as s:
            t = s.get(Task, task_id)
            t.resume_after = self._clock() + delay
            add_event(s, event, payload, task_id=task_id, problem_id=t.problem_id)
        return S.READY_TO_SUBMIT

    def _abort_if_unavailable(self, task_id: uuid.UUID, problem_id: str) -> S | None:
        with session_scope(self.engine) as s:
            p = s.get(Problem, problem_id)
            if p.upstream_status != UpstreamStatus.open:
                transition(s, task_id, S.ABORTED, pause_reason="solved upstream before submission")
                p.local_status = LocalStatus.solved_upstream
                return S.ABORTED
            if p.foreign_open_prs:
                transition(s, task_id, S.ABORTED,
                           pause_reason=f"foreign open PR before submission: {p.foreign_open_prs[0].get('url')}")
                p.local_status = LocalStatus.available
                return S.ABORTED
        return None

    def _own_open_pr(self, settings: Settings, branch: str) -> dict | None:
        prs = self._retry("list PRs", lambda: self.gh.list_open_prs(settings.upstream_repo))
        for pr in prs:
            login = ((pr.get("author") or {}).get("login") or "").lower()
            if pr.get("headRefName") == branch and login == settings.github_id.lower():
                return pr
        return None

    def submit(self, task_id: uuid.UUID) -> S:
        settings = self._settings_fn()
        with session_scope(self.engine) as s:
            task = s.get(Task, task_id)
            if task.state != S.READY_TO_SUBMIT:
                return S(task.state)
            problem_id, outcome, ws, rounds = task.problem_id, task.outcome, Path(task.workspace_path), task.round
            last = s.scalar(select(Round).where(Round.task_id == task_id).order_by(Round.n.desc()).limit(1))
            check = last.check_result if last is not None else None
        if settings.submit.recheck_upstream and self._sync_fn is not None:
            try:
                self._sync_fn()
            except Exception as exc:  # noqa: BLE001 - any sync failure defers the submission
                return self._defer(task_id, "submit_recheck_failed", {"error": str(exc)[:500]}, RETRY_LATER)
        aborted = self._abort_if_unavailable(task_id, problem_id)
        if aborted is not None:
            return aborted
        if not self.redis_state.pr_rate_allow(settings.submit.max_prs_per_hour, self._clock().timestamp()):
            return self._defer(task_id, "pr_rate_limited", {"max_per_hour": settings.submit.max_prs_per_hour},
                               RATE_RETRY_LATER)
        gid = settings.github_id
        branch = f"submission-{problem_id}"
        rel = f"solutions/{problem_id}/{gid}_submission_{self._clock():%Y%m%d%H%M%S}"
        kind = "proof" if outcome == "proved" else "disproof"
        main_theorem = read_result(ws).main_theorem or ""
        try:
            with mirror_lock(self.mirror.path):
                self._retry("fetch upstream", lambda: (self.mirror.ensure(), self.mirror.fetch_upstream()))
                self.mirror.start_branch(branch)
                copy_submission(ws / "submission", self.mirror.path / rel)
                sha = self.mirror.commit_all(f"Add submission for conjecture {problem_id} ({kind})",
                                             f"{gid} <{gid}@users.noreply.github.com>")
                self._retry("push", lambda: self.mirror.push(branch))
            existing = self._own_open_pr(settings, branch)
            if existing is not None:
                number, url = int(existing["number"]), existing.get("url") or ""
            else:
                body = render_pr_body(
                    kind_title=kind.capitalize(), problem_id=problem_id, verdict=outcome or "", main_theorem=main_theorem,
                    submission_dir=rel, axioms=axioms_from_check(check), prover_model=settings.prover.model,
                    reviewer_model=settings.reviewer.model, rounds=str(rounds))
                number, url = self._retry("create PR", lambda: self.gh.pr_create(
                    settings.upstream_repo, f"{gid}:{branch}", "main", f"{kind.capitalize()} of conjecture {problem_id}",
                    body))
        except (GitError, GhError) as exc:
            return self._defer(task_id, "submit_failed", {"error": str(exc)[:500]}, RETRY_LATER)
        with session_scope(self.engine) as s:
            s.add(Submission(task_id=task_id, problem_id=problem_id, branch=branch, submission_dir=rel,
                             commit_sha=sha, pr_number=number, pr_url=url, pr_state="open"))
            transition(s, task_id, S.SUBMITTED, resume_after=None)
            s.get(Problem, problem_id).local_status = LocalStatus.submitted
        log.info("submitted task %s as PR #%s", task_id, number)
        return S.SUBMITTED
```

- [ ] **Step 6: Replace `src/tlmc/services/submit_wiring.py`**

```python
"""Builds the PR submitter used by workers."""

from __future__ import annotations

from tlmc.config import load_settings
from tlmc.context import AppContext
from tlmc.submitter import PrSubmitter
from tlmc.sync.run import run_sync


def maybe_submitter(ctx: AppContext) -> PrSubmitter | None:
    if ctx.mirror is None or ctx.gh is None:
        return None
    return PrSubmitter(ctx.engine, load_settings, ctx.redis_state, ctx.mirror, ctx.gh,
                       sync_fn=lambda: run_sync(ctx.engine, load_settings(), ctx.mirror, ctx.gh))
```

- [ ] **Step 7: Run tests to verify they pass**

Run: `TLMC_TEST_PG_URL='<pg_url>' .venv/bin/pytest -m integration tests/test_submitter.py tests/test_worker.py -v`
Expected: 4 submitter tests pass; worker tests still pass.

- [ ] **Step 8: Commit**

```bash
git add tests/helpers.py templates/pr_body.md src/tlmc/submitter.py src/tlmc/services/submit_wiring.py tests/test_submitter.py
git commit -m "feat: add PR submitter with upstream recheck, rate limit and retries"
```

---

### Task 2: Archive sources and step parsers

**Files:**
- Create: `src/tlmc/archiver/__init__.py` (empty), `src/tlmc/archiver/sources.py`, `src/tlmc/archiver/steps.py`, `tests/test_archiver_sources.py`

**Interfaces:**
- Produces:
  - `sources.copy_file(src: Path, dst: Path) -> bool`, `copy_tree(src: Path, dst: Path) -> bool`
  - `sources.export_zcode_session(db: Path, session_id: str, since: datetime | None, out_dir: Path) -> list[dict]` (writes `messages.jsonl`, `parts.jsonl`; returns part records `{id, message_id, time_created, role, data}`)
  - `sources.copy_zcode_extras(zcode_cli: Path, session_id: str, workspace: Path | None, out_dir: Path, since: datetime | None) -> None`
  - `sources.find_agy_conversation(agy_home: Path, conversation_id: str) -> tuple[Path, Path] | None`, `copy_agy_conversation(agy_home: Path, conversation_id: str, out_dir: Path) -> Path | None`
  - `sources.snapshot_workspace(ws: Path, dst: Path) -> None`
  - `steps.Step(kind: str, content: str, ts: datetime | None)`, `steps.MAX_CHARS = 200_000`, `zcode_steps(parts: list[dict]) -> list[Step]`, `agy_steps(transcript: Path) -> list[Step]`

- [ ] **Step 1: Write the failing test**

```python
import tarfile
from datetime import timedelta
from pathlib import Path

import zstandard

from tests.helpers import make_agy_home, make_zcode_home
from tlmc.archiver.sources import copy_agy_conversation, copy_zcode_extras, export_zcode_session, snapshot_workspace
from tlmc.archiver.steps import MAX_CHARS, agy_steps, zcode_steps
from tlmc.db.session import utcnow

KINDS = ["text", "thinking", "tool_call", "tool_result", "text"]


def test_export_and_parse_zcode(tmp_path: Path):
    start = utcnow() - timedelta(minutes=1)
    ws = tmp_path / "ws-task"
    (ws / ".tlmc" / "logs").mkdir(parents=True)
    (ws / ".tlmc" / "logs" / "zcode-prover-x.out").write_text("{}")
    cli = make_zcode_home(tmp_path / "zc", "sess_1", ws, start)
    out = tmp_path / "out"
    parts = export_zcode_session(cli / "db" / "db.sqlite", "sess_1", start, out)
    assert len(parts) == 5  # the part from the earlier round is excluded
    assert len((out / "messages.jsonl").read_text().splitlines()) == 2
    steps = zcode_steps(parts)
    assert [s.kind for s in steps] == KINDS
    assert steps[0].content == "[user] Prove conjecture 1" and steps[2].content.startswith("Bash ")
    copy_zcode_extras(cli, "sess_1", ws, out, start)
    assert (out / "rollout" / "model-io-sess_1.jsonl").exists()
    assert (out / "memory" / f"{ws.name}-0123456789abcdef" / "MEMORY.md").exists()
    assert (out / "agents" / "sess_1" / "agent.json").exists()
    assert (out / "cli-logs" / "zcode-prover-x.out").exists()


def test_copy_and_parse_agy(tmp_path: Path):
    home = make_agy_home(tmp_path / "agy", "conv-1")
    out = tmp_path / "out"
    transcript = copy_agy_conversation(home, "conv-1", out)
    assert transcript is not None and (out / "conversations" / "conv-1.db").exists()
    steps = agy_steps(transcript)
    assert [s.kind for s in steps] == KINDS
    assert steps[2].content.startswith("run_command ") and steps[1].ts is not None
    assert copy_agy_conversation(home, "missing", tmp_path / "o2") is None


def test_steps_are_cleaned_and_truncated():
    parts = [{"time_created": 1, "role": "assistant", "data": {"type": "text", "text": "a\x00" + "b" * 300_000}}]
    (step,) = zcode_steps(parts)
    assert len(step.content) == MAX_CHARS and "\x00" not in step.content


def test_snapshot_skips_lake_and_session_db(tmp_path: Path):
    ws = tmp_path / "ws"
    (ws / "submission" / "lean" / ".lake" / "build").mkdir(parents=True)
    (ws / "submission" / "lean" / ".lake" / "build" / "x.olean").write_text("x")
    (ws / "submission" / "lean" / "Main.lean").write_text("x")
    (ws / ".tlmc").mkdir()
    (ws / ".tlmc" / "zcode-db.sqlite").write_text("db")
    dst = tmp_path / "snap.tar.zst"
    snapshot_workspace(ws, dst)
    with open(dst, "rb") as fh, zstandard.ZstdDecompressor().stream_reader(fh) as zr, \
            tarfile.open(fileobj=zr, mode="r|") as tar:
        names = [m.name for m in tar]
    assert "ws/submission/lean/Main.lean" in names
    assert not any(".lake" in n or "zcode-db" in n for n in names)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_archiver_sources.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tlmc.archiver'`.

- [ ] **Step 3: Implement `src/tlmc/archiver/sources.py`** (`src/tlmc/archiver/__init__.py` is empty)

```python
"""Read-only export of agent context from ZCode and agy storage (spec §9.1)."""

from __future__ import annotations

import json
import shutil
import sqlite3
import tarfile
from contextlib import closing
from datetime import datetime
from pathlib import Path

import zstandard

SNAPSHOT_SKIP = {".lake", "zcode-db.sqlite", "zcode-db.sqlite-wal", "zcode-db.sqlite-shm"}


def copy_file(src: Path, dst: Path) -> bool:
    if not src.is_file():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return True


def copy_tree(src: Path, dst: Path) -> bool:
    if not src.is_dir():
        return False
    shutil.copytree(src, dst, dirs_exist_ok=True, symlinks=True)
    return True


def export_zcode_session(db: Path, session_id: str, since: datetime | None, out_dir: Path) -> list[dict]:
    """Export the message/part rows written since `since` (one agent run) as JSONL."""
    since_ms = int(since.timestamp() * 1000) - 5000 if since else 0
    with closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)) as c:
        msgs = c.execute(
            "select id, time_created, data from message where session_id = ? and time_created >= ? "
            "order by time_created, id", (session_id, since_ms)).fetchall()
        parts = c.execute(
            "select id, message_id, time_created, data from part where session_id = ? and time_created >= ? "
            "order by time_created, id", (session_id, since_ms)).fetchall()
    out_dir.mkdir(parents=True, exist_ok=True)
    roles: dict[str, str | None] = {}
    with (out_dir / "messages.jsonl").open("w", encoding="utf-8") as fh:
        for mid, ts, data in msgs:
            d = json.loads(data)
            roles[mid] = d.get("role")
            fh.write(json.dumps({"id": mid, "time_created": ts, "data": d}, ensure_ascii=False) + "\n")
    records: list[dict] = []
    with (out_dir / "parts.jsonl").open("w", encoding="utf-8") as fh:
        for pid, mid, ts, data in parts:
            rec = {"id": pid, "message_id": mid, "time_created": ts, "role": roles.get(mid), "data": json.loads(data)}
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            records.append(rec)
    return records


def copy_zcode_extras(zcode_cli: Path, session_id: str, workspace: Path | None, out_dir: Path,
                      since: datetime | None) -> None:
    """Copy the rollout file, sub-agent/artifact dirs, project memory and CLI logs of one run."""
    name = f"model-io-{session_id}.jsonl"
    copy_file(zcode_cli / "rollout" / name, out_dir / "rollout" / name)
    for sub in ("agents", "artifacts"):
        copy_tree(zcode_cli / sub / session_id, out_dir / sub / session_id)
    if workspace is None:
        return
    projects = zcode_cli / "memories" / "projects"
    if projects.is_dir():
        for d in sorted(projects.iterdir()):
            if d.is_dir() and d.name.startswith(workspace.name):
                copy_tree(d, out_dir / "memory" / d.name)
    logs = workspace / ".tlmc" / "logs"
    if logs.is_dir():
        cutoff = since.timestamp() - 5 if since else 0
        for f in sorted(logs.glob("zcode-*")):
            if f.stat().st_mtime >= cutoff:
                copy_file(f, out_dir / "cli-logs" / f.name)


def find_agy_conversation(agy_home: Path, conversation_id: str) -> tuple[Path, Path] | None:
    for base in ("antigravity", "antigravity-cli"):
        brain = agy_home / base / "brain" / conversation_id
        if brain.is_dir():
            return brain, agy_home / base / "conversations" / f"{conversation_id}.db"
    return None


def copy_agy_conversation(agy_home: Path, conversation_id: str, out_dir: Path) -> Path | None:
    """Copy the brain dir and conversation DB; return the archived transcript path."""
    found = find_agy_conversation(agy_home, conversation_id)
    if found is None:
        return None
    brain, db = found
    copy_tree(brain, out_dir / "brain")
    copy_file(db, out_dir / "conversations" / db.name)
    transcript = out_dir / "brain" / ".system_generated" / "logs" / "transcript_full.jsonl"
    return transcript if transcript.exists() else None


def _snapshot_filter(ti: tarfile.TarInfo) -> tarfile.TarInfo | None:
    return None if SNAPSHOT_SKIP.intersection(Path(ti.name).parts) else ti


def snapshot_workspace(ws: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    with open(dst, "wb") as fh:
        with zstandard.ZstdCompressor(level=10).stream_writer(fh, closefd=False) as zw:
            with tarfile.open(fileobj=zw, mode="w|") as tar:
                tar.add(ws, arcname=ws.name, filter=_snapshot_filter)
```

- [ ] **Step 4: Implement `src/tlmc/archiver/steps.py`**

```python
"""Turns exported transcripts into searchable steps (agent_steps)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

MAX_CHARS = 200_000  # keeps each tsvector far below PostgreSQL's 1 MB limit


@dataclass
class Step:
    kind: str  # thinking | text | tool_call | tool_result
    content: str
    ts: datetime | None = None


def _dump(value) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _finish(steps: list[Step]) -> list[Step]:
    out: list[Step] = []
    for st in steps:
        text = st.content.replace("\x00", "")[:MAX_CHARS]
        if text.strip():
            out.append(Step(st.kind, text, st.ts))
    return out


def zcode_steps(parts: list[dict]) -> list[Step]:
    steps: list[Step] = []
    for rec in parts:
        d = rec.get("data") or {}
        ts = datetime.fromtimestamp(rec["time_created"] / 1000, UTC) if rec.get("time_created") else None
        kind = d.get("type")
        if kind == "reasoning":
            steps.append(Step("thinking", d.get("text") or "", ts))
        elif kind == "text":
            prefix = "[user] " if rec.get("role") == "user" else ""
            steps.append(Step("text", prefix + (d.get("text") or ""), ts))
        elif kind == "tool":
            state = d.get("state") or {}
            steps.append(Step("tool_call", f"{d.get('tool')} {_dump(state.get('input'))}", ts))
            if state.get("output") is not None:
                steps.append(Step("tool_result", _dump(state["output"]), ts))
    return _finish(steps)


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def agy_steps(transcript: Path) -> list[Step]:
    steps: list[Step] = []
    for line in transcript.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        ts = _parse_ts(d.get("created_at"))
        typ = d.get("type")
        if typ == "USER_INPUT":
            steps.append(Step("text", "[user] " + _dump(d.get("content") or ""), ts))
        elif typ == "PLANNER_RESPONSE":
            steps.append(Step("thinking", _dump(d.get("thinking") or ""), ts))
            steps.append(Step("text", _dump(d.get("content") or ""), ts))
            for call in d.get("tool_calls") or []:
                steps.append(Step("tool_call", f"{call.get('name')} {_dump(call.get('args'))}", ts))
        elif d.get("content"):
            steps.append(Step("tool_result", _dump(d["content"]), ts))
    return _finish(steps)
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_archiver_sources.py -v`
Expected: 4 passed.

- [ ] **Step 6: Commit**

```bash
git add src/tlmc/archiver tests/test_archiver_sources.py
git commit -m "feat: add archive exporters for ZCode/agy context and step parsers"
```

---

### Task 3: Archive service

**Files:**
- Create: `src/tlmc/archiver/service.py`, `tests/test_archiver_service.py`

**Interfaces:**
- Consumes: Task 2 functions, `AgentRun`, `AgentStep`, `Artifact`, `Round`, `Task`, `RedisState.archive_pop/archive_enqueue`, `add_event`.
- Produces: `ArchiveRoots(archive: Path, zcode_cli: Path, agy_home: Path)`; `classify(rel: Path) -> str`; `round_dir(roots, run, problem_id) -> Path`; `archive_run(engine, run_id: int, roots: ArchiveRoots) -> int` (number of archived files; idempotent); `backfill(engine, rs, older_than=timedelta(minutes=10)) -> int`; `archiver_tick(engine, rs, roots, timeout: int = 5) -> bool`.

- [ ] **Step 1: Write the failing test**

```python
from datetime import timedelta
from pathlib import Path

import fakeredis
import pytest

from tests.helpers import make_agy_home, make_zcode_home, new_task, seed_problems
from tlmc.archiver.service import ArchiveRoots, archive_run, archiver_tick, backfill
from tlmc.db.models import AgentRun, AgentStep, Artifact, Round, Task
from tlmc.db.session import session_scope, utcnow
from tlmc.redis_state import RedisState

pytestmark = pytest.mark.integration
PID = "00000000001"
KINDS = ["text", "thinking", "tool_call", "tool_result", "text"]


def test_archive_zcode_and_agy_runs(engine, tmp_path: Path):
    start = utcnow() - timedelta(minutes=1)
    seed_problems(engine, [PID])
    tid = new_task(engine, PID)
    ws = tmp_path / "runs" / PID / str(tid)
    (ws / "submission" / "lean" / ".lake").mkdir(parents=True)
    (ws / "submission" / "lean" / "Main.lean").write_text("theorem x : True := trivial")
    (ws / "result.json").write_text("{}")
    (ws / ".tlmc" / "logs").mkdir(parents=True)
    (ws / ".tlmc" / "logs" / "zcode-prover-1.out").write_text("{}")
    sb = tmp_path / "reviews" / str(tid) / "round-1"
    sb.mkdir(parents=True)
    (sb.parent / "logs-1").mkdir()
    (sb.parent / "logs-1" / "agy.out").write_text("{}")
    roots = ArchiveRoots(tmp_path / "archive", make_zcode_home(tmp_path / "zc", "sess_1", ws, start),
                         make_agy_home(tmp_path / "agy", "conv-1"))
    with session_scope(engine) as s:
        s.get(Task, tid).workspace_path = str(ws)
        s.add(Round(task_id=tid, n=1, status="accepted", check_result={"ok": True, "items": []},
                    review_verdict={"pass": True}))
        z = AgentRun(task_id=tid, round_n=1, agent="zcode", role="prover", session_id="sess_1", command=["zcode"],
                     cwd=str(ws), started_at=start, ended_at=utcnow())
        a = AgentRun(task_id=tid, round_n=1, agent="agy", role="reviewer", session_id="conv-1", command=["agy"],
                     cwd=str(sb), started_at=start, ended_at=utcnow())
        s.add_all([z, a])
        s.flush()
        zid, aid = z.id, a.id
    assert archive_run(engine, zid, roots) > 0
    assert archive_run(engine, aid, roots) > 0
    n_again = archive_run(engine, zid, roots)
    with session_scope(engine) as s:
        zsteps = s.query(AgentStep).filter_by(agent_run_id=zid).order_by(AgentStep.step_idx).all()
        assert [x.kind for x in zsteps] == KINDS
        asteps = s.query(AgentStep).filter_by(agent_run_id=aid).order_by(AgentStep.step_idx).all()
        assert [x.kind for x in asteps] == KINDS
        zkinds = {x.kind for x in s.query(Artifact).filter_by(agent_run_id=zid)}
        assert {"transcript", "rollout", "memory", "agent_log", "workspace_snapshot", "review"} <= zkinds
        assert s.query(Artifact).filter_by(agent_run_id=zid).count() == n_again
        akinds = {x.kind for x in s.query(Artifact).filter_by(agent_run_id=aid)}
        assert {"transcript", "agent_state", "agent_log", "review"} <= akinds
        run = s.get(AgentRun, zid)
        assert run.archived and run.archive_path.endswith(f"{PID}/{tid}/round-1")
    assert (roots.archive / PID / str(tid) / "round-1" / "workspace" / f"run-{zid}.tar.zst").exists()


def test_archiver_tick_and_backfill(engine, tmp_path: Path):
    seed_problems(engine, [PID])
    tid = new_task(engine, PID)
    with session_scope(engine) as s:
        run = AgentRun(task_id=tid, round_n=1, agent="zcode", role="prover", command=["zcode"],
                       started_at=utcnow() - timedelta(hours=2), ended_at=utcnow() - timedelta(hours=1))
        s.add(run)
        s.flush()
        rid = run.id
    rs = RedisState(fakeredis.FakeRedis())
    assert backfill(engine, rs) == 1
    roots = ArchiveRoots(tmp_path / "archive", tmp_path / "zc", tmp_path / "agy")
    assert archiver_tick(engine, rs, roots, timeout=1) is True
    assert archiver_tick(engine, rs, roots, timeout=1) is False
    with session_scope(engine) as s:
        assert s.get(AgentRun, rid).archived
```

- [ ] **Step 2: Run test to verify it fails**

Run: `TLMC_TEST_PG_URL='<pg_url>' .venv/bin/pytest -m integration tests/test_archiver_service.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tlmc.archiver.service'`.

- [ ] **Step 3: Implement `src/tlmc/archiver/service.py`**

```python
"""Archive service: copies agent context into var/archive and indexes it (spec §9)."""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from sqlalchemy import Engine, delete, select

from tlmc.archiver.sources import (copy_agy_conversation, copy_file, copy_zcode_extras, export_zcode_session,
                                   snapshot_workspace)
from tlmc.archiver.steps import Step, agy_steps, zcode_steps
from tlmc.db.models import AgentRun, AgentStep, Artifact, Round, Task
from tlmc.db.repo import add_event
from tlmc.db.session import session_scope, utcnow
from tlmc.redis_state import RedisState

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 3


@dataclass
class ArchiveRoots:
    archive: Path
    zcode_cli: Path
    agy_home: Path


def classify(rel: Path) -> str:
    top, name = rel.parts[0], rel.parts[-1]
    if top in ("messages.jsonl", "parts.jsonl"):
        return "transcript"
    if top == "brain":
        return "transcript" if name == "transcript_full.jsonl" else "agent_state"
    if top == "rollout":
        return "rollout"
    if top == "memory":
        return "memory"
    if top == "cli-logs":
        return "agent_log"
    return "agent_state"


def _collect(out: Path) -> list[tuple[Path, str]]:
    if not out.is_dir():
        return []
    return [(p, classify(p.relative_to(out))) for p in sorted(out.rglob("*")) if p.is_file()]


def _sha256(path: Path) -> tuple[str, int]:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest(), path.stat().st_size


def round_dir(roots: ArchiveRoots, run: AgentRun, problem_id: str | None) -> Path:
    if run.task_id is None or problem_id is None:
        return roots.archive / "triage" / f"run-{run.id}"
    return roots.archive / problem_id / str(run.task_id) / f"round-{run.round_n or 0}"


def archive_run(engine: Engine, run_id: int, roots: ArchiveRoots) -> int:
    with session_scope(engine) as s:
        run = s.get(AgentRun, run_id)
        if run is None:
            return 0
        task = s.get(Task, run.task_id) if run.task_id else None
        rnd = (s.scalar(select(Round).where(Round.task_id == run.task_id, Round.n == run.round_n))
               if task is not None else None)
        round_info = ({"n": rnd.n, "status": rnd.status, "check_result": rnd.check_result,
                       "review_verdict": rnd.review_verdict, "review_report_path": rnd.review_report_path,
                       "gemini_conversation_id": rnd.gemini_conversation_id} if rnd is not None else None)
    base = round_dir(roots, run, task.problem_id if task else None)
    tag = f"run-{run.id}"
    cwd = Path(run.cwd) if run.cwd else None
    files: list[tuple[Path, str]] = []
    steps: list[Step] = []
    if run.agent == "zcode" and run.session_id:
        out = base / "zcode" / tag
        task_db = cwd / ".tlmc" / "zcode-db.sqlite" if cwd else None
        db = task_db if task_db is not None and task_db.exists() else roots.zcode_cli / "db" / "db.sqlite"
        if db.exists():
            steps = zcode_steps(export_zcode_session(db, run.session_id, run.started_at, out))
        copy_zcode_extras(roots.zcode_cli, run.session_id, cwd, out, run.started_at)
        files += _collect(out)
    elif run.agent == "agy" and run.session_id:
        out = base / "agy" / tag
        transcript = copy_agy_conversation(roots.agy_home, run.session_id, out)
        if transcript is not None:
            steps = agy_steps(transcript)
        logs = cwd.parent / f"logs-{run.round_n}" if cwd else None
        if logs is not None and logs.is_dir():
            for f in sorted(logs.iterdir()):
                copy_file(f, out / "cli-logs" / f.name)
        files += _collect(out)
    if task is not None and run.role == "prover" and task.workspace_path and Path(task.workspace_path).is_dir():
        snap = base / "workspace" / f"{tag}.tar.zst"
        snapshot_workspace(Path(task.workspace_path), snap)
        files.append((snap, "workspace_snapshot"))
    if round_info is not None:
        chk = base / "checks" / tag / "round.json"
        chk.parent.mkdir(parents=True, exist_ok=True)
        chk.write_text(json.dumps(round_info, indent=2, default=str), encoding="utf-8")
        files.append((chk, "review"))
    with session_scope(engine) as s:
        s.execute(delete(Artifact).where(Artifact.agent_run_id == run_id))
        s.execute(delete(AgentStep).where(AgentStep.agent_run_id == run_id))
        for path, kind in files:
            digest, size = _sha256(path)
            s.add(Artifact(task_id=run.task_id, agent_run_id=run_id, kind=kind, path=str(path),
                           sha256=digest, bytes=size))
        s.add_all(AgentStep(agent_run_id=run_id, step_idx=i, kind=st.kind, content=st.content, ts=st.ts)
                  for i, st in enumerate(steps))
        r = s.get(AgentRun, run_id)
        r.archived, r.archive_path = True, str(base)
    return len(files)


def backfill(engine: Engine, rs: RedisState, older_than: timedelta = timedelta(minutes=10)) -> int:
    """Enqueue finished runs that were never archived (e.g. archiver was down)."""
    cutoff = utcnow() - older_than
    with session_scope(engine) as s:
        ids = list(s.scalars(select(AgentRun.id).where(
            AgentRun.archived.is_(False), AgentRun.ended_at.is_not(None), AgentRun.ended_at < cutoff)))
    for run_id in ids:
        rs.archive_enqueue({"agent_run_id": run_id})
    return len(ids)


def archiver_tick(engine: Engine, rs: RedisState, roots: ArchiveRoots, timeout: int = 5) -> bool:
    job = rs.archive_pop(timeout)
    if job is None:
        return False
    run_id = int(job["agent_run_id"])
    try:
        n = archive_run(engine, run_id, roots)
        log.info("archived agent run %s (%d files)", run_id, n)
    except Exception as exc:  # noqa: BLE001 - one bad run must not stop the archiver
        attempts = int(job.get("attempts", 0)) + 1
        log.exception("archiving agent run %s failed (attempt %d)", run_id, attempts)
        with session_scope(engine) as s:
            add_event(s, "archive_failed", {"agent_run_id": run_id, "attempt": attempts, "error": str(exc)[:500]})
        if attempts < MAX_ATTEMPTS:
            rs.archive_enqueue({"agent_run_id": run_id, "attempts": attempts})
    return True
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `TLMC_TEST_PG_URL='<pg_url>' .venv/bin/pytest -m integration tests/test_archiver_service.py -v`
Expected: 2 passed.

- [ ] **Step 5: Commit**

```bash
git add src/tlmc/archiver/service.py tests/test_archiver_service.py
git commit -m "feat: add archive service with artifact index and step indexing"
```

---

### Task 4: `tlmc ctx` queries and CLI

**Files:**
- Create: `src/tlmc/ctx.py`, `tests/test_ctx.py`
- Modify: `src/tlmc/cli.py` (append `ctx` sub-app above `if __name__ == "__main__":`)

**Interfaces:**
- Consumes: models, `func.plainto_tsquery`, `func.ts_headline`, `func.ts_rank`.
- Produces: `Hit(run_id, step_idx, kind, agent, role, problem_id, task_id, round_n, snippet)`; `search(s, query, problem=None, task=None, agent=None, kind=None, limit=20) -> list[Hit]`; `parse_range(spec: str | None) -> tuple[int | None, int | None]`; `show(s, run_id, start=None, end=None) -> tuple[AgentRun | None, list[AgentStep]]`; `history(s, problem_id) -> str`; `files(s, task_id: str) -> list[Artifact]`; CLI `tlmc ctx search|show|history|files`.

- [ ] **Step 1: Write the failing test**

```python
import fakeredis
import pytest
from typer.testing import CliRunner

import tlmc.cli as cli
from tests.helpers import new_task, seed_problems
from tlmc import ctx
from tlmc.config import load_settings, repo_root
from tlmc.context import AppContext
from tlmc.db.models import AgentRun, AgentStep, Artifact, Round
from tlmc.db.session import session_scope, utcnow
from tlmc.redis_state import RedisState

pytestmark = pytest.mark.integration
PID = "00000000001"


def seed(engine):
    seed_problems(engine, [PID])
    tid = new_task(engine, PID)
    with session_scope(engine) as s:
        s.add(Round(task_id=tid, n=1, status="rejected_review", check_result={"ok": True, "items": []},
                    review_verdict={"pass": False, "compiled": True, "semantic_match": False, "format_ok": True,
                                    "issues": [{"severity": "major", "location": "Main.lean",
                                                "description": "statement is weaker", "fix_hint": "quantify over all n"}],
                                    "summary": "weak statement"}))
        run = AgentRun(task_id=tid, round_n=1, agent="zcode", role="prover", session_id="sess_1",
                       command=["zcode"], started_at=utcnow())
        s.add(run)
        s.flush()
        s.add_all([AgentStep(agent_run_id=run.id, step_idx=0, kind="thinking", content="Try a counterexample with n = 7"),
                   AgentStep(agent_run_id=run.id, step_idx=1, kind="text", content="The counterexample works")])
        s.add(Artifact(task_id=tid, agent_run_id=run.id, kind="transcript", path="/var/archive/x/parts.jsonl",
                       sha256="0" * 64, bytes=1))
        rid = run.id
    return tid, rid


def test_search_show_history_files(engine):
    tid, rid = seed(engine)
    with session_scope(engine) as s:
        hits = ctx.search(s, "counterexample", problem=PID)
        assert {h.step_idx for h in hits} == {0, 1}
        assert all("<<counterexample>>" in h.snippet.lower() for h in hits)
        assert [h.step_idx for h in ctx.search(s, "counterexample", kind="thinking")] == [0]
        assert ctx.search(s, "counterexample", agent="agy") == []
        assert ctx.search(s, "counterexample", task=str(tid))[0].problem_id == PID
        run, steps = ctx.show(s, rid, *ctx.parse_range("1..1"))
        assert run.session_id == "sess_1" and [x.step_idx for x in steps] == [1]
        h = ctx.history(s, PID)
        assert "rejected_review" in h and "[major] Main.lean: statement is weaker" in h
        assert f"#{rid} prover/zcode" in h
        assert [a.kind for a in ctx.files(s, str(tid))] == ["transcript"]
    assert ctx.parse_range("..5") == (None, 5) and ctx.parse_range(None) == (None, None)


def test_ctx_cli(engine, monkeypatch):
    tid, rid = seed(engine)
    c = AppContext(load_settings(repo_root() / "config.json"), None, engine, RedisState(fakeredis.FakeRedis()),
                   None, None)
    monkeypatch.setattr(cli, "build_context", lambda: c)
    r = CliRunner()
    out = r.invoke(cli.app, ["ctx", "search", "counterexample", "--problem", PID])
    assert out.exit_code == 0 and f"run {rid} step 0" in out.stdout
    assert "Try a counterexample" in r.invoke(cli.app, ["ctx", "show", str(rid)]).stdout
    assert "History of conjecture" in r.invoke(cli.app, ["ctx", "history", PID]).stdout
    assert "parts.jsonl" in r.invoke(cli.app, ["ctx", "files", str(tid)]).stdout
```

- [ ] **Step 2: Run test to verify it fails**

Run: `TLMC_TEST_PG_URL='<pg_url>' .venv/bin/pytest -m integration tests/test_ctx.py -v`
Expected: FAIL with `ImportError: cannot import name 'ctx' from 'tlmc'`.

- [ ] **Step 3: Implement `src/tlmc/ctx.py`**

```python
"""Read-only queries over archived agent context (`tlmc ctx`, spec §9.2)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tlmc.db.models import AgentRun, AgentStep, Artifact, Problem, Round, Submission, Task

HEADLINE_OPTS = "MaxFragments=2, MaxWords=25, MinWords=8, StartSel=<<, StopSel=>>"


@dataclass
class Hit:
    run_id: int
    step_idx: int
    kind: str
    agent: str
    role: str
    problem_id: str | None
    task_id: str | None
    round_n: int | None
    snippet: str


def search(s: Session, query: str, problem: str | None = None, task: str | None = None,
           agent: str | None = None, kind: str | None = None, limit: int = 20) -> list[Hit]:
    q = func.plainto_tsquery("simple", query)
    rank = func.ts_rank(AgentStep.tsv, q)
    inner = (select(AgentStep.id.label("sid"), rank.label("rank"))
             .join(AgentRun, AgentRun.id == AgentStep.agent_run_id)
             .outerjoin(Task, Task.id == AgentRun.task_id)
             .where(AgentStep.tsv.op("@@")(q)))
    if problem:
        inner = inner.where(Task.problem_id == problem)
    if task:
        inner = inner.where(AgentRun.task_id == uuid.UUID(task))
    if agent:
        inner = inner.where(AgentRun.agent == agent)
    if kind:
        inner = inner.where(AgentStep.kind == kind)
    top = inner.order_by(rank.desc(), AgentStep.id.desc()).limit(limit).subquery()
    rows = s.execute(
        select(AgentStep.agent_run_id, AgentStep.step_idx, AgentStep.kind, AgentRun.agent, AgentRun.role,
               Task.problem_id, AgentRun.task_id, AgentRun.round_n,
               func.ts_headline("simple", AgentStep.content, q, HEADLINE_OPTS))
        .join(top, top.c.sid == AgentStep.id)
        .join(AgentRun, AgentRun.id == AgentStep.agent_run_id)
        .outerjoin(Task, Task.id == AgentRun.task_id)
        .order_by(top.c.rank.desc(), AgentStep.id.desc())
    ).all()
    return [Hit(r[0], r[1], r[2], r[3], r[4], r[5], str(r[6]) if r[6] else None, r[7], r[8]) for r in rows]


def parse_range(spec: str | None) -> tuple[int | None, int | None]:
    if not spec:
        return None, None
    a, _, b = spec.partition("..")
    return (int(a) if a else None, int(b) if b else None)


def show(s: Session, run_id: int, start: int | None = None,
         end: int | None = None) -> tuple[AgentRun | None, list[AgentStep]]:
    q = select(AgentStep).where(AgentStep.agent_run_id == run_id)
    if start is not None:
        q = q.where(AgentStep.step_idx >= start)
    if end is not None:
        q = q.where(AgentStep.step_idx <= end)
    return s.get(AgentRun, run_id), list(s.scalars(q.order_by(AgentStep.step_idx)))


def _check_line(check: dict | None) -> str | None:
    if not check:
        return None
    if check.get("ok"):
        return "check: ok"
    failed = [i.get("name") for i in check.get("items", []) if not i.get("ok")]
    return f"check: failed ({', '.join(failed)})"


def _verdict_lines(v: dict | None) -> list[str]:
    if not v:
        return []
    lines = [f"review: pass={v.get('pass')} compiled={v.get('compiled')} "
             f"semantic_match={v.get('semantic_match')} format_ok={v.get('format_ok')}",
             f"summary: {v.get('summary', '')}"]
    for i in v.get("issues") or []:
        hint = f" (fix: {i['fix_hint']})" if i.get("fix_hint") else ""
        lines.append(f"  - [{i.get('severity')}] {i.get('location')}: {i.get('description')}{hint}")
    return lines


def history(s: Session, problem_id: str) -> str:
    p = s.get(Problem, problem_id)
    if p is None:
        return f"problem {problem_id} not found\n"
    out = [f"# History of conjecture {problem_id}", f"upstream: {p.upstream_status}  local: {p.local_status}"]
    if p.unprovable_category:
        out.append(f"unprovable: {p.unprovable_category}  report: {p.unprovable_report_path or '-'}")
    if p.triage_score is not None:
        out.append(f"triage: score={p.triage_score} notes={p.triage_notes}")
    tasks = s.scalars(select(Task).where(Task.problem_id == problem_id).order_by(Task.created_at)).all()
    if not tasks:
        out.append("\nNo previous tasks.")
    for t in tasks:
        out += ["", f"## Task {t.id} — {t.state} (outcome {t.outcome or '-'}, round {t.round}, "
                    f"created {t.created_at:%Y-%m-%d %H:%M}Z)"]
        if t.pause_reason:
            out.append(f"reason: {t.pause_reason}")
        runs = s.scalars(select(AgentRun).where(AgentRun.task_id == t.id).order_by(AgentRun.id)).all()
        for r in s.scalars(select(Round).where(Round.task_id == t.id).order_by(Round.n)):
            out.append(f"### Round {r.n} — {r.status}")
            line = _check_line(r.check_result)
            if line:
                out.append(line)
            out += _verdict_lines(r.review_verdict)
            if r.review_report_path:
                out.append(f"review report: {r.review_report_path}")
            labels = [f"#{x.id} {x.role}/{x.agent}" + (f" session {x.session_id}" if x.session_id else "")
                      for x in runs if x.round_n == r.n]
            if labels:
                out.append("agent runs: " + ", ".join(labels))
        if t.last_feedback:
            out += ["last feedback sent to the prover:", t.last_feedback[:2000]]
        sub = s.scalar(select(Submission).where(Submission.task_id == t.id))
        if sub is not None:
            out.append(f"submission: {sub.submission_dir} PR #{sub.pr_number} {sub.pr_url} ({sub.pr_state})")
    return "\n".join(out) + "\n"


def files(s: Session, task_id: str) -> list[Artifact]:
    return list(s.scalars(select(Artifact).where(Artifact.task_id == uuid.UUID(task_id))
                          .order_by(Artifact.agent_run_id, Artifact.path)))
```

- [ ] **Step 4: Append the `ctx` sub-app to `src/tlmc/cli.py`** (above `if __name__ == "__main__":`)

```python
ctx_app = typer.Typer(help="Read-only queries over archived agent context")
app.add_typer(ctx_app, name="ctx")


@ctx_app.command("search")
def ctx_search(
    query: str,
    problem: str | None = typer.Option(None, "--problem", help="11-digit problem id"),
    task: str | None = typer.Option(None, "--task", help="task uuid"),
    agent: str | None = typer.Option(None, "--agent", help="zcode | agy"),
    kind: str | None = typer.Option(None, "--kind", help="thinking | text | tool_call | tool_result"),
    limit: int = typer.Option(20, "--limit"),
) -> None:
    """Full-text search over all archived agent steps."""
    from tlmc import ctx

    with session_scope(build_context().engine) as s:
        hits = ctx.search(s, query, problem=problem, task=task, agent=agent, kind=kind, limit=limit)
    for h in hits:
        typer.echo(f"run {h.run_id} step {h.step_idx} [{h.kind}] {h.agent}/{h.role} problem {h.problem_id} "
                   f"task {h.task_id} round {h.round_n}\n    {h.snippet}")
    if not hits:
        typer.echo("no matches")


@ctx_app.command("show")
def ctx_show(run_id: int, steps: str | None = typer.Option(None, "--steps", help="range a..b")) -> None:
    """Print the steps of one agent run."""
    from tlmc import ctx

    with session_scope(build_context().engine) as s:
        run, rows = ctx.show(s, run_id, *ctx.parse_range(steps))
    if run is None:
        typer.echo(f"agent run {run_id} not found")
        raise typer.Exit(code=1)
    typer.echo(f"run {run.id} {run.role}/{run.agent} session {run.session_id} task {run.task_id} "
               f"round {run.round_n} archive {run.archive_path}")
    for st in rows:
        typer.echo(f"--- step {st.step_idx} [{st.kind}] {st.ts or ''}\n{st.content}")


@ctx_app.command("history")
def ctx_history(problem_id: str) -> None:
    """All previous attempts on one problem."""
    from tlmc import ctx

    with session_scope(build_context().engine) as s:
        typer.echo(ctx.history(s, problem_id))


@ctx_app.command("files")
def ctx_files(task_id: str) -> None:
    """List archived files of one task."""
    from tlmc import ctx

    with session_scope(build_context().engine) as s:
        rows = ctx.files(s, task_id)
    for a in rows:
        typer.echo(f"run {a.agent_run_id} [{a.kind}] {a.bytes} B {a.path}")
    if not rows:
        typer.echo("no archived files")
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `TLMC_TEST_PG_URL='<pg_url>' .venv/bin/pytest -m integration tests/test_ctx.py -v`
Expected: 2 passed.

- [ ] **Step 6: Commit**

```bash
git add src/tlmc/ctx.py src/tlmc/cli.py tests/test_ctx.py
git commit -m "feat: add tlmc ctx search, show, history and files"
```

---

### Task 5: Triage

**Files:**
- Create: `templates/AGENTS.triage.md`, `src/tlmc/triage.py`, `tests/test_triage.py`
- Create (only if Step 1 says so): `templates/zcode.triage.json`
- Modify: `docs/superpowers/spikes/2026-12-22-spike-results.md` (new section "Triage reasoning level"), `config.json` (only if Step 1 says so)

**Interfaces:**
- Consumes: `AgentRunner`, `AgentRequest`, `FailureKind`, `AgentRun`, `Problem`, `RedisState.archive_enqueue/on_rate_limited`, `add_event`, `templates_dir`.
- Produces: `TriageItem` (pydantic); `TRIAGE_PROMPT`; `unscored_ids(s, limit: int) -> list[str]`; `has_unscored(s) -> bool`; `parse_triage(path: Path, ids: list[str]) -> dict[str, TriageItem]`; `prepare_workspace(base: Path, statements: dict[str, str]) -> Path`; `run_triage_batch(engine, runner, settings, redis_state, base: Path) -> int` (number of problems scored).

- [ ] **Step 1: Verify how a lower reasoning level is applied (live, container)**

S1 established the default (highest) level. Triage wants `triage.reasoning_level` (`low`). Try
the workspace config from S1 Step 3 with the `low` suffix and read the level back:

```bash
ssh -p <ssh-port> root@your-server.example 'mkdir -p /tmp/tlmc-tri/.zcode && cd /tmp/tlmc-tri && \
  printf "%s\n" "{ \"model\": { \"default\": \"account:zai-individual-coding-plan/GLM-5.4\$low\" } }" > .zcode/config.json && \
  zcode -p "Reply with exactly: OK" --cwd /tmp/tlmc-tri --mode yolo --json > out.json 2> err.txt; echo "exit=$?"' && \
ssh -p <ssh-port> root@your-server.example "python3 - <<'EOF'
import sqlite3, json
c = sqlite3.connect('file:/root/.zcode/cli/db/db.sqlite?mode=ro', uri=True)
sid, = c.execute(\"select id from session where directory='/tmp/tlmc-tri' order by time_created desc limit 1\").fetchone()
for (d,) in c.execute('select data from message where session_id=? order by time_created', (sid,)):
    m = json.loads(d)
    if m.get('role') == 'user':
        print(json.dumps(m.get('modelSelection'))); break
EOF"
```

Decision (record it in the spike results doc under "Triage reasoning level"):
- If `modelSelection` shows `GLM-5.4` with `reasoningLevel` `low`: save the working JSON as
  `templates/zcode.triage.json` (the triage workspace copies it to `.zcode/config.json`) and keep
  `triage.reasoning_level = "low"`.
- Otherwise (the key is ignored or rejected): do not create the file and set
  `"triage": {"enabled": true, "batch_size": 50, "reasoning_level": "max"}` in `config.json`, so
  the runner's model/level guard matches what ZCode actually uses.

- [ ] **Step 2: Write `templates/AGENTS.triage.md`**

````markdown
# Triage batch — The Last Math Competition

Each file in `problems/` is one conjecture (`<id>.md`). Do **not** try to solve them; spend a
few minutes per problem to estimate how promising it is to attempt a complete, machine-checked
proof or disproof (Lean 4 + Mathlib) now.

For every problem estimate:

- `well_defined` (bool): the statement is precise enough to formalize faithfully.
- `likely_false` (bool): you suspect a counterexample exists.
- `small_counterexample_hint` (string): a concrete candidate counterexample or search idea, or `""`.
- `est_difficulty`: one of `"easy"`, `"medium"`, `"hard"`, `"very_hard"`.
- `score` (number in [0, 1]): high means well-defined, likely quick to settle, and formalizable
  with existing Mathlib.

Quick computations (for example a small Python search) are allowed. Write the answers to
`triage.json` in this directory as a JSON array with exactly one object per problem:

```json
[{"id": "00000000001", "well_defined": true, "likely_false": false,
  "small_counterexample_hint": "", "est_difficulty": "hard", "score": 0.2}]
```
````

- [ ] **Step 3: Write the failing test `tests/test_triage.py`**

```python
import json
from pathlib import Path

import fakeredis
import pytest

from tests.helpers import seed_problems
from tlmc.agents.base import FailureKind
from tlmc.agents.fake import FakeAgentRunner, fail_result, ok_result
from tlmc.config import load_settings, repo_root
from tlmc.db.models import AgentRun, Event, Problem
from tlmc.db.session import session_scope
from tlmc.redis_state import RedisState
from tlmc.triage import has_unscored, run_triage_batch

pytestmark = pytest.mark.integration
IDS = ["00000000001", "00000000002", "00000000003"]


def test_triage_batch_scores_problems(engine, tmp_path: Path):
    seed_problems(engine, IDS)

    def step(req):
        assert sorted(p.stem for p in (req.cwd / "problems").glob("*.md")) == IDS
        assert "triage.json" in (req.cwd / "AGENTS.md").read_text()
        (req.cwd / "triage.json").write_text(json.dumps([
            {"id": IDS[0], "well_defined": True, "likely_false": True, "small_counterexample_hint": "n=7",
             "est_difficulty": "easy", "score": 0.9},
            {"id": IDS[1], "well_defined": False, "likely_false": False, "est_difficulty": "very_hard", "score": 0.05},
            {"id": "99999999999", "well_defined": True, "likely_false": True, "est_difficulty": "easy", "score": 1.0},
            {"id": IDS[2], "score": "bad"},
        ]))
        return ok_result("zcode", session_id="sess_t")

    rs = RedisState(fakeredis.FakeRedis())
    settings = load_settings(repo_root() / "config.json")
    assert run_triage_batch(engine, FakeAgentRunner("zcode", [step]), settings, rs, tmp_path / "triage") == 2
    with session_scope(engine) as s:
        p1 = s.get(Problem, IDS[0])
        assert p1.triage_score == 0.9 and p1.triage_notes["small_counterexample_hint"] == "n=7"
        p3 = s.get(Problem, IDS[2])
        assert p3.triage_score == 0.0 and p3.triage_notes["missing"] is True
        assert s.get(Problem, "99999999999") is None
        run = s.query(AgentRun).filter_by(role="triage").one()
        assert run.task_id is None and run.session_id == "sess_t"
        assert not has_unscored(s)
        run_id = run.id
    assert rs.archive_pop(timeout=1) == {"agent_run_id": run_id}


def test_triage_failure_leaves_scores_empty(engine, tmp_path: Path):
    seed_problems(engine, IDS[:1])
    runner = FakeAgentRunner("zcode", [lambda r: fail_result("zcode", FailureKind.quota, "1310")])
    settings = load_settings(repo_root() / "config.json")
    assert run_triage_batch(engine, runner, settings, RedisState(fakeredis.FakeRedis()), tmp_path / "t") == 0
    with session_scope(engine) as s:
        assert s.get(Problem, IDS[0]).triage_score is None
        assert s.query(Event).filter_by(type="triage_failed").count() == 1
```

- [ ] **Step 4: Run test to verify it fails**

Run: `TLMC_TEST_PG_URL='<pg_url>' .venv/bin/pytest -m integration tests/test_triage.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tlmc.triage'`.

- [ ] **Step 5: Implement `src/tlmc/triage.py`**

```python
"""Optional low-effort triage of open problems (spec §6.2)."""

from __future__ import annotations

import json
import logging
import shutil
import uuid
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import Engine, Select, cast, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from tlmc.agents.base import AgentRequest, AgentRunner, FailureKind
from tlmc.config import Settings
from tlmc.db.models import AgentRun, Problem
from tlmc.db.repo import add_event
from tlmc.db.session import session_scope, utcnow
from tlmc.paths import templates_dir
from tlmc.redis_state import RedisState
from tlmc.states import LocalStatus, UpstreamStatus

log = logging.getLogger(__name__)
TRIAGE_TIMEOUT_S = 4 * 3600
TRIAGE_PROMPT = ("Triage every conjecture in problems/ as described in AGENTS.md and write triage.json in this "
                 "directory. Do not attempt full proofs. Reply DONE when finished.")


class TriageItem(BaseModel):
    id: str
    well_defined: bool
    likely_false: bool
    small_counterexample_hint: str = ""
    est_difficulty: Literal["easy", "medium", "hard", "very_hard"]
    score: float = Field(ge=0, le=1)


def _unscored() -> Select:
    return select(Problem.id).where(
        Problem.upstream_status == UpstreamStatus.open,
        Problem.local_status == LocalStatus.available,
        func.jsonb_array_length(Problem.foreign_open_prs) == 0,
        Problem.triage_score.is_(None),
    )


def unscored_ids(s: Session, limit: int) -> list[str]:
    return list(s.scalars(_unscored().order_by(Problem.id).limit(limit)))


def has_unscored(s: Session) -> bool:
    return s.scalar(_unscored().limit(1)) is not None


def parse_triage(path: Path, ids: list[str]) -> dict[str, TriageItem]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(data, list):
        return {}
    wanted, out = set(ids), {}
    for raw in data:
        try:
            item = TriageItem.model_validate(raw)
        except ValidationError:
            continue
        if item.id in wanted and item.id not in out:
            out[item.id] = item
    return out


def prepare_workspace(base: Path, statements: dict[str, str]) -> Path:
    ws = base / f"batch-{utcnow():%Y%m%dT%H%M%S}-{uuid.uuid4().hex[:8]}"
    (ws / "problems").mkdir(parents=True)
    for pid, md in statements.items():
        (ws / "problems" / f"{pid}.md").write_text(md, encoding="utf-8")
    shutil.copy2(templates_dir() / "AGENTS.triage.md", ws / "AGENTS.md")
    zcode_cfg = templates_dir() / "zcode.triage.json"
    if zcode_cfg.exists():
        (ws / ".zcode").mkdir()
        shutil.copy2(zcode_cfg, ws / ".zcode" / "config.json")
    return ws


def run_triage_batch(engine: Engine, runner: AgentRunner, settings: Settings, redis_state: RedisState,
                     base: Path) -> int:
    with session_scope(engine) as s:
        ids = unscored_ids(s, settings.triage.batch_size)
        statements = {p.id: p.statement_md for p in s.scalars(select(Problem).where(Problem.id.in_(ids)))}
    if not ids:
        return 0
    ws = prepare_workspace(base, statements)
    req = AgentRequest("triage", TRIAGE_PROMPT, ws, TRIAGE_TIMEOUT_S, log_dir=ws / ".tlmc" / "logs")
    res = runner.run(req)
    with session_scope(engine) as s:
        run = AgentRun(task_id=None, round_n=None, agent=res.agent, role="triage", session_id=res.session_id,
                       command=res.command, cwd=str(ws), exit_code=res.exit_code,
                       timed_out=res.failure == FailureKind.timeout, failure_kind=res.failure,
                       failure_code=res.failure_code, input_tokens=res.input_tokens, output_tokens=res.output_tokens,
                       started_at=res.started_at, ended_at=res.ended_at)
        s.add(run)
        s.flush()
        run_id = run.id
    redis_state.archive_enqueue({"agent_run_id": run_id})
    if not res.ok:
        if res.failure == FailureKind.rate_limit and settings.adaptive_concurrency:
            redis_state.on_rate_limited(settings.max_parallel, utcnow().timestamp())
        with session_scope(engine) as s:
            add_event(s, "triage_failed", {"agent_run_id": run_id, "failure": res.failure, "code": res.failure_code})
        return 0
    items = parse_triage(ws / "triage.json", ids)
    if not items:
        with session_scope(engine) as s:
            add_event(s, "triage_unparseable", {"agent_run_id": run_id})
        return 0
    with session_scope(engine) as s:
        for pid in ids:
            p = s.get(Problem, pid)
            item = items.get(pid)
            if item is not None:
                p.triage_score = item.score
                p.triage_notes = {**item.model_dump(), "agent_run_id": run_id}
            else:
                p.triage_score = 0.0
                p.triage_notes = {"missing": True, "agent_run_id": run_id}
        add_event(s, "triage_batch", {"agent_run_id": run_id, "problems": len(ids), "scored": len(items)})
    log.info("triage batch scored %d of %d problems", len(items), len(ids))
    return len(items)
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `TLMC_TEST_PG_URL='<pg_url>' .venv/bin/pytest -m integration tests/test_triage.py -v`
Expected: 2 passed.

- [ ] **Step 7: Commit**

```bash
git add templates/AGENTS.triage.md src/tlmc/triage.py tests/test_triage.py docs/superpowers/spikes/2026-12-22-spike-results.md
git add templates/zcode.triage.json config.json 2>/dev/null || true
git commit -m "feat: add triage batches with structured scoring"
```

---

### Task 6: Process helpers, loop and scheduler

**Files:**
- Create: `src/tlmc/services/procs.py`, `src/tlmc/services/loop.py`, `src/tlmc/services/common.py`, `src/tlmc/services/scheduler.py`, `tests/test_procs_loop.py`, `tests/test_scheduler.py`
- Modify: `src/tlmc/redis_state.py` (add `lock_held`), `tests/test_redis_state.py` (add one test)

**Interfaces:**
- Consumes: `select_candidates`, `create_task`, `add_event`, `effective_pause`, `RedisState.maybe_recover/effective_concurrency/acquire_lock/release_lock/get_pause`, `has_unscored`, quota gate `check(provider) -> QuotaStatus`.
- Produces:
  - `RedisState.lock_held(name: str) -> bool`
  - `procs.pid_alive(pid: int | None, marker: str | None = None) -> bool`, `procs.child_env() -> dict[str, str]`, `procs.Spawner(logs_dir: Path | None = None)` with `spawn_worker(task_id: str) -> int`, `spawn_triage() -> int`, `reap() -> None`
  - `loop.install_stop_handlers(stop: threading.Event) -> None`, `loop.run_loop(name, tick, interval_s, stop, backoff_base: float = 5.0) -> None`
  - `common.ACTIVE_STATES`, `concurrency_limit(settings, rs, now: float) -> int`, `count_active(s) -> int`, `resumable_tasks(s, settings, pause, now) -> list[Task]`
  - `scheduler.SchedulerDeps(engine, settings_fn, redis_state, quota, sync_fn, spawner, clock=utcnow)`, `TickReport(skipped, synced, triage_spawned, dispatched)`, `Scheduler(deps).tick() -> TickReport`, `run_scheduler(scheduler, stop) -> None`, constants `LOOP_S = 60`, `LOCK_TTL_S = 300`, `SYNC_REFRESH = timedelta(minutes=30)`

- [ ] **Step 1: Add the failing Redis test to `tests/test_redis_state.py`**

```python
def test_lock_held(rs):
    assert not rs.lock_held("triage")
    rs.acquire_lock("triage", "a", 60)
    assert rs.lock_held("triage")
```

- [ ] **Step 2: Write the failing test `tests/test_procs_loop.py`**

```python
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from tlmc.services.loop import run_loop
from tlmc.services.procs import Spawner, pid_alive


def test_pid_alive_self_and_dead():
    assert pid_alive(os.getpid())
    assert not pid_alive(None)
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    assert not pid_alive(p.pid)


@pytest.mark.skipif(not Path("/proc").exists(), reason="needs /proc (Linux container)")
def test_pid_alive_detects_zombie_and_marker():
    z = subprocess.Popen([sys.executable, "-c", "pass"])
    time.sleep(0.5)  # exited but not reaped -> zombie
    assert not pid_alive(z.pid)
    z.wait()
    q = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)", "marker-123"])
    try:
        assert pid_alive(q.pid, "marker-123") and not pid_alive(q.pid, "other-task")
    finally:
        q.kill()
        q.wait()


def test_spawner_runs_cli_detached(tmp_path: Path):
    sp = Spawner(logs_dir=tmp_path)
    sp._spawn(["--help"], "help")
    for _ in range(100):
        sp.reap()
        if not sp._children:
            break
        time.sleep(0.1)
    assert "TLMC AutoResolver" in (tmp_path / "help.log").read_text()


def test_run_loop_backs_off_and_stops():
    stop = threading.Event()
    calls = []

    def tick():
        calls.append(time.monotonic())
        if len(calls) == 1:
            raise RuntimeError("boom")
        stop.set()

    run_loop("t", tick, lambda: 0, stop, backoff_base=0.01)
    assert len(calls) == 2
```

- [ ] **Step 3: Write the failing test `tests/test_scheduler.py`**

```python
import fakeredis
import pytest

from tests.helpers import FakeSpawner, Gate, force_state, new_task, seed_problems
from tlmc.config import load_settings, repo_root
from tlmc.db.models import Event, Task
from tlmc.db.session import session_scope
from tlmc.redis_state import RedisState
from tlmc.services.scheduler import Scheduler, SchedulerDeps
from tlmc.states import Pause

pytestmark = pytest.mark.integration


def cfg(triage=False, **kw):
    s = load_settings(repo_root() / "config.json")
    return s.model_copy(update={"triage": s.triage.model_copy(update={"enabled": triage}), **kw})


def make(engine, settings_obj, gate=None, sync=None):
    rs = RedisState(fakeredis.FakeRedis())
    sp = FakeSpawner()
    deps = SchedulerDeps(engine=engine, settings_fn=lambda: settings_obj, redis_state=rs, quota=gate or Gate(),
                         sync_fn=sync or (lambda: None), spawner=sp)
    return Scheduler(deps), rs, sp


def test_dispatches_up_to_capacity_in_id_order(engine):
    seed_problems(engine, ["00000000003", "00000000001", "00000000002"])
    sch, rs, sp = make(engine, cfg(max_parallel=2))
    rep = sch.tick()
    assert rep.synced and len(rep.dispatched) == 2 and rep.skipped is None
    with session_scope(engine) as s:
        tasks = s.query(Task).all()
        assert sorted(t.problem_id for t in tasks) == ["00000000001", "00000000002"]
        assert all(t.pid == 4242 for t in tasks)
    assert len(sp.workers) == 2
    assert sch.tick().skipped == "no capacity"


def test_pause_quota_and_sync_failure_block_dispatch(engine):
    seed_problems(engine, ["00000000001"])
    sch, rs, sp = make(engine, cfg())
    rs.set_pause(Pause.drain)
    assert sch.tick().skipped == "pause drain"
    sch2, _, sp2 = make(engine, cfg(), gate=Gate({"glm"}))
    assert sch2.tick().skipped == "glm quota: weekly remaining 1%"

    def boom():
        raise RuntimeError("git fetch failed")

    sch3, _, sp3 = make(engine, cfg(), sync=boom)
    assert sch3.tick().skipped == "sync failed"
    assert not (sp.workers or sp2.workers or sp3.workers)
    with session_scope(engine) as s:
        assert s.query(Event).filter_by(type="sync_failed").count() >= 1


def test_resumable_tasks_reserve_capacity_and_triage_takes_a_slot(engine):
    seed_problems(engine, ["00000000001", "00000000002", "00000000003"])
    tid = new_task(engine, "00000000001")
    force_state(engine, tid, "PAUSED_QUOTA", resume_stage="PROVING", resume_after=None)
    sch, rs, sp = make(engine, cfg(max_parallel=2, triage=True))
    rep = sch.tick()
    assert rep.triage_spawned and rep.dispatched == [] and sp.triage == 1
    rs.acquire_lock("triage", "other", 60)
    assert sch.tick().skipped == "no capacity"
    assert sp.triage == 1
```

- [ ] **Step 4: Run tests to verify they fail**

Run: `.venv/bin/pytest tests/test_redis_state.py tests/test_procs_loop.py -v; TLMC_TEST_PG_URL='<pg_url>' .venv/bin/pytest -m integration tests/test_scheduler.py -v`
Expected: `AttributeError: 'RedisState' object has no attribute 'lock_held'`; `ModuleNotFoundError: No module named 'tlmc.services.loop'`; `ModuleNotFoundError: No module named 'tlmc.services.scheduler'`.

- [ ] **Step 5: Add `lock_held` to `RedisState`** (in the `# --- locks` block of `src/tlmc/redis_state.py`, after `release_lock`)

```python
    def lock_held(self, name: str) -> bool:
        return bool(self.r.exists(f"{P}lock:{name}"))
```

- [ ] **Step 6: Implement `src/tlmc/services/procs.py`**

```python
"""Detached child processes (workers, triage) and liveness checks."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from tlmc.config import repo_root
from tlmc.paths import var_dir


def pid_alive(pid: int | None, marker: str | None = None) -> bool:
    """True if `pid` runs and is not a zombie; with /proc, also require `marker` in its command line."""
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    proc = Path(f"/proc/{pid}")
    if proc.exists():
        try:
            if (proc / "stat").read_text().rsplit(")", 1)[1].split()[0] == "Z":
                return False
            if marker and marker not in (proc / "cmdline").read_bytes().decode(errors="replace"):
                return False
        except OSError:
            return False
    return True


def child_env() -> dict[str, str]:
    """Environment for children: the venv's bin dir first so agents can run `tlmc ctx`."""
    env = os.environ.copy()
    env["PATH"] = f"{Path(sys.executable).parent}{os.pathsep}{env.get('PATH', '')}"
    return env


class Spawner:
    def __init__(self, logs_dir: Path | None = None):
        self.logs_dir = logs_dir or var_dir() / "logs"
        self._children: list[subprocess.Popen] = []

    def _spawn(self, args: list[str], log_name: str) -> int:
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        with open(self.logs_dir / f"{log_name}.log", "ab") as log_fh:
            p = subprocess.Popen([sys.executable, "-m", "tlmc.cli", *args], stdin=subprocess.DEVNULL,
                                 stdout=log_fh, stderr=subprocess.STDOUT, start_new_session=True,
                                 env=child_env(), cwd=repo_root())
        self._children.append(p)
        return p.pid

    def spawn_worker(self, task_id: str) -> int:
        return self._spawn(["worker", task_id], f"worker-{task_id}")

    def spawn_triage(self) -> int:
        return self._spawn(["triage-batch"], "triage")

    def reap(self) -> None:
        """Collect exited children so they do not linger as zombies."""
        self._children = [p for p in self._children if p.poll() is None]
```

- [ ] **Step 7: Implement `src/tlmc/services/loop.py`**

```python
"""Long-running loop with graceful shutdown and error back-off."""

from __future__ import annotations

import logging
import signal
import threading
from collections.abc import Callable

log = logging.getLogger(__name__)
MAX_BACKOFF_S = 300.0
DEFAULT_INTERVAL_S = 60.0


def install_stop_handlers(stop: threading.Event) -> None:
    def _handler(signum, _frame):
        log.info("received signal %s, stopping after the current tick", signum)
        stop.set()

    signal.signal(signal.SIGTERM, _handler)
    signal.signal(signal.SIGINT, _handler)


def run_loop(name: str, tick: Callable[[], object], interval_s: Callable[[], float], stop: threading.Event,
             backoff_base: float = 5.0) -> None:
    failures = 0
    while not stop.is_set():
        try:
            tick()
            failures = 0
        except Exception:  # noqa: BLE001 - PostgreSQL/Redis outages must not kill the service
            failures += 1
            log.exception("%s tick failed (%d in a row)", name, failures)
        if failures:
            delay = min(MAX_BACKOFF_S, backoff_base * 2 ** min(failures, 6))
        else:
            try:
                delay = interval_s()
            except Exception:  # noqa: BLE001 - e.g. config.json temporarily invalid
                log.exception("%s: could not compute interval", name)
                delay = DEFAULT_INTERVAL_S
        stop.wait(delay)
```

- [ ] **Step 8: Implement `src/tlmc/services/common.py`**

```python
"""Queries shared by the scheduler and the resumer."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from tlmc.config import Settings
from tlmc.db.models import Task
from tlmc.redis_state import RedisState
from tlmc.states import Pause, TaskState as S

ACTIVE_STATES = (S.QUEUED, S.PROVING, S.CHECKING, S.REVIEWING)


def concurrency_limit(settings: Settings, rs: RedisState, now: float) -> int:
    if not settings.adaptive_concurrency:
        return settings.max_parallel
    return rs.maybe_recover(settings.max_parallel, now)


def count_active(s: Session) -> int:
    return s.scalar(select(func.count()).select_from(Task).where(Task.state.in_(ACTIVE_STATES))) or 0


def resumable_tasks(s: Session, settings: Settings, pause: Pause, now: datetime) -> list[Task]:
    """Tasks the resumer may restart now (they take priority over new problems)."""
    if pause == Pause.stop:
        return []
    conds = [
        and_(Task.state == S.CRASHED, Task.crash_count <= settings.resumer.max_crash_retries),
        and_(Task.state == S.PAUSED_QUOTA, or_(Task.resume_after.is_(None), Task.resume_after <= now)),
    ]
    if pause == Pause.none:
        conds.append(Task.state == S.PAUSED_MANUAL)
    return list(s.scalars(select(Task).where(or_(*conds)).order_by(Task.updated_at)))
```

- [ ] **Step 9: Implement `src/tlmc/services/scheduler.py`**

```python
"""Scheduler service: sync, gate, claim and dispatch (spec §3, §6.1)."""

from __future__ import annotations

import logging
import os
import socket
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import Engine

from tlmc.config import Settings
from tlmc.db.models import Task
from tlmc.db.repo import add_event, create_task, select_candidates
from tlmc.db.session import session_scope, utcnow
from tlmc.pause import effective_pause
from tlmc.redis_state import RedisState
from tlmc.services.common import concurrency_limit, count_active, resumable_tasks
from tlmc.services.loop import run_loop
from tlmc.states import Pause
from tlmc.triage import has_unscored

log = logging.getLogger(__name__)
LOOP_S = 60
LOCK_TTL_S = 300
SYNC_REFRESH = timedelta(minutes=30)


@dataclass
class SchedulerDeps:
    engine: Engine
    settings_fn: Callable[[], Settings]
    redis_state: RedisState
    quota: object
    sync_fn: Callable[[], object]
    spawner: object
    clock: Callable[[], datetime] = utcnow


@dataclass
class TickReport:
    skipped: str | None = None
    synced: bool = False
    triage_spawned: bool = False
    dispatched: list[str] = field(default_factory=list)


class Scheduler:
    def __init__(self, deps: SchedulerDeps):
        self.d = deps
        self._last_sync: datetime | None = None

    def _sync(self, rep: TickReport) -> bool:
        try:
            self.d.sync_fn()
        except Exception as exc:  # noqa: BLE001 - a failed sync must never crash the loop
            log.warning("sync failed: %s", exc)
            with session_scope(self.d.engine) as s:
                add_event(s, "sync_failed", {"error": str(exc)[:500]})
            return False
        self._last_sync = self.d.clock()
        rep.synced = True
        return True

    def _skip(self, rep: TickReport, reason: str) -> TickReport:
        """Skip dispatching, but keep upstream state fresh so running tasks see new solutions."""
        if self._last_sync is None or self.d.clock() - self._last_sync >= SYNC_REFRESH:
            self._sync(rep)
        rep.skipped = reason
        return rep

    def tick(self) -> TickReport:
        d, rep = self.d, TickReport()
        settings, now = d.settings_fn(), d.clock()
        pause = effective_pause(settings.pause, d.redis_state.get_pause())
        if pause != Pause.none:
            return self._skip(rep, f"pause {pause}")
        st = d.quota.check("glm")
        if not st.ok:
            return self._skip(rep, f"glm quota: {st.reason}")
        triage_running = d.redis_state.lock_held("triage")
        with session_scope(d.engine) as s:
            active = count_active(s)
            reserved = len(resumable_tasks(s, settings, pause, now))
        capacity = (concurrency_limit(settings, d.redis_state, now.timestamp())
                    - active - reserved - int(triage_running))
        if capacity <= 0:
            return self._skip(rep, "no capacity")
        if not self._sync(rep):
            rep.skipped = "sync failed"
            return rep
        if settings.triage.enabled and not triage_running:
            with session_scope(d.engine) as s:
                pending = has_unscored(s)
            if pending:
                d.spawner.spawn_triage()
                rep.triage_spawned = True
                capacity -= 1
        if capacity <= 0:
            return rep
        order = "triage" if settings.triage.enabled else "id"
        with session_scope(d.engine) as s:
            task_ids = [create_task(s, pid).id for pid in select_candidates(s, capacity, order)]
        for tid in task_ids:
            pid = d.spawner.spawn_worker(str(tid))
            with session_scope(d.engine) as s:
                s.get(Task, tid).pid = pid
            rep.dispatched.append(str(tid))
        return rep


def run_scheduler(scheduler: Scheduler, stop: threading.Event) -> None:
    rs = scheduler.d.redis_state
    owner = f"{socket.gethostname()}:{os.getpid()}"

    def tick() -> None:
        if not rs.acquire_lock("scheduler", owner, LOCK_TTL_S):
            log.info("scheduler lock is held by another instance")
            return
        rep = scheduler.tick()
        log.info("scheduler tick: %s", rep)
        scheduler.d.spawner.reap()

    try:
        run_loop("scheduler", tick, lambda: LOOP_S, stop)
    finally:
        rs.release_lock("scheduler", owner)
```

- [ ] **Step 10: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_redis_state.py tests/test_procs_loop.py -v && TLMC_TEST_PG_URL='<pg_url>' .venv/bin/pytest -m integration tests/test_scheduler.py -v`
Expected: Redis 8 passed; procs/loop 3 passed + 1 skipped on macOS (4 passed in the container); scheduler 3 passed.

- [ ] **Step 11: Commit**

```bash
git add src/tlmc/redis_state.py src/tlmc/services/procs.py src/tlmc/services/loop.py src/tlmc/services/common.py src/tlmc/services/scheduler.py tests/test_redis_state.py tests/test_procs_loop.py tests/test_scheduler.py
git commit -m "feat: add scheduler service with detached workers and service loop"
```

---

### Task 7: Resumer

**Files:**
- Create: `src/tlmc/services/resumer.py`, `tests/test_resumer.py`

**Interfaces:**
- Consumes: `ACTIVE_STATES`, `concurrency_limit`, `count_active`, `resumable_tasks`, `pid_alive`, `transition`, `set_unprovable`, `add_event`, `effective_pause`, quota gate.
- Produces: `ResumerDeps(engine, settings_fn, redis_state, quota, spawner, clock=utcnow, alive_fn=pid_alive)`; `Resumer(deps).tick() -> dict[str, int]` with keys `crashed`, `failed`, `resumed`, `deferred`, `submits`; constants `CRASH_GRACE = timedelta(minutes=3)`, `SPAWN_LOCK_TTL_S = 180`.

Behavior (spec §8): (1) active tasks idle longer than `CRASH_GRACE` with no heartbeat and no live worker process → `CRASHED` (`crash_count + 1`, `resume_stage` = interrupted stage); (2) `CRASHED` with `crash_count > resumer.max_crash_retries` → `FAILED_CRASH` and the problem becomes `unprovable` / `other` (re-open with `tlmc problem reset`); (3) unless pause is `stop`, respawn workers for resumable tasks within capacity, re-probing quota for `PAUSED_QUOTA` and pushing `resume_after` forward when still blocked; (4) unless `dry_run`, respawn workers for parked `READY_TO_SUBMIT` tasks whose `resume_after` has passed (manual mode: only approved ones). The worker itself performs the `PAUSED_*`/`CRASHED` → `resume_stage` transition.

- [ ] **Step 1: Write the failing test**

```python
from datetime import timedelta

import fakeredis
import pytest

from tests.helpers import FakeSpawner, Gate, force_state, new_task, ready_task, seed_problems
from tlmc.config import load_settings, repo_root
from tlmc.db.models import Problem, Task
from tlmc.db.session import session_scope, utcnow
from tlmc.redis_state import RedisState
from tlmc.services.resumer import Resumer, ResumerDeps
from tlmc.states import Pause

pytestmark = pytest.mark.integration
OLD = timedelta(hours=1)
P1, P2 = "00000000001", "00000000002"


def cfg(**kw):
    return load_settings(repo_root() / "config.json").model_copy(update=kw)


def make(engine, settings_obj=None, gate=None):
    rs = RedisState(fakeredis.FakeRedis())
    sp = FakeSpawner()
    deps = ResumerDeps(engine=engine, settings_fn=lambda: settings_obj or cfg(), redis_state=rs,
                       quota=gate or Gate(), spawner=sp, alive_fn=lambda pid, marker=None: False)
    return Resumer(deps), rs, sp


def test_dead_worker_is_marked_crashed_and_respawned(engine):
    seed_problems(engine, [P1])
    tid = new_task(engine, P1)
    force_state(engine, tid, "PROVING", updated_ago=OLD, pid=999999)
    r, rs, sp = make(engine)
    rep = r.tick()
    assert (rep["crashed"], rep["resumed"]) == (1, 1) and sp.workers == [str(tid)]
    with session_scope(engine) as s:
        t = s.get(Task, tid)
        assert (t.state, t.resume_stage, t.crash_count, t.pid) == ("CRASHED", "PROVING", 1, 4242)


def test_heartbeat_or_recent_update_is_not_a_crash(engine):
    seed_problems(engine, [P1, P2])
    t1, t2 = new_task(engine, P1), new_task(engine, P2)
    force_state(engine, t1, "PROVING", updated_ago=OLD)
    force_state(engine, t2, "REVIEWING")
    r, rs, sp = make(engine)
    rs.heartbeat(str(t1))
    assert r.tick()["crashed"] == 0


def test_crash_budget_exhausted(engine):
    seed_problems(engine, [P1])
    tid = new_task(engine, P1)
    force_state(engine, tid, "CRASHED", resume_stage="PROVING", crash_count=4)
    r, rs, sp = make(engine)
    assert r.tick()["failed"] == 1 and sp.workers == []
    with session_scope(engine) as s:
        assert s.get(Task, tid).state == "FAILED_CRASH"
        p = s.get(Problem, P1)
        assert (p.local_status, p.unprovable_category) == ("unprovable", "other")


def test_quota_paused_resume_respects_gate(engine):
    seed_problems(engine, [P1])
    tid = new_task(engine, P1)
    force_state(engine, tid, "PAUSED_QUOTA", resume_stage="REVIEWING", resume_after=utcnow() - timedelta(minutes=1))
    r, rs, sp = make(engine, gate=Gate({"gemini"}))
    rep = r.tick()
    assert (rep["deferred"], rep["resumed"]) == (1, 0) and sp.workers == []
    with session_scope(engine) as s:
        assert s.get(Task, tid).resume_after.year == 2030
    force_state(engine, tid, "PAUSED_QUOTA", resume_stage="REVIEWING", resume_after=utcnow() - timedelta(minutes=1))
    r2, _, sp2 = make(engine)
    assert r2.tick()["resumed"] == 1 and sp2.workers == [str(tid)]


def test_manual_pause_and_parked_submission(engine, tmp_path):
    seed_problems(engine, [P1, P2])
    t1 = new_task(engine, P1)
    force_state(engine, t1, "PAUSED_MANUAL", resume_stage="PROVING")
    t2 = ready_task(engine, tmp_path, P2)
    r, rs, sp = make(engine, cfg(dry_run=False))
    rs.set_pause(Pause.stop)
    assert r.tick()["resumed"] == 0 and sp.workers == []
    rs.set_pause(Pause.none)
    rep = r.tick()
    assert (rep["resumed"], rep["submits"]) == (1, 1) and set(sp.workers) == {str(t1), str(t2)}
    r3, _, sp3 = make(engine, cfg(dry_run=True))
    assert r3.tick()["submits"] == 0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `TLMC_TEST_PG_URL='<pg_url>' .venv/bin/pytest -m integration tests/test_resumer.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tlmc.services.resumer'`.

- [ ] **Step 3: Implement `src/tlmc/services/resumer.py`**

```python
"""Resumer service: crash detection and automatic resumption (spec §8)."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Engine, or_, select

from tlmc.config import Settings
from tlmc.db.models import Task
from tlmc.db.repo import add_event, set_unprovable, transition
from tlmc.db.session import session_scope, utcnow
from tlmc.pause import effective_pause
from tlmc.redis_state import RedisState
from tlmc.services.common import ACTIVE_STATES, concurrency_limit, count_active, resumable_tasks
from tlmc.services.procs import pid_alive
from tlmc.states import Pause, TaskState as S, UnprovableCategory

log = logging.getLogger(__name__)
CRASH_GRACE = timedelta(minutes=3)
SPAWN_LOCK_TTL_S = 180


@dataclass
class ResumerDeps:
    engine: Engine
    settings_fn: Callable[[], Settings]
    redis_state: RedisState
    quota: object
    spawner: object
    clock: Callable[[], datetime] = utcnow
    alive_fn: Callable[..., bool] = pid_alive


class Resumer:
    def __init__(self, deps: ResumerDeps):
        self.d = deps

    def _alive(self, t: Task) -> bool:
        return self.d.redis_state.is_alive(str(t.id)) or self.d.alive_fn(t.pid, str(t.id))

    def _spawn(self, task_id: uuid.UUID) -> bool:
        if not self.d.redis_state.acquire_lock(f"spawn:{task_id}", "resumer", SPAWN_LOCK_TTL_S):
            return False
        pid = self.d.spawner.spawn_worker(str(task_id))
        with session_scope(self.d.engine) as s:
            s.get(Task, task_id).pid = pid
        return True

    def _detect_crashes(self, now: datetime, rep: dict[str, int]) -> None:
        with session_scope(self.d.engine) as s:
            stale = list(s.scalars(select(Task).where(Task.state.in_(ACTIVE_STATES),
                                                      Task.updated_at < now - CRASH_GRACE)))
        for t in stale:
            if self._alive(t):
                continue
            stage = S.PROVING if t.state == S.QUEUED else S(t.state)
            with session_scope(self.d.engine) as s:
                transition(s, t.id, S.CRASHED, resume_stage=stage, crash_count=t.crash_count + 1,
                           pause_reason="worker heartbeat lost")
            rep["crashed"] += 1

    def _fail_exhausted(self, settings: Settings, rep: dict[str, int]) -> None:
        with session_scope(self.d.engine) as s:
            over = s.scalars(select(Task).where(Task.state == S.CRASHED,
                                                Task.crash_count > settings.resumer.max_crash_retries)).all()
            for t in over:
                transition(s, t.id, S.FAILED_CRASH, pause_reason=f"crashed {t.crash_count} times")
                set_unprovable(s, t.problem_id, UnprovableCategory.other, None)
                rep["failed"] += 1

    def tick(self) -> dict[str, int]:
        d = self.d
        settings, now = d.settings_fn(), d.clock()
        rep = dict.fromkeys(("crashed", "failed", "resumed", "deferred", "submits"), 0)
        self._detect_crashes(now, rep)
        self._fail_exhausted(settings, rep)
        pause = effective_pause(settings.pause, d.redis_state.get_pause())
        if pause == Pause.stop:
            return rep
        with session_scope(d.engine) as s:
            capacity = (concurrency_limit(settings, d.redis_state, now.timestamp()) - count_active(s)
                        - int(d.redis_state.lock_held("triage")))
            candidates = resumable_tasks(s, settings, pause, now)
        for t in candidates:
            if capacity <= 0:
                break
            if self._alive(t):
                continue
            if t.state == S.PAUSED_QUOTA:
                provider = "gemini" if t.resume_stage == S.REVIEWING else "glm"
                st = d.quota.check(provider)
                if not st.ok:
                    retry = st.resume_after or now + timedelta(minutes=settings.resumer.unknown_reset_probe_minutes)
                    with session_scope(d.engine) as s:
                        s.get(Task, t.id).resume_after = retry
                        add_event(s, "resume_deferred", {"provider": provider, "reason": st.reason, "until": retry},
                                  task_id=t.id, problem_id=t.problem_id)
                    rep["deferred"] += 1
                    continue
            if self._spawn(t.id):
                capacity -= 1
                rep["resumed"] += 1
        if not settings.dry_run:
            with session_scope(d.engine) as s:
                parked = list(s.scalars(select(Task).where(
                    Task.state == S.READY_TO_SUBMIT, or_(Task.resume_after.is_(None), Task.resume_after <= now))))
            for t in parked:
                if settings.submit.mode == "manual" and not t.submit_approved:
                    continue
                if not self._alive(t) and self._spawn(t.id):
                    rep["submits"] += 1
        return rep
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `TLMC_TEST_PG_URL='<pg_url>' .venv/bin/pytest -m integration tests/test_resumer.py -v`
Expected: 5 passed.

- [ ] **Step 5: Commit**

```bash
git add src/tlmc/services/resumer.py tests/test_resumer.py
git commit -m "feat: add resumer for crashed, quota-paused and parked tasks"
```

---

### Task 8: PR tracker and hooks

**Files:**
- Create: `src/tlmc/hooks.py`, `src/tlmc/services/pr_tracker.py`, `tests/test_pr_tracker.py`

**Interfaces:**
- Consumes: `GhClient.pr_view` (fields `number,state,mergedAt,closedAt,comments,reviews,url`), `Submission`, `Problem`, `add_event`.
- Produces: `hooks.on_pr_merged(submission) -> None`, `hooks.on_pr_closed(submission) -> None` (empty); `collect_comments(view: dict) -> list[dict]`; `poll_once(engine, gh, upstream_repo: str, clock=utcnow, merged_hook=None, closed_hook=None) -> dict[str, int]` with keys `polled`, `merged`, `closed`, `errors`.

- [ ] **Step 1: Write the failing test**

```python
import pytest

from tests.helpers import force_state, new_task, seed_problems
from tlmc import hooks
from tlmc.db.models import Problem, Submission
from tlmc.db.session import session_scope
from tlmc.gh import GhError
from tlmc.services.pr_tracker import poll_once

pytestmark = pytest.mark.integration
IDS = ["00000000001", "00000000002", "00000000003"]


class FakeGh:
    def __init__(self, views):
        self.views = views

    def pr_view(self, repo, number):
        v = self.views[number]
        if isinstance(v, Exception):
            raise v
        return v


def seed(engine):
    seed_problems(engine, IDS)
    with session_scope(engine) as s:
        pass
    for n, pid in enumerate(IDS, start=1):
        tid = new_task(engine, pid)
        force_state(engine, tid, "SUBMITTED")
        with session_scope(engine) as s:
            s.add(Submission(task_id=tid, problem_id=pid, branch=f"submission-{pid}", submission_dir="solutions/x",
                             pr_number=n, pr_url=f"u{n}", pr_state="open"))
            s.get(Problem, pid).local_status = "submitted"


def test_poll_updates_states_and_fires_hooks(engine):
    seed(engine)
    merged, closed = [], []
    views = {
        1: {"state": "MERGED", "mergedAt": "2026-12-23T00:00:00Z",
            "comments": [{"author": {"login": "lidangzzz"}, "body": "LGTM", "createdAt": "2026-12-22T23:00:00Z"}],
            "reviews": []},
        2: {"state": "CLOSED", "closedAt": "2026-12-23T01:00:00Z", "comments": [],
            "reviews": [{"author": {"login": "x"}, "state": "CHANGES_REQUESTED", "body": "wrong",
                         "submittedAt": "2026-12-23T00:30:00Z"}]},
        3: GhError("api down"),
    }
    rep = poll_once(engine, FakeGh(views), "RSI-Labs/x", merged_hook=merged.append, closed_hook=closed.append)
    assert rep == {"polled": 2, "merged": 1, "closed": 1, "errors": 1}
    assert [m.pr_number for m in merged] == [1] and [c.pr_number for c in closed] == [2]
    with session_scope(engine) as s:
        s1 = s.query(Submission).filter_by(pr_number=1).one()
        assert s1.pr_state == "merged" and s1.merged_at is not None and s1.pr_comments[0]["body"] == "LGTM"
        s2 = s.query(Submission).filter_by(pr_number=2).one()
        assert s2.pr_state == "closed" and s2.pr_comments[0]["state"] == "CHANGES_REQUESTED"
        assert s.get(Problem, IDS[0]).local_status == "merged"
        assert s.get(Problem, IDS[1]).local_status == "pr_closed"
        assert s.query(Submission).filter_by(pr_number=3).one().last_polled_at is None
    views[3] = {"state": "OPEN", "comments": [], "reviews": []}
    rep = poll_once(engine, FakeGh(views), "RSI-Labs/x", merged_hook=merged.append, closed_hook=closed.append)
    assert rep == {"polled": 1, "merged": 0, "closed": 0, "errors": 0}


def test_default_hooks_are_noops():
    assert hooks.on_pr_merged(object()) is None
    assert hooks.on_pr_closed(object()) is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `TLMC_TEST_PG_URL='<pg_url>' .venv/bin/pytest -m integration tests/test_pr_tracker.py -v`
Expected: FAIL with `ImportError: cannot import name 'hooks' from 'tlmc'`.

- [ ] **Step 3: Implement `src/tlmc/hooks.py`**

```python
"""Extension points fired by the PR tracker. Intentionally empty in v1 (spec §10)."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tlmc.db.models import Submission


def on_pr_merged(submission: Submission) -> None:
    """Called once after a tracked PR is merged upstream."""


def on_pr_closed(submission: Submission) -> None:
    """Called once after a tracked PR is closed without being merged."""
```

- [ ] **Step 4: Implement `src/tlmc/services/pr_tracker.py`**

```python
"""PR tracker service (spec §10)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime

from sqlalchemy import Engine, select

from tlmc import hooks
from tlmc.db.models import Problem, Submission
from tlmc.db.repo import add_event
from tlmc.db.session import session_scope, utcnow
from tlmc.gh import GhError
from tlmc.states import LocalStatus

log = logging.getLogger(__name__)


def _ts(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def collect_comments(view: dict) -> list[dict]:
    out = [{"type": "comment", "author": (c.get("author") or {}).get("login"), "body": c.get("body", ""),
            "created_at": c.get("createdAt")} for c in view.get("comments") or []]
    out += [{"type": "review", "author": (r.get("author") or {}).get("login"), "state": r.get("state"),
             "body": r.get("body", ""), "created_at": r.get("submittedAt")} for r in view.get("reviews") or []]
    return out


def poll_once(engine: Engine, gh, upstream_repo: str, clock: Callable[[], datetime] = utcnow,
              merged_hook: Callable[[Submission], None] | None = None,
              closed_hook: Callable[[Submission], None] | None = None) -> dict[str, int]:
    rep = dict.fromkeys(("polled", "merged", "closed", "errors"), 0)
    with session_scope(engine) as s:
        open_subs = [(x.id, x.pr_number) for x in s.scalars(
            select(Submission).where(Submission.pr_state == "open", Submission.pr_number.is_not(None))
            .order_by(Submission.id))]
    for sub_id, number in open_subs:
        try:
            view = gh.pr_view(upstream_repo, number)
        except GhError as exc:
            log.warning("gh pr view #%s failed: %s", number, exc)
            rep["errors"] += 1
            continue
        rep["polled"] += 1
        state = str(view.get("state", "")).upper()
        hook = None
        with session_scope(engine) as s:
            sub = s.get(Submission, sub_id)
            sub.pr_comments = collect_comments(view)
            sub.last_polled_at = clock()
            if state == "MERGED":
                sub.pr_state, sub.merged_at = "merged", _ts(view.get("mergedAt")) or clock()
                s.get(Problem, sub.problem_id).local_status = LocalStatus.merged
                add_event(s, "pr_merged", {"pr": number}, task_id=sub.task_id, problem_id=sub.problem_id)
                hook = merged_hook or hooks.on_pr_merged
                rep["merged"] += 1
            elif state == "CLOSED":
                sub.pr_state, sub.closed_at = "closed", _ts(view.get("closedAt")) or clock()
                s.get(Problem, sub.problem_id).local_status = LocalStatus.pr_closed
                add_event(s, "pr_closed", {"pr": number}, task_id=sub.task_id, problem_id=sub.problem_id)
                hook = closed_hook or hooks.on_pr_closed
                rep["closed"] += 1
        if hook is not None:
            try:
                hook(sub)
            except Exception:  # noqa: BLE001 - hooks must never break tracking
                log.exception("PR hook failed for #%s", number)
    return rep
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `TLMC_TEST_PG_URL='<pg_url>' .venv/bin/pytest -m integration tests/test_pr_tracker.py -v`
Expected: 2 passed.

- [ ] **Step 6: Commit**

```bash
git add src/tlmc/hooks.py src/tlmc/services/pr_tracker.py tests/test_pr_tracker.py
git commit -m "feat: add PR tracker with empty merge/close hooks"
```

---

### Task 9: Service wiring, CLI (`run`, `submit`, `triage-batch`) and supervisord

**Files:**
- Create: `src/tlmc/services/runtime.py`, `deploy/supervisord.conf`, `deploy/entrypoint.snippet.sh`, `tests/test_cli_services.py`
- Modify: `src/tlmc/cli.py` (append commands above `if __name__ == "__main__":`), `deploy/README.md` (append a section)

**Interfaces:**
- Consumes: everything above, `build_quota_gate`, `AppContext`, `ZCodeRunner(cfg, reasoning_level=...)`, `ZCODE_HOME`, `AGY_HOME`.
- Produces: `runtime.build_spawner() -> Spawner`, `runtime.make_sync_fn(ctx) -> Callable[[], object]`, `runtime.build_scheduler(ctx, spawner) -> Scheduler`, `runtime.build_resumer(ctx, spawner) -> Resumer`, `runtime.archive_roots() -> ArchiveRoots`; CLI `tlmc submit TASK_ID`, `tlmc triage-batch` (hidden), `tlmc run scheduler|resumer|pr-tracker|archiver`.

- [ ] **Step 1: Write the failing test `tests/test_cli_services.py`**

```python
import fakeredis
import pytest
from typer.testing import CliRunner

import tlmc.cli as cli
from tests.helpers import ready_task, seed_problems
from tlmc.config import load_settings, repo_root
from tlmc.context import AppContext
from tlmc.db.models import Task
from tlmc.db.session import session_scope
from tlmc.redis_state import RedisState


def test_service_commands_are_registered():
    r = CliRunner()
    out = r.invoke(cli.app, ["run", "--help"])
    assert out.exit_code == 0
    for name in ("scheduler", "resumer", "pr-tracker", "archiver"):
        assert name in out.stdout
    assert "submit" in r.invoke(cli.app, ["--help"]).stdout


@pytest.mark.integration
def test_submit_approves_and_spawns_worker(engine, tmp_path, monkeypatch):
    seed_problems(engine, ["00000000001"])
    tid = ready_task(engine, tmp_path, "00000000001")
    settings = load_settings(repo_root() / "config.json").model_copy(update={"dry_run": False})
    c = AppContext(settings, None, engine, RedisState(fakeredis.FakeRedis()), None, None)
    monkeypatch.setattr(cli, "build_context", lambda: c)
    spawned = []
    monkeypatch.setattr("tlmc.services.procs.Spawner.spawn_worker", lambda self, t: spawned.append(t) or 4242)
    out = CliRunner().invoke(cli.app, ["submit", str(tid)])
    assert out.exit_code == 0 and spawned == [str(tid)]
    with session_scope(engine) as s:
        assert s.get(Task, tid).submit_approved is True
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_cli_services.py -v`
Expected: FAIL — `run --help` exits with code 2 (`No such command 'run'`).

- [ ] **Step 3: Implement `src/tlmc/services/runtime.py`**

```python
"""Builds the real services from an AppContext."""

from __future__ import annotations

from collections.abc import Callable

from tlmc.agents.agy import AGY_HOME
from tlmc.agents.zcode import ZCODE_HOME
from tlmc.archiver.service import ArchiveRoots
from tlmc.config import load_settings
from tlmc.context import AppContext
from tlmc.paths import archive_dir
from tlmc.services.procs import Spawner
from tlmc.services.resumer import Resumer, ResumerDeps
from tlmc.services.scheduler import Scheduler, SchedulerDeps
from tlmc.sync.run import run_sync
from tlmc.wiring import build_quota_gate


def build_spawner() -> Spawner:
    return Spawner()


def make_sync_fn(ctx: AppContext) -> Callable[[], object]:
    return lambda: run_sync(ctx.engine, load_settings(), ctx.mirror, ctx.gh)


def build_scheduler(ctx: AppContext, spawner: Spawner) -> Scheduler:
    return Scheduler(SchedulerDeps(engine=ctx.engine, settings_fn=load_settings, redis_state=ctx.redis_state,
                                   quota=build_quota_gate(ctx), sync_fn=make_sync_fn(ctx), spawner=spawner))


def build_resumer(ctx: AppContext, spawner: Spawner) -> Resumer:
    return Resumer(ResumerDeps(engine=ctx.engine, settings_fn=load_settings, redis_state=ctx.redis_state,
                               quota=build_quota_gate(ctx), spawner=spawner))


def archive_roots() -> ArchiveRoots:
    return ArchiveRoots(archive=archive_dir(), zcode_cli=ZCODE_HOME / "cli", agy_home=AGY_HOME)
```

- [ ] **Step 4: Append the commands to `src/tlmc/cli.py`** (above `if __name__ == "__main__":`)

```python
@app.command("submit")
def submit(task_id: str) -> None:
    """Approve a READY_TO_SUBMIT task for submission (submit.mode = manual) and start its worker."""
    import uuid

    from tlmc.services.procs import Spawner
    from tlmc.states import TaskState

    c = build_context()
    with session_scope(c.engine) as s:
        t = s.get(Task, uuid.UUID(task_id))
        if t is None:
            typer.echo(f"task {task_id} not found")
            raise typer.Exit(code=1)
        if t.state != TaskState.READY_TO_SUBMIT:
            typer.echo(f"task {task_id} is {t.state}, not READY_TO_SUBMIT")
            raise typer.Exit(code=1)
        t.submit_approved, t.resume_after = True, None
    if c.settings.dry_run:
        typer.echo("approval recorded; dry_run is true, so nothing will be pushed")
        return
    if c.redis_state.is_alive(task_id):
        typer.echo("approval recorded; the task's worker is already running")
        return
    pid = Spawner().spawn_worker(task_id)
    typer.echo(f"approval recorded; worker started (pid {pid})")


@app.command("triage-batch", hidden=True)
def triage_batch() -> None:
    """Run one triage batch (spawned by the scheduler)."""
    import os

    from tlmc.agents.zcode import ZCodeRunner
    from tlmc.config import load_settings
    from tlmc.paths import var_dir
    from tlmc.triage import run_triage_batch
    from tlmc.wiring import build_quota_gate

    c = build_context()
    owner = f"triage:{os.getpid()}"
    if not c.redis_state.acquire_lock("triage", owner, 5 * 3600):
        typer.echo("another triage batch is running")
        return
    try:
        if not build_quota_gate(c).check("glm").ok:
            typer.echo("GLM quota below threshold; skipping triage")
            return
        s = load_settings()
        runner = ZCodeRunner(s.prover, reasoning_level=s.triage.reasoning_level)
        typer.echo(f"triaged {run_triage_batch(c.engine, runner, s, c.redis_state, var_dir() / 'triage')} problems")
    finally:
        c.redis_state.release_lock("triage", owner)


run_app = typer.Typer(help="Long-running services (supervisord entry points)")
app.add_typer(run_app, name="run")


def _service_setup():
    import logging
    import threading

    from tlmc.services.loop import install_stop_handlers

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    stop = threading.Event()
    install_stop_handlers(stop)
    return build_context(), stop


@run_app.command("scheduler")
def run_scheduler_cmd() -> None:
    from tlmc.services.runtime import build_scheduler, build_spawner
    from tlmc.services.scheduler import run_scheduler

    ctx, stop = _service_setup()
    run_scheduler(build_scheduler(ctx, build_spawner()), stop)


@run_app.command("resumer")
def run_resumer_cmd() -> None:
    import logging

    from tlmc.config import load_settings
    from tlmc.services.loop import run_loop
    from tlmc.services.runtime import build_resumer, build_spawner

    ctx, stop = _service_setup()
    spawner = build_spawner()
    resumer = build_resumer(ctx, spawner)
    log = logging.getLogger("tlmc.resumer")

    def tick() -> None:
        rep = resumer.tick()
        spawner.reap()
        if any(rep.values()):
            log.info("resumer tick: %s", rep)

    run_loop("resumer", tick, lambda: load_settings().resumer.interval_seconds, stop)


@run_app.command("pr-tracker")
def run_pr_tracker_cmd() -> None:
    from tlmc.config import load_settings
    from tlmc.services.loop import run_loop
    from tlmc.services.pr_tracker import poll_once

    ctx, stop = _service_setup()
    run_loop("pr-tracker", lambda: poll_once(ctx.engine, ctx.gh, load_settings().upstream_repo),
             lambda: load_settings().pr_tracker.poll_minutes * 60, stop)


@run_app.command("archiver")
def run_archiver_cmd() -> None:
    from tlmc.archiver.service import archiver_tick, backfill
    from tlmc.services.loop import run_loop
    from tlmc.services.runtime import archive_roots

    ctx, stop = _service_setup()
    roots = archive_roots()
    backfill(ctx.engine, ctx.redis_state)
    run_loop("archiver", lambda: archiver_tick(ctx.engine, ctx.redis_state, roots), lambda: 0, stop)
```

- [ ] **Step 5: Write `deploy/supervisord.conf`**

```ini
; TLMC AutoResolver services. Start: supervisord -c /The-Last-Math-Competition-AutoResolver/deploy/supervisord.conf
; Control: supervisorctl -c /The-Last-Math-Competition-AutoResolver/deploy/supervisord.conf status|restart tlmc:*
; Workers are separate sessions (start_new_session); stopping a program never kills them.

[unix_http_server]
file=/tmp/tlmc-supervisor.sock
chmod=0700

[supervisord]
logfile=/The-Last-Math-Competition-AutoResolver/var/logs/supervisord.log
pidfile=/tmp/tlmc-supervisord.pid
childlogdir=/The-Last-Math-Competition-AutoResolver/var/logs

[rpcinterface:supervisor]
supervisor.rpcinterface_factory = supervisor.rpcinterface:make_main_rpcinterface

[supervisorctl]
serverurl=unix:///tmp/tlmc-supervisor.sock

[group:tlmc]
programs=scheduler,resumer,pr-tracker,archiver

[program:scheduler]
command=/The-Last-Math-Competition-AutoResolver/.venv/bin/tlmc run scheduler
directory=/The-Last-Math-Competition-AutoResolver
environment=HOME="/root",ELAN_HOME="/opt/elan",PATH="/The-Last-Math-Competition-AutoResolver/.venv/bin:/opt/elan/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
autostart=true
autorestart=true
startsecs=5
stopsignal=TERM
stopwaitsecs=120
stopasgroup=false
killasgroup=false
redirect_stderr=true
stdout_logfile=/The-Last-Math-Competition-AutoResolver/var/logs/scheduler.log
stdout_logfile_maxbytes=50MB
stdout_logfile_backups=5

[program:resumer]
command=/The-Last-Math-Competition-AutoResolver/.venv/bin/tlmc run resumer
directory=/The-Last-Math-Competition-AutoResolver
environment=HOME="/root",ELAN_HOME="/opt/elan",PATH="/The-Last-Math-Competition-AutoResolver/.venv/bin:/opt/elan/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
autostart=true
autorestart=true
startsecs=5
stopsignal=TERM
stopwaitsecs=60
stopasgroup=false
killasgroup=false
redirect_stderr=true
stdout_logfile=/The-Last-Math-Competition-AutoResolver/var/logs/resumer.log
stdout_logfile_maxbytes=50MB
stdout_logfile_backups=5

[program:pr-tracker]
command=/The-Last-Math-Competition-AutoResolver/.venv/bin/tlmc run pr-tracker
directory=/The-Last-Math-Competition-AutoResolver
environment=HOME="/root",PATH="/The-Last-Math-Competition-AutoResolver/.venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
autostart=true
autorestart=true
startsecs=5
stopsignal=TERM
stopwaitsecs=60
redirect_stderr=true
stdout_logfile=/The-Last-Math-Competition-AutoResolver/var/logs/pr-tracker.log
stdout_logfile_maxbytes=20MB
stdout_logfile_backups=3

[program:archiver]
command=/The-Last-Math-Competition-AutoResolver/.venv/bin/tlmc run archiver
directory=/The-Last-Math-Competition-AutoResolver
environment=HOME="/root",PATH="/The-Last-Math-Competition-AutoResolver/.venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
autostart=true
autorestart=true
startsecs=5
stopsignal=TERM
stopwaitsecs=60
redirect_stderr=true
stdout_logfile=/The-Last-Math-Competition-AutoResolver/var/logs/archiver.log
stdout_logfile_maxbytes=50MB
stdout_logfile_backups=5
```

- [ ] **Step 6: Write `deploy/entrypoint.snippet.sh`**

```bash
# --- TLMC AutoResolver services (insert into the host entrypoint.sh before the final exec) ---
TLMC_DIR=/The-Last-Math-Competition-AutoResolver
if [ -x "$TLMC_DIR/.venv/bin/tlmc" ] && [ -f "$TLMC_DIR/SK/sk.json" ]; then
  mkdir -p "$TLMC_DIR/var/logs"
  supervisord -c "$TLMC_DIR/deploy/supervisord.conf"
fi
```

- [ ] **Step 7: Append to `deploy/README.md`**

```markdown
## Services (Plan 3)

1. Insert `deploy/entrypoint.snippet.sh` into the host `entrypoint.sh` (before the final `exec`)
   and add `init: true` to the service in `docker-compose.yml` so orphaned workers are reaped.
2. `docker compose up -d` (no rebuild needed: supervisor is already in the image).
3. Without a restart, start the services by hand inside the container:
   `mkdir -p /The-Last-Math-Competition-AutoResolver/var/logs && supervisord -c /The-Last-Math-Competition-AutoResolver/deploy/supervisord.conf`
4. Control: `supervisorctl -c /The-Last-Math-Competition-AutoResolver/deploy/supervisord.conf status|restart tlmc:*`.
   Restarting services does not stop running workers.
```

- [ ] **Step 8: Run tests to verify they pass**

Run: `.venv/bin/pytest -v && TLMC_TEST_PG_URL='<pg_url>' .venv/bin/pytest -m integration -v`
Expected: full unit and integration suites pass.

- [ ] **Step 9: Commit**

```bash
git add src/tlmc/services/runtime.py src/tlmc/cli.py deploy/supervisord.conf deploy/entrypoint.snippet.sh deploy/README.md tests/test_cli_services.py
git commit -m "feat: add service entry points, submit approval and supervisord config"
```

---

### Task 10: Agent memory documentation

**Files:**
- Modify: `AGENTS.md` (append a section; the file's existing language is Chinese, so the section matches it)

- [ ] **Step 1: Append this section to the end of `AGENTS.md`**

```markdown
## TLMC AutoResolver 系统说明（供编码 Agent 阅读）

设计文档：`docs/superpowers/specs/2026-12-22-tlmc-autoresolver-design.md`；实现计划：`docs/superpowers/plans/`。

### 进程布局

所有服务运行在项目容器内，由 supervisord 管理（配置 `deploy/supervisord.conf`，日志在 `var/logs/`）：

| 进程 | 入口 | 作用 |
|---|---|---|
| scheduler | `tlmc run scheduler` | 单实例（Redis 锁 `tlmc:lock:scheduler`）。检查暂停与 GLM 额度 → 同步上游 → 领取问题 → 为每个任务启动独立 worker |
| resumer | `tlmc run resumer` | 每 60 秒：心跳丢失的任务标记 `CRASHED` 并重启；额度恢复后拉起 `PAUSED_QUOTA`；解除暂停后拉起 `PAUSED_MANUAL`；重试待提交任务 |
| pr-tracker | `tlmc run pr-tracker` | 轮询已提交 PR 的状态与评论，合并/关闭时调用 `src/tlmc/hooks.py`（v1 为空） |
| archiver | `tlmc run archiver` | 消费 `tlmc:archive:queue`，归档 Agent 上下文并建立全文索引 |
| worker | `tlmc worker <task_id>`（由 scheduler/resumer 启动） | 单个任务的状态机：ZCode 证明 → 确定性检查 → Gemini 审核 → 提交 PR |
| triage | `tlmc triage-batch`（由 scheduler 启动） | 低推理强度批量评估问题，写入 `problems.triage_score` |

常用命令：`tlmc status`、`tlmc quota`、`tlmc pause drain|stop|none`、`tlmc task show <task>`、
`tlmc problem show|reset <id>`、`tlmc submit <task>`（`submit.mode = "manual"` 时批准提交）、
`supervisorctl -c deploy/supervisord.conf status|restart tlmc:*`（重启服务不会杀掉正在运行的 worker）。

### 数据位置

| 数据 | 位置 |
|---|---|
| 持久状态 | PostgreSQL 库 `RSI-The-Last-Math-Competition` 的 schema `tlmc`：`problems`、`tasks`、`rounds`、`agent_runs`、`agent_steps`（全文索引）、`artifacts`、`submissions`、`quota_snapshots`、`sync_runs`、`events` |
| 临时协调 | Redis（前缀 `tlmc:`）：暂停标志、心跳、锁、构建信号量、自适应并发、归档队列、PR 速率 |
| 配置 / 凭据 | `config.json`（提交进 git）/ `SK/sk.json`（git-ignored） |
| 上游镜像 | `var/mirror/`（remote `upstream` = RSI-Labs，`origin` = HongLouWang fork） |
| 任务工作区 | `var/runs/<problem>/<task>/`（`submission/`、`result.json`、`UNPROVABLE.md`、`.tlmc/reviews/round-<n>.json`） |
| 审核沙箱 | `var/reviews/<task>/round-<n>/` |
| 归档 | `var/archive/<problem>/<task>/round-<n>/{zcode,agy,workspace,checks}/run-<agent_run_id>`；triage 归档在 `var/archive/triage/run-<id>/` |
| 无法证明报告 | `var/archive/<problem>/<task>/UNPROVABLE.md`（路径记录在 `problems.unprovable_report_path`） |

### 查询历史上下文

只读命令 `tlmc ctx`：

- `tlmc ctx history <problem_id>`：该问题的全部尝试、每轮检查结果、审核意见、无法证明报告路径、相关 agent run 编号。
- `tlmc ctx search "<关键词>" [--problem ID] [--task ID] [--agent zcode|agy] [--kind thinking|text|tool_call|tool_result]`：在全部 Agent 思考、输出、工具调用中全文检索。
- `tlmc ctx show <agent_run_id> [--steps a..b]`：逐步查看某次运行。
- `tlmc ctx files <task_id>`：列出归档文件（transcript、rollout、memory、工作区快照等）。

直接用 SQL：`SELECT agent_run_id, step_idx, kind FROM tlmc.agent_steps WHERE tsv @@ plainto_tsquery('simple', '...');`

### 三种审核模式（`config.json` 的 `review.mode`）

| 模式 | 确定性检查 | Gemini 会话 | 是否提供上一轮审核意见 |
|---|---|---|---|
| `layered_with_prior`（默认） | 是 | 每轮新会话 | 是（`PRIOR_REVIEW.json`） |
| `layered_fresh` | 是 | 每轮新会话 | 否 |
| `gemini_only` | 否 | 每轮新会话 | 否 |

Gemini 审核沙箱中不包含 ZCode 的 memory、对话记录、`result.json`，也不提供 `tlmc ctx`，以保证审核独立。

### 约定

- 不要手工修改 schema `tlmc` 中的数据，使用 `tlmc` CLI（例如 `tlmc problem reset`）。
- 永远不要调用 `POST /api/v1/coding-plan/reset/status`（会消耗重置次数）。
- 运行时数据只写在 `var/`；凭据只放在 `SK/sk.json`。
```

- [ ] **Step 2: Verify the review-mode table matches the spec**

Run: `grep -n "layered_with_prior\|layered_fresh\|gemini_only" docs/superpowers/specs/2026-12-22-tlmc-autoresolver-design.md AGENTS.md`
Expected: the three modes appear in both files with the same checks/session/prior semantics (spec §6.6 table).

- [ ] **Step 3: Commit**

```bash
git add AGENTS.md
git commit -m "docs: describe AutoResolver processes, data locations and ctx usage in AGENTS.md"
```

---

### Task 11: End-to-end run in the container

**Files:**
- Modify: `config.json` (temporary e2e values, then final values), `docs/superpowers/spikes/2026-12-22-spike-results.md` (new section "Plan 3 end-to-end")

- [ ] **Step 1: Configure a small dry run**

Set in `config.json`: `"dry_run": true`, `"max_parallel": 2`, `"triage": {"enabled": true, "batch_size": 10, "reasoning_level": <value decided in Task 5>}`, `"submit": {"mode": "manual", "recheck_upstream": true, "max_prs_per_hour": 6}`. Then:

```bash
.venv/bin/pytest && git add config.json && git commit -m "chore: configure end-to-end dry run" && git push
```

- [ ] **Step 2: Deploy and start the services**

```bash
ssh -p <ssh-port> root@your-server.example 'cd /The-Last-Math-Competition-AutoResolver && git pull && \
  .venv/bin/pip install -q -e ".[dev]" && .venv/bin/tlmc db upgrade && .venv/bin/tlmc quota && \
  mkdir -p var/logs && supervisord -c deploy/supervisord.conf && sleep 10 && \
  supervisorctl -c deploy/supervisord.conf status'
```

Expected: `tlmc quota` shows both providers; `scheduler`, `resumer`, `pr-tracker`, `archiver` are `RUNNING`.

- [ ] **Step 3: Observe dispatch, triage and archiving**

```bash
ssh -p <ssh-port> root@your-server.example 'cd /The-Last-Math-Competition-AutoResolver && .venv/bin/tlmc status && \
  tail -n 20 var/logs/scheduler.log && ls var/logs | head -20'
```

Expected within a few minutes: one `triage` log, two tasks in `PROVING`, `worker-<task>.log` files.
After the first agent runs finish (hours), check:

```bash
ssh -p <ssh-port> root@your-server.example 'cd /The-Last-Math-Competition-AutoResolver && .venv/bin/tlmc status && \
  .venv/bin/tlmc ctx search "lemma" --limit 3 && \
  .venv/bin/tlmc ctx history $(.venv/bin/python -c "
from tlmc.context import build_context
from tlmc.db.models import Task
from tlmc.db.session import session_scope
with session_scope(build_context().engine) as s: print(s.query(Task).order_by(Task.created_at).first().problem_id)") && \
  find var/archive -maxdepth 4 | head -20'
```

Expected: `ctx search` returns hits from ZCode thinking/text; `ctx history` lists rounds and agent
runs; `var/archive/<problem>/<task>/round-1/zcode/run-<id>/parts.jsonl` exists; `tlmc problem show`
of a triaged problem shows `triage_score`.

- [ ] **Step 4: Crash and pause drills**

```bash
ssh -p <ssh-port> root@your-server.example 'cd /The-Last-Math-Competition-AutoResolver && \
  T=$(.venv/bin/python -c "
from tlmc.context import build_context
from tlmc.db.models import Task
from tlmc.db.session import session_scope
with session_scope(build_context().engine) as s:
    t = s.query(Task).filter(Task.state == \"PROVING\").first(); print(t.id, t.pid)") && echo "$T" && \
  kill -9 -- -$(echo $T | cut -d" " -f2)'
```

Wait 5 minutes, then `tlmc task show <id>`. Expected: a `CRASHED` transition with
`crash_count 1` followed by a resume to `PROVING` (ZCode resumed with `--resume`).
Then run `tlmc pause stop`, wait 2 minutes (running tasks → `PAUSED_MANUAL`), run `tlmc pause
none`, wait 2 minutes (tasks back in `PROVING`).

- [ ] **Step 5: First real PR (requires explicit user confirmation)**

When a task reaches `READY_TO_SUBMIT`, show the user its `tlmc task show <id>` output, the
reviewer verdict and `var/runs/<problem>/<task>/submission/`. Only after the user explicitly
approves opening a PR to `RSI-Labs/The-Last-Math-Competition`: set `"dry_run": false` (keep
`"submit.mode": "manual"`), commit, push, `git pull` in the container (the services re-read
`config.json` every loop), then:

```bash
ssh -p <ssh-port> root@your-server.example 'cd /The-Last-Math-Competition-AutoResolver && .venv/bin/tlmc submit <task_id> && \
  sleep 120 && .venv/bin/tlmc task show <task_id> | head -5'
```

Expected: task `SUBMITTED`; `tlmc problem show <id>` → `submitted`; the PR exists on GitHub with
the English title/body; within `pr_tracker.poll_minutes` the `submissions.last_polled_at` column is set.

- [ ] **Step 6: Record results and set production values**

Append "Plan 3 end-to-end" to the spike results doc (tasks run, outcomes, crash/pause drill
results, PR URL). Ask the user for the production values (`max_parallel`, `submit.mode`,
`triage.batch_size`); write them to `config.json`; then:

```bash
git add config.json docs/superpowers/spikes/2026-12-22-spike-results.md
git commit -m "chore: record end-to-end results and set production configuration"
git push
ssh -p <ssh-port> root@your-server.example 'cd /The-Last-Math-Competition-AutoResolver && git pull'
```

---

## Exit criteria

- Unit and integration suites pass on the Mac; `tests/test_procs_loop.py` also passes in the container.
- In the container, supervisord runs the four services; tasks are dispatched, archived, searchable
  with `tlmc ctx`, survive a `kill -9` and a stop/none pause cycle, and one user-approved PR was
  opened and is being tracked.
