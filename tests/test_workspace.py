import json
from pathlib import Path

import pytest

from tlmc.config import load_settings, repo_root
from tlmc.submitter import render_pr_body
from tlmc.workspace import (
    ContractError,
    create_review_sandbox,
    create_task_workspace,
    format_report_author,
    read_result,
    rules_excerpt,
)

README = "# T\n\n## Rules\n\n### Rules for Problem Solvers\n1. Do it.\n\n## Leaderboard\n| x |\n"


@pytest.fixture
def template(tmp_path: Path) -> Path:
    tpl = tmp_path / "tpl"
    (tpl / ".lake" / "packages" / "mathlib").mkdir(parents=True)
    for n in ("lean-toolchain", "lake-manifest.json", "lakefile.toml"):
        (tpl / n).write_text(n)
    return tpl


def test_rules_excerpt():
    ex = rules_excerpt(README)
    assert ex.startswith("## Rules") and "Leaderboard" not in ex


def test_workspace_layout_and_contract(tmp_path: Path, template: Path):
    s = load_settings(repo_root() / "config.example.json")
    ws = create_task_workspace(tmp_path / "runs", "00000000001", "t-1", "# 00000000001\nstmt", "## Rules", s, template)
    assert (ws / "problem" / "ORIGINAL.md").read_text().startswith("# 00000000001")
    assert (ws / "problem" / "HISTORY.md").is_file()
    agents = (ws / "AGENTS.md").read_text()
    assert "The Last Math Competition" in agents
    assert "problem/HISTORY.md" in agents and "tlmc ctx" not in agents and "{" not in agents.split("```json")[0]
    assert "Isolation boundaries" in agents
    assert (ws / "submission" / "lean" / "Main.lean").exists()
    assert "00000000001" in (ws / "submission" / "report.tex").read_text()
    with pytest.raises(ContractError):
        read_result(ws)
    (ws / "result.json").write_text(json.dumps({"verdict": "disproved"}))
    with pytest.raises(ContractError):
        read_result(ws)  # main_theorem missing
    (ws / "result.json").write_text(json.dumps({"verdict": "disproved", "main_theorem": "TLMC.P1.main"}))
    assert read_result(ws).main_theorem == "TLMC.P1.main"
    (ws / "result.json").write_text(json.dumps({"verdict": "unprovable", "unprovable_category": "ill_defined"}))
    with pytest.raises(ContractError):
        read_result(ws)  # UNPROVABLE.md missing
    (ws / "UNPROVABLE.md").write_text("x" * 900)
    assert read_result(ws).verdict == "unprovable"


def test_workspace_without_isolation_keeps_tlmc_ctx_instructions(tmp_path: Path, template: Path):
    s = load_settings(repo_root() / "config.example.json")
    no_iso = s.model_copy(update={"isolation": s.isolation.model_copy(update={"enabled": False})})
    ws = create_task_workspace(tmp_path / "runs", "00000000001", "t-1", "# 00000000001\nstmt", "## Rules", no_iso, template)
    agents = (ws / "AGENTS.md").read_text()
    assert "tlmc ctx history 00000000001" in agents
    assert "Isolation boundaries" not in agents
    assert not (ws / "problem" / "HISTORY.md").exists()


def test_review_sandbox_is_isolated(tmp_path: Path, template: Path):
    s = load_settings(repo_root() / "config.example.json")
    ws = create_task_workspace(tmp_path / "runs", "00000000001", "t-1", "# 1", "## Rules", s, template)
    (ws / "result.json").write_text("{}")
    (ws / ".tlmc").mkdir(exist_ok=True)
    prior = tmp_path / "prior.json"
    prior.write_text("{\"pass\": false}")
    sb = create_review_sandbox(tmp_path / "reviews", ws, "t-1", 2, template, prior)
    names = {p.name for p in sb.iterdir()}
    assert names == {"ORIGINAL.md", "RULES.md", "AGENTS.md", "submission", "PRIOR_REVIEW.json"}
    assert "tlmc ctx" not in (sb / "AGENTS.md").read_text()
    assert "PRIOR_REVIEW.json" in (sb / "AGENTS.md").read_text()
    assert (sb / "submission" / "lean" / ".lake" / "packages" / "mathlib").exists()
    sb2 = create_review_sandbox(tmp_path / "reviews", ws, "t-1", 3, template, None)
    assert "PRIOR_REVIEW.json" not in {p.name for p in sb2.iterdir()}


def test_report_author_and_pr_body_include_autosolver_and_github_id(tmp_path: Path, template: Path):
    assert format_report_author("HongLouWang") == "HongLouWang (TLMC-AutoSolver)"
    assert format_report_author("TLMC-AutoSolver") == "TLMC-AutoSolver"
    assert format_report_author(None) == "TLMC-AutoSolver"

    s = load_settings(repo_root() / "config.example.json")
    ws = create_task_workspace(
        tmp_path / "runs", "00000000001", "t-author", "# 1", "## Rules", s, template, github_id="HongLouWang"
    )
    report_tex = (ws / "submission" / "report.tex").read_text(encoding="utf-8")
    assert r"\author{HongLouWang (TLMC-AutoSolver)}" in report_tex
    assert r"\author" in (ws / "AGENTS.md").read_text(encoding="utf-8")

    body = render_pr_body(
        kind_title="Proof",
        problem_id="00000000001",
        verdict="proved",
        main_theorem="TLMC.P00000000001.main",
        submission_dir="solutions/00000000001/HongLouWang_submission_20261229000000",
        axioms="axioms: ['propext']",
        github_id="HongLouWang",
        prover_model="m1",
        reviewer_model="m2",
        rounds="1",
    )
    assert "TLMC-AutoSolver" in body
    assert "@HongLouWang" in body
