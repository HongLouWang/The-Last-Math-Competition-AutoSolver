# Plan A — Resolver: schema, config and `pr-rework` service

> **For agentic workers:** use subagent-driven-development (recommended) or executing-plans. Steps use `- [ ]` checkboxes.

**Goal:** detect rejected PRs, collect the reason, rework the proof through the existing pipeline, resubmit, and enforce a configurable per-problem submission limit.

**Architecture:** a new single-instance service `tlmc run pr-rework` (loop like `pr-tracker`). It reads `Submission` rows kept fresh by `pr-tracker`, writes `Rejection` rows, creates rework `Task`s (carrying a rework context) and spawns the normal `tlmc worker`. The worker/submitter get small hooks (rework prompt, effective approval mode, branch/PR strategy).

**Tech Stack:** Python 3.12, SQLAlchemy 2 + Alembic (PostgreSQL), pydantic settings, typer, pytest (integration tests need `TLMC_TEST_PG_URL`; the `engine` fixture in `tests/conftest.py` builds a throw-away schema via `Base.metadata.create_all`).

**Spec:** `docs/design/2026-12-23-dashboard-control-and-pr-rework-design.md` (§5, §6)

## Global Constraints
- Repository content is English; no secrets or absolute home paths committed (`AGENTS.md`).
- Safe defaults: `dry_run: true`, `submit.mode: "manual"`, `rework.mode: "manual"`.
- Defaults: `rework.detect="closed"`, `rework.resubmit_strategy="new_pr"`, `rework.max_submissions_per_problem=10` (first submission counts).
- `submissions.task_id` stays unique; each rework is a new task + new `Submission` row.
- Never edit PostgreSQL by hand; schema changes go through Alembic (`migrations/versions/0003_*.py`).
- Run `.venv/bin/pytest` (unit) after every task; integration with `TLMC_TEST_PG_URL=... .venv/bin/pytest -m integration`.

## File Structure
| File | Responsibility |
|---|---|
| `src/tlmc/config.py` (modify) | `ReworkCfg`, `Settings.rework` |
| `src/tlmc/states.py` (modify) | `LocalStatus.resubmit_exhausted` |
| `src/tlmc/db/models.py` (modify) | new columns, `Rejection` |
| `migrations/versions/0003_rework.py` (create) | Alembic migration |
| `src/tlmc/rework/__init__.py`, `policy.py` (create) | pure detection + limit logic |
| `src/tlmc/rework/repo.py` (create) | DB helpers: counts, `create_rework_task`, `unlock` |
| `src/tlmc/rework/collector.py` (create) | gather raw PR feedback |
| `src/tlmc/rework/summarizer.py` (create) | heuristic + AI summarisation |
| `src/tlmc/rework/service.py` (create) | the tick |
| `src/tlmc/gh.py` (modify) | inline comments, checks, close, reopen |
| `src/tlmc/worker.py`, `workspace.py`, `prompts.py`, `submitter.py` (modify) | rework hooks |
| `src/tlmc/cli.py`, `docker/supervisord.conf`, `config.example.json` (modify) | wiring |

---

### Task A1: `ReworkCfg`

**Files:** Modify `src/tlmc/config.py`, `config.example.json`; Test `tests/test_config.py`

**Produces:** `Settings.rework: ReworkCfg`; `ReworkCfg.effective_mode(submit_mode: str) -> str`.

