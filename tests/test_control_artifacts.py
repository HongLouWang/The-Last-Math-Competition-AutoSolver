import base64
import hashlib
import io
import os
import tarfile
import uuid
from types import SimpleNamespace

import pytest
import zstandard
from sqlalchemy import create_engine
from sqlalchemy.schema import CreateIndex, CreateTable

from tlmc.archiver.sources import snapshot_workspace
from tlmc.config import load_settings, repo_root
from tlmc.control import register_all
from tlmc.control.registry import ACTIONS, ControlError
from tlmc.db.models import AgentRun, Artifact, Base, Problem, Task
from tlmc.db.session import session_scope, utcnow
from tlmc.states import LocalStatus, TaskState

_TEST_TABLES = [t for t in Base.metadata.sorted_tables if t.name != "agent_steps"]


@pytest.fixture
def art_ctx(tmp_path, monkeypatch):
    register_all()
    var_dir = tmp_path / "var"
    monkeypatch.setenv("TLMC_VAR_DIR", str(var_dir))
    engine = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})
    with engine.begin() as conn:
        for table in _TEST_TABLES:
            ddl = (
                str(CreateTable(table).compile(engine))
                .replace("::jsonb", "")
                .replace("tlmc.", "")
                .replace("id BIGINT NOT NULL", "id INTEGER NOT NULL")
            )
            conn.exec_driver_sql(ddl)
            for idx in table.indexes:
                idx_ddl = str(CreateIndex(idx).compile(engine)).replace("tlmc.", "")
                conn.exec_driver_sql(idx_ddl)
    settings = load_settings(repo_root() / "config.example.json")
    return SimpleNamespace(engine=engine, settings=settings, settings_fn=lambda: settings, var_dir=var_dir)


def _create_workspace_files(ws):
    (ws / "submission" / "lean" / ".lake").mkdir(parents=True)
    (ws / "problem").mkdir(parents=True)
    (ws / ".tlmc" / "reviews").mkdir(parents=True)
    (ws / ".tlmc" / "logs").mkdir(parents=True)
    (ws / ".zcode").mkdir(parents=True)

    (ws / "result.json").write_text('{"verdict": "proved"}\n', encoding="utf-8")
    (ws / "problem" / "ORIGINAL.md").write_text("# Problem 1\n", encoding="utf-8")
    (ws / ".tlmc" / "reviews" / "round-1.json").write_text('{"verdict": "accept"}\n', encoding="utf-8")
    (ws / ".tlmc" / "logs" / "zcode-1.log").write_text("secret log\n", encoding="utf-8")
    (ws / ".zcode" / "config.json").write_text('{"token": "secret"}\n', encoding="utf-8")
    (ws / "submission" / "lean" / "Main.lean").write_text("theorem t : 1 = 1 := rfl\n", encoding="utf-8")
    (ws / "submission" / "lean" / ".lake" / "cached.olean").write_bytes(b"ignore")
    (ws / "submission" / "report.tex").write_text("\\section{Proof}\n", encoding="utf-8")
    (ws / "submission" / "report.aux").write_text("aux\n", encoding="utf-8")
    (ws / "submission" / "report.log").write_text("log\n", encoding="utf-8")
    (ws / "submission" / "report.fls").write_text("fls\n", encoding="utf-8")
    (ws / "submission" / "report.fdb_latexmk").write_text("fdb\n", encoding="utf-8")
    (ws / "submission" / "report.synctex.gz").write_bytes(b"gz")
    (ws / "submission" / "data.bin").write_bytes(b"\xff\xfe\x00\x01binary")

    pdf_bytes = b"%PDF-1.4\n" + (b"A" * 700_000) + b"\n%%EOF"
    (ws / "submission" / "report.pdf").write_bytes(pdf_bytes)
    return pdf_bytes


