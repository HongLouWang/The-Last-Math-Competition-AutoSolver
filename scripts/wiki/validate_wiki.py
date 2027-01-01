"""Structural, link, Mermaid, and security validator for `docs/wiki/`."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.wiki.markdown_utils import SCOPES  # noqa: E402

IPV4_RE = re.compile(r"\b(?:25[0-5]|2[0-4]\d|1?\d?\d)(?:\.(?:25[0-5]|2[0-4]\d|1?\d?\d)){3}\b")
ALLOWED_IPV4_RE = re.compile(r"^(?:127\.0\.0\.1|0\.0\.0\.0|10\.0\.0\.\d+|192\.0\.2\.\d+)$")
SECRET_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b"),
)
PLACEHOLDER_RE = re.compile(r"(?<!`)\b(?:TBD|TODO|FIXME)\b(?!`)")
SNAPSHOT_LEAK_RE = re.compile(r"/snapshots/[A-Za-z0-9_.-]+")
BARE_MERMAID_RE = re.compile(
    r"^(?:(?:flowchart|graph)\s+(?:TD|TB|BT|RL|LR)|sequenceDiagram|stateDiagram(?:-v2)?|classDiagram|erDiagram)\s*;?\s*$"
)
MD_LINK_RE = re.compile(r"(!?)\[([^\]]+)\]\(([^)]*)\)")
SUPPORTED_MERMAID_TYPES = {
    "flowchart",
    "graph",
    "sequenceDiagram",
    "stateDiagram-v2",
    "stateDiagram",
    "classDiagram",
    "erDiagram",
    "xychart-beta",
    "mindmap",
    "pie",
}


def _validate_markdown_file(md_path: Path, wiki_root: Path) -> list[str]:
    errors: list[str] = []
    text = md_path.read_text(encoding="utf-8")
    rel_name = str(md_path.relative_to(wiki_root))

    if len(text.strip()) < 40:
        errors.append(f"{rel_name}: file content is unexpectedly short ({len(text.strip())} chars)")

    for m in IPV4_RE.finditer(text):
        ip = m.group(0)
        if not ALLOWED_IPV4_RE.match(ip):
            errors.append(f"{rel_name}: non-allowlisted IPv4 address {ip}")

    for pat in SECRET_PATTERNS:
        if pat.search(text):
            errors.append(f"{rel_name}: potential secret token matched {pat.pattern}")

    if SNAPSHOT_LEAK_RE.search(text):
        errors.append(f"{rel_name}: leaked container path matching /snapshots/<dir>")

    in_fence = False
    fence_marker = ""
    in_mermaid = False
    mermaid_lines: list[str] = []
    mermaid_start = 0

    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.lstrip()
        fmatch = re.match(r"^(`{3,}|~{3,})(.*)$", stripped)
        if fmatch:
            ticks = fmatch.group(1)[0] * len(fmatch.group(1))
            lang = fmatch.group(2).strip()
            if not in_fence:
                in_fence = True
                fence_marker = ticks
                if lang == "mermaid":
                    in_mermaid = True
                    mermaid_lines = []
                    mermaid_start = lineno
            elif stripped.startswith(fence_marker) and not lang:
                if in_mermaid:
                    errors.extend(_validate_mermaid_block(rel_name, mermaid_start, mermaid_lines))
                    in_mermaid = False
                in_fence = False
                fence_marker = ""
            continue

        if in_fence:
            if in_mermaid:
                mermaid_lines.append(line)
            continue

        if PLACEHOLDER_RE.search(line):
            errors.append(f"{rel_name}:{lineno}: contains placeholder token (TBD/TODO/FIXME)")

        if BARE_MERMAID_RE.match(line.strip()):
            errors.append(f"{rel_name}:{lineno}: bare unfenced mermaid diagram header '{line.strip()}'")

        for lmatch in MD_LINK_RE.finditer(line):
            target = lmatch.group(3).strip()
            if not target:
                errors.append(f"{rel_name}:{lineno}: empty link target in {lmatch.group(0)}")
                continue
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            target_path_str = target.split("#", 1)[0].split("?", 1)[0]
            if not target_path_str:
                continue
            if target_path_str.startswith("/"):
                # VitePress root-relative link like `/fullstack/` or `/zh/core/`
                cand_dir = wiki_root / target_path_str.lstrip("/")
                cand_md = wiki_root / (target_path_str.lstrip("/").rstrip("/") + ".md")
                if not ((cand_dir / "index.md").is_file() or cand_md.is_file()):
                    errors.append(f"{rel_name}:{lineno}: broken root-relative link {target}")
            else:
                resolved = (md_path.parent / target_path_str).resolve()
                if resolved.is_dir():
                    resolved = resolved / "index.md"
                elif not resolved.suffix:
                    resolved = resolved.with_suffix(".md")
                if not resolved.is_file():
                    errors.append(f"{rel_name}:{lineno}: broken relative link {target}")

    if in_fence:
        errors.append(f"{rel_name}: unclosed code fence starting with {fence_marker}")

    return errors


def _validate_mermaid_block(rel_name: str, start_line: int, lines: list[str]) -> list[str]:
    errors: list[str] = []
    non_comment = [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("%%")]
    if not non_comment:
        errors.append(f"{rel_name}:{start_line}: empty mermaid diagram")
        return errors

    first_token = non_comment[0].split()[0].rstrip(":")
    if first_token not in SUPPORTED_MERMAID_TYPES:
        errors.append(f"{rel_name}:{start_line}: unsupported mermaid diagram type {first_token!r}")

    subgraph_depth = 0
    for offset, raw in enumerate(lines, start=1):
        s = raw.strip()
        if not s or s.startswith("%%"):
            continue
        if re.match(r"^subgraph\b", s):
            subgraph_depth += 1
        elif s == "end" and first_token in {"flowchart", "graph"}:
            subgraph_depth -= 1
            if subgraph_depth < 0:
                errors.append(f"{rel_name}:{start_line + offset}: unmatched 'end' in mermaid subgraph")
                subgraph_depth = 0
        if s.count('"') % 2 != 0:
            errors.append(f"{rel_name}:{start_line + offset}: unbalanced double quotes in mermaid line: {s}")

    if first_token in {"flowchart", "graph"} and subgraph_depth != 0:
        errors.append(f"{rel_name}:{start_line}: unclosed mermaid subgraph (depth={subgraph_depth})")

    return errors


def validate_wiki_corpus(wiki_root: Path, *, min_pages_per_scope: int = 5) -> list[str]:
    """Return all structural, link, Mermaid, and security errors under `wiki_root`."""
    errors: list[str] = []
    if not wiki_root.is_dir():
        return [f"Wiki root directory does not exist: {wiki_root}"]

    for home_rel in ("index.md", "zh/index.md"):
        if not (wiki_root / home_rel).is_file():
            errors.append(f"Missing landing page: {home_rel}")

    for locale_prefix in ("", "zh/"):
        for scope in SCOPES:
            scope_dir = wiki_root / f"{locale_prefix}{scope}"
            if not scope_dir.is_dir():
                errors.append(f"Missing scope directory: {locale_prefix}{scope}")
                continue
            if not (scope_dir / "index.md").is_file():
                errors.append(f"Missing scope index.md: {locale_prefix}{scope}/index.md")
            chapter_files = [p for p in sorted(scope_dir.glob("*.md")) if p.name != "index.md"]
            if len(chapter_files) < min_pages_per_scope:
                errors.append(
                    f"{locale_prefix}{scope}: expected >= {min_pages_per_scope} chapters, found {len(chapter_files)}"
                )

    for md_file in sorted(wiki_root.rglob("*.md")):
        if "node_modules" in md_file.parts or ".vitepress" in md_file.parts:
            continue
        errors.extend(_validate_markdown_file(md_file, wiki_root))

    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate generated DeepWiki static corpus.")
    parser.add_argument(
        "--wiki-root",
        type=Path,
        default=ROOT / "docs" / "wiki",
        help="Path to docs/wiki directory",
    )
    parser.add_argument(
        "--min-pages",
        type=int,
        default=5,
        help="Minimum number of chapter pages required per scope and locale",
    )
    args = parser.parse_args(argv)
    issues = validate_wiki_corpus(args.wiki_root, min_pages_per_scope=args.min_pages)
    if issues:
        for item in issues:
            print(f"ERROR: {item}", file=sys.stderr)
        print(f"\nValidation FAILED with {len(issues)} issue(s).", file=sys.stderr)
        return 1
    md_count = sum(
        1
        for p in args.wiki_root.rglob("*.md")
        if "node_modules" not in p.parts and ".vitepress" not in p.parts
    )
    print(f"Validation PASSED: {md_count} Markdown files across {len(SCOPES)} scopes × 2 locales.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