- [ ] **Step 1: failing test** (append to `tests/test_config.py`)
```python
def test_rework_defaults_and_effective_mode():
    from tlmc.config import ReworkCfg
    cfg = ReworkCfg()
    assert (cfg.enabled, cfg.detect, cfg.resubmit_strategy) == (True, "closed", "new_pr")
    assert cfg.max_submissions_per_problem == 10 and cfg.poll_minutes == 10
    assert cfg.effective_mode("auto") == "auto"          # mode None follows submit.mode
    assert ReworkCfg(mode="manual").effective_mode("auto") == "manual"

def test_rework_rejects_bad_values():
    import pytest
    from pydantic import ValidationError
    from tlmc.config import ReworkCfg
    with pytest.raises(ValidationError):
        ReworkCfg(max_submissions_per_problem=0)
    with pytest.raises(ValidationError):
        ReworkCfg(detect="always")
```
- [ ] **Step 2:** `.venv/bin/pytest tests/test_config.py -k rework -v` → FAIL (`ImportError: ReworkCfg`).
- [ ] **Step 3: implement** — add after `PrTrackerCfg`, and add `rework: ReworkCfg = ReworkCfg()` to `Settings`:
```python
class ReworkCfg(_Strict):
    enabled: bool = True
    mode: Literal["auto", "manual"] | None = None  # None = follow submit.mode
    detect: Literal["closed", "changes_requested", "both"] = "closed"
    resubmit_strategy: Literal["new_pr", "update_or_new", "reopen"] = "new_pr"
    max_submissions_per_problem: int = Field(10, ge=1)
    poll_minutes: int = Field(10, ge=1)

    def effective_mode(self, submit_mode: str) -> str:
        return self.mode or submit_mode
```
  In `config.example.json` add `"rework": { "enabled": true, "mode": "manual", "detect": "closed", "resubmit_strategy": "new_pr", "max_submissions_per_problem": 10, "poll_minutes": 10 },`.
- [ ] **Step 4:** run `.venv/bin/pytest tests/test_config.py -v` → PASS.
- [ ] **Step 5:** `git add -A && git commit -m "feat(config): add rework settings"`

---

### Task A2: Schema (states, models, migration 0003)

**Files:** Modify `src/tlmc/states.py`, `src/tlmc/db/models.py`; Create `migrations/versions/0003_rework.py`; Test `tests/test_db_schema.py`

**Produces:** `LocalStatus.resubmit_exhausted`; `Problem.rework_max_submissions: int|None`; `Task.rework_of_submission_id: int|None`, `Task.rework_context: str|None`; `Submission.attempt_no: int` (default 1), `Submission.rework_of_submission_id: int|None`; `Rejection` model; `ConfigRevision` model (used by Plan B).

- [ ] **Step 1: failing test** (`pytestmark = integration`, uses `engine` fixture):
```python
def test_rework_schema_roundtrip(engine):
    from tests.helpers import seed_problems, new_task
    from tlmc.db.models import Problem, Rejection, Submission
    from tlmc.db.session import session_scope
    seed_problems(engine, ["00000000001"])
    tid = new_task(engine, "00000000001")
    with session_scope(engine) as s:
        s.get(Problem, "00000000001").rework_max_submissions = 3
        sub = Submission(task_id=tid, problem_id="00000000001", branch="b", submission_dir="d")
        s.add(sub); s.flush()
        assert sub.attempt_no == 1
        s.add(Rejection(submission_id=sub.id, problem_id="00000000001", kind="closed", raw={}))
    with session_scope(engine) as s:
        r = s.query(Rejection).one()
        assert r.status == "pending" and r.category is None
```
- [ ] **Step 2:** run → FAIL (attribute errors).
- [ ] **Step 3: implement.**
  - `states.py`: add `resubmit_exhausted = "resubmit_exhausted"` to `LocalStatus`.
  - `models.py` (imports `Integer, String, Text, ForeignKey, func` already present):
```python
# Problem
rework_max_submissions: Mapped[int | None] = mapped_column(Integer)
# Task
rework_of_submission_id: Mapped[int | None] = mapped_column(Integer)   # no FK: avoids a tasks<->submissions cycle
rework_context: Mapped[str | None] = mapped_column(Text)
# Submission
attempt_no: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
rework_of_submission_id: Mapped[int | None] = mapped_column(Integer)

class Rejection(Base):
    __tablename__ = "rejections"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    submission_id: Mapped[int] = mapped_column(ForeignKey("submissions.id"), unique=True)
    problem_id: Mapped[str] = mapped_column(ForeignKey("problems.id"), index=True)
    kind: Mapped[str] = mapped_column(String(24))              # closed | changes_requested
    raw: Mapped[dict] = mapped_column(JsonB, default=dict)
    category: Mapped[str | None] = mapped_column(String(32))
    summary: Mapped[str | None] = mapped_column(Text)
    action_items: Mapped[list] = mapped_column(JsonB, default=list, server_default=text("'[]'::jsonb"))
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    # pending | reworking | done | failed | reason_unknown | exhausted | abandoned
    detected_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())

class ConfigRevision(Base):
    __tablename__ = "config_revisions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    actor: Mapped[str] = mapped_column(String(64))
    diff: Mapped[dict] = mapped_column(JsonB, default=dict)
    snapshot: Mapped[dict] = mapped_column(JsonB, default=dict)
```
  - `migrations/versions/0003_rework.py` (`revision="0003"`, `down_revision="0002"`, `SCHEMA="tlmc"`), idempotent like 0002: use `_cols(bind, table)` and `op.add_column(..., schema=SCHEMA)` only when the column is missing for `problems.rework_max_submissions`, `tasks.rework_of_submission_id`, `tasks.rework_context`, `submissions.attempt_no` (`server_default="1"`, `nullable=False`), `submissions.rework_of_submission_id`; create tables `rejections` and `config_revisions` when `insp.has_table` is false, with the same columns/types as the models (`postgresql.JSONB`, `sa.DateTime(timezone=False)` matching `TS` — copy the TS type used in 0001). `downgrade()` drops them in reverse.