def test_workspace_and_archive_artifacts_allowlist_and_pdf_chunks(art_ctx):
    tid = uuid.uuid4()
    ws = art_ctx.var_dir / "runs" / "00000000001" / str(tid)
    pdf_bytes = _create_workspace_files(ws)

    snap = art_ctx.var_dir / "archive" / "00000000001" / str(tid) / "round-1" / "workspace" / "run-1.tar.zst"
    snapshot_workspace(ws, snap)

    # Mutate live workspace after snapshot to verify round-1 snapshot reads historical content
    (ws / "submission" / "lean" / "Main.lean").write_text("theorem t : 2 = 2 := rfl\n", encoding="utf-8")

    unprovable_path = art_ctx.var_dir / "archive" / "00000000001" / str(tid) / "UNPROVABLE.md"
    unprovable_path.write_text("# Unprovable\nProof blocked.\n", encoding="utf-8")

    with session_scope(art_ctx.engine) as s:
        s.add(
            Problem(
                id="00000000001",
                statement_md="s",
                statement_sha256="a" * 64,
                local_status=LocalStatus.unprovable,
                unprovable_report_path=str(unprovable_path),
                last_synced_at=utcnow(),
            )
        )
        s.add(Task(id=tid, problem_id="00000000001", state=TaskState.UNPROVABLE, workspace_path=str(ws)))
        run = AgentRun(
            id=1, task_id=tid, round_n=1, agent="zcode", role="prover", command=[], started_at=utcnow(), archived=True
        )
        s.add(run)
        s.flush()
        s.add(
            Artifact(
                task_id=tid,
                agent_run_id=1,
                kind="workspace_snapshot",
                path=str(snap),
                sha256="0" * 64,
                bytes=snap.stat().st_size,
            )
        )

    assert ACTIONS["artifacts.list"].kind == "read"
    listed = ACTIONS["artifacts.list"].handler(
        art_ctx, ACTIONS["artifacts.list"].model(task_id=str(tid), source="workspace"), "session-1"
    )
    assert listed["task_id"] == str(tid)
    assert listed["source"] == "workspace"
    assert listed["available_sources"] == ["workspace", "round-1"]
    paths = {item["path"] for item in listed["items"]}
    assert {
        "result.json",
        "problem/ORIGINAL.md",
        ".tlmc/reviews/round-1.json",
        "submission/lean/Main.lean",
        "submission/report.tex",
        "submission/report.pdf",
    } <= paths
    assert ".zcode/config.json" not in paths
    assert ".tlmc/logs/zcode-1.log" not in paths
    assert not any(".lake" in p for p in paths)
    for blocked_ext in (".aux", ".log", ".fls", ".fdb_latexmk", ".synctex.gz"):
        assert not any(p.endswith(blocked_ext) for p in paths)

    # Historical snapshot listing & read returns original theorem text
    snap_listed = ACTIONS["artifacts.list"].handler(
        art_ctx, ACTIONS["artifacts.list"].model(task_id=str(tid), source="round-1"), "session-1"
    )
    assert any(item["path"] == "submission/lean/Main.lean" for item in snap_listed["items"])
    assert not any(".zcode" in item["path"] for item in snap_listed["items"])

    old_lean = ACTIONS["artifacts.read_text"].handler(
        art_ctx,
        ACTIONS["artifacts.read_text"].model(task_id=str(tid), source="round-1", path="submission/lean/Main.lean"),
        "session-1",
    )
    assert "1 = 1" in old_lean["content"]
    assert old_lean["truncated"] is False

    new_lean = ACTIONS["artifacts.read_text"].handler(
        art_ctx,
        ACTIONS["artifacts.read_text"].model(task_id=str(tid), source="workspace", path="submission/lean/Main.lean"),
        "session-1",
    )
    assert "2 = 2" in new_lean["content"]

    # Traversal and blocked secret paths rejected with 403
    for bad in (
        "../escape.txt",
        "submission/../../etc/passwd",
        "/etc/passwd",
        "submission\\lean\\Main.lean",
        "submission/lean/Main.lean\x00.txt",
        ".zcode/config.json",
        ".tlmc/logs/zcode-1.log",
        ".tlmc/reviews/round-bad.json",
        "problem/SECRET.md",
        "submission/lean/.lake/cached.olean",
        "submission/report.aux",
        "submission/report.log",
        "submission/report.fls",
        "submission/report.fdb_latexmk",
        "submission/report.synctex.gz",
    ):
        for src in ("workspace", "round-1"):
            with pytest.raises(ControlError) as exc:
                ACTIONS["artifacts.read_text"].handler(
                    art_ctx, ACTIONS["artifacts.read_text"].model(task_id=str(tid), source=src, path=bad), "session-1"
                )
            assert exc.value.status == 403
            assert exc.value.code == "forbidden_path"

    # Binary files rejected with 415
    for bin_path in ("submission/report.pdf", "submission/data.bin"):
        for src in ("workspace", "round-1"):
            with pytest.raises(ControlError) as exc_bin:
                ACTIONS["artifacts.read_text"].handler(
                    art_ctx,
                    ACTIONS["artifacts.read_text"].model(task_id=str(tid), source=src, path=bin_path),
                    "session-1",
                )
            assert exc_bin.value.status == 415
            assert exc_bin.value.code == "binary_file"

    # Multi-chunk PDF assembly matches exact bytes (from both workspace and round-1)
    expected_sha = hashlib.sha256(pdf_bytes).hexdigest()
    for src in ("workspace", "round-1"):
        assembled = bytearray()
        offset = 0
        chunks_seen = 0
        while True:
            chunk = ACTIONS["artifacts.read_pdf_chunk"].handler(
                art_ctx,
                ACTIONS["artifacts.read_pdf_chunk"].model(
                    task_id=str(tid), source=src, offset=offset, chunk_bytes=999_999
                ),
                "session-1",
            )
            assert chunk["path"] == "submission/report.pdf"
            assert chunk["total_bytes"] == len(pdf_bytes)
            assert chunk["sha256"] == expected_sha
            raw_chunk = base64.b64decode(chunk["b64"])
            assert len(raw_chunk) <= 524_288
            assembled.extend(raw_chunk)
            chunks_seen += 1
            if chunk["eof"]:
                assert chunk["next_offset"] is None
                break
            offset = chunk["next_offset"]
        assert chunks_seen >= 2
        assert bytes(assembled) == pdf_bytes

    # Unprovable report endpoint
    rep = ACTIONS["problems.unprovable_report"].handler(
        art_ctx, ACTIONS["problems.unprovable_report"].model(id="00000000001"), "session-1"
    )
    assert rep["problem_id"] == "00000000001"
    assert "Proof blocked." in rep["content"]
    assert rep["truncated"] is False


