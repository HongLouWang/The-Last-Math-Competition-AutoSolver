"""Deterministic submission checks (spec §6.5). No model quota is used here."""

from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from tlmc.config import Settings
from tlmc.proc import Runner, run_cmd
from tlmc.redis_state import RedisState

FORBIDDEN = ("sorry", "admit", "native_decide", "axiom", "unsafe", "implemented_by", "extern", "opaque")
ALLOWED_AXIOMS = {"propext", "Classical.choice", "Quot.sound"}
TOKEN_RE = re.compile(r"(?<![\w.'])(" + "|".join(FORBIDDEN) + r")(?![\w'])")
AXIOMS_RE = re.compile(r"depends on axioms: \[([^\]]*)\]")
MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_TOTAL_BYTES = 60 * 1024 * 1024


@dataclass
class CheckItem:
    name: str
    ok: bool
    detail: str = ""


@dataclass
class CheckResult:
    items: list[CheckItem] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(i.ok for i in self.items)

    def to_dict(self) -> dict:
        return {"ok": self.ok, "items": [asdict(i) for i in self.items]}

    def feedback(self) -> str:
        failed = [i for i in self.items if not i.ok]
        return "\n\n".join(f"[{i.name}] FAILED\n{i.detail[-4000:]}" for i in failed) or "all checks passed"


def strip_comments(src: str) -> str:
    out, i, depth, n = [], 0, 0, len(src)
    while i < n:
        if src.startswith("/-", i):
            depth += 1
            i += 2
        elif depth and src.startswith("-/", i):
            depth -= 1
            i += 2
        elif depth:
            out.append("\n" if src[i] == "\n" else " ")
            i += 1
        elif src.startswith("--", i):
            j = src.find("\n", i)
            i = n if j == -1 else j
        else:
            out.append(src[i])
            i += 1
    return "".join(out)


def _lean_files(lean_dir: Path) -> list[Path]:
    return sorted(p for p in lean_dir.rglob("*.lean") if ".lake" not in p.relative_to(lean_dir).parts)


def scan_forbidden(lean_dir: Path) -> list[str]:
    hits = []
    for f in _lean_files(lean_dir):
        for lineno, line in enumerate(strip_comments(f.read_text(encoding="utf-8")).splitlines(), 1):
            if line.lstrip().startswith("#print axioms"):
                continue
            for m in TOKEN_RE.finditer(line):
                hits.append(f"{f.relative_to(lean_dir)}:{lineno}: {m.group(1)}")
    return hits


def parse_axioms(output: str) -> set[str] | None:
    if "does not depend on any axioms" in output:
        return set()
    m = AXIOMS_RE.search(output)
    if not m:
        return None
    return {a.strip() for a in m.group(1).split(",") if a.strip()}


def check_layout(sub: Path) -> list[str]:
    problems = []
    for rel in ("report.tex", "report.pdf", "README.md", "lean/lean-toolchain", "lean/Main.lean"):
        if not (sub / rel).exists():
            problems.append(f"{rel} missing")
    if not ((sub / "lean" / "lakefile.toml").exists() or (sub / "lean" / "lakefile.lean").exists()):
        problems.append("lean/lakefile.toml (or lakefile.lean) missing")
    total = 0
    for p in sub.rglob("*"):
        if p.is_file() and ".lake" not in p.relative_to(sub).parts:
            size = p.stat().st_size
            total += size
            if size > MAX_FILE_BYTES:
                problems.append(f"{p.relative_to(sub)} is larger than 20 MB")
    if total > MAX_TOTAL_BYTES:
        problems.append("submission is larger than 60 MB (excluding .lake)")
    return problems


def _tail(r) -> str:
    return (r.stdout + "\n" + r.stderr).strip()[-4000:]


def run_checks(ws: Path, main_theorem: str, settings: Settings, redis_state: RedisState,
               runner: Runner = run_cmd) -> CheckResult:
    sub, lean = ws / "submission", ws / "submission" / "lean"
    res = CheckResult()
    hits = scan_forbidden(lean)
    res.items.append(CheckItem("forbidden_tokens", not hits, "\n".join(hits)))
    with redis_state.lake_slot(settings.lean.build_semaphore):
        b = runner(["lake", "build"], cwd=lean, timeout_s=7200)
        res.items.append(CheckItem("lake_build", b.returncode == 0 and not b.timed_out, _tail(b)))
        if b.returncode == 0:
            probe_dir = ws / ".tlmc"
            probe_dir.mkdir(exist_ok=True)
            probe = probe_dir / "CheckAxioms.lean"
            probe.write_text(f"import Main\n#print axioms {main_theorem}\n", encoding="utf-8")
            a = runner(["lake", "env", "lean", str(probe)], cwd=lean, timeout_s=1800)
            axioms = parse_axioms(a.stdout + a.stderr)
            if axioms is None:
                res.items.append(CheckItem("axioms", False, f"could not read axioms of {main_theorem}:\n{_tail(a)}"))
            else:
                extra = sorted(axioms - ALLOWED_AXIOMS)
                res.items.append(CheckItem("axioms", not extra,
                                           f"disallowed axioms: {extra}" if extra else f"axioms: {sorted(axioms)}"))
        else:
            res.items.append(CheckItem("axioms", False, "skipped because lake build failed"))
    t = runner(["latexmk", "-pdf", "-interaction=nonstopmode", "-halt-on-error", "report.tex"], cwd=sub,
               timeout_s=900)
    res.items.append(CheckItem("latex", t.returncode == 0 and (sub / "report.pdf").exists(), _tail(t)))
    runner(["latexmk", "-c"], cwd=sub, timeout_s=120)
    layout = check_layout(sub)
    res.items.append(CheckItem("layout", not layout, "\n".join(layout)))
    verify = sub / "scripts" / "verify"
    if verify.exists() and os.access(verify, os.X_OK):
        v = runner([str(verify)], cwd=sub, timeout_s=1800)
        res.items.append(CheckItem("scripts", v.returncode == 0, _tail(v)))
    else:
        res.items.append(CheckItem("scripts", True, "no scripts/verify"))
    return res
