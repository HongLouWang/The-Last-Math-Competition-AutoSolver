"""Safe workspace and .tar.zst archive artifact inspection and chunked PDF streaming."""

from __future__ import annotations

import base64
import hashlib
import os
import re
import tarfile
import uuid
from pathlib import Path
from typing import Any, BinaryIO

import zstandard
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from tlmc.control.registry import ControlError, register
from tlmc.db.models import AgentRun, Artifact, Problem, Task
from tlmc.db.session import session_scope
from tlmc.paths import archive_dir, runs_dir

MAX_TEXT_BYTES = 524_288
MAX_PDF_BYTES = 20 * 1024 * 1024
DEFAULT_CHUNK_BYTES = 524_288
PDF_RELPATH = "submission/report.pdf"

_BLOCKED_TEX_SUFFIXES = (".aux", ".log", ".fls", ".fdb_latexmk", ".synctex.gz")
_ALLOWED_EXACT = frozenset(
    {
        "result.json",
        "UNPROVABLE.md",
        "problem/ORIGINAL.md",
        "problem/HISTORY.md",
        "problem/REWORK.md",
    }
)
_REVIEW_FILE_RE = re.compile(r"^round-\d+\.json$")
_SOURCE_ROUND_RE = re.compile(r"^round-(\d+)$")


class _StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ArtifactsListBody(_StrictBody):
    task_id: str
    source: str = "workspace"


class ArtifactsReadTextBody(_StrictBody):
    task_id: str
    source: str = "workspace"
    path: str = Field(..., min_length=1, max_length=1024)


class ArtifactsReadPdfChunkBody(_StrictBody):
    task_id: str
    source: str = "workspace"
    offset: int = Field(0, ge=0)
    chunk_bytes: int = DEFAULT_CHUNK_BYTES


class ProblemUnprovableReportBody(_StrictBody):
    id: str = Field(..., min_length=1, max_length=11)


def is_allowed_relpath(rel: str) -> bool:
    """Return True iff `rel` is a safe, allow-listed relative artifact path."""
    if not rel or rel.startswith("/") or "\\" in rel or "\x00" in rel:
        return False
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return False
    if ".lake" in parts:
        return False
    if parts[-1].endswith(_BLOCKED_TEX_SUFFIXES):
        return False
    if rel in _ALLOWED_EXACT:
        return True
    if len(parts) == 3 and parts[0] == ".tlmc" and parts[1] == "reviews" and _REVIEW_FILE_RE.fullmatch(parts[2]):
        return True
    return len(parts) >= 2 and parts[0] == "submission"


def _classify_kind(rel: str) -> str:
    lower = rel.lower()
    if lower.endswith(".pdf"):
        return "pdf"
    if lower.endswith(".lean"):
        return "lean"
    if lower.endswith((".tex", ".bib", ".cls", ".sty")):
        return "latex"
    if lower.endswith(".md"):
        return "markdown"
    if lower.endswith(".json"):
        return "json"
    return "text"


def _parse_task_id(raw: str) -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except ValueError as exc:
        raise ControlError(422, "invalid_body", "invalid task UUID") from exc


def _parse_source(source: str) -> int | None:
    if source == "workspace":
        return None
    m = _SOURCE_ROUND_RE.fullmatch(source)
    if m:
        return int(m.group(1))
    raise ControlError(422, "invalid_body", f"invalid artifact source: {source}")


def _validate_no_symlink_inside(base: Path, target: Path) -> Path:
    """Ensure `target` is inside `base` with no symlink components or escapes."""
    if not target.is_absolute() or ".." in target.parts or "\x00" in str(target):
        raise ControlError(403, "forbidden_path", "invalid path")
    base_resolved = base.resolve()
    if target.is_relative_to(base):
        rel = target.relative_to(base)
        cur = base
    elif target.is_relative_to(base_resolved):
        rel = target.relative_to(base_resolved)
        cur = base_resolved
    else:
        raise ControlError(403, "forbidden_path", "path outside allowed root")
    for part in rel.parts:
        if part in ("", ".", ".."):
            raise ControlError(403, "forbidden_path", "invalid path segment")
        cur = cur / part
        if cur.is_symlink():
            raise ControlError(403, "forbidden_path", "symlink not allowed")
    resolved = cur.resolve()
    if not resolved.is_relative_to(base_resolved):
        raise ControlError(403, "forbidden_path", "path escapes allowed root")
    return resolved