def test_symlink_escape_tar_symlinks_truncation_and_errors(art_ctx, tmp_path):
    tid = uuid.uuid4()
    ws = art_ctx.var_dir / "runs" / "00000000002" / str(tid)
    (ws / "submission" / "lean").mkdir(parents=True)

    outside_secret = tmp_path / "secret.txt"
    outside_secret.write_text("TOP SECRET\n", encoding="utf-8")
    os.symlink(outside_secret, ws / "submission" / "lean" / "Escape.lean")

    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    (outside_dir / "Leak.lean").write_text("LEAK\n", encoding="utf-8")
    os.symlink(outside_dir, ws / "submission" / "linked_dir")

    # Large text file > MAX_TEXT_BYTES (524_288) with multi-byte UTF-8 boundary
    big_text = "é" * 300_000  # 600_000 UTF-8 bytes
    (ws / "submission" / "big.txt").write_text(big_text, encoding="utf-8")

    # Archive containing a symlink member pointing outside
    snap = art_ctx.var_dir / "archive" / "00000000002" / str(tid) / "round-1" / "workspace" / "run-2.tar.zst"
    snap.parent.mkdir(parents=True)
    with open(snap, "wb") as fh:
        with zstandard.ZstdCompressor().stream_writer(fh, closefd=False) as zw:
            with tarfile.open(fileobj=zw, mode="w|") as tar:
                sym = tarfile.TarInfo(name=f"{tid}/submission/sym.lean")
                sym.type = tarfile.SYMTYPE
                sym.linkname = "/etc/passwd"
                tar.addfile(sym)

                reg_data = b"theorem ok : True := trivial\n"
                reg = tarfile.TarInfo(name=f"{tid}/submission/Good.lean")
                reg.size = len(reg_data)
                tar.addfile(reg, io.BytesIO(reg_data))

    bad_unprovable = tmp_path / "outside_unprovable.md"
    bad_unprovable.write_text("outside\n", encoding="utf-8")
    sym_unprovable = art_ctx.var_dir / "archive" / "00000000002" / str(tid) / "UNPROVABLE.md"
    os.symlink(bad_unprovable, sym_unprovable)

    with session_scope(art_ctx.engine) as s:
        s.add(
            Problem(
                id="00000000002",
                statement_md="s",
                statement_sha256="b" * 64,
                local_status=LocalStatus.unprovable,
                unprovable_report_path=str(sym_unprovable),
                last_synced_at=utcnow(),
            )
        )
        s.add(
            Problem(
                id="00000000003",
                statement_md="s",
                statement_sha256="c" * 64,
                local_status=LocalStatus.available,
                unprovable_report_path=None,
                last_synced_at=utcnow(),
            )
        )
        s.add(Task(id=tid, problem_id="00000000002", state=TaskState.PROVING, workspace_path=str(ws)))
        s.add(AgentRun(id=2, task_id=tid, round_n=1, agent="zcode", role="prover", command=[], started_at=utcnow(), archived=True))
        s.flush()
        s.add(
            Artifact(
                task_id=tid,
                agent_run_id=2,
                kind="workspace_snapshot",
                path=str(snap),
                sha256="0" * 64,
                bytes=snap.stat().st_size,
            )
        )

    # Listing skips symlink files/dirs
    listed = ACTIONS["artifacts.list"].handler(
        art_ctx, ACTIONS["artifacts.list"].model(task_id=str(tid), source="workspace"), "s1"
    )
    listed_paths = {i["path"] for i in listed["items"]}
    assert "submission/lean/Escape.lean" not in listed_paths
    assert "submission/linked_dir/Leak.lean" not in listed_paths
    assert "submission/big.txt" in listed_paths

    # Direct read of symlink rejected with 403
    for link_path in ("submission/lean/Escape.lean", "submission/linked_dir/Leak.lean"):
        with pytest.raises(ControlError) as exc_sym:
            ACTIONS["artifacts.read_text"].handler(
                art_ctx, ACTIONS["artifacts.read_text"].model(task_id=str(tid), source="workspace", path=link_path), "s1"
            )
        assert exc_sym.value.status == 403

    # Text truncation respects MAX_TEXT_BYTES and UTF-8 boundary
    big_res = ACTIONS["artifacts.read_text"].handler(
        art_ctx, ACTIONS["artifacts.read_text"].model(task_id=str(tid), source="workspace", path="submission/big.txt"), "s1"
    )
    assert big_res["truncated"] is True
    assert big_res["size_bytes"] == 600_000
    assert len(big_res["content"].encode("utf-8")) <= 524_288

    # Tar symlink skipped; only regular file visible and readable
    snap_listed = ACTIONS["artifacts.list"].handler(
        art_ctx, ACTIONS["artifacts.list"].model(task_id=str(tid), source="round-1"), "s1"
    )
    assert [i["path"] for i in snap_listed["items"]] == ["submission/Good.lean"]
    with pytest.raises(ControlError) as exc_tar_sym:
        ACTIONS["artifacts.read_text"].handler(
            art_ctx, ACTIONS["artifacts.read_text"].model(task_id=str(tid), source="round-1", path="submission/sym.lean"), "s1"
        )
    assert exc_tar_sym.value.status == 404

    # Missing PDF / missing file / missing task / missing round -> 404
    with pytest.raises(ControlError) as exc_no_pdf:
        ACTIONS["artifacts.read_pdf_chunk"].handler(
            art_ctx, ACTIONS["artifacts.read_pdf_chunk"].model(task_id=str(tid), source="workspace"), "s1"
        )
    assert exc_no_pdf.value.status == 404

    with pytest.raises(ControlError) as exc_no_round:
        ACTIONS["artifacts.list"].handler(
            art_ctx, ACTIONS["artifacts.list"].model(task_id=str(tid), source="round-99"), "s1"
        )
    assert exc_no_round.value.status == 404

    with pytest.raises(ControlError) as exc_no_task:
        ACTIONS["artifacts.list"].handler(
            art_ctx, ACTIONS["artifacts.list"].model(task_id=str(uuid.uuid4()), source="workspace"), "s1"
        )
    assert exc_no_task.value.status == 404

    # Unprovable report symlink escape -> 403; missing report / missing problem -> 404
    with pytest.raises(ControlError) as exc_unp_sym:
        ACTIONS["problems.unprovable_report"].handler(
            art_ctx, ACTIONS["problems.unprovable_report"].model(id="00000000002"), "s1"
        )
    assert exc_unp_sym.value.status == 403

    with pytest.raises(ControlError) as exc_unp_none:
        ACTIONS["problems.unprovable_report"].handler(
            art_ctx, ACTIONS["problems.unprovable_report"].model(id="00000000003"), "s1"
        )
    assert exc_unp_none.value.status == 404

    with pytest.raises(ControlError) as exc_unp_missing:
        ACTIONS["problems.unprovable_report"].handler(
            art_ctx, ACTIONS["problems.unprovable_report"].model(id="99999999999"), "s1"
        )
    assert exc_unp_missing.value.status == 404


