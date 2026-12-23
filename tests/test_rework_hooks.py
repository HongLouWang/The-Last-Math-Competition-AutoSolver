from pathlib import Path

from tlmc.prompts import prover_rework_prompt
from tlmc.workspace import write_rework_files


def test_prover_rework_prompt_includes_context_and_rework_md():
    p = prover_rework_prompt(30, "Fix sorry in lemma 2")
    assert "REWORK.md" in p
    assert "Fix sorry in lemma 2" in p
    assert "round 1 of 30" in p


def test_write_rework_files_copies_only_allowlisted_files(tmp_path: Path):
    ws = tmp_path / "ws"
    (ws / "submission" / "lean").mkdir(parents=True)
    (ws / "submission" / "lean" / "lakefile.lean").write_text("NEW_LAKEFILE", encoding="utf-8")

    prev = tmp_path / "prev"
    (prev / "lean" / "Sub").mkdir(parents=True)
    (prev / "lean" / ".lake").mkdir(parents=True)
    (prev / "scripts").mkdir(parents=True)
    (prev / "report.tex").write_text("OLD_REPORT", encoding="utf-8")
    (prev / "README.md").write_text("OLD_README", encoding="utf-8")
    (prev / "lean" / "Main.lean").write_text("theorem x : True := trivial", encoding="utf-8")
    (prev / "lean" / "Sub" / "Helper.lean").write_text("def h := 1", encoding="utf-8")
    (prev / "lean" / "lakefile.lean").write_text("OLD_LAKEFILE", encoding="utf-8")
    (prev / "lean" / ".lake" / "Ignored.lean").write_text("BAD", encoding="utf-8")
    (prev / "scripts" / "check.py").write_text("print(1)", encoding="utf-8")
    (prev / "junk.txt").write_text("IGNORED", encoding="utf-8")

    write_rework_files(ws, "REASON: missing proof", prev)

    assert "REASON: missing proof" in (ws / "problem" / "REWORK.md").read_text(encoding="utf-8")
    assert (ws / "submission" / "report.tex").read_text(encoding="utf-8") == "OLD_REPORT"
    assert (ws / "submission" / "README.md").read_text(encoding="utf-8") == "OLD_README"
    assert (ws / "submission" / "lean" / "Main.lean").read_text(encoding="utf-8") == "theorem x : True := trivial"
    assert (ws / "submission" / "lean" / "Sub" / "Helper.lean").read_text(encoding="utf-8") == "def h := 1"
    assert (ws / "submission" / "lean" / "lakefile.lean").read_text(encoding="utf-8") == "NEW_LAKEFILE"
    assert not (ws / "submission" / "lean" / ".lake" / "Ignored.lean").exists()
    assert (ws / "submission" / "scripts" / "check.py").read_text(encoding="utf-8") == "print(1)"
    assert not (ws / "submission" / "junk.txt").exists()
