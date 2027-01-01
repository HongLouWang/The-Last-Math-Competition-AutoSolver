"""Pure helpers for materializing DeepWiki-Open cache JSON into VitePress Markdown."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

SCOPES: tuple[str, ...] = (
    "fullstack",
    "core",
    "dashboard-server",
    "dashboard-frontend",
    "terminal",
)

SUBMODULE_SCOPE_DIRS: dict[str, str] = {
    "dashboard-server": "The-Last-Math-Competition-AutoSolver-Dashboard-Server",
    "dashboard-frontend": "The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend",
    "terminal": "The-Last-Math-Competition-AutoSolver-Terminal",
}

REPO_URLS: dict[str, str] = {
    "core": "https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver",
    "dashboard-server": "https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server",
    "dashboard-frontend": "https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend",
    "terminal": "https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal",
}

SCOPE_META: dict[str, dict[str, dict[str, str]]] = {
    "en": {
        "fullstack": {
            "title": "Full-Stack System Architecture",
            "short": "Full-Stack",
            "tagline": "End-to-end topology connecting the AutoSolver daemon suite, PostgreSQL/Redis planes, signed control RPC, Dashboard Server & 77-tool MCP endpoint, Web UI, and Terminal TUI.",
        },
        "core": {
            "title": "Core AutoSolver Engine (tlmc)",
            "short": "Core Engine",
            "tagline": "Prover → deterministic Lean 4 / LaTeX checker → isolated reviewer → PR submitter/rework pipeline, 4-layer PostgreSQL AI routing, 6-rate costing, and full-text context archiver.",
        },
        "dashboard-server": {
            "title": "Dashboard Server & MCP Endpoint",
            "short": "Dashboard Server",
            "tagline": "Django + Uvicorn ASGI control-plane API, scrypt/Bearer session auth, HMAC-SHA256 Redis Streams RPC facade, stateless Streamable HTTP /mcp server, and redacted audit logging.",
        },
        "dashboard-frontend": {
            "title": "Dashboard Web Frontend",
            "short": "Web Frontend",
            "tagline": "React + TypeScript + Vite monitoring and AI routing control center with bilingual UI, dark/light academic themes, KaTeX math, PDF artifact streaming, and zero-CDN Nginx hosting.",
        },
        "terminal": {
            "title": "Terminal TUI Client",
            "short": "Terminal TUI",
            "tagline": "Cross-platform Python Rich + Textual terminal client with 100% Web Dashboard parity, smart IP:Port & TOFU TLS discovery, native OS keyring storage, and single-file executables.",
        },
    },
    "zh": {
        "fullstack": {
            "title": "全栈系统统一架构",
            "short": "全栈视图",
            "tagline": "端到端串联 AutoSolver 核心守护进程群、PostgreSQL/Redis 数据与协调平面、HMAC 签名控制通道、Dashboard 服务端与 77 工具 MCP 端点、Web 前端及 Terminal 终端客户端。",
        },
        "core": {
            "title": "AutoSolver 核心引擎 (tlmc)",
            "short": "核心引擎",
            "tagline": "Prover 证明生成 → Lean 4 / LaTeX 确定性校验 → 独立沙箱审核 → PR 提交与返工状态机、PostgreSQL 四层统一 AI 路由、6 项模型费率计费与上下文全文归档检索。",
        },
        "dashboard-server": {
            "title": "Dashboard 服务端与 MCP 服务",
            "short": "Dashboard 后端",
            "tagline": "Django + Uvicorn ASGI 控制面后端、scrypt 访问密钥与滑动会话鉴权、HMAC-SHA256 Redis Streams 控制门面、无状态 Streamable HTTP /mcp 服务及敏感字段脱敏审计。",
        },
        "dashboard-frontend": {
            "title": "Dashboard Web 前端",
            "short": "Web 前端",
            "tagline": "React + TypeScript + Vite 监控与 AI 路由治理控制台，支持中英双语、三态主题、KaTeX 公式渲染、PDF 证明报告预览及零外部 CDN 的 Nginx 容器部署。",
        },
        "terminal": {
            "title": "Terminal 终端客户端 (TUI)",
            "short": "终端 TUI",
            "tagline": "跨平台 Python Rich + Textual 终端交互客户端，与 Web Dashboard 100% 功能对齐，支持智能 IP:Port 与 TOFU 证书指纹锁定、系统原生钥匙串存储及三端单文件打包。",
        },
    },
}

_SNAPSHOT_PREFIX_RE = re.compile(r"^(?:file://)?/?(?:tmp/[^/]+/)?snapshots/(?:tlmc-)?[^/]+/")
_LINE_SUFFIX_RE = re.compile(r"(?::L?(\d+)(?:-L?(\d+))?|#L(\d+)(?:-L?(\d+))?)$")
_SOURCE_EXT_RE = re.compile(
    r"\.(?:py|ts|tsx|js|jsx|mts|mjs|cjs|json|yaml|yml|toml|ini|cfg|conf|sh|sql|md|html|css|dockerfile)$"
    r"|(?:^|/)(?:Dockerfile|Makefile|LICENSE|\.gitignore|\.dockerignore|\.gitleaks\.toml|\.env\.example)$",
    re.IGNORECASE,
)
_DETAILS_BLOCK_RE = re.compile(
    r"<details>\s*<summary>\s*Relevant source files\s*</summary>[\s\S]*?</details>\s*",
    re.IGNORECASE,
)
_PREFIXED_SRC_RE = re.compile(
    r"\[(Sources?|Source):\s*([^\[\]\s():]+?)(?::L?(\d+)(?:-L?(\d+))?)?\]\(\)",
    re.IGNORECASE,
)
_STRAY_PARENS_RE = re.compile(r"(\]\([^)\s]+\))\(\)")
_MD_LINK_RE = re.compile(r"(!?)\[([^\]]+)\]\(([^)]*)\)")
_SPECIAL_MERMAID_CHARS = set("()[]{}:/@*?<>&|;%'=")


def slugify_page_id(raw_id: str, title: str, index: int) -> str:
    """Build a deterministic, non-repetitive ASCII filename stem like `01-system-overview`."""
    raw_clean = re.sub(r"[^a-zA-Z0-9]+", "-", raw_id.lower()).strip("-")
    raw_clean = re.sub(r"^(?:page|section|chapter)-\d+-?", "", raw_clean).strip("-")
    raw_clean = re.sub(r"^\d+-", "", raw_clean).strip("-")

    if raw_clean and re.search(r"[a-z]{3,}", raw_clean) and not re.fullmatch(r"(?:page|section|chapter)(?:-\d+)?", raw_clean):
        candidate = raw_clean
    else:
        candidate = re.sub(r"[^a-zA-Z0-9]+", "-", f"{raw_clean}-{title}".lower()).strip("-")
        candidate = re.sub(r"^(?:page-)?\d+-", "", candidate).strip("-")

    if not candidate or not re.search(r"[a-z]", candidate):
        candidate = f"chapter-{index:02d}"
    candidate = candidate[:64].strip("-")
    return f"{index:02d}-{candidate}"


def _extract_anchor(raw_path: str) -> tuple[str, str]:
    cleaned = raw_path.strip().strip("`").strip()
    m = _LINE_SUFFIX_RE.search(cleaned)
    if not m:
        return cleaned, ""
    base = cleaned[: m.start()]
    start = m.group(1) or m.group(3)
    end = m.group(2) or m.group(4)
    if end and end != start:
        return base, f"#L{start}-L{end}"
    return base, f"#L{start}"


def _clamp_anchor_to_file(target_repo_key: str, repo_rel: str, anchor: str) -> str:
    """Clamp `#Lstart(-Lend)` line anchors to the real line count of `repo_rel` when available."""
    if not anchor or not repo_rel:
        return anchor
    m = re.fullmatch(r"#L(\d+)(?:-L(\d+))?", anchor)
    if not m:
        return anchor
    repo_root = Path(__file__).resolve().parents[2]
    repo_dir = repo_root if target_repo_key == "core" else (repo_root / SUBMODULE_SCOPE_DIRS[target_repo_key])
    fpath = repo_dir / repo_rel
    if not fpath.is_file():
        return anchor
    try:
        total_lines = max(1, len(fpath.read_text(encoding="utf-8", errors="replace").splitlines()))
    except OSError:
        return anchor
    start = min(max(1, int(m.group(1))), total_lines)
    if m.group(2) is None:
        return f"#L{start}"
    end = min(max(start, int(m.group(2))), total_lines)
    return f"#L{start}-L{end}" if end > start else f"#L{start}"


def resolve_source_url(scope: str, raw_path: str) -> tuple[str, str]:
    """Map a snapshot/repo file path to `(display_path, public_github_url)`."""
    path_no_anchor, anchor = _extract_anchor(raw_path)
    rel = _SNAPSHOT_PREFIX_RE.sub("", path_no_anchor)
    rel = re.sub(r"^(?:file://)+", "", rel)
    while rel.startswith("./"):
        rel = rel[2:]
    rel = rel.lstrip("/")

    target_repo_key = scope if scope in REPO_URLS else "core"
    repo_rel = rel
    display_rel = rel

    # Map full submodule folder names or fullstack prefixes to their canonical repo
    prefix_map = {
        "core/": "core",
        "dashboard-server/": "dashboard-server",
        "dashboard-frontend/": "dashboard-frontend",
        "terminal/": "terminal",
        "The-Last-Math-Competition-AutoSolver-Dashboard-Server/": "dashboard-server",
        "The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend/": "dashboard-frontend",
        "The-Last-Math-Competition-AutoSolver-Terminal/": "terminal",
        "The-Last-Math-Competition-AutoSolver/": "core",
    }
    for prefix, mapped_key in prefix_map.items():
        if rel.startswith(prefix):
            target_repo_key = mapped_key
            repo_rel = rel[len(prefix) :]
            display_rel = f"{mapped_key}/{repo_rel}" if scope == "fullstack" else repo_rel
            break

    base_url = REPO_URLS[target_repo_key].rstrip("/")
    if not repo_rel:
        return display_rel or target_repo_key, base_url
    anchor = _clamp_anchor_to_file(target_repo_key, repo_rel, anchor)
    return f"{display_rel}{anchor}", f"{base_url}/blob/main/{repo_rel}{anchor}"


def _looks_like_source_path(candidate: str) -> bool:
    base, _ = _extract_anchor(candidate)
    base = _SNAPSHOT_PREFIX_RE.sub("", base)
    while base.startswith("./"):
        base = base[2:]
    base = base.lstrip("/")
    if not base or " " in base or base.startswith(("http://", "https://", "mailto:", "#")):
        return False
    return bool(_SOURCE_EXT_RE.search(base))


_REPO_TRACKED_INDEX: dict[str, dict[str, str]] = {}


def _basename_map_for_repo(repo_key: str) -> dict[str, str]:
    """Build a cached unique-or-preferred `basename -> rel_path` index for `repo_key`."""
    if repo_key in _REPO_TRACKED_INDEX:
        return _REPO_TRACKED_INDEX[repo_key]
    import subprocess

    repo_root = Path(__file__).resolve().parents[2]
    repo_dir = repo_root if repo_key == "core" else (repo_root / SUBMODULE_SCOPE_DIRS[repo_key])
    mapping: dict[str, str] = {}
    counts: dict[str, int] = {}
    if (repo_dir / ".git").exists():
        try:
            out = subprocess.check_output(["git", "-C", str(repo_dir), "ls-files"], text=True)
            for rel in out.splitlines():
                rel = rel.strip()
                if not rel:
                    continue
                bname = rel.rsplit("/", 1)[-1]
                counts[bname] = counts.get(bname, 0) + 1
                # Prefer non-test paths when basenames collide
                if bname not in mapping or ("test" in mapping[bname] and "test" not in rel):
                    mapping[bname] = rel
        except Exception:  # noqa: BLE001
            pass
    _REPO_TRACKED_INDEX[repo_key] = mapping
    return mapping


def rewrite_source_citations(markdown_text: str, scope: str, file_paths: list[str] | None = None) -> str:
    """Rewrite DeepWiki source file links outside fenced code blocks to GitHub blob URLs."""
    markdown_text = re.sub(r"</?instruction>", "", markdown_text, flags=re.IGNORECASE)
    by_basename: dict[str, str] = {}
    if scope in REPO_URLS:
        by_basename.update(_basename_map_for_repo(scope))
    for fp in file_paths or []:
        base_fp, _ = _extract_anchor(fp)
        bname = base_fp.rsplit("/", 1)[-1]
        if bname:
            by_basename[bname] = base_fp

    out_lines: list[str] = []
    in_fence = False
    fence_marker = ""

    for line in markdown_text.splitlines():
        stripped = line.lstrip()
        fence_match = re.match(r"^(`{3,}|~{3,})", stripped)
        if fence_match:
            marker = fence_match.group(1)[0] * len(fence_match.group(1))
            if not in_fence:
                in_fence = True
                fence_marker = marker
            elif stripped.startswith(fence_marker):
                in_fence = False
                fence_marker = ""
            out_lines.append(line)
            continue

        if in_fence:
            out_lines.append(line)
            continue

        def _replace_prefixed(m: re.Match[str]) -> str:
            prefix, token, s_ln, e_ln = m.group(1), m.group(2), m.group(3), m.group(4)
            resolved_token = token if "/" in token else by_basename.get(token, token)
            if not _looks_like_source_path(resolved_token):
                return m.group(0)
            suffix = f":{s_ln}-{e_ln}" if (s_ln and e_ln) else (f":{s_ln}" if s_ln else "")
            disp, gh_url = resolve_source_url(scope, f"{resolved_token}{suffix}")
            return f"{prefix}: [`{disp}`]({gh_url})"

        line = _PREFIXED_SRC_RE.sub(_replace_prefixed, line)

        def _replace_link(match: re.Match[str]) -> str:
            bang, label, target = match.group(1), match.group(2), match.group(3).strip()
            if bang == "!":
                return match.group(0)
            if target.startswith(("http://", "https://")) and "/snapshots/" not in target:
                return match.group(0)
            if target.startswith("#"):
                return match.group(0)
            if (
                target.endswith(".md") or ".md#" in target
            ) and not target.startswith(("file://", "/snapshots/")) and not _LINE_SUFFIX_RE.search(target):
                if target.startswith(("./", "../")):
                    return match.group(0)

            probe = target if (target and not target.startswith("()")) else label
            probe_base, probe_anchor = _extract_anchor(probe)
            if "/" not in probe_base and probe_base in by_basename:
                probe = f"{by_basename[probe_base]}{probe_anchor}"

            if target.startswith(("file://", "/snapshots/")) or (not target and _looks_like_source_path(probe)):
                _, gh_url = resolve_source_url(scope, probe)
                return f"[{label}]({gh_url})"
            if target and _looks_like_source_path(probe) and not target.startswith(("./", "../")):
                _, gh_url = resolve_source_url(scope, probe)
                return f"[{label}]({gh_url})"
            return match.group(0)

        rewritten = _MD_LINK_RE.sub(_replace_link, line)
        rewritten = _STRAY_PARENS_RE.sub(r"\1", rewritten)
        rewritten = re.sub(r"/snapshots/(?:tlmc-)?[a-z0-9-]+/", "", rewritten)
        out_lines.append(rewritten)

    return "\n".join(out_lines) + ("\n" if markdown_text.endswith("\n") else "")


def _quote_mermaid_node_shapes(line: str) -> str:
    stripped = line.strip()
    m_seq_note = re.match(
        r"^(\s*)Note\s+(?:right|left|over)\s+(?:of\s+)?([A-Za-z0-9_.-]+)\s*:\s*(.+)$",
        line,
        flags=re.IGNORECASE,
    )
    if m_seq_note:
        indent, target_id, note_txt = m_seq_note.groups()
        safe_note = note_txt.strip().replace('"', "'")
        return f'{indent}{target_id} -.-> {target_id}_note["{safe_note}"]'
    if not stripped or stripped.startswith(("%%", "subgraph ", "end", "classDef ", "class ", "style ", "linkStyle ", "direction ", "participant ", "actor ", "loop ", "alt ", "else", "opt ", "par ", "rect ")):
        return line

    # Normalize HTML line breaks and invalid sequenceDiagram arrows inside flowcharts
    line = re.sub(r"<br\s*/?>", "<br/>", line, flags=re.IGNORECASE)
    line = re.sub(r"-->>\|([^|]+)\|", r"-.->|\1|", line)
    m_colon_edge = re.match(r"^(\s*[A-Za-z0-9_.-]+\s*)-->>\s*([A-Za-z0-9_.-]+)\s*:\s*(.+)$", line)
    if m_colon_edge:
        lbl = m_colon_edge.group(3).strip().replace('"', "'")
        line = f'{m_colon_edge.group(1)}-. "{lbl}" .-> {m_colon_edge.group(2)}'
    else:
        line = line.replace("-->>", "-.->")

    # Match node definitions like ID([label]), ID[[label]], ID[(label)], ID((label)), ID[label], ID{label}, ID(label)
    shape_patterns: list[tuple[re.Pattern[str], str, str]] = [
        (re.compile(r"\b([A-Za-z0-9_.-]+)\(\[([^\]\n]+)\]\)" ), "([", "])"),
        (re.compile(r"\b([A-Za-z0-9_.-]+)\[\[([^\]\n]+)\]\]"), "[[", "]]"),
        (re.compile(r"\b([A-Za-z0-9_.-]+)\[\(([^\)\n]+)\)\]"), "[(", ")]"),
        (re.compile(r"\b([A-Za-z0-9_.-]+)\(\(([^\)\n]+)\)\)"), "((", "))"),
        (re.compile(r"\b([A-Za-z0-9_.-]+)\[([^\]\[\n]+)\]"), "[", "]"),
        (re.compile(r"\b([A-Za-z0-9_.-]+)\{([^\}\{\n]+)\}"), "{", "}"),
        (re.compile(r"\b([A-Za-z0-9_.-]+)\(([^\)\(\n]+)\)"), "(", ")"),
    ]

    for pattern, open_tok, close_tok in shape_patterns:
        def _repl(m: re.Match[str], o: str = open_tok, c: str = close_tok) -> str:
            node_id = m.group(1)
            if node_id in {"subgraph", "flowchart", "graph", "sequenceDiagram", "stateDiagram", "classDiagram", "erDiagram"}:
                return m.group(0)
            inner = m.group(2).strip()
            if (inner.startswith('"') and inner.endswith('"')) or (inner.startswith("`") and inner.endswith("`")):
                return m.group(0)
            if o in {"[", "{", "("} and inner.startswith(("(", "[", "{", "/")):
                return m.group(0)
            if any(ch in _SPECIAL_MERMAID_CHARS for ch in inner) or "<br/>" in inner:
                safe_inner = inner.replace('"', "'").replace("`", "'")
                return f'{node_id}{o}"{safe_inner}"{c}'
            return m.group(0)

        line = pattern.sub(_repl, line)

    return line


_BARE_MERMAID_HEADER_RE = re.compile(
    r"^(?:(?:flowchart|graph)\s+(?:TD|TB|BT|RL|LR)|sequenceDiagram|stateDiagram(?:-v2)?|classDiagram|erDiagram)\s*;?\s*$"
)
_MERMAID_CONTINUATION_RE = re.compile(
    r"^(?:%%|subgraph\b|end\b|direction\b|classDef\b|class\b|style\b|linkStyle\b|"
    r"autonumber\b|participant\b|actor\b|Note\b|note\b|loop\b|alt\b|else\b|opt\b|par\b|and\b|critical\b|break\b|rect\b|activate\b|deactivate\b|"
    r"state\b|namespace\b|"
    r"[A-Za-z0-9_.\"-]+\s*(?:-->|---|-\.-|==>|-->>|->>|--x|->x|--\)|-\)|<-->|\|\|--|\}o--|\}\|--)!?"
    r"|[A-Za-z0-9_.-]+(?:\[|\(|\{)|\s{2,}\S)"
)


def _auto_fence_bare_mermaid(markdown_text: str) -> str:
    """Wrap bare unfenced Mermaid diagrams emitted by LLMs in ```mermaid ... ``` fences."""
    lines = markdown_text.splitlines()
    out: list[str] = []
    in_fence = False
    fence_marker = ""
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]
        stripped = line.strip()
        fmatch = re.match(r"^(`{3,}|~{3,})", line.lstrip())
        if fmatch:
            ticks = fmatch.group(1)[0] * len(fmatch.group(1))
            if not in_fence:
                in_fence = True
                fence_marker = ticks
            elif line.lstrip().startswith(fence_marker):
                in_fence = False
                fence_marker = ""
            out.append(line)
            i += 1
            continue

        if not in_fence and _BARE_MERMAID_HEADER_RE.match(stripped):
            block: list[str] = [stripped]
            j = i + 1
            while j < n:
                cand = lines[j]
                cstrip = cand.strip()
                if not cstrip:
                    # Look ahead past blank lines inside a diagram (e.g. sequenceDiagram sections)
                    k = j + 1
                    while k < n and not lines[k].strip():
                        k += 1
                    if k < n and _MERMAID_CONTINUATION_RE.match(lines[k]):
                        block.append("")
                        j += 1
                        continue
                    break
                if (
                    cstrip.startswith(("Sources:", "Source:", "#", "```", "~~~", "<details", "</details", "| "))
                    and not cand.startswith("  ")
                ):
                    break
                if _MERMAID_CONTINUATION_RE.match(cand) or _MERMAID_CONTINUATION_RE.match(cstrip):
                    block.append(cand)
                    j += 1
                    continue
                break

            if len(block) >= 2:
                out.append("```mermaid")
                out.extend(block)
                out.append("```")
                i = j
                continue

        out.append(line)
        i += 1

    return "\n".join(out) + ("\n" if markdown_text.endswith("\n") else "")


_SEQ_MSG_RE = re.compile(
    r"^(\s*)([A-Za-z0-9_.\"-]+)\s*(--?>?>|--?[x)])([+-]?)([A-Za-z0-9_.\"-]+)\s*:(.*)$"
)


def _sanitize_sequence_diagram(block_lines: list[str]) -> list[str]:
    """Prevent `Trying to inactivate an inactive participant` errors in sequenceDiagram blocks."""
    active_counts: dict[str, int] = {}
    cleaned: list[str] = []

    for raw in block_lines:
        line = re.sub(r"<br\s*/?>", "<br/>", raw, flags=re.IGNORECASE)
        s = line.strip()
        if s.startswith("</") and s.endswith(">"):
            continue
        m_act = re.match(r"^\s*activate\s+([A-Za-z0-9_.\"-]+)\s*$", line)
        if m_act:
            p = m_act.group(1)
            active_counts[p] = active_counts.get(p, 0) + 1
            cleaned.append(line)
            continue
        m_deact = re.match(r"^\s*deactivate\s+([A-Za-z0-9_.\"-]+)\s*$", line)
        if m_deact:
            p = m_deact.group(1)
            if active_counts.get(p, 0) > 0:
                active_counts[p] -= 1
                cleaned.append(line)
            continue

        m_msg = _SEQ_MSG_RE.match(line)
        if m_msg:
            indent, src, arrow, mod, dst, rest = m_msg.groups()
            if mod == "+":
                active_counts[dst] = active_counts.get(dst, 0) + 1
                cleaned.append(f"{indent}{src}{arrow}+{dst}:{rest}")
            elif mod == "-":
                if active_counts.get(src, 0) > 0:
                    active_counts[src] -= 1
                    cleaned.append(f"{indent}{src}{arrow}-{dst}:{rest}")
                else:
                    # Unmatched deactivation on sender (LLM often meant target or already closed)
                    cleaned.append(f"{indent}{src}{arrow}{dst}:{rest}")
                    if active_counts.get(dst, 0) > 0:
                        active_counts[dst] -= 1
                        cleaned.append(f"{indent}deactivate {dst}")
            else:
                cleaned.append(line)
            continue

        cleaned.append(line)

    return cleaned


def sanitize_mermaid_blocks(markdown_text: str) -> str:
    """Auto-fence bare Mermaid diagrams, normalize `<br/>`, and fix flowchart/sequence syntax."""
    markdown_text = re.sub(r"</?instruction>", "", markdown_text, flags=re.IGNORECASE)
    markdown_text = _auto_fence_bare_mermaid(markdown_text)
    lines = markdown_text.splitlines()
    out: list[str] = []
    in_mermaid = False
    mermaid_buf: list[str] = []

    for line in lines:
        stripped = line.strip()
        if not in_mermaid and re.match(r"^```mermaid\s*$", stripped):
            in_mermaid = True
            mermaid_buf = []
            continue
        if in_mermaid and stripped == "```":
            in_mermaid = False
            diagram_kind = ""
            for bline in mermaid_buf:
                bs = bline.strip()
                if bs and not bs.startswith("%%"):
                    diagram_kind = bs.split()[0]
                    break
            out.append("```mermaid")
            if diagram_kind in {"flowchart", "graph"}:
                for bline in mermaid_buf:
                    if bline.strip().startswith("</") and bline.strip().endswith(">"):
                        continue
                    out.append(_quote_mermaid_node_shapes(bline))
            elif diagram_kind == "sequenceDiagram":
                out.extend(_sanitize_sequence_diagram(mermaid_buf))
            else:
                for bline in mermaid_buf:
                    out.append(re.sub(r"<br\s*/?>", "<br/>", bline, flags=re.IGNORECASE))
            out.append("```")
            mermaid_buf = []
            continue

        if in_mermaid:
            mermaid_buf.append(line)
        else:
            out.append(line)

    return "\n".join(out) + ("\n" if markdown_text.endswith("\n") else "")


def _ordered_page_ids(wiki_structure: dict[str, Any], generated_pages: dict[str, Any]) -> tuple[list[str], list[tuple[str, list[str]]]]:
    """Return `(ordered_page_ids, [(section_title, [page_ids...])])` preserving all pages."""
    sections_by_id = {s["id"]: s for s in (wiki_structure.get("sections") or []) if isinstance(s, dict) and "id" in s}
    root_ids = wiki_structure.get("rootSections") or [s["id"] for s in (wiki_structure.get("sections") or []) if isinstance(s, dict) and "id" in s]

    seen_pages: set[str] = set()
    visited_sections: set[str] = set()
    grouped: list[tuple[str, list[str]]] = []

    def _walk_section(sec_id: str) -> list[str]:
        if sec_id in visited_sections or sec_id not in sections_by_id:
            return []
        visited_sections.add(sec_id)
        sec = sections_by_id[sec_id]
        collected: list[str] = []
        for pid in sec.get("pages") or []:
            if pid in generated_pages and pid not in seen_pages:
                seen_pages.add(pid)
                collected.append(pid)
        for sub_id in sec.get("subsections") or []:
            collected.extend(_walk_section(sub_id))
        return collected

    for rid in root_ids:
        if rid in sections_by_id and rid not in visited_sections:
            sec_title = str(sections_by_id[rid].get("title") or "Overview").strip()
            pids = _walk_section(rid)
            if pids:
                grouped.append((sec_title, pids))

    # Append any remaining pages not referenced by rootSections
    leftover: list[str] = []
    for p in wiki_structure.get("pages") or []:
        pid = p.get("id") if isinstance(p, dict) else None
        if pid and pid in generated_pages and pid not in seen_pages:
            seen_pages.add(pid)
            leftover.append(pid)
    for pid in generated_pages:
        if pid not in seen_pages:
            seen_pages.add(pid)
            leftover.append(pid)
    if leftover:
        grouped.append(("Additional Chapters", leftover))

    flat = [pid for _, pids in grouped for pid in pids]
    return flat, grouped


def _strip_leading_duplicate_h1(body: str, title: str) -> str:
    lines = body.lstrip().splitlines()
    if lines and lines[0].startswith("# "):
        h1_text = lines[0][2:].strip().strip("*`")
        if h1_text.lower() == title.strip().lower() or len(lines) > 1:
            return "\n".join(lines[1:]).lstrip()
    return body.strip()


def _strip_adjacent_orphan_fences(markdown_text: str) -> str:
    """Remove stray duplicate bare ``` lines emitted right after closing a code block."""
    lines = markdown_text.splitlines()
    out: list[str] = []
    in_fence = False
    fence_marker = ""

    for idx, line in enumerate(lines):
        stripped = line.strip()
        fmatch = re.match(r"^(`{3,}|~{3,})(.*)$", stripped)
        if fmatch:
            ticks = fmatch.group(1)[0] * len(fmatch.group(1))
            lang = fmatch.group(2).strip()
            if not in_fence:
                # If a bare ``` appears immediately after we just closed a fence (or has no matching closer at EOF), drop it
                if not lang:
                    prev_non_empty = next((p.strip() for p in reversed(out) if p.strip()), "")
                    remaining_fences = sum(
                        1 for rem in lines[idx + 1 :] if re.match(r"^(`{3,}|~{3,})", rem.strip())
                    )
                    if prev_non_empty in ("```", "~~~") or remaining_fences == 0:
                        continue
                in_fence = True
                fence_marker = ticks
            elif stripped.startswith(fence_marker) and not lang:
                in_fence = False
                fence_marker = ""
        out.append(line)

    if in_fence:
        out.append(fence_marker)
    return "\n".join(out) + ("\n" if markdown_text.endswith("\n") else "")


