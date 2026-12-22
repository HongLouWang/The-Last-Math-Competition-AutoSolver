import tarfile
from datetime import timedelta
from pathlib import Path

import zstandard

from tests.helpers import make_agy_home, make_zcode_home
from tlmc.archiver.sources import copy_agy_conversation, copy_zcode_extras, export_zcode_session, snapshot_workspace
from tlmc.archiver.steps import MAX_CHARS, agy_steps, zcode_steps
from tlmc.db.session import utcnow

KINDS = ["text", "thinking", "tool_call", "tool_result", "text"]


def test_export_and_parse_zcode(tmp_path: Path):
    start = utcnow() - timedelta(minutes=1)
    ws = tmp_path / "ws-task"
    (ws / ".tlmc" / "logs").mkdir(parents=True)
    (ws / ".tlmc" / "logs" / "zcode-prover-x.out").write_text("{}")
    cli = make_zcode_home(tmp_path / "zc", "sess_1", ws, start)
    out = tmp_path / "out"
    parts = export_zcode_session(cli / "db" / "db.sqlite", "sess_1", start, out)
    assert len(parts) == 5  # the part from the earlier round is excluded
    assert len((out / "messages.jsonl").read_text().splitlines()) == 2
    steps = zcode_steps(parts)
    assert [s.kind for s in steps] == KINDS
    assert steps[0].content == "[user] Prove conjecture 1" and steps[2].content.startswith("Bash ")
    copy_zcode_extras(cli, "sess_1", ws, out, start)
    assert (out / "rollout" / "model-io-sess_1.jsonl").exists()
    assert (out / "memory" / f"{ws.name}-0123456789abcdef" / "MEMORY.md").exists()
    assert (out / "agents" / "sess_1" / "agent.json").exists()
    assert (out / "cli-logs" / "zcode-prover-x.out").exists()


def test_copy_and_parse_agy(tmp_path: Path):
    home = make_agy_home(tmp_path / "agy", "conv-1")
    out = tmp_path / "out"
    transcript = copy_agy_conversation(home, "conv-1", out)
    assert transcript is not None and (out / "conversations" / "conv-1.db").exists()
    steps = agy_steps(transcript)
    assert [s.kind for s in steps] == KINDS
    assert steps[2].content.startswith("run_command ") and steps[1].ts is not None
    assert copy_agy_conversation(home, "missing", tmp_path / "o2") is None


def test_steps_are_cleaned_and_truncated():
    parts = [{"time_created": 1, "role": "assistant", "data": {"type": "text", "text": "a\x00" + "b" * 300_000}}]
    (step,) = zcode_steps(parts)
    assert len(step.content) == MAX_CHARS and "\x00" not in step.content


def test_snapshot_skips_lake_and_session_db(tmp_path: Path):
    ws = tmp_path / "ws"
    (ws / "submission" / "lean" / ".lake" / "build").mkdir(parents=True)
    (ws / "submission" / "lean" / ".lake" / "build" / "x.olean").write_text("x")
    (ws / "submission" / "lean" / "Main.lean").write_text("x")
    (ws / ".tlmc").mkdir()
    (ws / ".tlmc" / "zcode-db.sqlite").write_text("db")
    dst = tmp_path / "snap.tar.zst"
    snapshot_workspace(ws, dst)
    with open(dst, "rb") as fh, zstandard.ZstdDecompressor().stream_reader(fh) as zr, \
            tarfile.open(fileobj=zr, mode="r|") as tar:
        names = [m.name for m in tar]
    assert "ws/submission/lean/Main.lean" in names
    assert not any(".lake" in n or "zcode-db" in n for n in names)
