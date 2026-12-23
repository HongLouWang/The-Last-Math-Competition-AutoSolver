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
from tlmc.states import LocalStatus
from tlmc.states import TaskState as S


class Gate:
    """Quota gate fake: providers or roles in `blocked` fail with a reset in 2030."""

    def __init__(self, blocked=()):
        self.blocked = set(blocked)
        self.calls: list[tuple[str, str | None]] = []

    def check(self, provider: str, role: str | None = None) -> QuotaStatus:
        self.calls.append((provider, role))
        if provider in self.blocked or (role is not None and role in self.blocked):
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