def materialize_scope_wiki(
    wiki_root: Path,
    scope: str,
    locale: str,
    cache_data: dict[str, Any],
) -> list[dict[str, Any]]:
    """Materialize one `(scope, locale)` DeepWiki `WikiCacheData` dict into Markdown chapters."""
    if scope not in SCOPES:
        raise ValueError(f"Unsupported scope: {scope}")
    if locale not in ("en", "zh"):
        raise ValueError(f"Unsupported locale: {locale}")

    wiki_structure = cache_data.get("wiki_structure") or {}
    generated_pages: dict[str, dict[str, Any]] = dict(cache_data.get("generated_pages") or {})
    if not generated_pages and wiki_structure.get("pages"):
        generated_pages = {p["id"]: p for p in wiki_structure["pages"] if isinstance(p, dict) and p.get("content")}

    if not generated_pages:
        raise ValueError(f"No generated_pages found for scope={scope} locale={locale}")

    base_dir = (wiki_root / scope) if locale == "en" else (wiki_root / "zh" / scope)
    base_dir.mkdir(parents=True, exist_ok=True)
    # Remove stale chapter files before writing fresh ones
    for old_md in base_dir.glob("*.md"):
        old_md.unlink()

    ordered_ids, grouped = _ordered_page_ids(wiki_structure, generated_pages)
    slug_by_id: dict[str, str] = {}
    for idx, pid in enumerate(ordered_ids, start=1):
        page_title = str(generated_pages[pid].get("title") or pid).strip()
        slug_by_id[pid] = slugify_page_id(pid, page_title, idx)

    url_prefix = f"/{scope}" if locale == "en" else f"/zh/{scope}"
    meta = SCOPE_META[locale][scope]
    src_summary_label = "Relevant Source Files" if locale == "en" else "关联源码文件"
    related_heading = "Related Chapters" if locale == "en" else "相关章节"

    for pid in ordered_ids:
        page = generated_pages[pid]
        title = str(page.get("title") or pid).strip()
        safe_yaml_title = title.replace("\\", "\\\\").replace('"', '\\"')
        slug = slug_by_id[pid]

        file_paths = [str(fp).strip() for fp in (page.get("filePaths") or []) if str(fp).strip()]
        raw_content = _DETAILS_BLOCK_RE.sub("", str(page.get("content") or "")).strip()
        body = _strip_leading_duplicate_h1(raw_content, title)
        body = _strip_adjacent_orphan_fences(body)
        body = rewrite_source_citations(body, scope, file_paths=file_paths)
        body = sanitize_mermaid_blocks(body)

        parts: list[str] = [
            "---",
            f'title: "{safe_yaml_title}"',
            "outline: deep",
            "---",
            "",
            f"# {title}",
            "",
        ]
        if file_paths:
            parts.extend(
                [
                    "<details>",
                    f"<summary>{src_summary_label}</summary>",
                    "",
                ]
            )
            seen_urls: set[str] = set()
            for fp in file_paths:
                disp, gh_url = resolve_source_url(scope, fp)
                if gh_url not in seen_urls:
                    seen_urls.add(gh_url)
                    parts.append(f"- [`{disp}`]({gh_url})")
            parts.extend(["", "</details>", ""])

        parts.append(body.rstrip())

        related_ids = [rid for rid in (page.get("relatedPages") or []) if rid in slug_by_id and rid != pid]
        if related_ids:
            parts.extend(["", "---", "", f"## {related_heading}", ""])
            for rid in related_ids:
                rtitle = str(generated_pages[rid].get("title") or rid).strip()
                parts.append(f"- [{rtitle}](./{slug_by_id[rid]}.md)")

        parts.append("")
        (base_dir / f"{slug}.md").write_text("\n".join(parts), encoding="utf-8")

    # Write scope index.md
    desc = str(wiki_structure.get("description") or meta["tagline"]).strip()
    desc = rewrite_source_citations(desc, scope)
    toc_heading = "Chapters & Architecture Map" if locale == "en" else "章节目录与架构导览"
    overview_label = "Overview" if locale == "en" else "板块概览"

    index_lines: list[str] = [
        "---",
        f'title: "{meta["title"]}"',
        "outline: deep",
        "---",
        "",
        f"# {meta['title']}",
        "",
        f"> {meta['tagline']}",
        "",
        desc,
        "",
        f"## {toc_heading}",
        "",
    ]

    sidebar_groups: list[dict[str, Any]] = [
        {
            "text": meta["short"],
            "items": [{"text": overview_label, "link": f"{url_prefix}/"}],
        }
    ]

    for sec_title, pids in grouped:
        display_sec = "补充章节" if locale == "zh" and sec_title == "Additional Chapters" else sec_title
        index_lines.append(f"### {display_sec}")
        index_lines.append("")
        sec_items: list[dict[str, str]] = []
        for pid in pids:
            ptitle = str(generated_pages[pid].get("title") or pid).strip()
            pslug = slug_by_id[pid]
            index_lines.append(f"- [{ptitle}](./{pslug}.md)")
            sec_items.append({"text": ptitle, "link": f"{url_prefix}/{pslug}"})
        index_lines.append("")
        sidebar_groups.append(
            {
                "text": display_sec,
                "collapsed": False,
                "items": sec_items,
            }
        )

    (base_dir / "index.md").write_text("\n".join(index_lines).rstrip() + "\n", encoding="utf-8")
    return sidebar_groups


