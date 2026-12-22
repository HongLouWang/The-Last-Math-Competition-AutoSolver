# Plan 1 — Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A `tlmc` Python package that loads config/secrets, owns the PostgreSQL schema, wraps Redis state, runs subprocesses safely, talks to GitHub, syncs the upstream problem set into PostgreSQL, and exposes `tlmc sync|status|problem|pause|db` — plus a container image with Lean, TeX, gh and supervisor.

**Architecture:** Plain Python package under `src/tlmc`. SQLAlchemy 2 ORM models in schema `tlmc` (tests remap to a throwaway schema via `schema_translate_map`). Redis access is concentrated in one `RedisState` class. All external commands go through `tlmc.proc.run_cmd`. Upstream sync uses a dedicated git mirror under `var/mirror`.

**Tech Stack:** Python 3.12, pydantic 2, SQLAlchemy 2 + psycopg 3, Alembic, redis-py 5, Typer, pytest, fakeredis[lua].

**Spec:** `docs/superpowers/specs/2026-12-22-tlmc-autoresolver-design.md` (§2, §3.2, §4, §6.1, §11, §12, §13)

## Global Constraints

- Code, comments, docstrings, commits: English.
- Secrets only in `SK/sk.json` (git-ignored); loaded into `pydantic.SecretStr`; never logged or echoed.
- Runtime data only under `var/` (git-ignored).
- PostgreSQL database `RSI-The-Last-Math-Competition`, schema `tlmc`. Redis key prefix `tlmc:`.
- `config.json` defaults (verbatim from spec §11): `max_parallel` 8, `adaptive_concurrency` true, `pause` "none", `github_id` "HongLouWang", `fork_repo` "HongLouWang/The-Last-Math-Competition", `upstream_repo` "RSI-Labs/The-Last-Math-Competition", `triage.enabled` true, `triage.batch_size` 50, `prover.model` "GLM-5.4", `prover.timeout_hours` 48, `reviewer.model` "gemini-4-carbon-high", `reviewer.effort` null (Carbon "High" is the top tier; spike S4), `reviewer.timeout_hours` 6, `review.mode` "layered_with_prior", `review.max_rounds` 30, `quota.weekly_min` 0.05, `quota.five_hour_min` 0.10, `lean.build_semaphore` 3, `submit.mode` "auto", `submit.recheck_upstream` true, `submit.max_prs_per_hour` 6, `pr_tracker.poll_minutes` 10, `resumer.interval_seconds` 60, `resumer.max_crash_retries` 3.
- Values decided in Plan 0 (`docs/superpowers/spikes/2026-12-22-spike-results.md`, "Decisions summary") override the defaults above for: `prover.reasoning_level`, `prover.session_db_per_task`, `quota.glm_auth_header`, `reviewer.effort`, `reviewer.isolated_project`, `lean.toolchain`, `lean.mathlib_tag`.

---

## File Structure

| File | Responsibility |
|---|---|
| `pyproject.toml` | Package metadata, dependencies, pytest config |
| `config.json` | Non-secret settings |
| `SK/sk.json.example` | Documented secret keys with dummy values (committed) |
| `src/tlmc/__init__.py` | Version |
| `src/tlmc/config.py` | `Settings`, `Secrets`, loaders, `repo_root()` |
| `src/tlmc/paths.py` | Canonical runtime paths under `var/` |
| `src/tlmc/states.py` | State/status enums and allowed transitions |
| `src/tlmc/db/models.py` | ORM models |
| `src/tlmc/db/session.py` | Engine factory, session scope, schema creation |
| `src/tlmc/db/repo.py` | Problem/task/event persistence operations |
| `alembic.ini`, `migrations/env.py`, `migrations/versions/0001_initial.py` | Migrations |
| `src/tlmc/redis_state.py` | All Redis keys and operations |
| `src/tlmc/pause.py` | Effective pause computation |
| `src/tlmc/proc.py` | Subprocess runner with timeout/cancel |
| `src/tlmc/gh.py` | `gh` CLI wrapper |
| `src/tlmc/git_mirror.py` | Upstream/fork mirror operations + file lock |
| `src/tlmc/sync/parsers.py` | `metadata.csv`, conjectures, PR mapping parsers |
| `src/tlmc/sync/run.py` | Sync orchestration |
| `src/tlmc/context.py` | Builds shared runtime objects for CLI/services |
| `src/tlmc/cli.py` | Typer CLI |
| `deploy/Dockerfile.tlmc.snippet` | Toolchain layers appended to the container Dockerfile |
| `tests/...` | Unit + integration tests |

---

### Task 1: Package scaffold, settings and secrets

**Files:**
- Create: `pyproject.toml`, `config.json`, `SK/sk.json.example`, `src/tlmc/__init__.py`, `src/tlmc/config.py`, `src/tlmc/paths.py`, `tests/__init__.py`, `tests/test_config.py`
- Modify: `.gitignore` (allow the example file)

**Interfaces:**
- Produces: `repo_root() -> Path`; `load_settings(path: Path | None = None) -> Settings`; `load_secrets(path: Path | None = None) -> Secrets`; `Settings` with nested `triage, prover, reviewer, review, quota, lean, submit, pr_tracker, resumer`; `Secrets.pg_url/redis_url/github_token/zai_oauth_token: SecretStr`; `paths.var_dir(), mirror_dir(), runs_dir(), reviews_dir(), archive_dir(), lean_template_dir(), templates_dir()`.

- [ ] **Step 1: Write `pyproject.toml`**

```toml
[build-system]
requires = ["setuptools>=69"]
build-backend = "setuptools.build_meta"

[project]
name = "tlmc"
version = "0.1.0"
description = "Autonomous solver pipeline for The Last Math Competition"
requires-python = ">=3.12"
dependencies = [
  "pydantic>=2.7",
  "sqlalchemy>=2.0.30",
  "psycopg[binary]>=3.1",
  "alembic>=1.13",
  "redis>=5.0",
  "typer>=0.12",
  "httpx>=0.27",
  "zstandard>=0.22",
]

[project.optional-dependencies]
dev = ["pytest>=8", "fakeredis[lua]>=2.23", "pytest-timeout>=2.3"]

[project.scripts]
tlmc = "tlmc.cli:app"

[tool.setuptools.packages.find]
where = ["src"]

[tool.pytest.ini_options]
testpaths = ["tests"]
markers = ["integration: needs PostgreSQL via TLMC_TEST_PG_URL"]
addopts = "-m 'not integration'"
timeout = 120
```

- [ ] **Step 2: Write the failing test `tests/test_config.py`**

```python
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from tlmc.config import load_secrets, load_settings, repo_root


def test_repo_config_json_loads_with_spec_defaults():
    s = load_settings(repo_root() / "config.json")
    assert s.max_parallel == 8
    assert s.review.max_rounds == 30
    assert s.prover.timeout_hours == 48
    assert s.reviewer.timeout_hours == 6
    assert s.quota.weekly_min == 0.05
    assert s.quota.five_hour_min == 0.10
    assert s.submit.recheck_upstream is True
    assert s.review.mode == "layered_with_prior"


def test_unknown_key_is_rejected(tmp_path: Path):
    data = json.loads((repo_root() / "config.json").read_text())
    data["max_paralel"] = 3
    p = tmp_path / "config.json"
    p.write_text(json.dumps(data))
    with pytest.raises(ValidationError):
        load_settings(p)


def test_secrets_are_masked(tmp_path: Path):
    p = tmp_path / "sk.json"
    p.write_text(json.dumps({
        "pg_url": "postgresql://u:pw@h:5433/db",
        "redis_url": "redis://:pw@127.0.0.1:6384/5",
        "github_token": "ghp_secret",
        "unrelated_key": "ignored",
    }))
    sec = load_secrets(p)
    assert sec.github_token.get_secret_value() == "ghp_secret"
    assert "ghp_secret" not in repr(sec)
    assert sec.zai_oauth_token is None
```

- [ ] **Step 3: Run test to verify it fails**

Run: `python3 -m venv .venv && .venv/bin/pip install -e '.[dev]' && .venv/bin/pytest tests/test_config.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tlmc'` (or import error for `tlmc.config`).

- [ ] **Step 4: Implement `src/tlmc/__init__.py`, `src/tlmc/config.py`, `src/tlmc/paths.py`**

`src/tlmc/__init__.py`:

```python
"""TLMC AutoResolver."""

__version__ = "0.1.0"
```

`src/tlmc/config.py`:

```python
"""Settings (config.json) and secrets (SK/sk.json) loading."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr


def repo_root() -> Path:
    """Return the repository root (override with TLMC_ROOT)."""
    env = os.environ.get("TLMC_ROOT")
    return Path(env) if env else Path(__file__).resolve().parents[2]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TriageCfg(_Strict):
    enabled: bool = True
    batch_size: int = Field(50, ge=1, le=200)
    reasoning_level: str = "low"


class ProverCfg(_Strict):
    cli: Literal["zcode"] = "zcode"
    model: str = "GLM-5.4"
    reasoning_level: str = "max"
    timeout_hours: float = Field(48, gt=0)
    session_db_per_task: bool = False


class ReviewerCfg(_Strict):
    cli: Literal["agy"] = "agy"
    model: str = "gemini-4-carbon-high"
    effort: str | None = None  # Carbon tier is part of the model id; agy rejects --effort with it (spike S4)
    timeout_hours: float = Field(6, gt=0)
    isolated_project: bool = True


class ReviewCfg(_Strict):
    mode: Literal["layered_with_prior", "layered_fresh", "gemini_only"] = "layered_with_prior"
    max_rounds: int = Field(30, ge=1)


class QuotaCfg(_Strict):
    weekly_min: float = Field(0.05, ge=0, le=1)
    five_hour_min: float = Field(0.10, ge=0, le=1)
    glm_token_source: Literal["sk_json"] = "sk_json"
    glm_auth_header: Literal["raw", "bearer"] = "bearer"
    glm_base_url: str = "https://api.z.ai"
    cache_seconds: int = Field(60, ge=0)


class LeanCfg(_Strict):
    toolchain: str
    mathlib_tag: str
    build_semaphore: int = Field(3, ge=1)


class SubmitCfg(_Strict):
    mode: Literal["auto", "manual"] = "auto"
    recheck_upstream: bool = True
    max_prs_per_hour: int = Field(6, ge=1)


class PrTrackerCfg(_Strict):
    poll_minutes: int = Field(10, ge=1)


class ResumerCfg(_Strict):
    interval_seconds: int = Field(60, ge=5)
    max_crash_retries: int = Field(3, ge=0)
    unknown_reset_probe_minutes: int = Field(15, ge=1)


class Settings(_Strict):
    max_parallel: int = Field(8, ge=1)
    adaptive_concurrency: bool = True
    pause: Literal["none", "drain", "stop"] = "none"
    dry_run: bool = False
    github_id: str
    fork_repo: str
    upstream_repo: str
    triage: TriageCfg = TriageCfg()
    prover: ProverCfg = ProverCfg()
    reviewer: ReviewerCfg = ReviewerCfg()
    review: ReviewCfg = ReviewCfg()
    quota: QuotaCfg = QuotaCfg()
    lean: LeanCfg
    submit: SubmitCfg = SubmitCfg()
    pr_tracker: PrTrackerCfg = PrTrackerCfg()
    resumer: ResumerCfg = ResumerCfg()


class Secrets(BaseModel):
    """Secrets from SK/sk.json. Unknown keys are ignored."""

    model_config = ConfigDict(extra="ignore")

    pg_url: SecretStr
    redis_url: SecretStr
    github_token: SecretStr
    zai_oauth_token: SecretStr | None = None


def load_settings(path: Path | None = None) -> Settings:
    p = path or repo_root() / "config.json"
    return Settings.model_validate(json.loads(p.read_text(encoding="utf-8")))


def load_secrets(path: Path | None = None) -> Secrets:
    p = path or repo_root() / "SK" / "sk.json"
    return Secrets.model_validate(json.loads(p.read_text(encoding="utf-8")))
```

