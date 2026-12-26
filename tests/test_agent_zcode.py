import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from tlmc.agents.base import AgentRequest, FailureKind
from tlmc.agents.zcode import (
    ZCodeRunner,
    classify_zcode,
    find_session_for_cwd,
    read_model_selection,
    sum_token_usage,
    sum_tokens,
)
from tlmc.proc import CmdResult

NOW = datetime(2026, 12, 22, 2, 0, tzinfo=UTC)


def make_db(path: Path, cwd: str, level: str = "max") -> None:
    c = sqlite3.connect(path)
    c.execute("create table session (id text, directory text, time_created int, time_updated int)")
    c.execute("create table message (id text, session_id text, time_created int, data text)")
    c.execute("create table part (id text, message_id text, session_id text, time_created int, data text)")
    ms = int(NOW.timestamp() * 1000)
    c.execute("insert into session values ('sess_old', ?, ?, ?)", (cwd, ms - 10**7, ms - 10**7))
    c.execute("insert into session values ('sess_new', ?, ?, ?)", (cwd, ms + 1000, ms + 5000))
    sel = {"providerId": "account:zai-individual-coding-plan", "modelId": "GLM-5.4", "options": {"reasoningLevel": level}}
    c.execute("insert into message values ('m1', 'sess_new', ?, ?)", (ms + 1000, json.dumps({"role": "user", "modelSelection": sel})))
    c.execute("insert into part values ('p1', 'm2', 'sess_new', ?, ?)",
              (ms + 2000, json.dumps({"type": "step-finish", "tokens": {"input": 100, "output": 7}})))
    c.commit()
    c.close()


def cmd(rc=0, timed_out=False, interrupted=False):
    return CmdResult(["zcode"], rc, "{}", "", timed_out, interrupted, NOW, NOW + timedelta(seconds=5))


def test_session_discovery_model_and_tokens(tmp_path: Path):
    db = tmp_path / "db.sqlite"
    make_db(db, "/ws")
    assert find_session_for_cwd(db, Path("/ws"), NOW) == "sess_new"
    assert read_model_selection(db, "sess_new")["options"]["reasoningLevel"] == "max"
    assert sum_tokens(db, "sess_new", NOW) == (100, 7)


def test_classify_quota_rate_and_crash():
    quota = {"error": {"cause": {"message": "Your limit will reset at 2026-12-22 18:00:00", "context": {"providerCode": "1310"}}}}
    rate = {"error": {"cause": {"message": "slow down", "context": {"providerCode": "1313"}}}}
    other = {"error": {"cause": {"message": "socket hang up", "context": {}}}}
    assert classify_zcode(cmd(), [quota])[:2] == (FailureKind.quota, "1310")
    assert classify_zcode(cmd(), [quota])[2] == datetime(2026, 12, 22, 10, 0, tzinfo=UTC)
    assert classify_zcode(cmd(), [rate])[:2] == (FailureKind.rate_limit, "1313")
    assert classify_zcode(cmd(), [other])[0] == FailureKind.crash
    assert classify_zcode(cmd(rc=2), [])[:2] == (FailureKind.crash, "exit_2")
    assert classify_zcode(cmd(timed_out=True), [quota])[0] == FailureKind.timeout
    assert classify_zcode(cmd(interrupted=True), [])[0] == FailureKind.interrupted
    assert classify_zcode(cmd(), []) == (None, None, None)