def write_landing_pages_and_sidebar(
    wiki_root: Path,
    sidebars: dict[str, dict[str, list[dict[str, Any]]]],
) -> None:
    """Write `docs/wiki/index.md`, `docs/wiki/zh/index.md`, and `docs/wiki/.vitepress/sidebar.json`."""
    vp_dir = wiki_root / ".vitepress"
    vp_dir.mkdir(parents=True, exist_ok=True)
    sidebar_map: dict[str, list[dict[str, Any]]] = {}
    for locale, scope_dict in sidebars.items():
        for scope, groups in scope_dict.items():
            key = f"/{scope}/" if locale == "en" else f"/zh/{scope}/"
            sidebar_map[key] = groups
    (vp_dir / "sidebar.json").write_text(
        json.dumps(sidebar_map, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    en_home = """---
layout: home
title: TLMC AutoSolver Architecture Wiki

hero:
  name: "TLMC AutoSolver"
  text: "DeepWiki Architecture & Codebase Guide"
  tagline: "Comprehensive bilingual Wiki for the autonomous Lean 4 / LaTeX proving engine, 4-layer AI routing plane, signed Redis control channel, 77-tool MCP server, Web Dashboard, and Terminal TUI."
  actions:
    - theme: brand
      text: "Explore Full-Stack Architecture →"
      link: /fullstack/
    - theme: alt
      text: "Core Engine (tlmc)"
      link: /core/
    - theme: alt
      text: "简体中文版"
      link: /zh/

features:
  - title: "Full-Stack System View"
    details: "End-to-end architecture across all 4 repositories: PostgreSQL tlmc schema, Redis coordination & HMAC-SHA256 control RPC (tlmc:ctl:*), /api/v1/* facade, and /mcp."
    link: /fullstack/
    linkText: "Open Full-Stack Wiki"
  - title: "Core AutoSolver Engine"
    details: "Per-task worker state machine (prover → deterministic Lean 4 & LaTeX verification → isolated reviewer → submitter/rework), 4-layer AI routing, 6-rate costing, and context archiver."
    link: /core/
    linkText: "Open Core Wiki"
  - title: "Dashboard Server & MCP"
    details: "Django + Uvicorn ASGI backend, scrypt access-key & 30-day sliding Bearer sessions, 70+ signed Redis RPC facade routes, 77-tool Streamable HTTP /mcp server, and redacted audit trail."
    link: /dashboard-server/
    linkText: "Open Dashboard Server Wiki"
  - title: "Dashboard Web Frontend"
    details: "React + TypeScript + Vite web control center with Statistics, AI & Routing workbench, GitHub PAT pool, Task/Artifact PDF inspector, bilingual i18n, and zero-CDN Nginx container."
    link: /dashboard-frontend/
    linkText: "Open Frontend Wiki"
  - title: "Terminal TUI Client"
    details: "Cross-platform Python Rich + Textual client with 100% Web Dashboard parity, smart IP:Port & TOFU TLS pinning, native OS keyring integration, and single-file binaries."
    link: /terminal/
    linkText: "Open Terminal Wiki"
---

## Repository Index

| Scope | Public GitHub Repository | English Wiki | 简体中文 Wiki |
|---|---|---|---|
| **Full-Stack Unified View** | All 4 repositories combined | [Full-Stack Architecture](./fullstack/index.md) | [全栈系统统一架构](./zh/fullstack/index.md) |
| **Core Engine (`tlmc`)** | [`HongLouWang/The-Last-Math-Competition-AutoSolver`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver) | [Core AutoSolver Engine](./core/index.md) | [AutoSolver 核心引擎](./zh/core/index.md) |
| **Dashboard Server** | [`HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server) | [Dashboard Server & MCP](./dashboard-server/index.md) | [Dashboard 服务端与 MCP](./zh/dashboard-server/index.md) |
| **Dashboard Frontend** | [`HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend) | [Dashboard Web Frontend](./dashboard-frontend/index.md) | [Dashboard Web 前端](./zh/dashboard-frontend/index.md) |
| **Terminal TUI** | [`HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal) | [Terminal TUI Client](./terminal/index.md) | [Terminal 终端客户端](./zh/terminal/index.md) |
"""

    zh_home = """---
layout: home
title: TLMC AutoSolver 架构与源码 Wiki

hero:
  name: "TLMC AutoSolver"
  text: "DeepWiki 全栈架构与代码导览"
  tagline: "覆盖 Lean 4 / LaTeX 自动证明与确定性校验引擎、四层统一 AI 路由与 6 费率计费、签名 Redis 控制通道、77 工具 MCP 服务、Web 控制台及跨平台 Terminal TUI 的中英双语技术百科。"
  actions:
    - theme: brand
      text: "浏览全栈统一架构 →"
      link: /zh/fullstack/
    - theme: alt
      text: "核心引擎 (tlmc)"
      link: /zh/core/
    - theme: alt
      text: "English Version"
      link: /

features:
  - title: "全栈系统统一视图"
    details: "跨 4 个公开仓库的端到端拓扑：PostgreSQL tlmc 数据模型、Redis 协调原语与 HMAC-SHA256 签名控制通道（tlmc:ctl:*）、/api/v1/* 门面及 /mcp 集成。"
    link: /zh/fullstack/
    linkText: "进入全栈架构 Wiki"
  - title: "AutoSolver 核心引擎"
    details: "单任务 Worker 状态机（Prover 证明 → Lean 4 / LaTeX 确定性校验 → 独立沙箱审核 → PR 提交与返工）、四层 AI 路由、6 项费率核算与上下文归档检索。"
    link: /zh/core/
    linkText: "进入核心引擎 Wiki"
  - title: "Dashboard 服务端与 MCP"
    details: "Django + Uvicorn ASGI 控制面后端、scrypt 访问密钥与 30 天滑动 Bearer 会话、70+ 签名 Redis RPC 门面路由、77 工具无状态 /mcp 服务及脱敏审计。"
    link: /zh/dashboard-server/
    linkText: "进入服务端 Wiki"
  - title: "Dashboard Web 前端"
    details: "React + TypeScript + Vite 监控与路由治理前端，涵盖统计分析、四层 AI 路由工作台、GitHub PAT 池、PDF 证明预览、中英双语与零 CDN Nginx 容器化。"
    link: /zh/dashboard-frontend/
    linkText: "进入前端 Wiki"
  - title: "Terminal 终端客户端 (TUI)"
    details: "跨平台 Python Rich + Textual 终端客户端，与 Web 前端 100% 功能对齐，内置智能 IP:Port 与 TOFU 证书指纹锁定、系统原生钥匙串存储及三端单文件可执行程序。"
    link: /zh/terminal/
    linkText: "进入终端 TUI Wiki"
---

## 仓库与板块导航索引

| 板块 | 公开 GitHub 仓库 | 简体中文 Wiki | English Wiki |
|---|---|---|---|
| **全栈系统统一视图** | 聚合主仓与 3 个子模块 | [全栈系统统一架构](./fullstack/index.md) | [Full-Stack Architecture](../fullstack/index.md) |
| **核心引擎 (`tlmc`)** | [`HongLouWang/The-Last-Math-Competition-AutoSolver`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver) | [AutoSolver 核心引擎](./core/index.md) | [Core AutoSolver Engine](../core/index.md) |
| **Dashboard 服务端** | [`HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server) | [Dashboard 服务端与 MCP](./dashboard-server/index.md) | [Dashboard Server & MCP](../dashboard-server/index.md) |
| **Dashboard Web 前端** | [`HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Dashboard-Server-Frontend) | [Dashboard Web 前端](./dashboard-frontend/index.md) | [Dashboard Web Frontend](../dashboard-frontend/index.md) |
| **Terminal 终端客户端** | [`HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal`](https://github.com/HongLouWang/The-Last-Math-Competition-AutoSolver-Terminal) | [Terminal 终端客户端](./terminal/index.md) | [Terminal TUI Client](../terminal/index.md) |
"""

    (wiki_root / "zh").mkdir(parents=True, exist_ok=True)
    (wiki_root / "index.md").write_text(en_home, encoding="utf-8")
    (wiki_root / "zh" / "index.md").write_text(zh_home, encoding="utf-8")
