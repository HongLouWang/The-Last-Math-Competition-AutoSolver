import json
import os
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tlmc.cli import app
from tlmc.config import load_secrets, load_settings
from tlmc.db.session import utcnow
from tlmc.doctor import CheckRow, has_failures, init_workspace, run_doctor
from tlmc.proc import CmdResult


def _ok_cmd(args, **_kwargs) -> CmdResult:
    now = utcnow()
    return CmdResult(list(args), 0, "leanprover/lean4:4.37.1 (default)\n", "", False, False, now, now)


def test_init_workspace_creates_safe_config_and_0600_secrets(tmp_path: Path):
    res = init_workspace(tmp_path, github_id="alice")
    assert res.config_created is True
    assert res.secrets_created is True
    assert (tmp_path / "var" / "logs").is_dir()

    cfg = load_settings(res.config_path)
    assert cfg.github_id == "alice"
    assert cfg.fork_repo == "alice/The-Last-Math-Competition"
    assert cfg.dry_run is True
    assert cfg.submit.mode == "manual"

    mode = res.secrets_path.stat().st_mode & 0o777
    assert mode == 0o600
    sec = load_secrets(res.secrets_path)
    assert sec.account_master_key is not None
    assert len(sec.account_master_key.get_secret_value()) >= 40

    # Idempotent without --force
    res2 = init_workspace(tmp_path, github_id="bob")
    assert res2.config_created is False
    assert res2.secrets_created is False
    assert load_settings(res2.config_path).github_id == "alice"


def test_doctor_all_ok_with_env_secrets_and_stubs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    init_workspace(tmp_path, github_id="alice")
    (tmp_path / "SK" / "sk.json").unlink()
    monkeypatch.setenv("TLMC_ROOT", str(tmp_path))
    monkeypatch.setenv("TLMC_PG_URL", "postgresql://u:p@h:5432/db")
    monkeypatch.setenv("TLMC_REDIS_URL", "redis://h:6379/0")

    rows = run_doctor(
        offline=True,
        require_toolchain=True,
        which_fn=lambda name: f"/usr/bin/{name}",
        run_fn=_ok_cmd,
        pg_probe=lambda url: CheckRow("postgres", "OK", "connected"),
        redis_probe=lambda url: CheckRow("redis", "OK", "PING ok"),
    )
    assert not has_failures(rows)
    by_name = {r.name: r for r in rows}
    assert by_name["secrets"].status == "OK"
    assert "environment" in by_name["secrets"].detail
    assert by_name["lean"].status == "OK"
    assert by_name["latex"].status == "OK"


def test_doctor_require_toolchain_turns_missing_lean_into_fail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    init_workspace(tmp_path, github_id="alice")
    monkeypatch.setenv("TLMC_ROOT", str(tmp_path))
    os.chmod(tmp_path / "SK" / "sk.json", 0o644)

    present = {"git", "zstd"}
    rows_warn = run_doctor(
        offline=True,
        require_toolchain=False,
        which_fn=lambda name: f"/usr/bin/{name}" if name in present else None,
        run_fn=_ok_cmd,
        pg_probe=lambda url: CheckRow("postgres", "OK", "connected"),
        redis_probe=lambda url: CheckRow("redis", "OK", "PING ok"),
    )
    assert not has_failures(rows_warn)
    by_name = {r.name: r for r in rows_warn}
    assert by_name["secrets"].status == "WARN"
    assert by_name["lean"].status == "WARN"
    assert by_name["latex"].status == "WARN"
    assert by_name["agent_clis"].status == "WARN"

    rows_strict = run_doctor(
        offline=True,
        require_toolchain=True,
        which_fn=lambda name: f"/usr/bin/{name}" if name in present else None,
        run_fn=_ok_cmd,
        pg_probe=lambda url: CheckRow("postgres", "OK", "connected"),
        redis_probe=lambda url: CheckRow("redis", "OK", "PING ok"),
    )
    assert has_failures(rows_strict)
    strict_map = {r.name: r for r in rows_strict}
    assert strict_map["lean"].status == "FAIL"
    assert strict_map["latex"].status == "FAIL"


def test_cli_init_and_doctor_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TLMC_ROOT", str(tmp_path))
    runner = CliRunner()
    res = runner.invoke(app, ["init", "--github-id", "tester"])
    assert res.exit_code == 0, res.output
    assert (tmp_path / "config.json").is_file()
    assert (tmp_path / "SK" / "sk.json").is_file()

    monkeypatch.setattr("tlmc.doctor._default_pg_probe", lambda url: CheckRow("postgres", "OK", "ok"))
    monkeypatch.setattr("tlmc.doctor._default_redis_probe", lambda url: CheckRow("redis", "OK", "ok"))
    monkeypatch.setattr("tlmc.doctor.shutil.which", lambda name: f"/usr/bin/{name}" if name in {"git", "zstd"} else None)
    res_doc = runner.invoke(app, ["doctor", "--offline", "--json"])
    assert res_doc.exit_code == 0, res_doc.output
    parsed = json.loads(res_doc.output)
    assert isinstance(parsed, list) and any(r["name"] == "postgres" and r["status"] == "OK" for r in parsed)


def test_cli_init_accepts_custom_pg_and_redis_urls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TLMC_ROOT", str(tmp_path))
    runner = CliRunner()
    res = runner.invoke(
        app,
        [
            "init",
            "--github-id",
            "tester",
            "--pg-url",
            "postgresql://custom:pw@db.example:5435/tlmc",
            "--redis-url",
            "redis://:pw@redis.example:6385/2",
        ],
    )
    assert res.exit_code == 0, res.output
    sec = load_secrets(tmp_path / "SK" / "sk.json")
    assert sec.pg_url.get_secret_value() == "postgresql://custom:pw@db.example:5435/tlmc"
    assert sec.redis_url.get_secret_value() == "redis://:pw@redis.example:6385/2"


def test_doctor_accepts_claude_binary_for_claudecode_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    init_workspace(tmp_path, github_id="alice")
    cfg_path = tmp_path / "config.json"
    data = json.loads(cfg_path.read_text(encoding="utf-8"))
    data["triage"].pop("profile", None)
    data["prover"].pop("profile", None)
    data["reviewer"].pop("profile", None)
    data["triage"]["cli"] = "opencode"
    data["prover"]["cli"] = "mcode"
    data["reviewer"]["cli"] = "claudecode"
    data["reviewer"]["model"] = "opus"
    cfg_path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setenv("TLMC_ROOT", str(tmp_path))

    present = {"git", "zstd", "opencode", "mcode", "claude"}
    rows = run_doctor(
        offline=True,
        which_fn=lambda name: f"/usr/bin/{name}" if name in present else None,
        run_fn=_ok_cmd,
        pg_probe=lambda url: CheckRow("postgres", "OK", "connected"),
        redis_probe=lambda url: CheckRow("redis", "OK", "PING ok"),
    )
    by_name = {r.name: r for r in rows}
    assert by_name["agent_clis"].status == "OK"