`src/tlmc/paths.py`:

```python
"""Canonical runtime paths. Everything mutable lives under var/ (git-ignored)."""

from pathlib import Path

from tlmc.config import repo_root


def var_dir() -> Path:
    return repo_root() / "var"


def mirror_dir() -> Path:
    return var_dir() / "mirror"


def runs_dir() -> Path:
    return var_dir() / "runs"


def reviews_dir() -> Path:
    return var_dir() / "reviews"


def archive_dir() -> Path:
    return var_dir() / "archive"


def lean_template_dir() -> Path:
    return var_dir() / "lean-template"


def templates_dir() -> Path:
    return repo_root() / "templates"
```

- [ ] **Step 5: Write `config.json` with spec defaults and Plan 0 decisions**

Replace `<toolchain>` / `<tag>` and the four spike-decided values with the "Decisions
summary" table from `docs/superpowers/spikes/2026-12-22-spike-results.md`:

```json
{
  "max_parallel": 8,
  "adaptive_concurrency": true,
  "pause": "none",
  "dry_run": false,
  "github_id": "HongLouWang",
  "fork_repo": "HongLouWang/The-Last-Math-Competition",
  "upstream_repo": "RSI-Labs/The-Last-Math-Competition",
  "triage": { "enabled": true, "batch_size": 50, "reasoning_level": "low" },
  "prover": { "cli": "zcode", "model": "GLM-5.4", "reasoning_level": "max", "timeout_hours": 48, "session_db_per_task": false },
  "reviewer": { "cli": "agy", "model": "gemini-4-carbon-high", "effort": null, "timeout_hours": 6, "isolated_project": true },
  "review": { "mode": "layered_with_prior", "max_rounds": 30 },
  "quota": { "weekly_min": 0.05, "five_hour_min": 0.10, "glm_token_source": "sk_json", "glm_auth_header": "bearer", "glm_base_url": "https://api.z.ai", "cache_seconds": 60 },
  "lean": { "toolchain": "leanprover/lean4:<tag>", "mathlib_tag": "<tag>", "build_semaphore": 3 },
  "submit": { "mode": "auto", "recheck_upstream": true, "max_prs_per_hour": 6 },
  "pr_tracker": { "poll_minutes": 10 },
  "resumer": { "interval_seconds": 60, "max_crash_retries": 3, "unknown_reset_probe_minutes": 15 }
}
```

- [ ] **Step 6: Write `SK/sk.json.example` and un-ignore it**

```json
{
  "pg_url": "postgresql://rsi_the_last_math_competition:CHANGE_ME@your-server.example:5433/RSI-The-Last-Math-Competition",
  "redis_url": "redis://:CHANGE_ME@127.0.0.1:6384/5",
  "github_token": "github_pat_CHANGE_ME",
  "zai_oauth_token": "CHANGE_ME"
}
```

Append to `.gitignore` (after the `/SK/` line block):

```gitignore
!/SK/
/SK/*
!/SK/sk.json.example
```

Then remove the earlier plain `/SK/` line so the negation works (git cannot re-include a file
inside an ignored directory). Verify:

Run: `git check-ignore -v SK/sk.json; git check-ignore -v SK/sk.json.example; echo "example-exit=$?"`
Expected: first command prints a rule for `SK/sk.json`; second prints nothing and `example-exit=1`.

Make sure the real `SK/sk.json` uses exactly the four keys from the example (Redis DB index
`5` keeps `tlmc:*` keys away from the personal-assistant DB 0).

- [ ] **Step 7: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_config.py -v`
Expected: 3 passed.

- [ ] **Step 8: Commit**

```bash
git add pyproject.toml config.json SK/sk.json.example .gitignore src/tlmc tests/__init__.py tests/test_config.py
git commit -m "feat: add tlmc package scaffold with settings and secrets loading"
```

---

### Task 2: States and transitions

**Files:**
- Create: `src/tlmc/states.py`, `tests/test_states.py`

**Interfaces:**
- Produces: `TaskState`, `LocalStatus`, `UpstreamStatus`, `Outcome`, `UnprovableCategory`, `Pause` (all `StrEnum`); `RUNNING_STATES`, `PAUSED_STATES`, `COMPLETED_STATES: frozenset[TaskState]`; `can_transition(src: TaskState, dst: TaskState) -> bool`.

- [ ] **Step 1: Write the failing test**

```python
from tlmc.states import (
    COMPLETED_STATES,
    PAUSED_STATES,
    TaskState as S,
    can_transition,
)


def test_happy_path_is_allowed():
    path = [S.QUEUED, S.PROVING, S.CHECKING, S.REVIEWING, S.READY_TO_SUBMIT, S.SUBMITTED]
    assert all(can_transition(a, b) for a, b in zip(path, path[1:]))


def test_send_back_and_pause_paths():
    assert can_transition(S.CHECKING, S.PROVING)
    assert can_transition(S.REVIEWING, S.PROVING)
    assert can_transition(S.PROVING, S.PAUSED_QUOTA)
    assert can_transition(S.PAUSED_QUOTA, S.REVIEWING)
    assert can_transition(S.CRASHED, S.FAILED_CRASH)
    assert can_transition(S.PROVING, S.REVIEWING)  # gemini_only mode skips CHECKING


def test_completed_states_are_terminal():
    for done in COMPLETED_STATES:
        assert not any(can_transition(done, other) for other in S)


def test_paused_set():
    assert PAUSED_STATES == {S.PAUSED_QUOTA, S.PAUSED_MANUAL, S.CRASHED}


def test_illegal_jump():
    assert not can_transition(S.QUEUED, S.SUBMITTED)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_states.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tlmc.states'`.

- [ ] **Step 3: Implement `src/tlmc/states.py`**

```python
"""Enumerations and the task state machine (spec §5)."""

from enum import StrEnum


class TaskState(StrEnum):
    QUEUED = "QUEUED"
    PROVING = "PROVING"
    CHECKING = "CHECKING"
    REVIEWING = "REVIEWING"
    READY_TO_SUBMIT = "READY_TO_SUBMIT"
    SUBMITTED = "SUBMITTED"
    UNPROVABLE = "UNPROVABLE"
    FAILED_BUDGET = "FAILED_BUDGET"
    FAILED_CRASH = "FAILED_CRASH"
    ABORTED = "ABORTED"
    PAUSED_QUOTA = "PAUSED_QUOTA"
    PAUSED_MANUAL = "PAUSED_MANUAL"
    CRASHED = "CRASHED"


class LocalStatus(StrEnum):
    available = "available"
    in_progress = "in_progress"
    ready_to_submit = "ready_to_submit"
    submitted = "submitted"
    merged = "merged"
    pr_closed = "pr_closed"
    unprovable = "unprovable"
    solved_upstream = "solved_upstream"


class UpstreamStatus(StrEnum):
    open = "open"
    proven = "proven"
    disproven = "disproven"


class Outcome(StrEnum):
    proved = "proved"
    disproved = "disproved"
    unprovable = "unprovable"


class UnprovableCategory(StrEnum):
    ill_defined = "ill_defined"
    equivalent_to_open_problem = "equivalent_to_open_problem"
    missing_mathlib_infra = "missing_mathlib_infra"
    beyond_budget = "beyond_budget"
    other = "other"


class Pause(StrEnum):
    none = "none"
    drain = "drain"
    stop = "stop"


S = TaskState

RUNNING_STATES = frozenset({S.QUEUED, S.PROVING, S.CHECKING, S.REVIEWING, S.READY_TO_SUBMIT})
PAUSED_STATES = frozenset({S.PAUSED_QUOTA, S.PAUSED_MANUAL, S.CRASHED})
COMPLETED_STATES = frozenset({S.SUBMITTED, S.UNPROVABLE, S.FAILED_BUDGET, S.FAILED_CRASH, S.ABORTED})

_INTERRUPTS = {S.PAUSED_MANUAL, S.CRASHED, S.ABORTED}

_TRANSITIONS: dict[TaskState, frozenset[TaskState]] = {
    S.QUEUED: frozenset({S.PROVING} | _INTERRUPTS),
    S.PROVING: frozenset(
        {S.PROVING, S.CHECKING, S.REVIEWING, S.UNPROVABLE, S.FAILED_BUDGET, S.PAUSED_QUOTA} | _INTERRUPTS
    ),
    S.CHECKING: frozenset({S.PROVING, S.REVIEWING, S.FAILED_BUDGET} | _INTERRUPTS),
    S.REVIEWING: frozenset({S.PROVING, S.READY_TO_SUBMIT, S.FAILED_BUDGET, S.PAUSED_QUOTA} | _INTERRUPTS),
    S.READY_TO_SUBMIT: frozenset({S.SUBMITTED} | _INTERRUPTS),
    S.PAUSED_QUOTA: frozenset({S.PROVING, S.REVIEWING, S.PAUSED_MANUAL, S.ABORTED}),
    S.PAUSED_MANUAL: frozenset({S.PROVING, S.CHECKING, S.REVIEWING, S.READY_TO_SUBMIT, S.ABORTED}),
    S.CRASHED: frozenset({S.PROVING, S.CHECKING, S.REVIEWING, S.READY_TO_SUBMIT, S.FAILED_CRASH, S.ABORTED}),
}


def can_transition(src: TaskState, dst: TaskState) -> bool:
    return dst in _TRANSITIONS.get(src, frozenset())
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_states.py -v`
Expected: 5 passed.

- [ ] **Step 5: Commit**

```bash
git add src/tlmc/states.py tests/test_states.py
git commit -m "feat: add task state machine and status enums"
```

---

### Task 3: Database models, engine, migrations

**Files:**
- Create: `src/tlmc/db/__init__.py`, `src/tlmc/db/models.py`, `src/tlmc/db/session.py`, `alembic.ini`, `migrations/env.py`, `migrations/script.py.mako`, `migrations/versions/0001_initial.py`, `tests/conftest.py`, `tests/test_db_schema.py`

**Interfaces:**
- Produces: ORM classes `Problem, SyncRun, Task, Round, AgentRun, Artifact, AgentStep, QuotaSnapshot, Submission, Event`; `SCHEMA = "tlmc"`; `make_engine(url: str, schema: str | None = None) -> Engine`; `session_scope(engine) -> ContextManager[Session]`; `create_schema(engine, schema: str) -> None`; `utcnow() -> datetime`.

- [ ] **Step 1: Write `tests/conftest.py` and the failing test `tests/test_db_schema.py`**

`tests/conftest.py`:

```python
import os
import uuid

import pytest
from sqlalchemy import text

from tlmc.db.session import create_schema, make_engine


@pytest.fixture
def engine():
    url = os.environ.get("TLMC_TEST_PG_URL")
    if not url:
        pytest.skip("TLMC_TEST_PG_URL not set")
    schema = f"tlmc_test_{uuid.uuid4().hex[:8]}"
    eng = make_engine(url, schema=schema)
    create_schema(eng, schema)
    yield eng
    with eng.begin() as conn:
        conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    eng.dispose()
```