- [ ] **Step 4:** `TLMC_TEST_PG_URL=... .venv/bin/pytest -m integration tests/test_db_schema.py -v` → PASS; also `tlmc db upgrade` against a scratch DB succeeds twice (idempotent).
- [ ] **Step 5:** commit `feat(db): rework schema (rejections, attempts, config revisions)`.

---

### Task A3: Policy (pure) and repo helpers

**Files:** Create `src/tlmc/rework/__init__.py`, `policy.py`, `repo.py`; Test `tests/test_rework_policy.py`, `tests/test_rework_repo.py`

**Produces:**
- `policy.has_changes_requested(comments: list[dict]) -> bool`
- `policy.should_detect(detect: str, pr_state: str, comments: list[dict]) -> str | None` → `"closed"`, `"changes_requested"` or `None`
- `repo.submission_count(s, problem_id) -> int`
- `repo.effective_limit(settings, problem) -> int`
- `repo.create_rework_task(s, problem_id, prev_submission_id, context) -> Task`
- `repo.unlock(s, problem_id, new_limit: int | None = None) -> None`

- [ ] **Step 1: failing tests** `tests/test_rework_policy.py`
```python
from tlmc.rework.policy import has_changes_requested, should_detect

R = lambda a, st: {"type": "review", "author": a, "state": st}

def test_latest_review_per_author_wins():
    assert has_changes_requested([R("m", "CHANGES_REQUESTED")])
    assert not has_changes_requested([R("m", "CHANGES_REQUESTED"), R("m", "APPROVED")])
    assert has_changes_requested([R("a", "APPROVED"), R("b", "CHANGES_REQUESTED")])
    assert not has_changes_requested([{"type": "comment", "author": "m", "body": "x"}])

def test_should_detect_matrix():
    cr = [R("m", "CHANGES_REQUESTED")]
    assert should_detect("closed", "closed", []) == "closed"
    assert should_detect("closed", "open", cr) is None
    assert should_detect("changes_requested", "open", cr) == "changes_requested"
    assert should_detect("changes_requested", "closed", []) is None
    assert should_detect("both", "closed", []) == "closed"
    assert should_detect("both", "open", cr) == "changes_requested"
    assert should_detect("both", "merged", cr) is None
```
- [ ] **Step 2:** run → FAIL (module missing).
- [ ] **Step 3: implement** `policy.py`
```python
"""Pure rejection-detection rules."""
from __future__ import annotations

def has_changes_requested(comments: list[dict]) -> bool:
    latest: dict[str, str] = {}
    for c in comments or []:
        if c.get("type") == "review" and c.get("state") in {"CHANGES_REQUESTED", "APPROVED", "DISMISSED"}:
            latest[str(c.get("author"))] = str(c["state"])   # list is chronological
    return any(v == "CHANGES_REQUESTED" for v in latest.values())

def should_detect(detect: str, pr_state: str, comments: list[dict]) -> str | None:
    if pr_state == "closed" and detect in ("closed", "both"):
        return "closed"
    if pr_state == "open" and detect in ("changes_requested", "both") and has_changes_requested(comments):
        return "changes_requested"
    return None
```
- [ ] **Step 4:** policy test PASS.
- [ ] **Step 5: failing repo tests** (`integration`):
```python
def test_count_limit_and_create_task(engine):
    # seed problem P with one closed submission (attempt 1), local_status pr_closed
    ...  # use tests.helpers seed_problems/new_task/force_state exactly as tests/test_pr_tracker.py::seed
    with session_scope(engine) as s:
        assert submission_count(s, P) == 1
        assert effective_limit(settings, s.get(Problem, P)) == 10
        s.get(Problem, P).rework_max_submissions = 2
        assert effective_limit(settings, s.get(Problem, P)) == 2
        t = create_rework_task(s, P, prev_id, "ctx")
        assert t.state == "QUEUED" and t.rework_of_submission_id == prev_id and t.rework_context == "ctx"
        assert s.get(Problem, P).local_status == "in_progress"
    with session_scope(engine) as s, pytest.raises(ValueError):
        create_rework_task(s, P, prev_id, "ctx")     # problem is in_progress now

def test_unlock_resets_exhausted(engine):
    # problem local_status=resubmit_exhausted, limit 1, count 1, rejection status exhausted
    unlock(s, P)           # no explicit limit -> limit = count + 1, status pr_closed, rejection pending
```
  (Write both tests fully, with seeding as in `tests/test_pr_tracker.py::seed`.)