def _validated_ws_root(task: Task) -> Path:
    if not task.workspace_path:
        raise ControlError(404, "not_found", f"task {task.id} has no workspace")
    ws_root = _validate_no_symlink_inside(runs_dir(), Path(task.workspace_path))
    if not ws_root.is_dir():
        raise ControlError(404, "not_found", f"workspace for task {task.id} not found")
    return ws_root


def _live_ws_available(task: Task) -> bool:
    if not task.workspace_path:
        return False
    try:
        ws_root = _validate_no_symlink_inside(runs_dir(), Path(task.workspace_path))
    except ControlError:
        return False
    return ws_root.is_dir()


def _find_round_snapshots(s: Any, task: Task, *, strict: bool = False) -> dict[int, Path]:
    runs = list(
        s.scalars(
            select(AgentRun)
            .where(AgentRun.task_id == task.id, AgentRun.role == "prover", AgentRun.round_n.is_not(None))
            .order_by(AgentRun.round_n.asc(), AgentRun.id.desc())
        )
    )
    art_paths: dict[int, str] = {}
    if runs:
        run_ids = [r.id for r in runs]
        for art in s.scalars(
            select(Artifact).where(Artifact.kind == "workspace_snapshot", Artifact.agent_run_id.in_(run_ids))
        ):
            if art.agent_run_id is not None:
                art_paths[art.agent_run_id] = art.path

    arch_base = archive_dir()
    snapshots: dict[int, Path] = {}
    for run in runs:
        rnd = run.round_n
        if rnd is None or rnd in snapshots:
            continue
        candidates: list[Path] = []
        if run.id in art_paths:
            candidates.append(Path(art_paths[run.id]))
        candidates.append(arch_base / task.problem_id / str(task.id) / f"round-{rnd}" / "workspace" / f"run-{run.id}.tar.zst")
        for cand in candidates:
            try:
                resolved = _validate_no_symlink_inside(arch_base, cand)
            except ControlError:
                if strict:
                    raise
                continue
            if resolved.is_file():
                snapshots[rnd] = resolved
                break
    return snapshots


def _available_sources(s: Any, task: Task) -> tuple[list[str], dict[int, Path]]:
    sources: list[str] = []
    if _live_ws_available(task):
        sources.append("workspace")
    snapshots = _find_round_snapshots(s, task)
    for rnd in sorted(snapshots):
        sources.append(f"round-{rnd}")
    return sources, snapshots


def _resolve_live_file(ws_root: Path, rel: str) -> Path:
    cur = ws_root
    for part in rel.split("/"):
        cur = cur / part
        if cur.is_symlink():
            raise ControlError(403, "forbidden_path", "symlink not allowed")
    resolved = cur.resolve()
    if not resolved.is_relative_to(ws_root):
        raise ControlError(403, "forbidden_path", "path escapes workspace root")
    if not resolved.exists() or not resolved.is_file():
        raise ControlError(404, "not_found", f"artifact {rel} not found")
    return resolved


