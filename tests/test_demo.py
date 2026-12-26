from pathlib import Path

import fakeredis
import pytest

from tlmc.config import load_settings, repo_root
from tlmc.demo import (
    DEMO_LEAN_BAD,
    DEMO_LEAN_GOOD,
    DEMO_REPORT_TEX,
    _fast_checker,
    create_demo_lean_template,
    run_demo_with_deps,
)
from tlmc.redis_state import RedisState
from tlmc.states import TaskState


def test_demo_lean_template_has_no_mathlib_dependency(tmp_path: Path):
    tpl = create_demo_lean_template(tmp_path / "tpl", "leanprover/lean4:v4.37.1")
    assert (tpl / "lean-toolchain").read_text().strip() == "leanprover/lean4:v4.37.1"
    lakefile = (tpl / "lakefile.toml").read_text()
    assert "mathlib" not in lakefile
    assert 'name = "Main"' in lakefile
    assert (tpl / ".lake" / "packages").is_dir()


def test_fast_checker_rejects_sorry_and_accepts_clean_demo(tmp_path: Path):
    ws = tmp_path / "ws"
    (ws / "submission" / "lean").mkdir(parents=True)
    (ws / "submission" / "lean" / "lean-toolchain").write_text("leanprover/lean4:v4.37.1\n")
    (ws / "submission" / "lean" / "lakefile.toml").write_text('name = "TlmcDemo"\n')
    (ws / "submission" / "README.md").write_text("# Demo\n")
    (ws / "submission" / "report.tex").write_text(DEMO_REPORT_TEX)

    (ws / "submission" / "lean" / "Main.lean").write_text(DEMO_LEAN_BAD)
    bad = _fast_checker(ws, "demo_main")
    assert bad.ok is False
    assert "sorry" in bad.feedback()

    (ws / "submission" / "lean" / "Main.lean").write_text(DEMO_LEAN_GOOD)
    good = _fast_checker(ws, "demo_main")
    assert good.ok is True
    assert (ws / "submission" / "report.pdf").is_file()


def test_demo_end_to_end_two_round_pipeline_sqlite(tmp_path: Path):
    from sqlalchemy import create_engine, event

    from tlmc.db.models import Base

    eng = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})

    @event.listens_for(eng, "connect")
    def _enable_fk(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(eng)
    try:
        settings = load_settings(repo_root() / "config.example.json")
        rs = RedisState(fakeredis.FakeRedis(), prefix="tlmc:demo:")
        summary = run_demo_with_deps(eng, rs, settings, tmp_path / "demo", real_toolchain=False)
        assert summary.final_state == TaskState.READY_TO_SUBMIT
        assert summary.rounds == 2
        assert summary.round_statuses == ["rejected_check", "accepted"]
        assert (summary.workspace_path / "submission" / "report.pdf").is_file()
        assert summary.review_sandbox_path.is_dir()
        assert not (summary.review_sandbox_path / "result.json").exists()
    finally:
        eng.dispose()


@pytest.mark.integration
def test_demo_end_to_end_two_round_pipeline(engine, tmp_path: Path):
    settings = load_settings(repo_root() / "config.example.json")
    rs = RedisState(fakeredis.FakeRedis(), prefix="tlmc:demo:")
    summary = run_demo_with_deps(engine, rs, settings, tmp_path / "demo", real_toolchain=False)
    assert summary.final_state == TaskState.READY_TO_SUBMIT
    assert summary.rounds == 2
    assert summary.round_statuses == ["rejected_check", "accepted"]
    assert (summary.workspace_path / "submission" / "report.pdf").is_file()
    assert summary.review_sandbox_path.is_dir()
    assert not (summary.review_sandbox_path / "result.json").exists()