- [ ] **Step 6: implement** `repo.py`
```python
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from tlmc.config import Settings
from tlmc.db.models import Problem, Rejection, Submission, Task
from tlmc.db.repo import add_event
from tlmc.states import LocalStatus, TaskState
import uuid

CREATABLE_FROM = {LocalStatus.pr_closed, LocalStatus.submitted}

def submission_count(s: Session, problem_id: str) -> int:
    return s.scalar(select(func.count()).select_from(Submission).where(Submission.problem_id == problem_id)) or 0

def effective_limit(settings: Settings, problem: Problem) -> int:
    return problem.rework_max_submissions or settings.rework.max_submissions_per_problem

def create_rework_task(s: Session, problem_id: str, prev_submission_id: int, context: str) -> Task:
    p = s.get(Problem, problem_id, with_for_update=True)
    if p is None or p.local_status not in CREATABLE_FROM:
        raise ValueError(f"problem {problem_id} is not reworkable")
    p.local_status = LocalStatus.in_progress
    t = Task(id=uuid.uuid4(), problem_id=problem_id, state=TaskState.QUEUED, round=1,
             rework_of_submission_id=prev_submission_id, rework_context=context)
    s.add(t); s.flush()
    add_event(s, "rework_task_created", {"prev_submission": prev_submission_id}, task_id=t.id, problem_id=problem_id)
    return t

def unlock(s: Session, problem_id: str, new_limit: int | None = None) -> None:
    p = s.get(Problem, problem_id, with_for_update=True)
    if p is None:
        raise ValueError(f"problem {problem_id} not found")
    count = submission_count(s, problem_id)
    p.rework_max_submissions = new_limit if new_limit is not None else count + 1
    if p.local_status == LocalStatus.resubmit_exhausted:
        p.local_status = LocalStatus.pr_closed
    for r in s.scalars(select(Rejection).where(Rejection.problem_id == problem_id, Rejection.status == "exhausted")):
        r.status = "pending"
    add_event(s, "rework_unlocked", {"limit": p.rework_max_submissions}, problem_id=problem_id)
```
- [ ] **Step 7:** all new tests PASS; commit `feat(rework): policy and repo helpers`.

> Note for the executor: a rejected *open* PR leaves `problems.local_status == submitted`; that is why `CREATABLE_FROM` includes it.

---

### Task A4: GitHub additions, collector, summarizer

**Files:** Modify `src/tlmc/gh.py`; Create `src/tlmc/rework/collector.py`, `summarizer.py`; Test `tests/test_rework_collector.py`

**Produces:**
- `GhClient.pr_inline_comments(repo, number) -> list[dict]`, `pr_checks(repo, number) -> list[dict]`, `pr_failed_log(repo, run_id) -> str`, `pr_close(repo, number, comment)`, `pr_reopen(repo, number)`
- `collector.collect_raw(gh, repo, number) -> dict` with keys `comments, reviews, inline, failed_checks, state`
- `summarizer.Summary(category: str, summary: str, action_items: list[str], known: bool)`
- `summarizer.Summarizer` protocol: `summarize(raw: dict) -> Summary`; `HeuristicSummarizer`, `AgentSummarizer(runner, settings, workdir)`; `ChainSummarizer([agent, heuristic])`.
- categories: `lean_error | axioms | statement_mismatch | report_quality | duplicate | ci_failure | style | other | unknown`