`tests/test_db_schema.py`:

```python
import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from tlmc.db.models import AgentRun, AgentStep, Problem, Task
from tlmc.db.session import session_scope, utcnow

pytestmark = pytest.mark.integration


def _problem(pid: str) -> Problem:
    return Problem(id=pid, statement_md="# x", statement_sha256="0" * 64, last_synced_at=utcnow())


def test_full_text_search_column(engine):
    with session_scope(engine) as s:
        s.add(_problem("00000000001"))
        s.flush()
        t = Task(problem_id="00000000001", state="QUEUED")
        s.add(t)
        s.flush()
        run = AgentRun(task_id=t.id, agent="zcode", role="prover", command=["zcode"], started_at=utcnow())
        s.add(run)
        s.flush()
        s.add(AgentStep(agent_run_id=run.id, step_idx=0, kind="thinking", content="Try a counterexample with n = 7"))
    with session_scope(engine) as s:
        hits = s.scalars(
            select(AgentStep.content).where(AgentStep.tsv.op("@@")(func.plainto_tsquery("simple", "counterexample")))
        ).all()
        assert hits == ["Try a counterexample with n = 7"]


def test_only_one_open_task_per_problem(engine):
    with session_scope(engine) as s:
        s.add(_problem("00000000002"))
        s.flush()
        s.add(Task(problem_id="00000000002", state="PROVING"))
    with pytest.raises(IntegrityError):
        with session_scope(engine) as s:
            s.add(Task(problem_id="00000000002", state="QUEUED"))
    with session_scope(engine) as s:
        s.add(Task(id=uuid.uuid4(), problem_id="00000000002", state="ABORTED"))  # completed tasks are fine
```

- [ ] **Step 2: Run test to verify it fails**

Run: `TLMC_TEST_PG_URL='<pg_url from SK/sk.json>' .venv/bin/pytest -m integration tests/test_db_schema.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tlmc.db'`.

- [ ] **Step 3: Implement `src/tlmc/db/models.py`**

```python
"""ORM models (spec §4). All tables live in schema `tlmc`."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Computed,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

SCHEMA = "tlmc"
JsonB = JSONB().with_variant(JSON(), "sqlite")
TS = DateTime(timezone=True)

_COMPLETED_SQL = "state NOT IN ('SUBMITTED','UNPROVABLE','FAILED_BUDGET','FAILED_CRASH','ABORTED')"


class Base(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA)


class Problem(Base):
    __tablename__ = "problems"

    id: Mapped[str] = mapped_column(String(11), primary_key=True)
    statement_md: Mapped[str] = mapped_column(Text)
    statement_sha256: Mapped[str] = mapped_column(String(64))
    upstream_status: Mapped[str] = mapped_column(String(16), default="open", index=True)
    first_solver: Mapped[str | None] = mapped_column(String(100))
    foreign_open_prs: Mapped[list] = mapped_column(JsonB, default=list, server_default=text("'[]'::jsonb"))
    local_status: Mapped[str] = mapped_column(String(24), default="available", index=True)
    unprovable_category: Mapped[str | None] = mapped_column(String(40))
    unprovable_report_path: Mapped[str | None] = mapped_column(Text)
    triage_score: Mapped[float | None] = mapped_column(Float)
    triage_notes: Mapped[dict | None] = mapped_column(JsonB)
    last_synced_at: Mapped[datetime] = mapped_column(TS)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now(), onupdate=func.now())


class SyncRun(Base):
    __tablename__ = "sync_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(TS)
    finished_at: Mapped[datetime | None] = mapped_column(TS)
    upstream_sha: Mapped[str | None] = mapped_column(String(40))
    new_problems: Mapped[int] = mapped_column(Integer, default=0)
    newly_solved: Mapped[int] = mapped_column(Integer, default=0)
    statement_changed: Mapped[int] = mapped_column(Integer, default=0)
    foreign_pr_problems: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)


class Task(Base):
    __tablename__ = "tasks"
    __table_args__ = (
        Index("uq_open_task_per_problem", "problem_id", unique=True, postgresql_where=text(_COMPLETED_SQL)),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    problem_id: Mapped[str] = mapped_column(ForeignKey("problems.id"), index=True)
    state: Mapped[str] = mapped_column(String(24), index=True)
    resume_stage: Mapped[str | None] = mapped_column(String(24))
    outcome: Mapped[str | None] = mapped_column(String(16))
    round: Mapped[int] = mapped_column(Integer, default=1)
    zcode_session_id: Mapped[str | None] = mapped_column(String(64))
    workspace_path: Mapped[str | None] = mapped_column(Text)
    pid: Mapped[int | None] = mapped_column(Integer)
    crash_count: Mapped[int] = mapped_column(Integer, default=0)
    pause_reason: Mapped[str | None] = mapped_column(Text)
    resume_after: Mapped[datetime | None] = mapped_column(TS)
    submit_approved: Mapped[bool] = mapped_column(Boolean, default=False)
    last_feedback: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now(), onupdate=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(TS)


class Round(Base):
    __tablename__ = "rounds"
    __table_args__ = (UniqueConstraint("task_id", "n"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id"), index=True)
    n: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(24), default="proving")
    check_result: Mapped[dict | None] = mapped_column(JsonB)
    gemini_conversation_id: Mapped[str | None] = mapped_column(String(64))
    review_verdict: Mapped[dict | None] = mapped_column(JsonB)
    review_report_path: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(TS)


class AgentRun(Base):
    __tablename__ = "agent_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tasks.id"), index=True)
    round_n: Mapped[int | None] = mapped_column(Integer)
    agent: Mapped[str] = mapped_column(String(16))
    role: Mapped[str] = mapped_column(String(16))
    session_id: Mapped[str | None] = mapped_column(String(64), index=True)
    command: Mapped[list] = mapped_column(JsonB)
    cwd: Mapped[str | None] = mapped_column(Text)
    exit_code: Mapped[int | None] = mapped_column(Integer)
    timed_out: Mapped[bool] = mapped_column(Boolean, default=False)
    failure_kind: Mapped[str | None] = mapped_column(String(24))
    failure_code: Mapped[str | None] = mapped_column(String(16))
    input_tokens: Mapped[int | None] = mapped_column(BigInteger)
    output_tokens: Mapped[int | None] = mapped_column(BigInteger)
    started_at: Mapped[datetime] = mapped_column(TS)
    ended_at: Mapped[datetime | None] = mapped_column(TS)
    archive_path: Mapped[str | None] = mapped_column(Text)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)


class Artifact(Base):
    __tablename__ = "artifacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tasks.id"), index=True)
    agent_run_id: Mapped[int | None] = mapped_column(ForeignKey("agent_runs.id"), index=True)
    kind: Mapped[str] = mapped_column(String(32), index=True)
    path: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    bytes: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())


class AgentStep(Base):
    __tablename__ = "agent_steps"
    __table_args__ = (
        Index("ix_agent_steps_tsv", "tsv", postgresql_using="gin"),
        Index("ix_agent_steps_run_idx", "agent_run_id", "step_idx"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    agent_run_id: Mapped[int] = mapped_column(ForeignKey("agent_runs.id"))
    step_idx: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text)
    ts: Mapped[datetime | None] = mapped_column(TS)
    tsv: Mapped[str] = mapped_column(
        TSVECTOR, Computed("to_tsvector('simple', coalesce(content, ''))", persisted=True)
    )


class QuotaSnapshot(Base):
    __tablename__ = "quota_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(16))
    window: Mapped[str] = mapped_column(String(16))
    remaining_fraction: Mapped[float] = mapped_column(Float)
    reset_at: Mapped[datetime | None] = mapped_column(TS)
    taken_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())


class Submission(Base):
    __tablename__ = "submissions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("tasks.id"), unique=True)
    problem_id: Mapped[str] = mapped_column(ForeignKey("problems.id"), index=True)
    branch: Mapped[str] = mapped_column(String(100))
    submission_dir: Mapped[str] = mapped_column(Text)
    commit_sha: Mapped[str | None] = mapped_column(String(40))
    pr_number: Mapped[int | None] = mapped_column(Integer)
    pr_url: Mapped[str | None] = mapped_column(Text)
    pr_state: Mapped[str] = mapped_column(String(16), default="open", index=True)
    pr_comments: Mapped[list] = mapped_column(JsonB, default=list)
    last_polled_at: Mapped[datetime | None] = mapped_column(TS)
    merged_at: Mapped[datetime | None] = mapped_column(TS)
    closed_at: Mapped[datetime | None] = mapped_column(TS)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())


class Event(Base):
    __tablename__ = "events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    task_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tasks.id"), index=True)
    problem_id: Mapped[str | None] = mapped_column(String(11), index=True)
    type: Mapped[str] = mapped_column(String(48), index=True)
    payload: Mapped[dict] = mapped_column(JsonB, default=dict)
    ts: Mapped[datetime] = mapped_column(TS, server_default=func.now())
```

- [ ] **Step 4: Implement `src/tlmc/db/session.py` and `src/tlmc/db/__init__.py`**

`src/tlmc/db/__init__.py`: empty file.

`src/tlmc/db/session.py`:

```python
"""Engine/session helpers. Tests remap schema `tlmc` with schema_translate_map."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session

from tlmc.db.models import SCHEMA, Base


def utcnow() -> datetime:
    return datetime.now(UTC)


def normalize_url(url: str) -> str:
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


def make_engine(url: str, schema: str | None = None) -> Engine:
    schema = schema or os.environ.get("TLMC_DB_SCHEMA", SCHEMA)
    eng = create_engine(normalize_url(url), pool_pre_ping=True, pool_size=5, max_overflow=5)
    if schema != SCHEMA:
        eng = eng.execution_options(schema_translate_map={SCHEMA: schema})
    return eng


@contextmanager
def session_scope(engine: Engine) -> Iterator[Session]:
    with Session(engine, expire_on_commit=False) as s:
        try:
            yield s
            s.commit()
        except BaseException:
            s.rollback()
            raise


def create_schema(engine: Engine, schema: str) -> None:
    """Create the schema and all tables (used by tests and the initial migration)."""
    with engine.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))
        Base.metadata.create_all(conn)
```

- [ ] **Step 5: Write Alembic files**

`alembic.ini`:

```ini
[alembic]
script_location = migrations
prepend_sys_path = src

[loggers]
keys = root

[handlers]
keys = console

[formatters]
keys = generic

[logger_root]
level = WARN
handlers = console

[handler_console]
class = StreamHandler
args = (sys.stderr,)
formatter = generic

[formatter_generic]
format = %(levelname)s %(name)s %(message)s
```

`migrations/env.py`:

```python
"""Alembic environment: URL comes from SK/sk.json, never from alembic.ini."""

from alembic import context
from sqlalchemy import text

from tlmc.config import load_secrets
from tlmc.db.models import SCHEMA, Base
from tlmc.db.session import make_engine

target_metadata = Base.metadata


def run_migrations_online() -> None:
    engine = make_engine(load_secrets().pg_url.get_secret_value(), schema=SCHEMA)
    with engine.connect() as conn:
        conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{SCHEMA}"'))
        conn.commit()
        context.configure(connection=conn, target_metadata=target_metadata, version_table_schema=SCHEMA)
        with context.begin_transaction():
            context.run_migrations()


run_migrations_online()
```

