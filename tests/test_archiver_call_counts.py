from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

from sqlalchemy import create_engine

from tlmc.archiver.codex import codex_steps
from tlmc.archiver.extra_agents import claudecode_steps, mcode_steps, opencode_steps
from tlmc.archiver.service import ArchiveRoots, archive_run
from tlmc.archiver.steps import Step, StepList, agy_steps, count_assistant_blocks, zcode_steps
from tlmc.db.models import AgentRun, AgentStep, Base
from tlmc.db.session import session_scope, utcnow


def _jsonl(path: Path, events: list[dict]) -> Path:
    path.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")
    return path


def test_count_assistant_blocks_on_steps():
    steps = [
        Step("thinking", "a"),
        Step("tool_call", "b"),
        Step("tool_result", "c"),
        Step("text", "d"),
        Step("text", "[user] e"),
        Step("text", "f"),
    ]
    assert count_assistant_blocks(steps) == 3
    assert count_assistant_blocks([]) == 0


def test_zcode_counts_step_finish():
    parts = [
        {"data": {"type": "step-start"}, "time_created": 1000},
        {"data": {"type": "reasoning", "text": "think"}, "time_created": 1001},
        {
            "data": {"type": "tool", "tool": "bash", "state": {"input": {"cmd": "ls"}, "output": "a"}},
            "time_created": 1002,
        },
        {"data": {"type": "step-finish", "tokens": {"input": 10, "output": 2}}, "time_created": 1003},
        {"data": {"type": "step-start"}, "time_created": 1004},
        {"data": {"type": "text", "text": "done"}, "time_created": 1005},
        {"data": {"type": "step-finish", "tokens": {"input": 12, "output": 3}}, "time_created": 1006},
    ]
    steps = zcode_steps(parts)
    assert isinstance(steps, StepList)
    assert steps.llm_calls == 2
    assert sum(s.kind == "tool_call" for s in steps) == 1
    assert zcode_steps([]).llm_calls == 0


def test_agy_counts_planner_responses(tmp_path: Path):
    tr = _jsonl(
        tmp_path / "t.jsonl",
        [
            {"type": "USER_INPUT", "content": "go", "created_at": "2026-12-29T00:00:00Z"},
            {
                "type": "PLANNER_RESPONSE",
                "thinking": "t",
                "content": "",
                "tool_calls": [{"name": "run", "args": {}}],
                "created_at": "2026-12-29T00:00:01Z",
            },
            {"type": "TOOL", "content": "out", "created_at": "2026-12-29T00:00:02Z"},
            {"type": "PLANNER_RESPONSE", "content": "done", "created_at": "2026-12-29T00:00:03Z"},
        ],
    )
    assert agy_steps(tr).llm_calls == 2


def test_codex_counts_turn_completed(tmp_path: Path):
    tr = _jsonl(
        tmp_path / "codex.out",
        [
            {"type": "item.completed", "item": {"type": "agent_message", "text": "a"}},
            {"type": "turn.completed", "usage": {"input_tokens": 1, "output_tokens": 1}},
            {"type": "item.completed", "item": {"type": "agent_message", "text": "b"}},
            {"type": "turn.completed", "usage": {"input_tokens": 1, "output_tokens": 1}},
        ],
    )
    steps = codex_steps(tr)
    assert steps.llm_calls == 2
    assert [s.content for s in steps] == ["a", "b"]


def test_opencode_jsonl_counts_step_finish(tmp_path: Path):
    tr = _jsonl(
        tmp_path / "oc.out",
        [
            {"type": "step_start"},
            {"type": "reasoning", "part": {"type": "reasoning", "text": "r"}},
            {"type": "tool_use", "part": {"type": "tool", "tool": "bash", "state": {"input": {}, "output": "ok"}}},
            {"type": "step_finish", "part": {"type": "step-finish"}},
            {"type": "step_start"},
            {"type": "text", "part": {"type": "text", "text": "done"}},
            {"type": "step_finish", "part": {"type": "step-finish"}},
        ],
    )
    steps = opencode_steps(tr)
    assert steps.llm_calls == 2
    assert [s.kind for s in steps] == ["thinking", "tool_call", "tool_result", "text"]


def test_opencode_db_parts_delegate_to_zcode(tmp_path: Path):
    parts = [
        {"data": {"type": "step-start"}, "time_created": 1000},
        {"data": {"type": "text", "text": "hi"}, "time_created": 1001},
        {"data": {"type": "step-finish", "tokens": {"input": 1, "output": 1}}, "time_created": 1002},
    ]
    assert opencode_steps(tmp_path / "missing.jsonl", db_parts=parts).llm_calls == 1


def test_claudecode_session_counts_distinct_message_ids(tmp_path: Path):
    tr = _jsonl(
        tmp_path / "s.jsonl",
        [
            {"type": "user", "message": {"role": "user", "content": "go"}},
            {
                "type": "assistant",
                "message": {"role": "assistant", "id": "m1", "content": [{"type": "thinking", "thinking": "t"}]},
            },
            {
                "type": "assistant",
                "message": {
                    "role": "assistant",
                    "id": "m1",
                    "content": [{"type": "tool_use", "name": "Bash", "input": {}}],
                },
            },
            {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": "ok"}]}},
            {
                "type": "assistant",
                "message": {"role": "assistant", "id": "m2", "content": [{"type": "text", "text": "a"}]},
            },
            {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "b"}]}},
        ],
    )
    assert claudecode_steps(tr).llm_calls == 3