- [ ] **Step 1: failing tests**
```python
from tlmc.rework.collector import collect_raw
from tlmc.rework.summarizer import HeuristicSummarizer

class G:
    def pr_view(self, repo, n): return {"state": "CLOSED", "comments": [{"author": {"login": "m"}, "body": "uses sorry in lemma 3", "createdAt": "t"}], "reviews": [], "statusCheckRollup": [{"name": "lean", "conclusion": "FAILURE", "detailsUrl": "https://github.com/o/r/actions/runs/42/job/1"}]}
    def pr_inline_comments(self, repo, n): return [{"user": {"login": "m"}, "body": "axiom propext not allowed", "path": "a.lean"}]
    def pr_failed_log(self, repo, run_id): return "error: unknown constant"

def test_collect_and_heuristic():
    raw = collect_raw(G(), "o/r", 7)
    assert raw["failed_checks"][0]["run_id"] == "42" and "unknown constant" in raw["failed_checks"][0]["log"]
    s = HeuristicSummarizer().summarize(raw)
    assert s.known and s.category in {"lean_error", "axioms"}
    assert HeuristicSummarizer().summarize({"comments": [], "reviews": [], "inline": [], "failed_checks": []}).known is False
```
- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3: implement.**
  - `gh.py`: extend `PR_VIEW_FIELDS = "number,state,mergedAt,closedAt,comments,reviews,url,reviewDecision,statusCheckRollup,headRefName"` (existing `collect_comments` ignores new keys; existing tests still pass). Add:
```python
def pr_inline_comments(self, repo: str, number: int) -> list[dict]:
    return json.loads(self._gh("api", f"repos/{repo}/pulls/{number}/comments", "--paginate") or "[]")

def pr_failed_log(self, repo: str, run_id: str) -> str:
    return self._gh("run", "view", run_id, "--repo", repo, "--log-failed")[-8000:]

def pr_close(self, repo: str, number: int, comment: str) -> None:
    self._gh("pr", "close", str(number), "--repo", repo, "--comment", comment)

def pr_reopen(self, repo: str, number: int) -> None:
    self._gh("pr", "reopen", str(number), "--repo", repo)
```
  - `collector.py`:
```python
import re
from tlmc.gh import GhError

RUN_RE = re.compile(r"/actions/runs/(\d+)")

def collect_raw(gh, repo: str, number: int) -> dict:
    view = gh.pr_view(repo, number)
    try:
        inline = gh.pr_inline_comments(repo, number)
    except GhError:
        inline = []
    failed = []
    for chk in view.get("statusCheckRollup") or []:
        if str(chk.get("conclusion", "")).upper() not in {"FAILURE", "TIMED_OUT", "CANCELLED"}:
            continue
        m = RUN_RE.search(chk.get("detailsUrl") or "")
        log = ""
        if m:
            try:
                log = gh.pr_failed_log(repo, m.group(1))
            except GhError:
                log = ""
        failed.append({"name": chk.get("name"), "run_id": m.group(1) if m else None, "log": log})
    return {
        "state": view.get("state"),
        "comments": [{"author": (c.get("author") or {}).get("login"), "body": c.get("body", "")} for c in view.get("comments") or []],
        "reviews": [{"author": (r.get("author") or {}).get("login"), "state": r.get("state"), "body": r.get("body", "")} for r in view.get("reviews") or []],
        "inline": [{"author": (c.get("user") or {}).get("login"), "path": c.get("path"), "body": c.get("body", "")} for c in inline],
        "failed_checks": failed,
    }
```
  - `summarizer.py`: `Summary` dataclass; `HeuristicSummarizer` concatenates all bodies and logs (lower-cased), keyword table in this priority order: `sorry|error:|unknown constant|type mismatch` → `lean_error`; `axiom|propext|classical.choice|sorryax` → `axioms`; `statement|does not match|different from|wrong theorem` → `statement_mismatch`; `report|latex|readme|format` → `report_quality`; `duplicate|already (solved|proven)` → `duplicate`; any failed check with no other hit → `ci_failure`; no text and no failed checks → `Summary("unknown", "", [], known=False)`. `summary` = first 600 chars of the most relevant body; `action_items` = one item per distinct matching body/inline comment (max 5, 200 chars each).
  - `AgentSummarizer.summarize`: write `feedback.json` (raw, truncated to 30 000 chars) into a temp dir with an `AGENTS.md` instructing "write `rejection.json` = `{category, summary, action_items[]}` using only the allowed categories", run `runner.run(AgentRequest("triage", PROMPT, tmp, 900, log_dir=tmp/".tlmc"/"logs", isolation=build_isolation_spec(settings, "triage")))`, parse `rejection.json` with a pydantic model; any failure/invalid output raises `SummarizerError`. `ChainSummarizer` tries each in order, catching `Exception`, returning the first result that is `known`; if all unknown returns the last result.