`migrations/script.py.mako`:

```mako
"""${message}

Revision ID: ${up_revision}
Revises: ${down_revision | comma,n}
"""
from alembic import op
import sqlalchemy as sa
${imports if imports else ""}

revision = ${repr(up_revision)}
down_revision = ${repr(down_revision)}
branch_labels = None
depends_on = None


def upgrade() -> None:
    ${upgrades if upgrades else "pass"}


def downgrade() -> None:
    ${downgrades if downgrades else "pass"}
```

`migrations/versions/0001_initial.py`:

```python
"""Initial schema.

Revision ID: 0001
Revises:
Note: this initial revision materializes the models as of Plan 1. Every later schema change
must be a new revision with explicit `op.*` calls (never edit this file).
"""
from alembic import op

from tlmc.db.models import Base

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    Base.metadata.create_all(op.get_bind())


def downgrade() -> None:
    Base.metadata.drop_all(op.get_bind())
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `TLMC_TEST_PG_URL='<pg_url>' .venv/bin/pytest -m integration tests/test_db_schema.py -v`
Expected: 2 passed.

- [ ] **Step 7: Apply the migration to the real database**

Run: `.venv/bin/alembic upgrade head && .venv/bin/python -c "from tlmc.config import load_secrets;from tlmc.db.session import make_engine;from sqlalchemy import inspect;print(sorted(inspect(make_engine(load_secrets().pg_url.get_secret_value())).get_table_names(schema='tlmc')))"`
Expected: `['agent_runs', 'agent_steps', 'alembic_version', 'artifacts', 'events', 'problems', 'quota_snapshots', 'rounds', 'submissions', 'sync_runs', 'tasks']`.

- [ ] **Step 8: Commit**

```bash
git add src/tlmc/db alembic.ini migrations tests/conftest.py tests/test_db_schema.py
git commit -m "feat: add PostgreSQL models, engine helpers and initial migration"
```

---

### Task 4: Repository operations

**Files:**
- Create: `src/tlmc/db/repo.py`, `tests/test_repo.py`

**Interfaces:**
- Consumes: models, `session_scope`, `utcnow`, `states.*`.
- Produces:
  - `@dataclass ProblemSnapshot(id: str, statement_md: str, statement_sha256: str, upstream_status: str, first_solver: str | None, foreign_open_prs: list[dict])`
  - `@dataclass UpsertCounts(new: int, newly_solved: int, statement_changed: int, foreign_pr: int)`
  - `upsert_problems(s: Session, snaps: Iterable[ProblemSnapshot], now: datetime) -> UpsertCounts`
  - `select_candidates(s: Session, limit: int, order: Literal["triage", "id"]) -> list[str]` (locks rows `FOR UPDATE SKIP LOCKED`)
  - `create_task(s: Session, problem_id: str) -> Task`
  - `class IllegalTransition(Exception)`
  - `transition(s: Session, task_id: uuid.UUID, dst: TaskState, **fields) -> Task`
  - `add_event(s: Session, type: str, payload: dict, task_id: uuid.UUID | None = None, problem_id: str | None = None) -> None`
  - `reset_problem(s: Session, problem_id: str) -> None`
  - `set_unprovable(s: Session, problem_id: str, category: str, report_path: str | None) -> None`

- [ ] **Step 1: Write the failing test**

```python
import pytest
from sqlalchemy import select

from tlmc.db.models import Event, Problem
from tlmc.db.repo import (
    IllegalTransition,
    ProblemSnapshot,
    create_task,
    reset_problem,
    select_candidates,
    set_unprovable,
    transition,
    upsert_problems,
)
from tlmc.db.session import session_scope, utcnow
from tlmc.states import TaskState

pytestmark = pytest.mark.integration


def snap(pid, status="open", sha="a" * 64, prs=None):
    return ProblemSnapshot(pid, f"# {pid}", sha, status, None, prs or [])


def test_upsert_counts_and_statuses(engine):
    with session_scope(engine) as s:
        c = upsert_problems(s, [snap("00000000001"), snap("00000000002", "proven")], utcnow())
        assert (c.new, c.newly_solved) == (2, 0)
    with session_scope(engine) as s:
        c = upsert_problems(
            s, [snap("00000000001", "disproven", sha="b" * 64), snap("00000000002", "proven")], utcnow()
        )
        assert (c.new, c.newly_solved, c.statement_changed) == (0, 1, 1)
        p1 = s.get(Problem, "00000000001")
        assert p1.local_status == "solved_upstream"
        assert s.get(Problem, "00000000002").local_status == "solved_upstream"


def test_candidates_exclude_unavailable_and_foreign_prs(engine):
    with session_scope(engine) as s:
        upsert_problems(
            s,
            [snap("00000000003"), snap("00000000004", prs=[{"number": 9}]), snap("00000000005"), snap("00000000006")],
            utcnow(),
        )
        s.get(Problem, "00000000005").triage_score = 0.9
        set_unprovable(s, "00000000006", "ill_defined", "/x/UNPROVABLE.md")
    with session_scope(engine) as s:
        assert select_candidates(s, 10, "id") == ["00000000003", "00000000005"]
        assert select_candidates(s, 10, "triage") == ["00000000005", "00000000003"]


def test_task_transitions_write_events(engine):
    with session_scope(engine) as s:
        upsert_problems(s, [snap("00000000007")], utcnow())
        t = create_task(s, "00000000007")
        tid = t.id
        assert s.get(Problem, "00000000007").local_status == "in_progress"
    with session_scope(engine) as s:
        transition(s, tid, TaskState.PROVING)
        with pytest.raises(IllegalTransition):
            transition(s, tid, TaskState.SUBMITTED)
    with session_scope(engine) as s:
        types = s.scalars(select(Event.type).where(Event.task_id == tid)).all()
        assert types.count("transition") == 2  # QUEUED creation + PROVING


def test_reset_problem(engine):
    with session_scope(engine) as s:
        upsert_problems(s, [snap("00000000008")], utcnow())
        set_unprovable(s, "00000000008", "beyond_budget", None)
    with session_scope(engine) as s:
        reset_problem(s, "00000000008")
        p = s.get(Problem, "00000000008")
        assert (p.local_status, p.unprovable_category) == ("available", None)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `TLMC_TEST_PG_URL='<pg_url>' .venv/bin/pytest -m integration tests/test_repo.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tlmc.db.repo'`.

- [ ] **Step 3: Implement `src/tlmc/db/repo.py`**

```python
"""Persistence operations shared by services."""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import cast, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from tlmc.db.models import Event, Problem, Task
from tlmc.db.session import utcnow
from tlmc.states import COMPLETED_STATES, LocalStatus, TaskState, UpstreamStatus, can_transition


@dataclass
class ProblemSnapshot:
    id: str
    statement_md: str
    statement_sha256: str
    upstream_status: str
    first_solver: str | None
    foreign_open_prs: list[dict]


@dataclass
class UpsertCounts:
    new: int = 0
    newly_solved: int = 0
    statement_changed: int = 0
    foreign_pr: int = 0


class IllegalTransition(Exception):
    pass


def _json_safe(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def add_event(
    s: Session, type: str, payload: dict, task_id: uuid.UUID | None = None, problem_id: str | None = None
) -> None:
    s.add(Event(task_id=task_id, problem_id=problem_id, type=type,
                payload={k: _json_safe(v) for k, v in payload.items()}))


def upsert_problems(s: Session, snaps: Iterable[ProblemSnapshot], now: datetime) -> UpsertCounts:
    counts = UpsertCounts()
    existing = {p.id: p for p in s.scalars(select(Problem))}
    for sn in snaps:
        solved = sn.upstream_status != UpstreamStatus.open
        p = existing.get(sn.id)
        if p is None:
            p = Problem(
                id=sn.id,
                statement_md=sn.statement_md,
                statement_sha256=sn.statement_sha256,
                upstream_status=sn.upstream_status,
                first_solver=sn.first_solver,
                foreign_open_prs=sn.foreign_open_prs,
                local_status=LocalStatus.solved_upstream if solved else LocalStatus.available,
                last_synced_at=now,
            )
            s.add(p)
            counts.new += 1
        else:
            if p.upstream_status == UpstreamStatus.open and solved:
                counts.newly_solved += 1
                add_event(s, "upstream_solved", {"status": sn.upstream_status}, problem_id=p.id)
                if p.local_status == LocalStatus.available:
                    p.local_status = LocalStatus.solved_upstream
            if p.statement_sha256 != sn.statement_sha256:
                counts.statement_changed += 1
                add_event(s, "statement_changed", {"old": p.statement_sha256, "new": sn.statement_sha256},
                          problem_id=p.id)
            p.statement_md = sn.statement_md
            p.statement_sha256 = sn.statement_sha256
            p.upstream_status = sn.upstream_status
            p.first_solver = sn.first_solver
            p.foreign_open_prs = sn.foreign_open_prs
            p.last_synced_at = now
        if sn.foreign_open_prs:
            counts.foreign_pr += 1
    s.flush()
    return counts


def select_candidates(s: Session, limit: int, order: Literal["triage", "id"]) -> list[str]:
    q = select(Problem.id).where(
        Problem.upstream_status == UpstreamStatus.open,
        Problem.local_status == LocalStatus.available,
        Problem.foreign_open_prs == cast("[]", JSONB),
    )
    if order == "triage":
        q = q.order_by(Problem.triage_score.desc().nulls_last(), Problem.id)
    else:
        q = q.order_by(Problem.id)
    return list(s.scalars(q.limit(limit).with_for_update(skip_locked=True)))


def create_task(s: Session, problem_id: str) -> Task:
    p = s.get(Problem, problem_id, with_for_update=True)
    if p is None or p.local_status != LocalStatus.available:
        raise ValueError(f"problem {problem_id} is not available")
    p.local_status = LocalStatus.in_progress
    t = Task(id=uuid.uuid4(), problem_id=problem_id, state=TaskState.QUEUED, round=1)
    s.add(t)
    s.flush()
    add_event(s, "transition", {"from": None, "to": TaskState.QUEUED}, task_id=t.id, problem_id=problem_id)
    return t


def transition(s: Session, task_id: uuid.UUID, dst: TaskState, **fields: Any) -> Task:
    t = s.get(Task, task_id, with_for_update=True)
    if t is None:
        raise ValueError(f"task {task_id} not found")
    src = TaskState(t.state)
    if not can_transition(src, dst):
        raise IllegalTransition(f"{src} -> {dst}")
    for key, value in fields.items():
        setattr(t, key, value)
    t.state = dst
    if dst in COMPLETED_STATES:
        t.finished_at = utcnow()
    add_event(s, "transition", {"from": src, "to": dst, **fields}, task_id=t.id, problem_id=t.problem_id)
    s.flush()
    return t


def set_unprovable(s: Session, problem_id: str, category: str, report_path: str | None) -> None:
    p = s.get(Problem, problem_id, with_for_update=True)
    p.local_status = LocalStatus.unprovable
    p.unprovable_category = category
    p.unprovable_report_path = report_path
    add_event(s, "unprovable", {"category": category, "report": report_path}, problem_id=problem_id)


def reset_problem(s: Session, problem_id: str) -> None:
    p = s.get(Problem, problem_id, with_for_update=True)
    if p is None:
        raise ValueError(f"problem {problem_id} not found")
    p.local_status = LocalStatus.available if p.upstream_status == UpstreamStatus.open else LocalStatus.solved_upstream
    p.unprovable_category = None
    p.unprovable_report_path = None
    add_event(s, "problem_reset", {}, problem_id=problem_id)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `TLMC_TEST_PG_URL='<pg_url>' .venv/bin/pytest -m integration tests/test_repo.py -v`
Expected: 4 passed.

- [ ] **Step 5: Commit**

```bash
git add src/tlmc/db/repo.py tests/test_repo.py
git commit -m "feat: add repository operations for problems, tasks and events"
```

---

### Task 5: Redis state and effective pause

**Files:**
- Create: `src/tlmc/redis_state.py`, `src/tlmc/pause.py`, `tests/test_redis_state.py`

**Interfaces:**
- Produces: `class RedisState(r: redis.Redis)` with methods
  `get_pause() -> Pause`, `set_pause(p: Pause) -> None`,
  `heartbeat(task_id: str, ttl: int = 90) -> None`, `is_alive(task_id: str) -> bool`, `clear_heartbeat(task_id: str) -> None`,
  `acquire_lock(name: str, owner: str, ttl: int) -> bool`, `release_lock(name: str, owner: str) -> None`,
  `lake_slot(limit: int, wait_s: float = 3600, stale_s: int = 14400) -> ContextManager[None]`,
  `effective_concurrency(max_parallel: int) -> int`, `on_rate_limited(max_parallel: int, now: float) -> int`, `maybe_recover(max_parallel: int, now: float) -> int`,
  `archive_enqueue(job: dict) -> None`, `archive_pop(timeout: int) -> dict | None`,
  `pr_rate_allow(max_per_hour: int, now: float) -> bool`,
  `cache_get(key: str) -> dict | None`, `cache_set(key: str, value: dict, ttl: int) -> None`;
  `effective_pause(config_value: str, redis_value: Pause) -> Pause`.

- [ ] **Step 1: Write the failing test**

```python
import fakeredis
import pytest

