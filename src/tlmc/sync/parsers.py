"""Parsers for the upstream repository layout."""

from __future__ import annotations

import csv
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

ID_RE = re.compile(r"\b(\d{11})\b")
SOLUTION_PATH_RE = re.compile(r"^solutions/(\d{11})/")
BRANCH_RE = re.compile(r"(\d{11})")


@dataclass
class UpstreamInfo:
    status: str
    first_solver: str | None


def parse_metadata(path: Path) -> dict[str, UpstreamInfo]:
    out: dict[str, UpstreamInfo] = {}
    with path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            pid = row["id"].strip()
            if row.get("proven", "").strip().lower() == "true":
                status = "proven"
            elif row.get("disproven", "").strip().lower() == "true":
                status = "disproven"
            else:
                status = "open"
            out[pid] = UpstreamInfo(status, (row.get("first_solver") or "").strip() or None)
    return out


def parse_conjectures(directory: Path) -> dict[str, tuple[str, str]]:
    out: dict[str, tuple[str, str]] = {}
    for f in sorted(directory.glob("*.md")):
        if not re.fullmatch(r"\d{11}", f.stem):
            continue
        md = f.read_text(encoding="utf-8")
        out[f.stem] = (md, hashlib.sha256(md.encode()).hexdigest())
    return out


def _ids_for_pr(pr: dict) -> set[str]:
    ids = {m.group(1) for f in pr.get("files") or [] if (m := SOLUTION_PATH_RE.match(f.get("path", "")))}
    if not ids:
        ids = set(ID_RE.findall(pr.get("title") or ""))
    if not ids:
        ids = set(BRANCH_RE.findall(pr.get("headRefName") or ""))
    return ids


def map_open_prs(prs: list[dict], own_login: str) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for pr in prs:
        author = (pr.get("author") or {}).get("login", "")
        if author.lower() == own_login.lower():
            continue
        for pid in sorted(_ids_for_pr(pr)):
            out.setdefault(pid, []).append({"number": pr["number"], "url": pr.get("url"), "author": author})
    return out