def test_runner_builds_command_and_detects_model_mismatch(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    db = tmp_path / "db.sqlite"
    make_db(db, str(ws), level="high")
    seen = {}

    def fake_run(args, **kw):
        seen["args"], seen["env"] = args, kw["env"]
        return cmd()

    log_dir = tmp_path / "log"
    log_dir.mkdir()
    r = ZCodeRunner(model="GLM-5.4", thinking_effort="max", runner=fake_run, db_path=db, log_dir=log_dir)
    res = r.run(AgentRequest("prover", "do it", ws, 60, resume_session="sess_new"))
    assert seen["args"][:4] == ["zcode", "-p", "do it", "--cwd"] and "--resume" in seen["args"]
    assert res.session_id == "sess_new"
    assert (res.failure, res.failure_code) == (FailureKind.crash, "model_mismatch")


def test_per_task_db_sets_env(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    seen = {}

    def fake_run(args, **kw):
        seen["env"] = kw["env"]
        return cmd()

    (tmp_path / "log").mkdir()
    r = ZCodeRunner(session_db_per_task=True, runner=fake_run, db_path=tmp_path / "x.sqlite",
                    log_dir=tmp_path / "log")
    r.run(AgentRequest("prover", "p", ws, 60))
    assert seen["env"]["ZCODE_SESSION_DB_PATH"] == str(ws / ".tlmc" / "zcode-db.sqlite")


def test_read_model_selection_ignores_synthetic_runtime_messages(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    db = tmp_path / "db.sqlite"
    make_db(db, str(ws), level="max")
    ms = int(NOW.timestamp() * 1000)
    c = sqlite3.connect(db)
    c.execute(
        "insert into message values ('m_synth1', 'sess_new', ?, ?)",
        (
            ms + 3000,
            json.dumps({
                "role": "user",
                "synthetic": True,
                "semantics": {"origin": "agent_runtime", "kind": "system_reminder", "source": "environment"},
                "modelSelection": {"providerId": "account:zai-individual-coding-plan", "modelId": "GLM-5.4"},
            }),
        ),
    )
    c.execute(
        "insert into message values ('m_synth2', 'sess_new', ?, ?)",
        (
            ms + 4000,
            json.dumps({
                "role": "user",
                "semantics": {"origin": "agent_runtime", "kind": "background_notification"},
                "modelSelection": {"providerId": "account:zai-individual-coding-plan", "modelId": "GLM-5.4"},
            }),
        ),
    )
    c.commit()
    c.close()

    assert read_model_selection(db, "sess_new")["options"]["reasoningLevel"] == "max"

    log_dir = tmp_path / "log"
    log_dir.mkdir()
    r = ZCodeRunner(model="GLM-5.4", thinking_effort="max", runner=lambda args, **kw: cmd(), db_path=db, log_dir=log_dir)
    res = r.run(AgentRequest("prover", "do it", ws, 60, resume_session="sess_new"))
    assert res.ok is True
    assert res.failure is None


def test_read_model_selection_uses_latest_real_user_turn_on_resume(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    db = tmp_path / "db.sqlite"
    make_db(db, str(ws), level="max")
    ms = int(NOW.timestamp() * 1000)
    c = sqlite3.connect(db)
    c.execute(
        "insert into message values ('m_resume', 'sess_new', ?, ?)",
        (
            ms + 3000,
            json.dumps({
                "role": "user",
                "semantics": {"origin": "real_user", "kind": "user_prompt"},
                "modelSelection": {
                    "providerId": "account:zai-individual-coding-plan",
                    "modelId": "GLM-5.4",
                    "options": {"reasoningLevel": "high"},
                },
            }),
        ),
    )
    c.execute(
        "insert into message values ('m_todo', 'sess_new', ?, ?)",
        (
            ms + 4000,
            json.dumps({
                "role": "user",
                "synthetic": True,
                "semantics": {"origin": "agent_runtime", "kind": "todo_reminder"},
                "modelSelection": {
                    "providerId": "account:zai-individual-coding-plan",
                    "modelId": "GLM-5.4",
                    "options": {"reasoningLevel": "max"},
                },
            }),
        ),
    )
    c.commit()
    c.close()

    assert read_model_selection(db, "sess_new")["options"]["reasoningLevel"] == "high"


def test_zcode_records_cache_hit_and_miss_tokens(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    db = tmp_path / "db.sqlite"
    make_db(db, str(ws), level="max")
    ms = int(NOW.timestamp() * 1000)
    c = sqlite3.connect(db)
    c.execute("delete from part")
    c.execute(
        "insert into part values ('p1', 'm2', 'sess_new', ?, ?)",
        (
            ms + 2000,
            json.dumps({
                "type": "step-finish",
                "tokens": {
                    "total": 377110,
                    "input": 375870,
                    "output": 1240,
                    "reasoning": 0,
                    "cache": {"read": 372800, "write": 0},
                },
            }),
        ),
    )
    c.commit()
    c.close()

    tok = sum_token_usage(db, "sess_new", NOW)
    assert (tok.input_tokens, tok.output_tokens, tok.cache_hit_tokens, tok.cache_miss_tokens) == (
        375870,
        1240,
        372800,
        3070,
    )

    log_dir = tmp_path / "log"
    log_dir.mkdir()
    r = ZCodeRunner(model="GLM-5.4", thinking_effort="max", runner=lambda args, **kw: cmd(), db_path=db, log_dir=log_dir)
    res = r.run(AgentRequest("prover", "do it", ws, 60, resume_session="sess_new"))
    assert res.ok
    assert (res.input_tokens, res.output_tokens, res.cache_hit_tokens, res.cache_miss_tokens) == (
        375870,
        1240,
        372800,
        3070,
    )


def test_zcode_parses_usage_from_json_stdout_when_sandbox_db_missing(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    sandbox_zcode = tmp_path / "sandbox" / ".zcode"
    sandbox_zcode.mkdir(parents=True)
    payload = {
        "sessionId": "sess_json_only",
        "response": "done",
        "usage": {
            "source": "provider",
            "inputTokens": 589254,
            "outputTokens": 9560,
            "totalTokens": 598814,
            "cacheReadTokens": 517504,
            "cacheWriteTokens": 0,
        },
    }

    def fake_run(args, **kw):
        return CmdResult(args, 0, json.dumps(payload), "", False, False, NOW, NOW + timedelta(seconds=5))

    r = ZCodeRunner(
        model="gpt-6.3-astra",
        thinking_effort=None,
        runner=fake_run,
        db_path=tmp_path / "nonexistent.sqlite",
        log_dir=tmp_path / "nonexistent_log",
    )
    res = r.run(
        AgentRequest(
            "prover",
            "solve",
            ws,
            60,
            env_overrides={"ZCODE_HOME": str(sandbox_zcode)},
        )
    )
    assert res.ok
    assert res.session_id == "sess_json_only"
    assert res.output_text == "done"
    assert (res.input_tokens, res.output_tokens, res.cache_hit_tokens, res.cache_miss_tokens) == (
        589254,
        9560,
        517504,
        71750,
    )


def test_zcode_falls_back_to_default_db_when_sandbox_db_missing(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    default_db = tmp_path / "default.sqlite"
    make_db(default_db, str(ws), level="max")
    sandbox_zcode = tmp_path / "sandbox" / ".zcode"
    sandbox_zcode.mkdir(parents=True)
    log_dir = tmp_path / "log"
    log_dir.mkdir()

    r = ZCodeRunner(model="GLM-5.4", thinking_effort="max", runner=lambda args, **kw: cmd(), db_path=default_db, log_dir=log_dir)
    res = r.run(
        AgentRequest(
            "prover",
            "solve",
            ws,
            60,
            resume_session="sess_new",
            env_overrides={"ZCODE_HOME": str(sandbox_zcode)},
        )
    )
    assert res.ok
    assert (res.input_tokens, res.output_tokens) == (100, 7)


def test_zcode_falls_back_when_sandbox_db_is_stale(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    default_db = tmp_path / "default.sqlite"
    make_db(default_db, str(ws), level="max")

    # Simulate an imported ambient sandbox with a stale db.sqlite that lacks sess_new.
    sandbox_zcode = tmp_path / "sandbox" / ".zcode"
    stale_db = sandbox_zcode / "cli" / "db" / "db.sqlite"
    stale_db.parent.mkdir(parents=True)
    c = sqlite3.connect(stale_db)
    c.execute("create table session (id text, directory text, time_created int, time_updated int)")
    c.execute("create table message (id text, session_id text, time_created int, data text)")
    c.execute("create table part (id text, message_id text, session_id text, time_created int, data text)")
    c.commit()
    c.close()

    log_dir = tmp_path / "log"
    log_dir.mkdir()

    r = ZCodeRunner(model="GLM-5.4", thinking_effort="max", runner=lambda args, **kw: cmd(), db_path=default_db, log_dir=log_dir)
    res = r.run(
        AgentRequest(
            "prover",
            "solve",
            ws,
            60,
            resume_session="sess_new",
            env_overrides={"ZCODE_HOME": str(sandbox_zcode)},
        )
    )
    assert res.ok
    assert (res.input_tokens, res.output_tokens) == (100, 7)
