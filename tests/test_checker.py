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

    s = load_settings(repo_root() / "config.example.json")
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

    s = load_settings(repo_root() / "config.example.json")
    res = run_checks(ws, "m", s, RedisState(fakeredis.FakeRedis()), runner=fake_run)
    assert not res.ok and "sorryAx" in res.feedback()