- [ ] **Step 4:** tests PASS (add one for `ChainSummarizer` falling back when the agent raises). Existing `tests/test_gh_and_mirror.py` and `tests/test_pr_tracker.py` still pass.
- [ ] **Step 5:** commit `feat(rework): collect PR feedback and summarize rejection reasons`.

---

### Task A5: Worker, workspace, submitter hooks

**Files:** Modify `src/tlmc/workspace.py`, `prompts.py`, `worker.py` (`_start` ~L174, prompt choice ~L250, manual check L427), `submitter.py` (branch/PR logic ~L113-L203); Test `tests/test_worker.py`, `tests/test_submitter.py`

**Produces:** `prompts.prover_rework_prompt(max_rounds: int, context: str) -> str`; `workspace.write_rework_files(ws: Path, context: str, prev_submission: Path | None) -> None`.

- [ ] **Step 1: failing tests**
  - `test_workspace.py`: `write_rework_files(ws, "REASON", prev)` creates `problem/REWORK.md` containing `REASON` and copies `prev/*` into `ws/"submission"` without overwriting `lean/lakefile`-style template files that already exist (copy only `lean/**/*.lean`, `report.tex`, `README.md`, `scripts/**` — keep the exact allow-list in the test).
  - `test_worker.py`: a task with `rework_context` set and no resume session uses `prover_rework_prompt` (assert the fake prover received a prompt containing `REWORK.md`); a rework task with `rework.mode="manual"` and `submit.mode="auto"` stops in `READY_TO_SUBMIT`; a normal task with `submit.mode="auto"` still submits.
  - `test_submitter.py`: (a) `new_pr` strategy creates branch `submission-<pid>-r2`, PR body ends with `Supersedes #<old>`, new `Submission.attempt_no == 2`, `rework_of_submission_id == old.id`; (b) `update_or_new` with an open previous PR reuses `prev.branch`, no `pr_create`, old row marked `pr_state="superseded"`; (c) `reopen` calls `gh.pr_reopen` and reuses `prev.pr_number`; (d) `new_pr` for a previously *open* PR (changes_requested) calls `gh.pr_close(old, "Superseded by #new")` and marks the old row `superseded`.
- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3: implement.**
  - `prompts.py`:
```python
def prover_rework_prompt(max_rounds: int, context: str) -> str:
    return (
        "A previous submission for this conjecture was rejected upstream. Read problem/REWORK.md for the reviewer's "
        "reasons and start from the previous files already placed in submission/. Fix every issue (or change "
        f"direction if the rejection shows the verdict is wrong). This is round 1 of {max_rounds}. Follow AGENTS.md "
        "and write result.json when done.\n\n--- REJECTION ---\n" + context
    )
```
  - `workspace.write_rework_files`: writes `problem/REWORK.md` (`# Rework context\n\n` + context) and copies the allow-listed files from `prev`.
  - `worker._start`: after `create_task_workspace`, if `task.rework_context`: look up `prev = s.get(Submission, task.rework_of_submission_id)`; `prev_dir = Path(prev_task.workspace_path)/"submission"` of `s.get(Task, prev.task_id)` when it exists; call `write_rework_files(ws, task.rework_context, prev_dir if prev_dir.is_dir() else None)`.
  - prompt choice (L250): `if resume_sid is None: prompt = prover_rework_prompt(...) if task.rework_context else prover_initial_prompt(...)`.
  - L427: replace `settings.submit.mode == "manual"` by
