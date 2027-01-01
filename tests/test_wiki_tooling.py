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

    disp4, url4 = resolve_source_url("terminal", ".github/workflows/build.yml:10-25")
    assert disp4 == ".github/workflows/build.yml#L10-L25"
    assert (
        url4
        == "https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal/blob/main/.github/workflows/build.yml#L10-L25"
    )

    # Line anchors exceeding the real file line count are clamped automatically
    disp5, url5 = resolve_source_url("core", "AGENTS.md:85-9999")
    assert not disp5.endswith("-L9999")
    assert url5.startswith("https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver/blob/main/AGENTS.md#L85-L")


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


def test_sanitize_mermaid_auto_fences_bare_diagrams_and_quotes_labels() -> None:
    bare_md = (
        "核心流程如下：\n\n"
        "graph TD\n"
        "    A[AI 客户端] -->|POST /mcp| B(MCP View 调度器)\n"
        "    B --> C{鉴权 / 检查?}\n\n"
        "Sources: https://example.com\n\n"
        "序列图：\n\n"
        "sequenceDiagram\n"
        "    autonumber\n"
        "    participant C as Client\n"
        "    participant S as Server\n\n"
        "    C->>+S: POST /mcp (JSON-RPC 2.0)\n"
        "    S-->>-C: 200 OK\n\n"
        "总结段落。\n"
    )
    fixed = sanitize_mermaid_blocks(bare_md)
    assert fixed.count("```mermaid") == 2
    assert fixed.count("\n```\n") >= 2
    assert 'B("MCP View 调度器")' in fixed or "B(MCP View 调度器)" in fixed
    assert 'C{"鉴权 / 检查?"}' in fixed
    assert "总结段落。" in fixed
    # Ensure summary prose is outside the closed fence
    assert fixed.rstrip().endswith("总结段落。")


def test_sanitize_mermaid_fixes_flowchart_seq_arrows_and_unmatched_deactivations() -> None:
    md = (
        "```mermaid\n"
        "graph TD\n"
        "    A[Client] -->> B[Server]: Request\n"
        "    B -->>|Reply| A\n"
        "</instruction>\n"
        "```\n\n"
        "```mermaid\n"
        "sequenceDiagram\n"
        "    participant U as User\n"
        "    participant F as Frontend\n"
        "    U->>+F: Start\n"
        "    U->>-F: Stop\n"
        "```\n"
    )
    fixed = sanitize_mermaid_blocks(md)
    assert "-->>" not in fixed.split("sequenceDiagram")[0]
    assert "</instruction>" not in fixed
    assert "U->>F: Stop" in fixed
    assert "deactivate F" in fixed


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

    # Inject a broken link and forbidden IP (assembled dynamically so git-tracked source stays IP-clean)
    forbidden_ip = ".".join(("198", "51", "100", "9"))
    bad_file = wiki_root / "core" / "01-system-overview.md"
    bad_file.write_text(
        bad_file.read_text(encoding="utf-8") + f"\nBroken [link](./99-missing.md) on {forbidden_ip}\n",
        encoding="utf-8",
    )
    errors_after = validate_wiki_corpus(wiki_root, min_pages_per_scope=2)
    assert any("99-missing.md" in e for e in errors_after)
    assert any(forbidden_ip in e for e in errors_after)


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
