import json
import shutil
from pathlib import Path

import pytest

from tlmc import config_store as cs
from tlmc.config import repo_root


@pytest.fixture
def cfg(tmp_path: Path) -> Path:
    p = tmp_path / "config.json"
    shutil.copy(repo_root() / "config.example.json", p)
    return p


def test_edit_whitelisted_and_validated(cfg: Path):
    out = cs.apply_patch(None, {"max_parallel": 6, "rework.max_submissions_per_problem": 4}, "session-1", path=cfg)
    assert out["changed"]["max_parallel"] == [4, 6]
    assert out["changed"]["rework.max_submissions_per_problem"] == [10, 4]
    data = json.loads(cfg.read_text(encoding="utf-8"))
    assert data["max_parallel"] == 6 and data["rework"]["max_submissions_per_problem"] == 4


def test_invalid_value_rejected_and_file_untouched(cfg: Path):
    before = cfg.read_text(encoding="utf-8")
    with pytest.raises(cs.ConfigError) as exc:
        cs.apply_patch(None, {"max_parallel": 0}, "session-1", path=cfg)
    assert exc.value.code == "invalid"
    assert cfg.read_text(encoding="utf-8") == before


def test_unknown_and_protected_paths(cfg: Path):
    with pytest.raises(cs.ConfigError) as exc:
        cs.apply_patch(None, {"upstream_repo": "other/repo"}, "session-1", path=cfg)
    assert exc.value.code == "confirm_required"

    with pytest.raises(cs.ConfigError) as exc:
        cs.apply_patch(None, {"nope.thing": 1}, "session-1", path=cfg)
    assert exc.value.code == "not_editable"

    with pytest.raises(cs.ConfigError) as exc:
        cs.apply_patch(None, {"github_id": "x"}, "session-1", path=cfg)
    assert exc.value.code == "not_editable"

    out_dry = cs.apply_patch(None, {"dry_run": False}, "session-1", path=cfg)
    assert out_dry["changed"]["dry_run"] == [True, False]
    assert json.loads(cfg.read_text(encoding="utf-8"))["dry_run"] is False

    out = cs.apply_patch(None, {"isolation.enabled": False}, "session-1", confirm=True, reason="disable sandbox", path=cfg)
    assert out["changed"]["isolation.enabled"] == [True, False]
    assert json.loads(cfg.read_text(encoding="utf-8"))["isolation"]["enabled"] is False


def test_schema_and_read(cfg: Path):
    s = cs.schema()
    assert "max_parallel" in s["editable"]
    assert "dry_run" in s["editable"]
    assert "dry_run" not in s["protected"]
    assert "isolation." in s["protected"]
    assert "properties" in s["settings_schema"]
    assert cs.read(cfg)["max_parallel"] == 4


@pytest.mark.integration
def test_revision_and_event_persisted(engine, cfg: Path):
    from sqlalchemy import select

    from tlmc.db.models import ConfigRevision, Event
    from tlmc.db.session import session_scope

    out = cs.apply_patch(engine, {"max_parallel": 5}, "session-7", path=cfg)
    assert out["revision"] is not None
    with session_scope(engine) as s:
        rev = s.get(ConfigRevision, out["revision"])
        assert rev is not None and rev.actor == "session-7" and rev.diff == {"max_parallel": [4, 5]}
        ev = s.scalars(select(Event).where(Event.type == "ctl_config_patch")).one()
        assert ev.payload["actor"] == "session-7"
