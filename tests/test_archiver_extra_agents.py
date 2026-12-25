import json
from pathlib import Path

from tlmc.archiver.extra_agents import (
    claudecode_steps,
    copy_claudecode_run,
    copy_mcode_run,
    copy_opencode_run,
    mcode_steps,
    opencode_steps,
)


def test_opencode_archiver_extracts_steps_and_logs(tmp_path: Path):
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    events = [
        {"type": "step_start", "sessionID": "ses_1"},
        {"type": "reasoning", "part": {"type": "reasoning", "text": "Consider lemma A"}},
        {"type": "tool_use", "part": {"type": "tool", "tool": "bash", "state": {"input": {"cmd": "lake build"}, "output": "ok"}}},
        {"type": "text", "part": {"type": "text", "text": "Done"}},
    ]
    out_file = log_dir / "opencode-prover-20261225T100000.out"
    out_file.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")

    arch_out = tmp_path / "arch_oc"
    transcripts, db_parts = copy_opencode_run(tmp_path / "oc_data", "ses_1", log_dir, arch_out)
    assert len(transcripts) == 1 and db_parts == []
    steps = opencode_steps(transcripts[0])
    assert [(s.kind, s.content) for s in steps] == [
        ("thinking", "Consider lemma A"),
        ("tool_call", 'bash {"cmd": "lake build"}'),
        ("tool_result", "ok"),
        ("text", "Done"),
    ]


def test_mcode_archiver_extracts_steps_and_sessions(tmp_path: Path):
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    events = [
        {"type": "reasoning", "text": "Check bounds"},
        {"type": "command_execution", "command": "lake build", "aggregated_output": "built"},
        {"type": "agent_message", "text": "Finished"},
    ]
    out_file = log_dir / "mcode-reviewer-20261225T100000.out"
    out_file.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")

    m_home = tmp_path / ".minimax"
    (m_home / "sessions").mkdir(parents=True)
    (m_home / "sessions" / "sess-mc_1.jsonl").write_text("{}\n", encoding="utf-8")

    arch_out = tmp_path / "arch_mc"
    transcripts = copy_mcode_run(m_home, "mc_1", log_dir, arch_out)
    assert len(transcripts) == 1
    assert (arch_out / "rollout" / "sess-mc_1.jsonl").is_file()
    steps = mcode_steps(transcripts[0])
    assert [(s.kind, s.content) for s in steps] == [
        ("thinking", "Check bounds"),
        ("tool_call", "command_execution lake build"),
        ("tool_result", "built"),
        ("text", "Finished"),
    ]


def test_claudecode_archiver_extracts_transcript_and_fallback_steps(tmp_path: Path):
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    out_file = log_dir / "claudecode-prover-20261225T100000.out"
    out_file.write_text(json.dumps({"session_id": "cc_9", "is_error": False, "result": "FALLBACK"}), encoding="utf-8")

    cc_home = tmp_path / ".claude"
    proj = cc_home / "projects" / "ws"
    proj.mkdir(parents=True)
    tr = proj / "cc_9.jsonl"
    tr.write_text(
        "\n".join([
            json.dumps({"type": "user", "message": {"role": "user", "content": "Prove it"}}),
            json.dumps({
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "content": [
                        {"type": "thinking", "thinking": "Use induction"},
                        {"type": "tool_use", "name": "Bash", "input": {"command": "lake build"}},
                        {"type": "text", "text": "Proved"},
                    ],
                },
            }),
        ])
        + "\n",
        encoding="utf-8",
    )

    arch_out = tmp_path / "arch_cc"
    sess_files, cli_outs = copy_claudecode_run(cc_home, "cc_9", log_dir, arch_out)
    assert len(sess_files) == 1 and len(cli_outs) == 1
    assert [(s.kind, s.content) for s in claudecode_steps(sess_files[0])] == [
        ("text", "[user] Prove it"),
        ("thinking", "Use induction"),
        ("tool_call", 'Bash {"command": "lake build"}'),
        ("text", "Proved"),
    ]
    assert [(s.kind, s.content) for s in claudecode_steps(cli_outs[0])] == [("text", "FALLBACK")]