```python
mode = settings.rework.effective_mode(settings.submit.mode) if task.rework_of_submission_id else settings.submit.mode
if mode == "manual" and not task.submit_approved:
```
  - `submitter.submit`: after loading `task`, load `prev = s.get(Submission, task.rework_of_submission_id)` if set (inside the existing session block; copy `prev.id, prev.branch, prev.pr_number, prev.pr_state, prev.attempt_no`). Compute:
```python
strategy = settings.rework.resubmit_strategy
attempt = (prev_attempt + 1) if prev else 1
if prev and strategy == "new_pr":
    branch = f"submission-{problem_id}-r{attempt}"
elif prev and strategy in ("update_or_new", "reopen") and (prev_state == "open" or strategy == "reopen"):
    branch = prev_branch                       # existing `_own_open_pr` then reuses the open PR
else:
    branch = f"submission-{problem_id}-r{attempt}" if prev else f"submission-{problem_id}"
```
    After the push: `if prev and strategy == "reopen" and prev_state == "closed": gh.pr_reopen(upstream, prev_pr); number, url = prev_pr, prev_url`. When a new PR is created for a `prev`, append `\n\nSupersedes #{prev_pr}.` to `body`. After the `Submission` row is added: if `prev` and `number != prev_pr`, call `gh.pr_close(upstream, prev_pr, f"Superseded by #{number}")` only when `prev_state == "open"`, then set the old row `pr_state="superseded"`; if `number == prev_pr` set the old row to `superseded` as well. New row gets `attempt_no=attempt, rework_of_submission_id=prev_id`. Failures of `pr_close` are logged, not fatal.
- [ ] **Step 4:** `.venv/bin/pytest tests/test_worker.py tests/test_submitter.py tests/test_workspace.py -v` PASS; full unit suite green.
- [ ] **Step 5:** commit `feat(rework): rework-aware worker, workspace and submitter`.

---

### Task A6: `pr-rework` service

**Files:** Create `src/tlmc/rework/service.py`; Modify `src/tlmc/cli.py` (next to `run_pr_tracker_cmd`, ~L532), `docker/supervisord.conf` (group + program), `src/tlmc/services/runtime.py` (builder), `tests/test_cli_services.py`; Test `tests/test_rework_service.py`

**Produces:** `ReworkDeps`, `ReworkService.tick() -> dict[str, int]` with counters `detected, queued, exhausted, unknown, finished`; `tlmc run pr-rework`.

Candidate selection (only the newest attempt per problem, no existing `Rejection`):
```python
latest = select(func.max(Submission.attempt_no)).where(Submission.problem_id == Problem.id).scalar_subquery()
```

- [ ] **Step 1: failing tests** `tests/test_rework_service.py` (integration; `FakeGh` returns the `collect_raw` payload; `FakeSpawner` from `tests/helpers.py`; `ZeroSummarizer`/`Fixed` fake summarizer). Cases:
  1. closed PR + detect=closed → one `Rejection(status="reworking")`, one rework task spawned, problem `in_progress`.
  2. open PR with CHANGES_REQUESTED + detect=closed → nothing; with detect=changes_requested → task created.
  3. unknown reason → `Rejection.status == "reason_unknown"`, no task, event `rework_reason_unknown`.
  4. limit: 2 existing submissions, limit 2 → problem `resubmit_exhausted`, rejection `exhausted`, no spawn; then `unlock` + tick → spawned.
  5. per-problem override beats global limit.
  6. pause `drain`/`stop` or no capacity (`count_active >= limit`) → rejection stays `pending`, no task.
  7. `upstream_status != open` → rejection `abandoned`.
  8. a finished rework task that produced a new submission marks the old rejection `done`; one that ended `UNPROVABLE` marks it `failed`.
  9. `rework.enabled=false` → tick returns `{}`.
