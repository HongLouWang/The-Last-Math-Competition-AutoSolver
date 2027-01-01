from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tlmc.config import repo_root

ROOT = repo_root()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.wiki.generate_deepwiki import build_clean_snapshots  # noqa: E402
from scripts.wiki.markdown_utils import (  # noqa: E402
    SCOPES,
    materialize_scope_wiki,
    resolve_source_url,
    rewrite_source_citations,
    sanitize_mermaid_blocks,
    write_landing_pages_and_sidebar,
)
from scripts.wiki.validate_wiki import validate_wiki_corpus  # noqa: E402


def test_resolve_source_url_routes_fullstack_and_repo_paths() -> None:
    disp, url = resolve_source_url("fullstack", "dashboard-server/dashboard/facade.py")
    assert disp == "dashboard-server/dashboard/facade.py"
    assert (
        url
        == "https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server/blob/main/dashboard/facade.py"
    )

    disp2, url2 = resolve_source_url("core", "/snapshots/tlmc-core/src/tlmc/cli.py:15-42")
    assert disp2 == "src/tlmc/cli.py#L15-L42"
    assert (
        url2
        == "https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/cli.py#L15-L42"
    )

    disp3, url3 = resolve_source_url("terminal", "src/tlmc_terminal/app.py#L9")
    assert disp3 == "src/tlmc_terminal/app.py#L9"
    assert (
        url3
        == "https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/app.py#L9"
    )


def test_rewrite_source_citations_converts_deepwiki_citations() -> None:
    raw = (
        "See [core/src/tlmc/cli.py:12-30]() and "
        "[terminal/src/tlmc_terminal/app.py](file:///snapshots/tlmc-fullstack/terminal/src/tlmc_terminal/app.py#L5) "
        "and [dashboard/mcp/views.py:88](dashboard/mcp/views.py:88)."
    )
    out = rewrite_source_citations(raw, "fullstack")
    assert (
        "https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/src/tlmc/cli.py#L12-L30"
        in out
    )
    assert (
        "https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/src/tlmc_terminal/app.py#L5"
        in out
    )
    assert "/snapshots/" not in out


def test_sanitize_mermaid_quotes_special_node_labels_and_normalizes_br() -> None:
    md = (
        "Intro\n"
        "```mermaid\n"
        "flowchart TD\n"
        "    A[Worker (per task)] --> B[Redis tlmc:ctl:*<br>Stream]\n"
        '    C["Already (Quoted)"] --> D{Pass / Fail?}\n'
        "```\n"
    )
    fixed = sanitize_mermaid_blocks(md)
    assert 'A["Worker (per task)"]' in fixed
    assert 'B["Redis tlmc:ctl:*<br/>Stream"]' in fixed
    assert 'C["Already (Quoted)"]' in fixed
    assert 'D{"Pass / Fail?"}' in fixed


