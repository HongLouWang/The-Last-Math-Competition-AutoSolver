"""Task workspace, review sandbox and the prover output contract (spec §6.3, §6.6)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ValidationError, model_validator

from tlmc.config import Settings
from tlmc.lean_template import instantiate_lean_project, link_packages
from tlmc.paths import templates_dir
from tlmc.states import UnprovableCategory

UNPROVABLE_MIN_CHARS = 800
PRIOR_SECTION = (
    "## Previous review\n\n`PRIOR_REVIEW.json` is your own verdict from the previous round. Check whether "
    "each listed issue is now fixed, but review the whole submission again from scratch."
)
MEMORY_CLI_SECTION = (
    "## Your memory and past context\n\n"
    "All past agent runs are archived and indexed. Use these commands (run from any directory):\n\n"
    "- `tlmc ctx history {problem_id}` — every previous attempt on this conjecture: verdicts,\n"
    "  reviewer rejections, unprovable reports. **Run this at the start of every round.**\n"
    "- `tlmc ctx search \"<words>\" --problem {problem_id}` — full-text search over past reasoning,\n"
    "  outputs and tool calls (add `--kind thinking` to search only reasoning).\n"
    "- `tlmc ctx show <agent_run_id> --steps 0..50` — read a past run step by step.\n"
    "- `tlmc ctx files <task_id>` — list archived files (old Lean/LaTeX versions, logs)."
)
MEMORY_ISOLATED_SECTION = (
    "## Past context\n\n"
    "Summaries of any previous attempts on this conjecture are pre-rendered in `problem/HISTORY.md`.\n"
    "Read `problem/HISTORY.md` at the start of each round; external database/archive commands are disabled."
)
PROVER_ISOLATION_SECTION = (
    "\n\n## Isolation boundaries\n\n"
    "- Work strictly inside this task directory; parent/host repository files and local mirrors are blocked.\n"
    "- Do not access blocked competition or solver repositories on disk or over the network."
)
REVIEW_ISOLATION_SECTION = (
    "\n\n## Isolation boundaries\n\n"
    "- Work strictly inside this review sandbox; parent/host repository files and local mirrors are blocked.\n"
    "- Do not access blocked competition or solver repositories on disk or over the network."
)


class ContractError(Exception):
    pass


class ProverResult(BaseModel):
    verdict: Literal["proved", "disproved", "unprovable"]
    main_theorem: str | None = None
    formalization_notes: str = ""
    unprovable_category: UnprovableCategory | None = None

    @model_validator(mode="after")
    def _consistent(self) -> ProverResult:
        if self.verdict == "unprovable" and self.unprovable_category is None:
            raise ValueError("unprovable_category is required when verdict is unprovable")
        if self.verdict != "unprovable" and not self.main_theorem:
            raise ValueError("main_theorem is required for proved/disproved")
        return self


def _render(name: str, **values: str) -> str:
    return (templates_dir() / name).read_text(encoding="utf-8").format(**values)


def _render_latex(name: str, **values: str) -> str:
    text = (templates_dir() / name).read_text(encoding="utf-8")
    for k, v in values.items():
        text = text.replace("{" + k + "}", v)
    return text


def rules_excerpt(readme_md: str) -> str:
    start = readme_md.find("## Rules")
    end = readme_md.find("\n## ", start + 1)
    return readme_md[start:end if end != -1 else None].strip() + "\n"


def format_report_author(github_id: str | None) -> str:
    clean = (github_id or "").strip()
    if clean and clean != "TLMC-AutoSolver":
        return f"{clean} (TLMC-AutoSolver)"
    return "TLMC-AutoSolver"


def create_task_workspace(
    base: Path,
    problem_id: str,
    task_id: str,
    statement_md: str,
    rules_md: str,
    settings: Settings,
    template: Path,
    *,
    github_id: str | None = None,
) -> Path:
    ws = base / problem_id / task_id
    for d in ("problem", "submission/scripts", ".tlmc/logs", ".tlmc/reviews"):
        (ws / d).mkdir(parents=True, exist_ok=True)
    (ws / "problem" / "ORIGINAL.md").write_text(statement_md, encoding="utf-8")
    (ws / "RULES.md").write_text(rules_md, encoding="utf-8")
    fs_isolated = settings.isolation.filesystem_active("prover")
    if fs_isolated:
        (ws / "problem" / "HISTORY.md").write_text(
            f"# History of conjecture {problem_id}\n\nNo previous tasks.\n",
            encoding="utf-8",
        )
        memory_section = MEMORY_ISOLATED_SECTION
    else:
        memory_section = MEMORY_CLI_SECTION.format(problem_id=problem_id)
    isolation_section = PROVER_ISOLATION_SECTION if settings.isolation.stage_active("prover") else ""
    (ws / "AGENTS.md").write_text(
        _render(
            "AGENTS.task.md",
            problem_id=problem_id,
            task_id=task_id,
            max_rounds=str(settings.review.max_rounds),
            memory_section=memory_section,
            isolation_section=isolation_section,
        ),
        encoding="utf-8",
    )
    raw_github_id = github_id or str(getattr(settings, "github_id", "") or "")
    author_id = format_report_author(raw_github_id)
    (ws / "submission" / "report.tex").write_text(
        _render_latex("report.tex", problem_id=problem_id, github_id=author_id), encoding="utf-8"
    )
    (ws / "submission" / "README.md").write_text(_render_latex("submission_README.md", problem_id=problem_id),
                                                 encoding="utf-8")
    zcode_cfg = templates_dir() / "zcode.workspace.json"
    if zcode_cfg.exists():
        (ws / ".zcode").mkdir(exist_ok=True)
        shutil.copy2(zcode_cfg, ws / ".zcode" / "config.json")
    instantiate_lean_project(ws / "submission" / "lean", template)
    return ws


def write_rework_files(ws: Path, context: str, prev_submission: Path | None) -> None:
    """Write problem/REWORK.md and copy allow-listed user files from a previous submission."""
    (ws / "problem").mkdir(parents=True, exist_ok=True)
    (ws / "problem" / "REWORK.md").write_text("# Rework context\n\n" + context.strip() + "\n", encoding="utf-8")
    if prev_submission is None or not prev_submission.is_dir():
        return
    dst_sub = ws / "submission"
    for name in ("report.tex", "README.md"):
        src = prev_submission / name
        if src.is_file():
            shutil.copy2(src, dst_sub / name)
    prev_lean = prev_submission / "lean"
    if prev_lean.is_dir():
        for src in prev_lean.rglob("*.lean"):
            rel = src.relative_to(prev_lean)
            if ".lake" in rel.parts or rel.name == "lakefile.lean":
                continue
            target = dst_sub / "lean" / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
    prev_scripts = prev_submission / "scripts"
    if prev_scripts.is_dir():
        for src in prev_scripts.rglob("*"):
            if src.is_file():
                rel = src.relative_to(prev_scripts)
                target = dst_sub / "scripts" / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, target)


def read_result(ws: Path) -> ProverResult:
    p = ws / "result.json"
    if not p.exists():
        raise ContractError("result.json is missing")
    try:
        res = ProverResult.model_validate(json.loads(p.read_text(encoding="utf-8")))
    except (ValueError, ValidationError) as exc:
        raise ContractError(f"result.json is invalid: {exc}") from exc
    if res.verdict == "unprovable":
        report = ws / "UNPROVABLE.md"
        if not report.exists() or len(report.read_text(encoding="utf-8")) < UNPROVABLE_MIN_CHARS:
            raise ContractError(f"UNPROVABLE.md must exist and be at least {UNPROVABLE_MIN_CHARS} characters")
    return res


def create_review_sandbox(base: Path, ws: Path, task_id: str, round_n: int, template: Path,
                          prior_report: Path | None, settings: Settings | None = None) -> Path:
    sb = base / task_id / f"round-{round_n}"
    if sb.exists():
        shutil.rmtree(sb)
    sb.mkdir(parents=True)
    problem_id = ws.parent.name
    shutil.copy2(ws / "problem" / "ORIGINAL.md", sb / "ORIGINAL.md")
    shutil.copy2(ws / "RULES.md", sb / "RULES.md")
    shutil.copytree(ws / "submission", sb / "submission",
                    ignore=shutil.ignore_patterns(".lake", "*.aux", "*.log", "*.fls", "*.fdb_latexmk"))
    link_packages(sb / "submission" / "lean", template)
    if prior_report is not None:
        shutil.copy2(prior_report, sb / "PRIOR_REVIEW.json")
    agents_text = _render(
        "AGENTS.review.md",
        problem_id=problem_id,
        prior_section=PRIOR_SECTION if prior_report else "",
    )
    if settings is not None and settings.isolation.stage_active("reviewer"):
        agents_text = agents_text.rstrip() + REVIEW_ISOLATION_SECTION + "\n"
    (sb / "AGENTS.md").write_text(agents_text, encoding="utf-8")
    return sb
