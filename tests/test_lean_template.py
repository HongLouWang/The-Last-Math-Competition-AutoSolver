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
