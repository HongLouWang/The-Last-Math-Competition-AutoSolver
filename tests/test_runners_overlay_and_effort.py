import json
import os
import stat
from datetime import UTC, datetime
from pathlib import Path

from tlmc.accounts.models import RuntimeProviderOverlay
from tlmc.agents.agy import AgyRunner
from tlmc.agents.base import AgentRequest
from tlmc.agents.claudecode import ClaudeCodeRunner
from tlmc.agents.codex import CodexRunner
from tlmc.agents.mcode import MCodeRunner
from tlmc.agents.opencode import OpenCodeRunner
from tlmc.agents.zcode import ZCodeRunner
from tlmc.config import ProverCfg, ReviewerCfg
from tlmc.proc import CmdResult


def _ok_cmd(stdout: str = "{}"):
    now = datetime.now(UTC)
    return CmdResult(["cmd"], 0, stdout, "", False, False, now, now)


def test_zcode_runner_writes_0600_overlay_and_unlinks_after_run(tmp_path: Path):
    seen_env: dict[str, str] = {}
    seen_overlay_content: dict = {}
    seen_mode: list[int] = []
    seen_argv: list[str] = []

    def fake_run(args, *, cwd=None, env=None, timeout_s=None, cancel=None, stdout_path=None, stderr_path=None):
        seen_argv.extend(args)
        seen_env.update(env or {})
        ov = Path(seen_env["ZCODE_PERSONAL_PROVIDER_CONFIG_FILE"])
        assert ov.is_file()
        seen_mode.append(stat.S_IMODE(ov.stat().st_mode))
        seen_overlay_content.update(json.loads(ov.read_text(encoding="utf-8")))
        return _ok_cmd(json.dumps({"response": "ok"}))

    overlay = RuntimeProviderOverlay(
        provider_id="tlmc-runtime",
        protocol="openai_chat",
        base_url="https://api.deepseek.com/v1",
        api_key="sk-secret-deepseek",
    )
    runner = ZCodeRunner(
        ProverCfg(cli="zcode", model="deepseek-reasoner", reasoning_level="max"),
        runner=fake_run,
        db_path=tmp_path / "missing.sqlite",
        log_dir=tmp_path / "zlogs",
        reasoning_level="max",
        runtime_overlay=overlay,
    )
    req = AgentRequest("prover", "prove it", tmp_path, 60.0, log_dir=tmp_path / "run-logs")
    res = runner.run(req)
    assert res.ok
    assert seen_mode == [0o600]
    assert "sk-secret-deepseek" not in " ".join(seen_argv)
    assert seen_overlay_content["config"]["defaultModelSelection"]["modelId"] == "deepseek-reasoner"
    assert seen_overlay_content["config"]["defaultModelSelection"]["options"]["reasoningLevel"] == "max"
    assert not Path(seen_env["ZCODE_PERSONAL_PROVIDER_CONFIG_FILE"]).exists()


def test_mcode_runner_passes_effort_and_cleans_up_overlay_config(tmp_path: Path):
    seen_args: list[str] = []
    seen_env: dict[str, str] = {}
    cfg_path_holder: list[Path] = []

    def fake_run(args, *, cwd=None, env=None, timeout_s=None, cancel=None, stdout_path=None, stderr_path=None):
        seen_args.extend(args)
        seen_env.update(env or {})
        if "--config" in args:
            p = Path(args[args.index("--config") + 1])
            assert p.is_file()
            cfg_path_holder.append(p)
        return _ok_cmd(json.dumps({"sessionId": "mc-1", "output": "done"}))

    overlay = RuntimeProviderOverlay(
        provider_id="tlmc-runtime",
        protocol="anthropic_messages",
        base_url="https://api.anthropic.com",
        api_key="sk-ant-open",
    )
    runner = MCodeRunner(
        model="claude-sonnet-4-6",
        effort="xhigh",
        runner=fake_run,
        runtime_overlay=overlay,
    )
    res = runner.run(AgentRequest("prover", "hi", tmp_path, 60.0, log_dir=tmp_path / "logs"))
    assert res.ok
    assert "--effort" in seen_args and seen_args[seen_args.index("--effort") + 1] == "xhigh"
    assert "--model" in seen_args and seen_args[seen_args.index("--model") + 1] == "tlmc-runtime/claude-sonnet-4-6"
    assert "sk-ant-open" not in " ".join(seen_args)
    assert seen_env.get("TLMC_MCODE_RUNTIME_API_KEY") == "sk-ant-open"
    assert cfg_path_holder and not cfg_path_holder[0].exists()


def test_opencode_runner_appends_variant_and_cleans_up_xdg_overlay(tmp_path: Path):
    seen_args: list[str] = []
    seen_xdg: list[Path] = []

    def fake_run(args, *, cwd=None, env=None, timeout_s=None, cancel=None, stdout_path=None, stderr_path=None):
        seen_args.extend(args)
        xdg = Path((env or {})["XDG_CONFIG_HOME"])
        assert (xdg / "opencode" / "opencode.json").is_file()
        seen_xdg.append(xdg)
        return _ok_cmd(json.dumps({"sessionID": "oc-1", "response": "done"}))

    overlay = RuntimeProviderOverlay(
        provider_id="tlmc-runtime",
        protocol="openai_chat",
        base_url="https://api.deepseek.com/v1",
        api_key="sk-oc-secret",
    )
    runner = OpenCodeRunner(
        model="deepseek-reasoner",
        effort="high",
        runner=fake_run,
        runtime_overlay=overlay,
    )
    res = runner.run(AgentRequest("prover", "hi", tmp_path, 60.0, log_dir=tmp_path / "logs"))
    assert res.ok
    assert "--model" in seen_args
    assert seen_args[seen_args.index("--model") + 1] == "tlmc-runtime/deepseek-reasoner#high"
    assert "sk-oc-secret" not in " ".join(seen_args)
    assert seen_xdg and not seen_xdg[0].exists()


def test_proprietary_runners_strip_third_party_api_keys_even_in_single_account_mode(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-leak")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-leak")
    monkeypatch.setenv("GEMINI_API_KEY", "gem-leak")

    captured: dict[str, dict[str, str]] = {}

    def cap(name: str, out: str):
        def _fn(args, *, cwd=None, env=None, timeout_s=None, cancel=None, stdout_path=None, stderr_path=None):
            captured[name] = dict(env if env is not None else os.environ)
            return _ok_cmd(out)
        return _fn

    CodexRunner(model="gpt-5.4", effort=None, runner=cap("codex", '{"type":"thread.started","thread_id":"t1"}\n')).run(
        AgentRequest("prover", "hi", tmp_path, 60.0, log_dir=tmp_path / "l1")
    )
    ClaudeCodeRunner(model="opus", effort="max", binary="claude", runner=cap("claude", '{"result":"ok","session_id":"c1"}')).run(
        AgentRequest("prover", "hi", tmp_path, 60.0, log_dir=tmp_path / "l2")
    )
    AgyRunner(
        ReviewerCfg(cli="agy", model="gemini-4-carbon-high", effort=None),
        tmp_path / "schema.json",
        runner=cap("agy", '{"status":"SUCCESS","conversation_id":"a1","response":"ok"}'),
    ).run(AgentRequest("prover", "hi", tmp_path, 60.0, log_dir=tmp_path / "l3"))

    assert "OPENAI_API_KEY" not in captured["codex"]
    assert "ANTHROPIC_API_KEY" not in captured["claude"]
    assert "GEMINI_API_KEY" not in captured["agy"]