def test_materialize_and_validate_wiki_corpus(tmp_path: Path) -> None:
    sample_cache = {
        "wiki_structure": {
            "id": "wiki",
            "title": "Architecture Wiki",
            "description": "System overview and internals.",
            "pages": [
                {
                    "id": "page-1",
                    "title": "System Overview",
                    "content": "# System Overview\n\nCore architecture.\n\n```mermaid\nflowchart LR\n    A[Scheduler] --> B[Worker (Lean 4)]\n```\n",
                    "filePaths": ["src/tlmc/cli.py"],
                    "importance": "high",
                    "relatedPages": ["page-2"],
                },
                {
                    "id": "page-2",
                    "title": "Control Channel",
                    "content": "## Control Channel\n\nHandles `tlmc:ctl:*` requests via [src/tlmc/control/service.py:10-20]().\n",
                    "filePaths": ["src/tlmc/control/service.py"],
                    "importance": "medium",
                    "relatedPages": ["page-1"],
                },
            ],
            "sections": [
                {
                    "id": "sec-1",
                    "title": "Architecture",
                    "pages": ["page-1", "page-2"],
                    "subsections": [],
                }
            ],
            "rootSections": ["sec-1"],
        },
        "generated_pages": {},
    }
    sample_cache["generated_pages"] = {
        p["id"]: p for p in sample_cache["wiki_structure"]["pages"]
    }

    wiki_root = tmp_path / "wiki"
    sidebars: dict[str, dict[str, list[dict]]] = {"en": {}, "zh": {}}

    for locale in ("en", "zh"):
        for scope in SCOPES:
            items = materialize_scope_wiki(wiki_root, scope, locale, sample_cache)
            assert len(items) >= 1
            sidebars[locale][scope] = items

    write_landing_pages_and_sidebar(wiki_root, sidebars)
    assert (wiki_root / ".vitepress" / "sidebar.json").is_file()

    errors = validate_wiki_corpus(wiki_root, min_pages_per_scope=2)
    assert errors == []

    # Inject a broken link and forbidden IP and confirm validator catches both
    bad_file = wiki_root / "core" / "01-system-overview.md"
    bad_file.write_text(
        bad_file.read_text(encoding="utf-8") + "\nBroken [link](./99-missing.md) on 203.0.113.9\n",
        encoding="utf-8",
    )
    errors_after = validate_wiki_corpus(wiki_root, min_pages_per_scope=2)
    assert any("99-missing.md" in e for e in errors_after)
    assert any("203.0.113.9" in e for e in errors_after)


def test_build_clean_snapshots_excludes_secrets_and_untracked(tmp_path: Path) -> None:
    fake_root = tmp_path / "repo"
    sub_dir = fake_root / "The-Last-Math-Competition-AutoSolver-Terminal"
    (fake_root / "src" / "tlmc").mkdir(parents=True)
    (fake_root / "SK").mkdir(parents=True)
    (fake_root / "var" / "runs").mkdir(parents=True)
    (fake_root / "docs" / "wiki").mkdir(parents=True)
    (sub_dir / "src").mkdir(parents=True)

    (fake_root / "README.md").write_text("# Core\n", encoding="utf-8")
    (fake_root / "src" / "tlmc" / "main.py").write_text("x = 1\n", encoding="utf-8")
    (fake_root / "SK" / "sk.json").write_text('{"secret": "nope"}\n', encoding="utf-8")
    (fake_root / "SK" / "sk.json.example").write_text('{"secret": ""}\n', encoding="utf-8")
    (fake_root / "var" / "runs" / "leak.txt").write_text("runtime\n", encoding="utf-8")
    (fake_root / "docs" / "wiki" / "old.md").write_text("old wiki\n", encoding="utf-8")
    (fake_root / "package-lock.json").write_text("{}\n", encoding="utf-8")
    (sub_dir / "README.md").write_text("# Terminal\n", encoding="utf-8")
    (sub_dir / "src" / "tui.py").write_text("y = 2\n", encoding="utf-8")

    subprocess.run(["git", "init", str(fake_root)], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(fake_root), "add", "README.md", "src/tlmc/main.py", "SK/sk.json.example", "docs/wiki/old.md", "package-lock.json"],
        check=True,
        capture_output=True,
    )
    subprocess.run(["git", "init", str(sub_dir)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(sub_dir), "add", "README.md", "src/tui.py"], check=True, capture_output=True)

    staging = tmp_path / "staging"
    snaps = build_clean_snapshots(fake_root, staging, scopes=("core", "terminal", "fullstack"))
    assert (snaps["core"] / "src" / "tlmc" / "main.py").is_file()
    assert not (snaps["core"] / "SK" / "sk.json").exists()
    assert not (snaps["core"] / "var").exists()
    assert not (snaps["core"] / "docs" / "wiki").exists()
    assert not (snaps["core"] / "package-lock.json").exists()
    assert (snaps["terminal"] / "src" / "tui.py").is_file()
    assert (snaps["fullstack"] / "core" / "src" / "tlmc" / "main.py").is_file()
    assert (snaps["fullstack"] / "terminal" / "src" / "tui.py").is_file()
    assert (snaps["fullstack"] / "README.md").is_file()