- [ ] **Step 2:** run → FAIL.
- [ ] **Step 3: implement `service.py`.**
```python
@dataclass
class ReworkDeps:
    engine: Engine
    settings_fn: Callable[[], Settings]
    redis_state: RedisState
    gh: object
    spawner: object                    # .spawn_worker(task_id: str)
    summarizer: Summarizer
    clock: Callable[[], datetime] = utcnow

class ReworkService:
    def __init__(self, d: ReworkDeps): self.d = d

    def tick(self) -> dict[str, int]:
        settings = self.d.settings_fn()
        cfg = settings.rework
        rep = dict.fromkeys(("detected", "queued", "exhausted", "unknown", "finished"), 0)
        if not cfg.enabled:
            return {}
        self._finish(rep)
        self._detect(settings, rep)
        pause = effective_pause(settings.pause, self.d.redis_state.get_pause())
        if pause == Pause.none:
            self._dispatch(settings, rep)
        return rep
```
  - `_detect`: for each candidate submission (`pr_state in ("open","closed")`, no `Rejection`, newest attempt) compute `kind = should_detect(cfg.detect, sub.pr_state, sub.pr_comments)`; if set → `raw = collect_raw(gh, settings.upstream_repo, sub.pr_number)`; `summ = summarizer.summarize(raw)`; insert `Rejection(kind, raw, category, summary, action_items, status="pending" if summ.known else "reason_unknown")`; event `rework_rejection_detected` (or `rework_reason_unknown`); `GhError` → log, skip (retry next tick).
  - `_dispatch` (per `pending` rejection, oldest first):
    1. `Problem.upstream_status != open` → `abandoned`.
    2. `submission_count >= effective_limit` → `Problem.local_status = resubmit_exhausted`, rejection `exhausted`, event `rework_exhausted`.
    3. capacity: `limit = concurrency_limit(settings, redis_state, now.timestamp())`; `count_active(s) + (queued_this_tick) >= limit` → break.
    4. `create_rework_task(s, pid, sub.id, context)` where context =
       `f"Previous PR: {sub.pr_url}\nKind: {kind}\nCategory: {category}\n\n{summary}\n\nAction items:\n- ..."`; after commit `spawner.spawn_worker(str(task.id))`; rejection → `reworking`. A `ValueError`/`IntegrityError` (task already open) → leave `pending`.
  - `_finish`: for rejections `reworking`, find tasks with `rework_of_submission_id == rejection.submission_id` in `COMPLETED_STATES`; if a `Submission` with that `rework_of_submission_id` exists → `done`, else → `failed`.
  - CLI:
```python
@run_app.command("pr-rework")
def run_pr_rework_cmd() -> None:
    from tlmc.rework.service import build_service
    ctx = build_context()
    stop = threading.Event(); install_stop_handlers(stop)
    svc = build_service(ctx, build_spawner())
    run_loop("pr-rework", svc.tick, lambda: load_settings().rework.poll_minutes * 60, stop)
```
    `build_service` (in `service.py`, importing wiring lazily): `ChainSummarizer([AgentSummarizer(...), HeuristicSummarizer()])` when an agent runner can be built, else heuristic only. Use a Redis lock like the other single-instance services (copy the exact lock helper call from `run_scheduler_cmd`).
  - `docker/supervisord.conf`: add `pr-rework` to `[group:tlmc] programs=` and a `[program:pr-rework]` section copied from `[program:pr-tracker]` (log `pr-rework.log`). Update `tests/test_cli_services.py` service-name tuple and `tests/test_docker_configs.py` expectations.
- [ ] **Step 4:** `.venv/bin/pytest -q` and `TLMC_TEST_PG_URL=... .venv/bin/pytest -m integration -q` PASS.
- [ ] **Step 5:** commit `feat(rework): pr-rework service`.

---

### Task A7: CLI helpers and docs

**Files:** Modify `src/tlmc/cli.py`, `docs/operations.md`, `docs/threat-model.md`, `README.md`; Test `tests/test_cli.py`

- [ ] **Step 1: failing test:** `tlmc rework unlock <problem> [--limit N]` calls `unlock` (CliRunner + `engine` fixture or monkeypatched `build_context`); `tlmc rework status --json` prints rejections grouped by status.
- [ ] **Step 2–4:** add a `rework_app = typer.Typer()` registered as `rework` with `unlock` and `status`; document the `rework.*` settings, rejection statuses, and the AI-summary data flow (PR text is sent to the summarizer agent) in `docs/operations.md` and `docs/threat-model.md`.
- [ ] **Step 5:** commit `feat(rework): cli and docs`.

## Self-review against spec
- §5.1 detection → A3/A6; §5.2 reasons → A4; §5.3 task → A2/A5/A6; §5.4 strategies → A5; §5.5 limits/unlock → A3/A6/A7; §5.6 config → A1; §6 data model → A2; §8 tests → each task.