def test_claudecode_single_result_uses_num_turns(tmp_path: Path):
    a = tmp_path / "a.out"
    a.write_text(json.dumps({"result": "ok", "num_turns": 4, "session_id": "s"}), encoding="utf-8")
    b = tmp_path / "b.out"
    b.write_text(json.dumps({"result": "ok", "session_id": "s"}), encoding="utf-8")
    c = tmp_path / "c.out"
    c.write_text(json.dumps({"result": "ok", "num_turns": True, "session_id": "s"}), encoding="utf-8")
    assert claudecode_steps(a).llm_calls == 4
    assert claudecode_steps(b).llm_calls is None
    assert claudecode_steps(c).llm_calls is None


def test_mcode_counts_blocks(tmp_path: Path):
    tr = _jsonl(
        tmp_path / "mc.out",
        [
            {"type": "reasoning", "text": "Check"},
            {"type": "command_execution", "command": "lake build", "aggregated_output": "built"},
            {"type": "agent_message", "text": "Finished"},
        ],
    )
    assert mcode_steps(tr).llm_calls == 2
    single = tmp_path / "single.out"
    single.write_text(json.dumps({"type": "agent_message", "text": "only"}), encoding="utf-8")
    assert mcode_steps(single).llm_calls == 1


def test_empty_transcripts_return_steplist(tmp_path: Path):
    empty = tmp_path / "empty.out"
    empty.write_text("", encoding="utf-8")
    for parsed in (mcode_steps(empty), claudecode_steps(empty)):
        assert isinstance(parsed, StepList)
        assert list(parsed) == []
        assert parsed.llm_calls is None


def _sqlite():
    e = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})
    Base.metadata.create_all(e)
    return e


def _roots(tmp_path: Path) -> ArchiveRoots:
    return ArchiveRoots(
        archive=tmp_path / "archive",
        zcode_cli=tmp_path / "zcli",
        agy_home=tmp_path / "agy",
        codex_home=tmp_path / ".codex",
    )


def _codex_run(eng, ws: Path) -> int:
    with session_scope(eng) as s:
        # One day back: SQLite returns naive datetimes and copy_codex_run's mtime cutoff uses .timestamp(),
        # so keep a margin larger than any UTC offset.
        run = AgentRun(
            agent="codex",
            role="prover",
            command=[],
            cwd=str(ws),
            session_id="thr_1",
            started_at=utcnow() - timedelta(days=1),
        )
        s.add(run)
        s.flush()
        return run.id


def test_archive_run_persists_counts(tmp_path: Path):
    eng = _sqlite()
    ws = tmp_path / "ws"
    logs = ws / ".tlmc" / "logs"
    logs.mkdir(parents=True)
    _jsonl(
        logs / "codex-prover-20261229T000000.out",
        [
            {
                "type": "item.completed",
                "item": {"type": "command_execution", "command": "lake build", "aggregated_output": "ok"},
            },
            {"type": "turn.completed", "usage": {"input_tokens": 1, "output_tokens": 1}},
        ],
    )
    run_id = _codex_run(eng, ws)
    archive_run(eng, run_id, _roots(tmp_path))
    with session_scope(eng) as s:
        r = s.get(AgentRun, run_id)
        assert (r.archived, r.llm_calls, r.tool_calls) == (True, 1, 1)
        assert s.query(AgentStep).filter(AgentStep.agent_run_id == run_id).count() == 2


def test_archive_run_sums_transcripts_and_overwrites_on_rearchive(tmp_path: Path):
    eng = _sqlite()
    ws = tmp_path / "ws"
    logs = ws / ".tlmc" / "logs"
    logs.mkdir(parents=True)
    turn = {"type": "turn.completed", "usage": {"input_tokens": 1, "output_tokens": 1}}
    tool = {"type": "item.completed", "item": {"type": "command_execution", "command": "ls", "aggregated_output": "x"}}
    _jsonl(logs / "codex-prover-20261229T000000.out", [tool, turn])
    _jsonl(logs / "codex-prover-20261229T000100.out", [tool, turn, tool, turn])
    run_id = _codex_run(eng, ws)
    archive_run(eng, run_id, _roots(tmp_path))
    with session_scope(eng) as s:
        r = s.get(AgentRun, run_id)
        assert (r.llm_calls, r.tool_calls) == (3, 3)
    # Re-archive after the transcripts changed: counts are overwritten, not accumulated.
    for f in logs.iterdir():
        f.unlink()
    _jsonl(logs / "codex-prover-20261229T000200.out", [turn])
    archive_run(eng, run_id, _roots(tmp_path))
    with session_scope(eng) as s:
        r = s.get(AgentRun, run_id)
        assert (r.llm_calls, r.tool_calls) == (1, 0)


def test_archive_run_unknown_agent_leaves_counts_null(tmp_path: Path):
    eng = _sqlite()
    with session_scope(eng) as s:
        run = AgentRun(agent="fake", role="prover", command=[], started_at=utcnow())
        s.add(run)
        s.flush()
        run_id = run.id
    archive_run(eng, run_id, _roots(tmp_path))
    with session_scope(eng) as s:
        r = s.get(AgentRun, run_id)
        assert (r.archived, r.llm_calls, r.tool_calls) == (True, None, None)
