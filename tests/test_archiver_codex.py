import json
from pathlib import Path

from tlmc.archiver.codex import codex_steps, copy_codex_run


def test_codex_steps_extracts_thinking_text_and_tool_calls(tmp_path: Path):
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    events = [
        {"type": "thread.started", "thread_id": "thr_99"},
        {"type": "item.completed", "item": {"type": "reasoning", "text": "Try induction on k"}},
        {"type": "item.completed", "item": {"type": "command_execution", "command": "lake build",
                                            "aggregated_output": "Build completed successfully", "exit_code": 0}},
        {"type": "item.completed", "item": {"type": "agent_message", "text": "Proof verified and written to result.json"}},
    ]
    out_file = log_dir / "codex-prover-20261223T030000.out"
    out_file.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")

    codex_home = tmp_path / ".codex"
    sess_dir = codex_home / "sessions" / "2026" / "12" / "23"
    sess_dir.mkdir(parents=True)
    (sess_dir / "rollout-2026-12-23-thr_99.jsonl").write_text('{"rollout": 1}\n', encoding="utf-8")

    archive_out = tmp_path / "archive_out"
    transcripts = copy_codex_run(codex_home, "thr_99", log_dir, archive_out)
    assert len(transcripts) == 1
    assert (archive_out / "rollout" / "rollout-2026-12-23-thr_99.jsonl").is_file()

    steps = codex_steps(transcripts[0])
    assert [(s.kind, s.content) for s in steps] == [
        ("thinking", "Try induction on k"),
        ("tool_call", "command_execution lake build"),
        ("tool_result", "Build completed successfully"),
        ("text", "Proof verified and written to result.json"),
    ]