from tlmc.pause import effective_pause
from tlmc.redis_state import RedisState
from tlmc.states import Pause


@pytest.fixture
def rs():
    return RedisState(fakeredis.FakeRedis())


def test_pause_roundtrip_and_strictest_wins(rs):
    assert rs.get_pause() == Pause.none
    rs.set_pause(Pause.drain)
    assert rs.get_pause() == Pause.drain
    assert effective_pause("stop", Pause.drain) == Pause.stop
    assert effective_pause("none", Pause.drain) == Pause.drain


def test_heartbeat(rs):
    assert not rs.is_alive("t1")
    rs.heartbeat("t1", ttl=30)
    assert rs.is_alive("t1")
    rs.clear_heartbeat("t1")
    assert not rs.is_alive("t1")


def test_lock_is_exclusive(rs):
    assert rs.acquire_lock("scheduler", "a", 60)
    assert not rs.acquire_lock("scheduler", "b", 60)
    assert rs.acquire_lock("scheduler", "a", 60)  # owner refresh
    rs.release_lock("scheduler", "a")
    assert rs.acquire_lock("scheduler", "b", 60)


def test_lake_semaphore_limits_concurrency(rs):
    with rs.lake_slot(limit=1):
        with pytest.raises(TimeoutError):
            with rs.lake_slot(limit=1, wait_s=0.2):
                pass
    with rs.lake_slot(limit=1, wait_s=0.2):
        pass


def test_adaptive_concurrency(rs):
    assert rs.effective_concurrency(8) == 8
    assert rs.on_rate_limited(8, now=1000.0) == 4
    assert rs.on_rate_limited(8, now=1001.0) == 2
    assert rs.maybe_recover(8, now=1001.0 + 60) == 2
    assert rs.maybe_recover(8, now=1001.0 + 1801) == 3


def test_archive_queue_and_pr_rate(rs):
    rs.archive_enqueue({"agent_run_id": 1})
    assert rs.archive_pop(timeout=1) == {"agent_run_id": 1}
    assert rs.archive_pop(timeout=1) is None
    assert all(rs.pr_rate_allow(2, now=100.0 + i) for i in range(2))
    assert not rs.pr_rate_allow(2, now=103.0)
    assert rs.pr_rate_allow(2, now=100.0 + 3601)


def test_cache(rs):
    rs.cache_set("quota:glm", {"x": 1}, ttl=60)
    assert rs.cache_get("quota:glm") == {"x": 1}
    assert rs.cache_get("quota:gemini") is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_redis_state.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tlmc.redis_state'`.

- [ ] **Step 3: Implement `src/tlmc/pause.py`**

```python
"""Global pause: the stricter of config.json `pause` and Redis `tlmc:pause` wins."""

from tlmc.states import Pause

_ORDER = {Pause.none: 0, Pause.drain: 1, Pause.stop: 2}


def effective_pause(config_value: str, redis_value: Pause) -> Pause:
    cfg = Pause(config_value)
    return cfg if _ORDER[cfg] >= _ORDER[redis_value] else redis_value
```

- [ ] **Step 4: Implement `src/tlmc/redis_state.py`**

```python
"""All Redis keys used by TLMC live here (prefix `tlmc:`)."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import redis

from tlmc.states import Pause

P = "tlmc:"
RECOVER_AFTER_S = 1800

_ACQUIRE_SEM = """
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', tonumber(ARGV[1]) - tonumber(ARGV[2]))
if redis.call('ZCARD', KEYS[1]) < tonumber(ARGV[3]) then
  redis.call('ZADD', KEYS[1], ARGV[1], ARGV[4])
  return 1
end
return 0
"""


class RedisState:
    def __init__(self, r: redis.Redis):
        self.r = r
        self._acquire_sem = r.register_script(_ACQUIRE_SEM)

    # --- pause -------------------------------------------------------------
    def get_pause(self) -> Pause:
        v = self.r.get(P + "pause")
        return Pause(v.decode()) if v else Pause.none

    def set_pause(self, p: Pause) -> None:
        self.r.set(P + "pause", p.value)

    # --- heartbeats ----------------------------------------------------------
    def heartbeat(self, task_id: str, ttl: int = 90) -> None:
        self.r.set(f"{P}hb:{task_id}", str(time.time()), ex=ttl)

    def is_alive(self, task_id: str) -> bool:
        return bool(self.r.exists(f"{P}hb:{task_id}"))

    def clear_heartbeat(self, task_id: str) -> None:
        self.r.delete(f"{P}hb:{task_id}")

    # --- locks ---------------------------------------------------------------
    def acquire_lock(self, name: str, owner: str, ttl: int) -> bool:
        key = f"{P}lock:{name}"
        if self.r.set(key, owner, nx=True, ex=ttl):
            return True
        current = self.r.get(key)
        if current is not None and current.decode() == owner:
            self.r.expire(key, ttl)
            return True
        return False

    def release_lock(self, name: str, owner: str) -> None:
        key = f"{P}lock:{name}"
        current = self.r.get(key)
        if current is not None and current.decode() == owner:
            self.r.delete(key)

    # --- build semaphore -------------------------------------------------------
    @contextmanager
    def lake_slot(self, limit: int, wait_s: float = 3600, stale_s: int = 14400) -> Iterator[None]:
        key = P + "sem:lake"
        member = uuid.uuid4().hex
        deadline = time.monotonic() + wait_s
        while not self._acquire_sem(keys=[key], args=[time.time(), stale_s, limit, member]):
            if time.monotonic() >= deadline:
                raise TimeoutError("timed out waiting for a lake build slot")
            time.sleep(0.1)
        try:
            yield
        finally:
            self.r.zrem(key, member)

    # --- adaptive concurrency ----------------------------------------------------
    def effective_concurrency(self, max_parallel: int) -> int:
        v = self.r.get(P + "concurrency:effective")
        return min(int(v), max_parallel) if v else max_parallel

    def on_rate_limited(self, max_parallel: int, now: float) -> int:
        new = max(1, self.effective_concurrency(max_parallel) // 2)
        self.r.set(P + "concurrency:effective", new)
        self.r.set(P + "concurrency:last_change", now)
        return new

    def maybe_recover(self, max_parallel: int, now: float) -> int:
        cur = self.effective_concurrency(max_parallel)
        last = self.r.get(P + "concurrency:last_change")
        if cur < max_parallel and last is not None and now - float(last) >= RECOVER_AFTER_S:
            cur += 1
            self.r.set(P + "concurrency:effective", cur)
            self.r.set(P + "concurrency:last_change", now)
        return cur

    # --- archive queue -------------------------------------------------------------
    def archive_enqueue(self, job: dict) -> None:
        self.r.lpush(P + "archive:queue", json.dumps(job))

    def archive_pop(self, timeout: int) -> dict | None:
        item = self.r.brpop([P + "archive:queue"], timeout=timeout)
        return json.loads(item[1]) if item else None

    # --- PR rate limit --------------------------------------------------------------
    def pr_rate_allow(self, max_per_hour: int, now: float) -> bool:
        key = P + "pr:rate"
        self.r.zremrangebyscore(key, "-inf", now - 3600)
        if self.r.zcard(key) >= max_per_hour:
            return False
        self.r.zadd(key, {f"{now}:{uuid.uuid4().hex}": now})
        return True

    # --- generic JSON cache ---------------------------------------------------------
    def cache_get(self, key: str) -> dict | None:
        v = self.r.get(f"{P}cache:{key}")
        return json.loads(v) if v else None

    def cache_set(self, key: str, value: dict, ttl: int) -> None:
        if ttl > 0:
            self.r.set(f"{P}cache:{key}", json.dumps(value), ex=ttl)
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_redis_state.py -v`
Expected: 7 passed.

- [ ] **Step 6: Commit**

```bash
git add src/tlmc/redis_state.py src/tlmc/pause.py tests/test_redis_state.py
git commit -m "feat: add Redis state helpers and effective pause"
```

---

### Task 6: Subprocess runner

**Files:**
- Create: `src/tlmc/proc.py`, `tests/test_proc.py`

**Interfaces:**
- Produces: `@dataclass CmdResult(args: list[str], returncode: int, stdout: str, stderr: str, timed_out: bool, interrupted: bool, started_at: datetime, ended_at: datetime)`; `run_cmd(args: list[str], cwd: Path | None = None, env: dict[str, str] | None = None, timeout_s: float | None = None, cancel: threading.Event | None = None, stdout_path: Path | None = None, stderr_path: Path | None = None, input_text: str | None = None) -> CmdResult`; `Runner = Callable[..., CmdResult]`.

- [ ] **Step 1: Write the failing test**

```python
import threading
import time
from pathlib import Path

from tlmc.proc import run_cmd


def test_success_captures_output():
    r = run_cmd(["sh", "-c", "echo out; echo err >&2"])
    assert (r.returncode, r.stdout.strip(), r.stderr.strip()) == (0, "out", "err")
    assert not r.timed_out and not r.interrupted


def test_timeout_kills_process_group():
    t0 = time.monotonic()
    r = run_cmd(["sh", "-c", "sleep 30 & sleep 30"], timeout_s=1)
    assert r.timed_out and time.monotonic() - t0 < 20


def test_cancel_sends_sigint():
    ev = threading.Event()
    threading.Timer(0.5, ev.set).start()
    r = run_cmd(["sh", "-c", "trap 'exit 130' INT; while true; do sleep 0.1; done"], cancel=ev)
    assert r.interrupted and r.returncode == 130


def test_stdout_to_file(tmp_path: Path):
    out = tmp_path / "o.log"
    r = run_cmd(["sh", "-c", "echo hello"], stdout_path=out)
    assert out.read_text().strip() == "hello" and r.stdout.strip() == "hello"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_proc.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tlmc.proc'`.

