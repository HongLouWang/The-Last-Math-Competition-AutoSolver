from __future__ import annotations

import json
import shutil
import uuid
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from tlmc.config import load_settings, repo_root
from tlmc.states import TaskState
from tlmc.task_ops import approve_submission


def test_approve_submission_reloads_dry_run_from_config(tmp_path: Path, monkeypatch):
    cfg_path = tmp_path / "config.json"
    shutil.copy(repo_root() / "config.example.json", cfg_path)
    stale_settings = load_settings(cfg_path)
    assert stale_settings.dry_run is True

    # Simulate config.json being updated to dry_run=False while control process still holds stale ctx.settings
    raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    raw["dry_run"] = False
    cfg_path.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")

    tid = uuid.uuid4()
    fake_task = SimpleNamespace(id=tid, state=TaskState.READY_TO_SUBMIT, submit_approved=False, resume_after="later")

    class FakeSession:
        def get(self, model, key, with_for_update=False):
            return fake_task if key == tid else None

    @contextmanager
    def fake_session_scope(_engine):
        yield FakeSession()

    monkeypatch.setattr("tlmc.task_ops.session_scope", fake_session_scope)

    spawned: list[str] = []
    spawner = SimpleNamespace(spawn_worker=lambda task_id: spawned.append(task_id))
    ctx = SimpleNamespace(
        engine=None,
        settings=stale_settings,
        config_path=cfg_path,
        redis_state=SimpleNamespace(is_alive=lambda _tid: False),
    )

    res = approve_submission(ctx, spawner, tid)
    assert res == "started"
    assert fake_task.submit_approved is True
    assert fake_task.resume_after is None
    assert spawned == [str(tid)]


def test_approve_submission_honors_ctx_settings_without_reload_hooks(tmp_path: Path, monkeypatch):
    cfg_path = tmp_path / "config.json"
    shutil.copy(repo_root() / "config.example.json", cfg_path)
    disk_settings = load_settings(cfg_path)
    assert disk_settings.dry_run is True

    # Point TLMC_CONFIG at a disk file with dry_run=True; ctx without reload hooks must honor ctx.settings.
    monkeypatch.setenv("TLMC_CONFIG", str(cfg_path))
    live_settings = disk_settings.model_copy(update={"dry_run": False})

    tid = uuid.uuid4()
    fake_task = SimpleNamespace(id=tid, state=TaskState.READY_TO_SUBMIT, submit_approved=False, resume_after="later")

    class FakeSession:
        def get(self, model, key, with_for_update=False):
            return fake_task if key == tid else None

    @contextmanager
    def fake_session_scope(_engine):
        yield FakeSession()

    monkeypatch.setattr("tlmc.task_ops.session_scope", fake_session_scope)

    spawned: list[str] = []
    spawner = SimpleNamespace(spawn_worker=lambda task_id: spawned.append(task_id))
    ctx = SimpleNamespace(
        engine=None,
        settings=live_settings,
        redis_state=SimpleNamespace(is_alive=lambda _tid: False),
    )

    res = approve_submission(ctx, spawner, tid)
    assert res == "started"
    assert fake_task.submit_approved is True
    assert fake_task.resume_after is None
    assert spawned == [str(tid)]