def test_canonical_snapshot_fallback_ws_symlink_and_unprovable_truncation(art_ctx, tmp_path):
    tid_canon = uuid.uuid4()
    ws_canon = art_ctx.var_dir / "runs" / "00000000004" / str(tid_canon)
    (ws_canon / "submission").mkdir(parents=True)
    (ws_canon / "submission" / "Proof.lean").write_text("theorem p : True := trivial\n", encoding="utf-8")
    (ws_canon / "UNPROVABLE.md").write_text("# Blocked\n", encoding="utf-8")
    snap_canon = (
        art_ctx.var_dir / "archive" / "00000000004" / str(tid_canon) / "round-2" / "workspace" / "run-10.tar.zst"
    )
    snapshot_workspace(ws_canon, snap_canon)

    tid_bad_ws = uuid.uuid4()
    outside_ws = tmp_path / "outside_ws"
    outside_ws.mkdir()
    (outside_ws / "result.json").write_text("{}", encoding="utf-8")
    bad_ws_link = art_ctx.var_dir / "runs" / "00000000005" / str(tid_bad_ws)
    bad_ws_link.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(outside_ws, bad_ws_link)

    big_unprovable = art_ctx.var_dir / "runs" / "00000000004" / "UNPROVABLE.md"
    big_unprovable.write_text("x" * 600_000, encoding="utf-8")

    with session_scope(art_ctx.engine) as s:
        s.add(
            Problem(
                id="00000000004",
                statement_md="s",
                statement_sha256="d" * 64,
                local_status=LocalStatus.unprovable,
                unprovable_report_path=str(big_unprovable),
                last_synced_at=utcnow(),
            )
        )
        s.add(
            Problem(
                id="00000000005",
                statement_md="s",
                statement_sha256="e" * 64,
                local_status=LocalStatus.available,
                last_synced_at=utcnow(),
            )
        )
        s.add(Task(id=tid_canon, problem_id="00000000004", state=TaskState.PROVING, workspace_path=str(ws_canon)))
        s.add(Task(id=tid_bad_ws, problem_id="00000000005", state=TaskState.ABORTED, workspace_path=str(bad_ws_link)))
        s.add(
            AgentRun(
                id=10,
                task_id=tid_canon,
                round_n=2,
                agent="zcode",
                role="prover",
                command=[],
                started_at=utcnow(),
                archived=True,
            )
        )

    # Canonical snapshot path located even without an Artifact row
    listed = ACTIONS["artifacts.list"].handler(
        art_ctx, ACTIONS["artifacts.list"].model(task_id=str(tid_canon), source="round-2"), "s1"
    )
    assert "round-2" in listed["available_sources"]
    assert {i["path"] for i in listed["items"]} == {"UNPROVABLE.md", "submission/Proof.lean"}

    # Workspace root symlink escape rejected with 403
    with pytest.raises(ControlError) as exc_ws:
        ACTIONS["artifacts.list"].handler(
            art_ctx, ACTIONS["artifacts.list"].model(task_id=str(tid_bad_ws), source="workspace"), "s1"
        )
    assert exc_ws.value.status == 403

    # Unprovable report inside runs_dir is allowed and truncated at MAX_TEXT_BYTES
    rep = ACTIONS["problems.unprovable_report"].handler(
        art_ctx, ACTIONS["problems.unprovable_report"].model(id="00000000004"), "s1"
    )
    assert rep["truncated"] is True
    assert len(rep["content"].encode("utf-8")) == 524_288