- [ ] **Step 3: Implement `src/tlmc/proc.py`**

```python
"""Subprocess execution with process-group timeout and cooperative cancel."""

from __future__ import annotations

import os
import signal
import subprocess
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from tlmc.db.session import utcnow

MAX_CAPTURE = 10 * 1024 * 1024


@dataclass
class CmdResult:
    args: list[str]
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool
    interrupted: bool
    started_at: datetime
    ended_at: datetime


def _signal_group(proc: subprocess.Popen, sig: int) -> None:
    try:
        os.killpg(proc.pid, sig)
    except ProcessLookupError:
        pass


def _stop(proc: subprocess.Popen, first: int, grace: float) -> None:
    _signal_group(proc, first)
    try:
        proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        _signal_group(proc, signal.SIGKILL)
        proc.wait()


def _read(f) -> str:
    f.flush()
    f.seek(0)
    return f.read(MAX_CAPTURE).decode("utf-8", errors="replace")


def run_cmd(
    args: list[str],
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout_s: float | None = None,
    cancel: threading.Event | None = None,
    stdout_path: Path | None = None,
    stderr_path: Path | None = None,
    input_text: str | None = None,
) -> CmdResult:
    started = utcnow()
    out_f = open(stdout_path, "w+b") if stdout_path else tempfile.TemporaryFile()
    err_f = open(stderr_path, "w+b") if stderr_path else tempfile.TemporaryFile()
    timed_out = interrupted = False
    try:
        proc = subprocess.Popen(
            args, cwd=cwd, env=env, stdout=out_f, stderr=err_f,
            stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
            start_new_session=True,
        )
        if input_text is not None:
            proc.stdin.write(input_text.encode())
            proc.stdin.close()
        deadline = None if timeout_s is None else started.timestamp() + timeout_s
        while True:
            try:
                proc.wait(timeout=0.2)
                break
            except subprocess.TimeoutExpired:
                pass
            if cancel is not None and cancel.is_set():
                interrupted = True
                _stop(proc, signal.SIGINT, grace=30)
                break
            if deadline is not None and utcnow().timestamp() >= deadline:
                timed_out = True
                _stop(proc, signal.SIGTERM, grace=10)
                break
        return CmdResult(list(args), proc.returncode, _read(out_f), _read(err_f),
                         timed_out, interrupted, started, utcnow())
    finally:
        out_f.close()
        err_f.close()


Runner = Callable[..., CmdResult]
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_proc.py -v`
Expected: 4 passed.

- [ ] **Step 5: Commit**

```bash
git add src/tlmc/proc.py tests/test_proc.py
git commit -m "feat: add subprocess runner with timeout and cancel"
```

---

### Task 7: GitHub client and git mirror

**Files:**
- Create: `src/tlmc/gh.py`, `src/tlmc/git_mirror.py`, `tests/test_gh_and_mirror.py`

**Interfaces:**
- Consumes: `run_cmd`, `CmdResult`.
- Produces:
  - `class GhError(Exception)`; `class GhClient(token: str, runner: Runner = run_cmd)` with `list_open_prs(repo: str) -> list[dict]`, `pr_view(repo: str, number: int) -> dict`, `pr_create(repo: str, head: str, base: str, title: str, body: str) -> tuple[int, str]`, `repo_sync(fork: str) -> None`.
  - `class GitError(Exception)`; `class GitMirror(path: Path, fork_repo: str, upstream_repo: str, token: str, runner: Runner = run_cmd)` with `ensure() -> None`, `fetch_upstream() -> str`, `checkout_upstream() -> None`, `start_branch(branch: str) -> None`, `commit_all(message: str, author: str) -> str`, `push(branch: str) -> None`; `mirror_lock(path: Path) -> ContextManager[None]` (fcntl lock on `<path>.lock`).

- [ ] **Step 1: Write the failing test**

```python
import json
import subprocess
from pathlib import Path

from tlmc.gh import GhClient
from tlmc.git_mirror import GitMirror, mirror_lock
from tlmc.proc import CmdResult
from tlmc.db.session import utcnow


class FakeRunner:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []

    def __call__(self, args, **kw):
        self.calls.append((args, kw))
        out = self.outputs.pop(0)
        return CmdResult(args, 0, out, "", False, False, utcnow(), utcnow())


def test_gh_list_and_create_use_token_env():
    fr = FakeRunner([json.dumps([{"number": 5}]), "https://github.com/RSI-Labs/x/pull/77\n"])
    gh = GhClient("tok", runner=fr)
    assert gh.list_open_prs("RSI-Labs/x") == [{"number": 5}]
    assert gh.pr_create("RSI-Labs/x", "HongLouWang:b", "main", "t", "b") == (77, "https://github.com/RSI-Labs/x/pull/77")
    args, kw = fr.calls[0]
    assert args[:3] == ["gh", "pr", "list"] and kw["env"]["GH_TOKEN"] == "tok"


def _git(cwd, *a):
    subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)


def test_mirror_against_local_bare_repos(tmp_path: Path, monkeypatch):
    up = tmp_path / "up.git"
    fork = tmp_path / "fork.git"
    seed = tmp_path / "seed"
    for bare in (up, fork):
        _git(tmp_path, "init", "--bare", "-b", "main", str(bare))
    seed.mkdir()
    _git(seed, "init", "-b", "main")
    (seed / "metadata.csv").write_text("id\n")
    _git(seed, "add", ".")
    _git(seed, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "init")
    _git(seed, "push", str(up), "main")
    m = GitMirror(tmp_path / "mirror", "fork", "up", "tok",
                  url_for=lambda repo: str(up) if repo == "up" else str(fork))
    with mirror_lock(m.path):
        m.ensure()
        sha = m.fetch_upstream()
        m.checkout_upstream()
        assert len(sha) == 40 and (m.path / "metadata.csv").exists()
        m.start_branch("submission-00000000001")
        (m.path / "solutions").mkdir()
        (m.path / "solutions" / "a.txt").write_text("x")
        commit = m.commit_all("Add submission", "HongLouWang <HongLouWang@users.noreply.github.com>")
        m.push("submission-00000000001")
    out = subprocess.run(["git", "--git-dir", str(fork), "rev-parse", "submission-00000000001"],
                         capture_output=True, text=True, check=True).stdout.strip()
    assert out == commit
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_gh_and_mirror.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tlmc.gh'`.

- [ ] **Step 3: Implement `src/tlmc/gh.py`**

```python
"""Thin wrapper over the `gh` CLI. The token is passed via GH_TOKEN only."""

from __future__ import annotations

import json
import os

from tlmc.proc import Runner, run_cmd

PR_LIST_FIELDS = "number,title,headRefName,author,files,url"
PR_VIEW_FIELDS = "number,state,mergedAt,closedAt,comments,reviews,url"


class GhError(Exception):
    pass


class GhClient:
    def __init__(self, token: str, runner: Runner = run_cmd):
        self._token = token
        self._run = runner

    def _gh(self, *args: str) -> str:
        env = {**os.environ, "GH_TOKEN": self._token, "GH_PROMPT_DISABLED": "1"}
        r = self._run(["gh", *args], env=env, timeout_s=180)
        if r.returncode != 0:
            raise GhError(f"gh {args[0]} {args[1] if len(args) > 1 else ''} failed: {r.stderr.strip()[:500]}")
        return r.stdout

    def list_open_prs(self, repo: str) -> list[dict]:
        return json.loads(self._gh("pr", "list", "--repo", repo, "--state", "open", "--limit", "1000",
                                   "--json", PR_LIST_FIELDS))

    def pr_view(self, repo: str, number: int) -> dict:
        return json.loads(self._gh("pr", "view", str(number), "--repo", repo, "--json", PR_VIEW_FIELDS))

    def pr_create(self, repo: str, head: str, base: str, title: str, body: str) -> tuple[int, str]:
        out = self._gh("pr", "create", "--repo", repo, "--head", head, "--base", base,
                       "--title", title, "--body", body)
        url = out.strip().splitlines()[-1].strip()
        return int(url.rstrip("/").rsplit("/", 1)[1]), url

    def repo_sync(self, fork: str) -> None:
        self._gh("repo", "sync", fork, "--branch", "main")
```

- [ ] **Step 4: Implement `src/tlmc/git_mirror.py`**

```python
"""Dedicated clone of upstream (remote `upstream`) and the fork (remote `origin`).

The GitHub token is never written to disk: pushes pass it as a one-shot HTTP header.
"""

from __future__ import annotations

import base64
import fcntl
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from tlmc.proc import Runner, run_cmd


class GitError(Exception):
    pass


def github_url(repo: str) -> str:
    return f"https://github.com/{repo}.git"


@contextmanager
def mirror_lock(path: Path) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(str(path) + ".lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


class GitMirror:
    def __init__(
        self,
        path: Path,
        fork_repo: str,
        upstream_repo: str,
        token: str,
        runner: Runner = run_cmd,
        url_for: Callable[[str], str] = github_url,
    ):
        self.path = path
        self.fork_repo = fork_repo
        self.upstream_repo = upstream_repo
        self._token = token
        self._run = runner
        self._url_for = url_for

    def _git(self, *args: str, auth: bool = False, timeout: float = 900) -> str:
        pre: list[str] = []
        if auth and self._url_for is github_url:
            basic = base64.b64encode(f"x-access-token:{self._token}".encode()).decode()
            pre = ["-c", "credential.helper=", "-c", f"http.https://github.com/.extraheader=AUTHORIZATION: basic {basic}"]
        r = self._run(["git", *pre, *args], cwd=self.path, timeout_s=timeout)
        if r.returncode != 0:
            raise GitError(f"git {args[0]} failed: {r.stderr.strip()[:500]}")
        return r.stdout

    def ensure(self) -> None:
        if not (self.path / ".git").exists():
            self.path.mkdir(parents=True, exist_ok=True)
            self._git("init", "-b", "main")
            self._git("remote", "add", "upstream", self._url_for(self.upstream_repo))
            self._git("remote", "add", "origin", self._url_for(self.fork_repo))
            self._git("config", "user.name", "tlmc-autoresolver")
            self._git("config", "user.email", "tlmc-autoresolver@users.noreply.github.com")

    def fetch_upstream(self) -> str:
        self._git("fetch", "--prune", "upstream", "main", auth=True)
        return self._git("rev-parse", "upstream/main").strip()

    def checkout_upstream(self) -> None:
        self._git("checkout", "--force", "-B", "tlmc-sync", "upstream/main")
        self._git("clean", "-fd")

    def start_branch(self, branch: str) -> None:
        self._git("checkout", "--force", "-B", branch, "upstream/main")
        self._git("clean", "-fd")

    def commit_all(self, message: str, author: str) -> str:
        self._git("add", "-A")
        self._git("commit", "-m", message, f"--author={author}")
        return self._git("rev-parse", "HEAD").strip()

    def push(self, branch: str) -> None:
        self._git("push", "--force", "origin", f"{branch}:{branch}", auth=True)
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_gh_and_mirror.py -v`
Expected: 2 passed.

- [ ] **Step 6: Commit**

```bash
git add src/tlmc/gh.py src/tlmc/git_mirror.py tests/test_gh_and_mirror.py
git commit -m "feat: add gh client and upstream/fork git mirror"
```

---

### Task 8: Sync parsers

