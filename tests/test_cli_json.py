"""Unit tests for JSON output in `tlmc status`, `tlmc task show`, and `tlmc problem show`."""

from __future__ import annotations

import json
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from types import SimpleNamespace

import fakeredis
from typer.testing import CliRunner

import tlmc.cli as cli
from tlmc.config import load_settings, repo_root
from tlmc.context import AppContext
from tlmc.redis_state import RedisState


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return list(self._rows)


class _FakeSession:
    def __init__(self, *, execute_results=None, get_map=None, scalars_results=None):
        self._execute_results = list(execute_results or [])
        self._get_map = dict(get_map or {})
        self._scalars_results = list(scalars_results or [])

    def execute(self, _stmt):
        return _FakeResult(self._execute_results.pop(0))

    def get(self, model, key):
        return self._get_map.get((model, key))

    def scalars(self, _stmt):
        return list(self._scalars_results.pop(0))


def _patch_ctx(monkeypatch, session: _FakeSession, redis_state: RedisState | None = None):
    rs = redis_state or RedisState(fakeredis.FakeRedis())
    c = AppContext(load_settings(repo_root() / "config.example.json"), None, object(), rs, None, None)
    monkeypatch.setattr(cli, "build_context", lambda: c)

    @contextmanager
    def _fake_scope(_engine):
        yield session

    monkeypatch.setattr(cli, "session_scope", _fake_scope)
    return c


def test_status_json(monkeypatch):
    tid_alive = uuid.uuid4()
    tid_dead = uuid.uuid4()
    rs = RedisState(fakeredis.FakeRedis())
    rs.heartbeat(str(tid_alive))

    sess = _FakeSession(
        execute_results=[
            [("available", 5), ("in_progress", 2)],
            [("PROVING", 1), ("PAUSED_QUOTA", 1), ("SUBMITTED", 3)],
            [
                (tid_alive, "00000000001", "PROVING", 2, None),
                (tid_dead, "00000000002", "PAUSED_QUOTA", 1, "quota low"),
            ],
        ]
    )
    _patch_ctx(monkeypatch, sess, rs)

    res = CliRunner().invoke(cli.app, ["status", "--json"])
    assert res.exit_code == 0, res.stdout
    data = json.loads(res.stdout)
    assert data == {
        "effective_pause": "none",
        "problems": {"available": 5, "in_progress": 2},
        "tasks": {"PAUSED_QUOTA": 1, "PROVING": 1, "SUBMITTED": 3},
        "running": [
            {
                "id": str(tid_alive),
                "problem_id": "00000000001",
                "state": "PROVING",
                "round": 2,
                "pause_reason": None,
                "alive": True,
            },
            {
                "id": str(tid_dead),
                "problem_id": "00000000002",
                "state": "PAUSED_QUOTA",
                "round": 1,
                "pause_reason": "quota low",
                "alive": False,
            },
        ],
    }


def test_task_show_json(monkeypatch):
    from tlmc.db.models import Task

    tid = uuid.uuid4()
    now = datetime(2026, 12, 23, 12, 0, 0, tzinfo=UTC)
    rs = RedisState(fakeredis.FakeRedis())
    rs.heartbeat(str(tid))

    task_obj = SimpleNamespace(
        id=tid,
        problem_id="00000000001",
        state="REVIEWING",
        resume_stage=None,
        round=1,
        outcome=None,
        pid=1234,
        crash_count=0,
        submit_approved=False,
        zcode_session_id="zc-1",
        prover_provider="zcode",
        prover_model="glm-5",
        prover_session_id="ps-1",
        workspace_path="/tmp/ws",
        pause_reason=None,
        resume_after=None,
        created_at=now,
        updated_at=now,
        finished_at=None,
    )
    round_obj = SimpleNamespace(
        n=1,
        status="reviewing",
        check_result={"ok": True, "items": []},
        review_verdict=None,
        review_report_path="/tmp/review.md",
        started_at=now,
        finished_at=None,
    )
    event_obj = SimpleNamespace(
        id=7,
        ts=now,
        type="state_transition",
        payload={"from": "CHECKING", "to": "REVIEWING"},
    )
    sess = _FakeSession(
        get_map={(Task, tid): task_obj},
        scalars_results=[[round_obj], [event_obj]],
    )
    _patch_ctx(monkeypatch, sess, rs)

    res = CliRunner().invoke(cli.app, ["task", "show", str(tid), "--json"])
    assert res.exit_code == 0, res.stdout
    data = json.loads(res.stdout)
    assert data["id"] == str(tid)
    assert data["problem_id"] == "00000000001"
    assert data["state"] == "REVIEWING"
    assert data["alive"] is True
    assert data["created_at"] == now.isoformat()
    assert data["rounds"] == [
        {
            "n": 1,
            "status": "reviewing",
            "check_ok": True,
            "check_result": {"ok": True, "items": []},
            "review_verdict": None,
            "review_report_path": "/tmp/review.md",
            "started_at": now.isoformat(),
            "finished_at": None,
        }
    ]
    assert data["events"] == [
        {
            "id": 7,
            "ts": now.isoformat(),
            "type": "state_transition",
            "payload": {"from": "CHECKING", "to": "REVIEWING"},
        }
    ]


def test_task_show_invalid_or_missing_exits_nonzero(monkeypatch):
    sess = _FakeSession()
    _patch_ctx(monkeypatch, sess)

    assert CliRunner().invoke(cli.app, ["task", "show", "not-a-uuid", "--json"]).exit_code == 1
    assert CliRunner().invoke(cli.app, ["task", "show", str(uuid.uuid4()), "--json"]).exit_code == 1


def test_problem_show_json(monkeypatch):
    from tlmc.db.models import Problem

    prob = SimpleNamespace(
        id="00000000001",
        upstream_status="open",
        local_status="unprovable",
        unprovable_category="ill_defined",
        unprovable_report_path="/var/archive/x/UNPROVABLE.md",
        triage_score=0.42,
        foreign_open_prs=[12],
        statement_md="# Conjecture 1",
    )
    sess = _FakeSession(get_map={(Problem, "00000000001"): prob})
    _patch_ctx(monkeypatch, sess)

    res = CliRunner().invoke(cli.app, ["problem", "show", "00000000001", "--json"])
    assert res.exit_code == 0, res.stdout
    data = json.loads(res.stdout)
    assert data == {
        "id": "00000000001",
        "upstream_status": "open",
        "local_status": "unprovable",
        "unprovable_category": "ill_defined",
        "unprovable_report_path": "/var/archive/x/UNPROVABLE.md",
        "triage_score": 0.42,
        "foreign_open_prs": [12],
        "statement_md": "# Conjecture 1",
    }