def _list_live_workspace(ws_root: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for root_str, dirnames, filenames in os.walk(ws_root, followlinks=False):
        root_path = Path(root_str)
        rel_dir = root_path.relative_to(ws_root)
        # Prune non-allowlisted top-level trees, .lake, and symlink directories before descending
        kept_dirs: list[str] = []
        for d in sorted(dirnames):
            if d == ".lake" or (root_path / d).is_symlink():
                continue
            if rel_dir == Path("."):
                if d in ("submission", "problem", ".tlmc"):
                    kept_dirs.append(d)
            elif rel_dir == Path(".tlmc"):
                if d == "reviews":
                    kept_dirs.append(d)
            else:
                kept_dirs.append(d)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            fpath = root_path / fname
            if fpath.is_symlink():
                continue
            rel = fname if rel_dir == Path(".") else f"{rel_dir.as_posix()}/{fname}"
            if not is_allowed_relpath(rel):
                continue
            if not fpath.resolve().is_relative_to(ws_root):
                continue
            items.append({"path": rel, "size_bytes": fpath.stat().st_size, "kind": _classify_kind(rel)})
    items.sort(key=lambda x: x["path"])
    return items


def _strip_tar_member_relpath(member_name: str, prefixes: set[str]) -> str | None:
    if "\\" in member_name or "\x00" in member_name:
        return None
    raw_parts = [p for p in member_name.split("/") if p and p != "."]
    if any(p == ".." for p in raw_parts):
        return None
    if raw_parts and raw_parts[0] in prefixes:
        raw_parts = raw_parts[1:]
    if not raw_parts:
        return None
    rel = "/".join(raw_parts)
    return rel if is_allowed_relpath(rel) else None


def _tar_prefixes(task: Task) -> set[str]:
    prefixes = {str(task.id)}
    if task.workspace_path:
        prefixes.add(Path(task.workspace_path).name)
    return prefixes


def _list_archive_snapshot(snap_path: Path, prefixes: set[str]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    with snap_path.open("rb") as fh:
        with zstandard.ZstdDecompressor().stream_reader(fh) as zw:
            with tarfile.open(fileobj=zw, mode="r|") as tar:
                for ti in tar:
                    if not ti.isfile():
                        continue
                    rel = _strip_tar_member_relpath(ti.name, prefixes)
                    if rel is None:
                        continue
                    items.append({"path": rel, "size_bytes": int(ti.size), "kind": _classify_kind(rel)})
    items.sort(key=lambda x: x["path"])
    return items


def _decode_text_bytes(raw: bytes, size_bytes: int) -> tuple[str, bool]:
    truncated = size_bytes > MAX_TEXT_BYTES or len(raw) > MAX_TEXT_BYTES
    sample = raw[:MAX_TEXT_BYTES]
    if b"\x00" in sample:
        raise ControlError(415, "binary_file", "binary file cannot be read as text")
    if truncated:
        for trim in range(4):
            chunk = sample[:-trim] if trim else sample
            try:
                return chunk.decode("utf-8"), True
            except UnicodeDecodeError as exc:
                if trim == 3:
                    raise ControlError(415, "binary_file", "file is not valid UTF-8 text") from exc
    try:
        return sample.decode("utf-8"), False
    except UnicodeDecodeError as exc:
        raise ControlError(415, "binary_file", "file is not valid UTF-8 text") from exc


def _read_bounded(stream: BinaryIO, limit: int) -> bytes:
    buf = bytearray()
    while len(buf) < limit:
        chunk = stream.read(min(65536, limit - len(buf)))
        if not chunk:
            break
        buf.extend(chunk)
    return bytes(buf)


def _read_pdf_chunk_from_stream(stream: BinaryIO, total_bytes: int, offset: int, chunk_bytes: int) -> dict[str, Any]:
    if total_bytes > MAX_PDF_BYTES:
        raise ControlError(413, "file_too_large", f"PDF exceeds {MAX_PDF_BYTES} bytes")
    if offset > total_bytes:
        raise ControlError(416, "range_not_satisfiable", "offset beyond end of PDF")

    h = hashlib.sha256()
    buf = bytearray()
    pos = 0
    end_target = offset + chunk_bytes
    while True:
        block = stream.read(65536)
        if not block:
            break
        h.update(block)
        b_start = pos
        b_end = pos + len(block)
        if b_end > offset and b_start < end_target:
            s_off = max(0, offset - b_start)
            e_off = min(len(block), end_target - b_start)
            buf.extend(block[s_off:e_off])
        pos = b_end
        if pos > MAX_PDF_BYTES:
            raise ControlError(413, "file_too_large", f"PDF exceeds {MAX_PDF_BYTES} bytes")

    end_pos = offset + len(buf)
    eof = end_pos >= pos
    return {
        "total_bytes": pos,
        "sha256": h.hexdigest(),
        "offset": offset,
        "next_offset": None if eof else end_pos,
        "eof": eof,
        "b64": base64.b64encode(bytes(buf)).decode("ascii"),
    }


def _load_task_and_sources(ctx: Any, task_id_raw: str) -> tuple[Task, list[str], dict[int, Path]]:
    tid = _parse_task_id(task_id_raw)
    with session_scope(ctx.engine) as s:
        task = s.get(Task, tid)
        if task is None:
            raise ControlError(404, "not_found", f"task {task_id_raw} not found")
        sources, snapshots = _available_sources(s, task)
        s.expunge(task)
    return task, sources, snapshots


def _open_snapshot_member_read_text(snap_path: Path, prefixes: set[str], target_rel: str) -> tuple[int, str, bool]:
    with snap_path.open("rb") as fh:
        with zstandard.ZstdDecompressor().stream_reader(fh) as zw:
            with tarfile.open(fileobj=zw, mode="r|") as tar:
                for ti in tar:
                    if not ti.isfile():
                        continue
                    rel = _strip_tar_member_relpath(ti.name, prefixes)
                    if rel != target_rel:
                        continue
                    if rel == PDF_RELPATH or rel.lower().endswith(".pdf"):
                        raise ControlError(415, "binary_file", "PDF file must be read via PDF endpoint")
                    extracted = tar.extractfile(ti)
                    if extracted is None:
                        raise ControlError(404, "not_found", f"artifact {target_rel} not found")
                    raw = _read_bounded(extracted, MAX_TEXT_BYTES + 1)
                    size_bytes = int(ti.size)
                    content, truncated = _decode_text_bytes(raw, size_bytes)
                    return size_bytes, content, truncated
    raise ControlError(404, "not_found", f"artifact {target_rel} not found")


def _open_snapshot_pdf_chunk(
    snap_path: Path, prefixes: set[str], offset: int, chunk_bytes: int
) -> dict[str, Any]:
    with snap_path.open("rb") as fh:
        with zstandard.ZstdDecompressor().stream_reader(fh) as zw:
            with tarfile.open(fileobj=zw, mode="r|") as tar:
                for ti in tar:
                    if not ti.isfile():
                        continue
                    rel = _strip_tar_member_relpath(ti.name, prefixes)
                    if rel != PDF_RELPATH:
                        continue
                    extracted = tar.extractfile(ti)
                    if extracted is None:
                        raise ControlError(404, "not_found", f"artifact {PDF_RELPATH} not found")
                    return _read_pdf_chunk_from_stream(extracted, int(ti.size), offset, chunk_bytes)
    raise ControlError(404, "not_found", f"artifact {PDF_RELPATH} not found")


@register("artifacts.list", "read", ArtifactsListBody)
def handle_artifacts_list(ctx: Any, body: ArtifactsListBody, _actor: str) -> dict[str, Any]:
    round_n = _parse_source(body.source)
    task, sources, snapshots = _load_task_and_sources(ctx, body.task_id)
    if round_n is None:
        ws_root = _validated_ws_root(task)
        items = _list_live_workspace(ws_root)
    else:
        snap_path = snapshots.get(round_n)
        if snap_path is None:
            raise ControlError(404, "not_found", f"snapshot {body.source} not found for task {task.id}")
        items = _list_archive_snapshot(snap_path, _tar_prefixes(task))
    return {
        "task_id": str(task.id),
        "source": body.source,
        "available_sources": sources,
        "items": items,
    }


@register("artifacts.read_text", "read", ArtifactsReadTextBody)
def handle_artifacts_read_text(ctx: Any, body: ArtifactsReadTextBody, _actor: str) -> dict[str, Any]:
    round_n = _parse_source(body.source)
    if not is_allowed_relpath(body.path):
        raise ControlError(403, "forbidden_path", f"path {body.path!r} is not allow-listed")
    task, _sources, snapshots = _load_task_and_sources(ctx, body.task_id)
    if round_n is None:
        ws_root = _validated_ws_root(task)
        fpath = _resolve_live_file(ws_root, body.path)
        if body.path == PDF_RELPATH or body.path.lower().endswith(".pdf"):
            raise ControlError(415, "binary_file", "PDF file must be read via PDF endpoint")
        size_bytes = fpath.stat().st_size
        with fpath.open("rb") as fh:
            raw = _read_bounded(fh, MAX_TEXT_BYTES + 1)
        content, truncated = _decode_text_bytes(raw, size_bytes)
    else:
        snap_path = snapshots.get(round_n)
        if snap_path is None:
            raise ControlError(404, "not_found", f"snapshot {body.source} not found for task {task.id}")
        size_bytes, content, truncated = _open_snapshot_member_read_text(snap_path, _tar_prefixes(task), body.path)

    return {
        "task_id": str(task.id),
        "source": body.source,
        "path": body.path,
        "size_bytes": size_bytes,
        "truncated": truncated,
        "content": content,
    }


@register("artifacts.read_pdf_chunk", "read", ArtifactsReadPdfChunkBody)
def handle_artifacts_read_pdf_chunk(ctx: Any, body: ArtifactsReadPdfChunkBody, _actor: str) -> dict[str, Any]:
    round_n = _parse_source(body.source)
    chunk_bytes = max(1, min(body.chunk_bytes, DEFAULT_CHUNK_BYTES))
    task, _sources, snapshots = _load_task_and_sources(ctx, body.task_id)
    if round_n is None:
        ws_root = _validated_ws_root(task)
        fpath = _resolve_live_file(ws_root, PDF_RELPATH)
        total_bytes = fpath.stat().st_size
        with fpath.open("rb") as fh:
            chunk = _read_pdf_chunk_from_stream(fh, total_bytes, body.offset, chunk_bytes)
    else:
        snap_path = snapshots.get(round_n)
        if snap_path is None:
            raise ControlError(404, "not_found", f"snapshot {body.source} not found for task {task.id}")
        chunk = _open_snapshot_pdf_chunk(snap_path, _tar_prefixes(task), body.offset, chunk_bytes)

    return {
        "task_id": str(task.id),
        "source": body.source,
        "path": PDF_RELPATH,
        **chunk,
    }


def _resolve_unprovable_report(raw_path: str) -> Path:
    cand = Path(raw_path)
    if not cand.is_absolute() or ".." in cand.parts or "\x00" in raw_path:
        raise ControlError(403, "forbidden_path", "invalid unprovable report path")
    for base in (archive_dir(), runs_dir()):
        base_resolved = base.resolve()
        if cand.is_relative_to(base) or cand.is_relative_to(base_resolved):
            return _validate_no_symlink_inside(base, cand)
    raise ControlError(403, "forbidden_path", "unprovable report path outside allowed roots")


@register("problems.unprovable_report", "read", ProblemUnprovableReportBody)
def handle_problems_unprovable_report(ctx: Any, body: ProblemUnprovableReportBody, _actor: str) -> dict[str, Any]:
    with session_scope(ctx.engine) as s:
        p = s.get(Problem, body.id)
        if p is None:
            raise ControlError(404, "not_found", f"problem {body.id} not found")
        report_path = p.unprovable_report_path
    if not report_path:
        raise ControlError(404, "not_found", f"no unprovable report for problem {body.id}")

    resolved = _resolve_unprovable_report(report_path)
    if not resolved.exists() or not resolved.is_file():
        raise ControlError(404, "not_found", f"unprovable report file for problem {body.id} not found")

    size_bytes = resolved.stat().st_size
    with resolved.open("rb") as fh:
        raw = _read_bounded(fh, MAX_TEXT_BYTES + 1)
    content, truncated = _decode_text_bytes(raw, size_bytes)
    return {
        "problem_id": body.id,
        "path": report_path,
        "content": content,
        "truncated": truncated,
    }