**Files:**
- Create: `src/tlmc/sync/__init__.py`, `src/tlmc/sync/parsers.py`, `tests/test_sync_parsers.py`, `tests/fixtures/metadata_sample.csv`, `tests/fixtures/conjectures/00000000001.md`, `tests/fixtures/conjectures/00000000214.md`

**Interfaces:**
- Produces: `@dataclass UpstreamInfo(status: str, first_solver: str | None)`; `parse_metadata(path: Path) -> dict[str, UpstreamInfo]`; `parse_conjectures(directory: Path) -> dict[str, tuple[str, str]]` (id → (markdown, sha256)); `map_open_prs(prs: list[dict], own_login: str) -> dict[str, list[dict]]`.

- [ ] **Step 1: Create fixtures from the real upstream files**

```bash
mkdir -p tests/fixtures/conjectures
head -1 The-Last-Math-Competition/metadata.csv > tests/fixtures/metadata_sample.csv
grep -E '^(00000000001|00000000214|00000008845),' The-Last-Math-Competition/metadata.csv >> tests/fixtures/metadata_sample.csv
cp The-Last-Math-Competition/conjectures/00000000001.md The-Last-Math-Competition/conjectures/00000000214.md tests/fixtures/conjectures/
cat tests/fixtures/metadata_sample.csv
```

Expected: header plus three rows (CRLF line endings preserved); `00000000214` and
`00000008845` have `proven` or `disproven` = `true`.

- [ ] **Step 2: Write the failing test**

```python
import hashlib
from pathlib import Path

from tlmc.sync.parsers import map_open_prs, parse_conjectures, parse_metadata

FIX = Path(__file__).parent / "fixtures"


def test_parse_metadata_statuses():
    meta = parse_metadata(FIX / "metadata_sample.csv")
    assert meta["00000000001"].status == "open"
    assert meta["00000000214"].status in {"proven", "disproven"}
    assert meta["00000000214"].first_solver


def test_parse_conjectures_hash():
    conj = parse_conjectures(FIX / "conjectures")
    md, sha = conj["00000000001"]
    assert md.startswith("# 00000000001")
    assert sha == hashlib.sha256(md.encode()).hexdigest()
    assert set(conj) == {"00000000001", "00000000214"}


def test_map_open_prs_by_files_title_and_branch_excluding_own():
    prs = [
        {"number": 1, "url": "u1", "title": "x", "headRefName": "a", "author": {"login": "alice"},
         "files": [{"path": "solutions/00000000005/alice_submission_1/report.tex"}]},
        {"number": 2, "url": "u2", "title": "Disproof of 00000000006", "headRefName": "b",
         "author": {"login": "bob"}, "files": []},
        {"number": 3, "url": "u3", "title": "y", "headRefName": "submission-00000000007",
         "author": {"login": "carol"}, "files": []},
        {"number": 4, "url": "u4", "title": "Disproof of 00000000008", "headRefName": "c",
         "author": {"login": "HongLouWang"}, "files": []},
    ]
    m = map_open_prs(prs, own_login="HongLouWang")
    assert set(m) == {"00000000005", "00000000006", "00000000007"}
    assert m["00000000005"] == [{"number": 1, "url": "u1", "author": "alice"}]
```

- [ ] **Step 3: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_sync_parsers.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tlmc.sync'`.

- [ ] **Step 4: Implement `src/tlmc/sync/parsers.py`** (`src/tlmc/sync/__init__.py` is empty)

```python
"""Parsers for the upstream repository layout."""

from __future__ import annotations

import csv
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

ID_RE = re.compile(r"\b(\d{11})\b")
SOLUTION_PATH_RE = re.compile(r"^solutions/(\d{11})/")
BRANCH_RE = re.compile(r"(\d{11})")


@dataclass
class UpstreamInfo:
    status: str
    first_solver: str | None


def parse_metadata(path: Path) -> dict[str, UpstreamInfo]:
    out: dict[str, UpstreamInfo] = {}
    with path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            pid = row["id"].strip()
            if row.get("proven", "").strip().lower() == "true":
                status = "proven"
            elif row.get("disproven", "").strip().lower() == "true":
                status = "disproven"
            else:
                status = "open"
            out[pid] = UpstreamInfo(status, (row.get("first_solver") or "").strip() or None)
    return out


def parse_conjectures(directory: Path) -> dict[str, tuple[str, str]]:
    out: dict[str, tuple[str, str]] = {}
    for f in sorted(directory.glob("*.md")):
        if not re.fullmatch(r"\d{11}", f.stem):
            continue
        md = f.read_text(encoding="utf-8")
        out[f.stem] = (md, hashlib.sha256(md.encode()).hexdigest())
    return out


def _ids_for_pr(pr: dict) -> set[str]:
    ids = {m.group(1) for f in pr.get("files") or [] if (m := SOLUTION_PATH_RE.match(f.get("path", "")))}
    if not ids:
        ids = set(ID_RE.findall(pr.get("title") or ""))
    if not ids:
        ids = set(BRANCH_RE.findall(pr.get("headRefName") or ""))
    return ids


def map_open_prs(prs: list[dict], own_login: str) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for pr in prs:
        author = (pr.get("author") or {}).get("login", "")
        if author.lower() == own_login.lower():
            continue
        for pid in sorted(_ids_for_pr(pr)):
            out.setdefault(pid, []).append({"number": pr["number"], "url": pr.get("url"), "author": author})
    return out
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `.venv/bin/pytest tests/test_sync_parsers.py -v`
Expected: 3 passed.

- [ ] **Step 6: Commit**

```bash
git add src/tlmc/sync tests/test_sync_parsers.py tests/fixtures/metadata_sample.csv tests/fixtures/conjectures
git commit -m "feat: add parsers for metadata, conjectures and open PRs"
```

---

### Task 9: Sync orchestration

**Files:**
- Create: `src/tlmc/sync/run.py`, `tests/test_sync_run.py`

**Interfaces:**
- Consumes: `GitMirror`, `mirror_lock`, `GhClient`, parsers, `upsert_problems`, `SyncRun`.
- Produces: `@dataclass SyncResult(upstream_sha: str, counts: UpsertCounts, sync_run_id: int)`; `run_sync(engine, settings: Settings, mirror: GitMirror, gh: GhClient) -> SyncResult`.

- [ ] **Step 1: Write the failing test**

```python
import shutil
from pathlib import Path

import pytest

from tlmc.config import load_settings, repo_root
from tlmc.db.models import Problem, SyncRun
from tlmc.db.session import session_scope
from tlmc.sync.run import run_sync

pytestmark = pytest.mark.integration
FIX = Path(__file__).parent / "fixtures"


class FakeMirror:
    def __init__(self, path: Path):
        self.path = path

    def ensure(self):
        shutil.copy(FIX / "metadata_sample.csv", self.path / "metadata.csv")
        shutil.copytree(FIX / "conjectures", self.path / "conjectures", dirs_exist_ok=True)

    def fetch_upstream(self):
        return "f" * 40

    def checkout_upstream(self):
        pass


class FakeGh:
    synced = False

    def list_open_prs(self, repo):
        return [{"number": 3, "url": "u", "title": "Proof of 00000000001", "headRefName": "x",
                 "author": {"login": "someone"}, "files": []}]

    def repo_sync(self, fork):
        self.synced = True


def test_run_sync_populates_problems(engine, tmp_path: Path):
    settings = load_settings(repo_root() / "config.json")
    gh = FakeGh()
    res = run_sync(engine, settings, FakeMirror(tmp_path), gh)
    assert res.upstream_sha == "f" * 40 and res.counts.new == 2 and gh.synced
    with session_scope(engine) as s:
        p1 = s.get(Problem, "00000000001")
        assert p1.foreign_open_prs[0]["number"] == 3
        assert s.get(Problem, "00000000214").local_status == "solved_upstream"
        assert s.get(SyncRun, res.sync_run_id).finished_at is not None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `TLMC_TEST_PG_URL='<pg_url>' .venv/bin/pytest -m integration tests/test_sync_run.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tlmc.sync.run'`.

- [ ] **Step 3: Implement `src/tlmc/sync/run.py`**

```python
"""Upstream sync (spec §6.1)."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy import Engine

from tlmc.config import Settings
from tlmc.db.models import SyncRun
from tlmc.db.repo import ProblemSnapshot, UpsertCounts, add_event, upsert_problems
from tlmc.db.session import session_scope, utcnow
from tlmc.gh import GhError
from tlmc.git_mirror import mirror_lock
from tlmc.sync.parsers import UpstreamInfo, map_open_prs, parse_conjectures, parse_metadata

log = logging.getLogger(__name__)


@dataclass
class SyncResult:
    upstream_sha: str
    counts: UpsertCounts
    sync_run_id: int


def run_sync(engine: Engine, settings: Settings, mirror, gh) -> SyncResult:
    started = utcnow()
    with mirror_lock(mirror.path):
        mirror.ensure()
        sha = mirror.fetch_upstream()
        mirror.checkout_upstream()
        meta = parse_metadata(mirror.path / "metadata.csv")
        conj = parse_conjectures(mirror.path / "conjectures")
    prs = map_open_prs(gh.list_open_prs(settings.upstream_repo), settings.github_id)
    default = UpstreamInfo("open", None)
    snaps = [
        ProblemSnapshot(pid, md, digest, meta.get(pid, default).status, meta.get(pid, default).first_solver,
                        prs.get(pid, []))
        for pid, (md, digest) in conj.items()
    ]
    with session_scope(engine) as s:
        counts = upsert_problems(s, snaps, utcnow())
        run = SyncRun(started_at=started, finished_at=utcnow(), upstream_sha=sha, new_problems=counts.new,
                      newly_solved=counts.newly_solved, statement_changed=counts.statement_changed,
                      foreign_pr_problems=counts.foreign_pr)
        s.add(run)
        s.flush()
        run_id = run.id
    try:
        gh.repo_sync(settings.fork_repo)
    except GhError as exc:
        log.warning("fork sync failed: %s", exc)
        with session_scope(engine) as s:
            add_event(s, "fork_sync_failed", {"error": str(exc)[:500]})
    return SyncResult(sha, counts, run_id)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `TLMC_TEST_PG_URL='<pg_url>' .venv/bin/pytest -m integration tests/test_sync_run.py -v`
Expected: 1 passed.

- [ ] **Step 5: Commit**

```bash
git add src/tlmc/sync/run.py tests/test_sync_run.py
git commit -m "feat: add upstream sync orchestration"
```

---

### Task 10: Runtime context and CLI (`db`, `sync`, `status`, `problem`, `pause`)

**Files:**
- Create: `src/tlmc/context.py`, `src/tlmc/cli.py`, `tests/test_cli.py`

**Interfaces:**
- Consumes: everything above.
- Produces: `@dataclass AppContext(settings, secrets, engine, redis_state, gh, mirror)`; `build_context() -> AppContext`; Typer `app` with commands `db upgrade`, `sync`, `status`, `problem show ID`, `problem reset ID`, `pause none|drain|stop`. Later plans add commands to the same `app` / sub-apps `problem_app`, `task_app`.

- [ ] **Step 1: Write the failing test**

```python
import fakeredis
import pytest
from typer.testing import CliRunner

import tlmc.cli as cli
from tlmc.config import load_settings, repo_root
from tlmc.context import AppContext
from tlmc.db.repo import ProblemSnapshot, set_unprovable, upsert_problems
from tlmc.db.session import session_scope, utcnow
from tlmc.redis_state import RedisState

pytestmark = pytest.mark.integration


@pytest.fixture
def ctx(engine, monkeypatch):
    c = AppContext(load_settings(repo_root() / "config.json"), None, engine,
                   RedisState(fakeredis.FakeRedis()), None, None)
    monkeypatch.setattr(cli, "build_context", lambda: c)
    with session_scope(engine) as s:
        upsert_problems(s, [ProblemSnapshot("00000000001", "# 1", "a" * 64, "open", None, [])], utcnow())
        set_unprovable(s, "00000000001", "ill_defined", "/var/archive/x/UNPROVABLE.md")
    return c


def test_status_problem_and_pause(ctx):
    r = CliRunner()
    out = r.invoke(cli.app, ["status"])
    assert out.exit_code == 0 and "unprovable" in out.stdout
    out = r.invoke(cli.app, ["problem", "show", "00000000001"])
    assert "ill_defined" in out.stdout and "UNPROVABLE.md" in out.stdout
    assert r.invoke(cli.app, ["problem", "reset", "00000000001"]).exit_code == 0
    assert r.invoke(cli.app, ["pause", "drain"]).exit_code == 0
    assert ctx.redis_state.get_pause() == "drain"
    assert "effective pause: drain" in r.invoke(cli.app, ["status"]).stdout
```

- [ ] **Step 2: Run test to verify it fails**

Run: `TLMC_TEST_PG_URL='<pg_url>' .venv/bin/pytest -m integration tests/test_cli.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tlmc.context'`.

- [ ] **Step 3: Implement `src/tlmc/context.py`**

```python
"""Builds the shared runtime objects used by the CLI and services."""

from __future__ import annotations

from dataclasses import dataclass

import redis
from sqlalchemy import Engine

from tlmc.config import Secrets, Settings, load_secrets, load_settings
from tlmc.db.session import make_engine
from tlmc.gh import GhClient
from tlmc.git_mirror import GitMirror
from tlmc.paths import mirror_dir
from tlmc.redis_state import RedisState


@dataclass
class AppContext:
    settings: Settings
    secrets: Secrets | None
    engine: Engine
    redis_state: RedisState
    gh: GhClient | None
    mirror: GitMirror | None


def build_context() -> AppContext:
    settings = load_settings()
    secrets = load_secrets()
    token = secrets.github_token.get_secret_value()
    return AppContext(
        settings=settings,
        secrets=secrets,
        engine=make_engine(secrets.pg_url.get_secret_value()),
        redis_state=RedisState(redis.Redis.from_url(secrets.redis_url.get_secret_value())),
        gh=GhClient(token),
        mirror=GitMirror(mirror_dir(), settings.fork_repo, settings.upstream_repo, token),
    )
```

- [ ] **Step 4: Implement `src/tlmc/cli.py`**

```python
"""`tlmc` command line interface."""

from __future__ import annotations

import typer
from sqlalchemy import func, select

from tlmc.context import build_context
from tlmc.db.models import Problem, Task
from tlmc.db.repo import reset_problem
from tlmc.db.session import session_scope
from tlmc.pause import effective_pause
from tlmc.states import Pause

app = typer.Typer(no_args_is_help=True, help="TLMC AutoResolver")
db_app = typer.Typer(help="Database commands")
problem_app = typer.Typer(help="Problem commands")
task_app = typer.Typer(help="Task commands")
app.add_typer(db_app, name="db")
app.add_typer(problem_app, name="problem")
app.add_typer(task_app, name="task")


@db_app.command("upgrade")
def db_upgrade() -> None:
    """Apply Alembic migrations."""
    from alembic import command
    from alembic.config import Config

    from tlmc.config import repo_root

    command.upgrade(Config(str(repo_root() / "alembic.ini")), "head")
    typer.echo("database upgraded")


@app.command("sync")
def sync() -> None:
    """Sync the upstream problem set into PostgreSQL."""
    from tlmc.sync.run import run_sync

    c = build_context()
    res = run_sync(c.engine, c.settings, c.mirror, c.gh)
    typer.echo(f"upstream {res.upstream_sha[:12]}: new={res.counts.new} newly_solved={res.counts.newly_solved} "
               f"statement_changed={res.counts.statement_changed} foreign_pr={res.counts.foreign_pr}")


@app.command("status")
def status() -> None:
    """Show problem/task counts and the effective pause."""
    c = build_context()
    settings = c.settings
    with session_scope(c.engine) as s:
        local = s.execute(select(Problem.local_status, func.count()).group_by(Problem.local_status)).all()
        tasks = s.execute(select(Task.state, func.count()).group_by(Task.state)).all()
        running = s.execute(
            select(Task.id, Task.problem_id, Task.state, Task.round, Task.pause_reason)
            .where(Task.finished_at.is_(None)).order_by(Task.created_at)
        ).all()
    typer.echo(f"effective pause: {effective_pause(settings.pause, c.redis_state.get_pause())}")
    typer.echo("problems: " + ", ".join(f"{k}={v}" for k, v in sorted(local)))
    typer.echo("tasks: " + ", ".join(f"{k}={v}" for k, v in sorted(tasks)))
    for tid, pid, state, rnd, reason in running:
        typer.echo(f"  {tid} problem={pid} state={state} round={rnd}" + (f" reason={reason}" if reason else ""))


@problem_app.command("show")
def problem_show(problem_id: str) -> None:
    c = build_context()
    with session_scope(c.engine) as s:
        p = s.get(Problem, problem_id)
        if p is None:
            raise typer.Exit(code=1)
        typer.echo(f"id: {p.id}\nupstream: {p.upstream_status}\nlocal: {p.local_status}\n"
                   f"unprovable: {p.unprovable_category or '-'}\nreport: {p.unprovable_report_path or '-'}\n"
                   f"triage_score: {p.triage_score}\nforeign_open_prs: {p.foreign_open_prs}\n\n{p.statement_md}")


@problem_app.command("reset")
def problem_reset(problem_id: str) -> None:
    """Make an unprovable/closed problem selectable again."""
    c = build_context()
    with session_scope(c.engine) as s:
        reset_problem(s, problem_id)
    typer.echo(f"problem {problem_id} reset")


@app.command("pause")
def pause(level: Pause) -> None:
    """Set the Redis pause flag (none | drain | stop)."""
    build_context().redis_state.set_pause(level)
    typer.echo(f"redis pause set to {level}")


if __name__ == "__main__":
    app()
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `TLMC_TEST_PG_URL='<pg_url>' .venv/bin/pytest -m integration tests/test_cli.py -v && .venv/bin/pytest -v`
Expected: integration test passes; full unit suite passes.

- [ ] **Step 6: Commit**

```bash
git add src/tlmc/context.py src/tlmc/cli.py tests/test_cli.py
git commit -m "feat: add CLI for sync, status, problems and pause"
```

---

### Task 11: Container toolchain and first real sync

**Files:**
- Create: `deploy/Dockerfile.tlmc.snippet`, `deploy/README.md`

**Interfaces:**
- Produces: container with `gh`, `latexmk`/TeX, `elan` + pinned toolchain under `/opt/elan`, `psql`, `supervisord`, `zstd`; project venv at `/The-Last-Math-Competition-AutoResolver/.venv`.

- [ ] **Step 1: Write `deploy/Dockerfile.tlmc.snippet`**

```dockerfile
# --- TLMC AutoResolver toolchain (appended to the container Dockerfile) ---
ARG LEAN_TOOLCHAIN
RUN apt-get update && apt-get install -y --no-install-recommends \
      curl ca-certificates git zstd postgresql-client supervisor \
      texlive-latex-base texlive-latex-recommended texlive-latex-extra \
      texlive-fonts-recommended texlive-science latexmk \
    && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg \
      -o /usr/share/keyrings/githubcli-archive-keyring.gpg \
 && echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
      > /etc/apt/sources.list.d/github-cli.list \
 && apt-get update && apt-get install -y --no-install-recommends gh && rm -rf /var/lib/apt/lists/*
ENV ELAN_HOME=/opt/elan
ENV PATH="/opt/elan/bin:${PATH}"
RUN curl -sSfL https://raw.githubusercontent.com/leanprover/elan/master/elan-init.sh \
      | sh -s -- -y --no-modify-path --default-toolchain "${LEAN_TOOLCHAIN}"
```

- [ ] **Step 2: Write `deploy/README.md`**

```markdown
# Deployment

Container compose dir on the host: `/opt/the-last-math-competition-autoresolver/`.

1. Append `deploy/Dockerfile.tlmc.snippet` to the host `Dockerfile` (before `ENTRYPOINT`).
2. Build with the pinned toolchain from `config.json` (`lean.toolchain`):
   `docker compose build --build-arg LEAN_TOOLCHAIN=leanprover/lean4:<tag> && docker compose up -d`
3. Inside the container: create the venv and install the package:
   `cd /The-Last-Math-Competition-AutoResolver && python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'`
4. Copy secrets (never via git): `scp -P 2208 SK/sk.json root@your-server.example:/The-Last-Math-Competition-AutoResolver/SK/sk.json`
   then `chmod 600` it inside the container.
5. `tlmc db upgrade` then `tlmc sync`.
```

- [ ] **Step 3: Apply on the host and rebuild**

```bash
ssh root@your-server.example 'cd /opt/the-last-math-competition-autoresolver && cp Dockerfile Dockerfile.bak-$(date +%Y%m%d) && grep -n ENTRYPOINT Dockerfile'
```

Insert the snippet content immediately before the `ENTRYPOINT` line shown (edit with
`ssh root@your-server.example` + an editor, or `scp` a patched copy), then:

```bash
TOOLCHAIN=$(python3 -c "import json;print(json.load(open('config.json'))['lean']['toolchain'])")
ssh root@your-server.example "cd /opt/the-last-math-competition-autoresolver && docker compose build --build-arg LEAN_TOOLCHAIN=$TOOLCHAIN && docker compose up -d"
```

- [ ] **Step 4: Verify tools in the container**

Run: `ssh -p 2208 root@your-server.example 'gh --version | head -1; latexmk -v | head -2; lean --version; psql --version; supervisord -v; zstd -V; zcode --version; agy --version'`
Expected: every command prints a version; `lean --version` matches `lean.toolchain`.

- [ ] **Step 5: Install the package, copy secrets, migrate, first sync**

```bash
git push
scp -P 2208 SK/sk.json root@your-server.example:/The-Last-Math-Competition-AutoResolver/SK/sk.json
ssh -p 2208 root@your-server.example 'cd /The-Last-Math-Competition-AutoResolver && git pull && chmod 600 SK/sk.json && \
  python3 -m venv .venv && .venv/bin/pip install -q -e ".[dev]" && .venv/bin/tlmc db upgrade && \
  .venv/bin/tlmc sync && .venv/bin/tlmc status'
```

Expected: `tlmc sync` reports `new=10000` (or the current upstream count) and
`newly_solved=0`; `tlmc status` shows about 1141 `solved_upstream` and the rest `available`.

- [ ] **Step 6: Commit**

```bash
git add deploy/Dockerfile.tlmc.snippet deploy/README.md
git commit -m "build: add container toolchain snippet and deployment notes"
```

---

## Exit criteria

- `pytest` (unit) and `pytest -m integration` pass on the Mac.
- In the container, `tlmc sync` populated `tlmc.problems` from upstream and `tlmc status`
  matches the upstream leaderboard counts.
