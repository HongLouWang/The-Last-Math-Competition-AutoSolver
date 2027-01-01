"""Unit tests for the flattened v2 unified routing CLI command groups."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

import fakeredis
import pytest
from sqlalchemy import create_engine, event
from typer.testing import CliRunner

import tlmc.cli as cli
from tlmc.accounts.crypto import generate_master_key
from tlmc.config import Secrets, load_settings, repo_root
from tlmc.context import AppContext
from tlmc.db.models import Base
from tlmc.db.repo import ProblemSnapshot, create_task, upsert_problems
from tlmc.db.session import session_scope, utcnow
from tlmc.redis_state import RedisState
from tlmc.routing.presets import seed_builtin_routing


@pytest.fixture
def cli_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    eng = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})

    @event.listens_for(eng, "connect")
    def _fk(conn, _):
        conn.cursor().execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(eng)
    with session_scope(eng) as s:
        seed_builtin_routing(s)

    rs = RedisState(fakeredis.FakeRedis())
    master_key = generate_master_key()
    sk_path = tmp_path / "SK" / "sk.json"
    sk_path.parent.mkdir(parents=True, exist_ok=True)
    sk_path.write_text(
        json.dumps(
            {
                "pg_url": "postgresql://u:p@localhost/tlmc",
                "redis_url": "redis://localhost:6379/0",
                "account_master_key": master_key,
            }
        ),
        encoding="utf-8",
    )
    cfg_src = repo_root() / "config.example.json"
    (tmp_path / "config.json").write_text(cfg_src.read_text(encoding="utf-8"), encoding="utf-8")
    settings = load_settings(cfg_src)
    secrets = Secrets.model_validate(json.loads(sk_path.read_text(encoding="utf-8")))
    ctx = AppContext(settings, secrets, eng, rs, None, None)

    monkeypatch.setenv("TLMC_ROOT", str(tmp_path))
    monkeypatch.setenv("TLMC_VAR_DIR", str(tmp_path / "var"))
    monkeypatch.setenv("TLMC_SECRETS", str(sk_path))
    monkeypatch.setattr(cli, "build_context", lambda: ctx)
    return ctx, tmp_path


def test_provider_models_profile_role_cli_flow(cli_env, monkeypatch: pytest.MonkeyPatch):
    _ctx, _tmp_path = cli_env
    runner = CliRunner()

    # Built-in providers listed
    res = runner.invoke(cli.app, ["provider", "list", "--json"])
    assert res.exit_code == 0, res.output
    provs = json.loads(res.output)["items"]
    assert {"agy", "claude_sub", "codex_sub", "zai_sub", "minimax_sub"} <= {p["id"] for p in provs}

    # Add metered provider from preset
    res = runner.invoke(cli.app, ["provider", "add", "--preset", "deepseek", "--json"])
    assert res.exit_code == 0, res.output
    created = json.loads(res.output)["provider"]
    assert created["id"] == "deepseek"
    assert created["protocol"] == "openai_chat"

    # Edit provider
    res = runner.invoke(
        cli.app,
        ["provider", "edit", "deepseek", "--display-name", "DeepSeek Prod", "--json"],
    )
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["provider"]["display_name"] == "DeepSeek Prod"

    # Upsert model with explicit 0.0 vs None pricing preservation
    res = runner.invoke(
        cli.app,
        [
            "provider",
            "set-model",
            "deepseek",
            "deepseek-reasoner",
            "--input-price",
            "0.55",
            "--output-price",
            "2.19",
            "--cache-hit-price",
            "0.14",
            "--cache-write-30m-price",
            "0",
            "--cache-write-12h-price",
            "0.55",
            "--json",
        ],
    )
    assert res.exit_code == 0, res.output
    model_data = json.loads(res.output)["model"]
    assert model_data["input_per_1m_usd"] == 0.55
    assert model_data["output_per_1m_usd"] == 2.19
    assert model_data["cache_hit_per_1m_usd"] == 0.14
    assert model_data["cache_miss_per_1m_usd"] is None
    assert model_data["cache_write_30m_per_1m_usd"] == 0.0
    assert model_data["cache_write_12h_per_1m_usd"] == 0.55

    # Discover models
    monkeypatch.setattr(
        "tlmc.accounts.connection_test.discover_provider_models",
        lambda *_args, **_kwargs: ["deepseek-reasoner", "deepseek-v3.2"],
    )
    res = runner.invoke(
        cli.app,
        ["provider", "models", "deepseek", "--discover", "--api-key", "sk-test", "--json"],
    )
    assert res.exit_code == 0, res.output
    disc = json.loads(res.output)
    assert "deepseek-v3.2" in disc["discovered"]
    assert any(m["model_id"] == "deepseek-v3.2" for m in disc["models"])

    # Remove unused model
    res = runner.invoke(cli.app, ["provider", "remove-model", "deepseek", "deepseek-v3.2", "--json"])
    assert res.exit_code == 0, res.output

    # Profile CRUD + rename
    res = runner.invoke(
        cli.app,
        [
            "profile",
            "add",
            "ds-prover",
            "--agent",
            "opencode",
            "--provider",
            "deepseek",
            "--model",
            "deepseek-reasoner",
            "--effort",
            "max",
            "--json",
        ],
    )
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["profile"]["model_id"] == "deepseek-reasoner"

    res = runner.invoke(cli.app, ["profile", "rename", "ds-prover", "ds-prover-v2", "--json"])
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["profile"]["name"] == "ds-prover-v2"

    # Role update & show
    res = runner.invoke(
        cli.app,
        [
            "role",
            "set",
            "prover",
            "--primary",
            "ds-prover-v2",
            "--fallbacks",
            "zcode-glm-max",
            "--policy",
            "most_headroom",
            "--weekly-min",
            "0.05",
            "--five-hour-min",
            "0.12",
            "--timeout-hours",
            "36",
            "--json",
        ],
    )
    assert res.exit_code == 0, res.output
    role_data = json.loads(res.output)["role"]
    assert role_data["steps"] == ["ds-prover-v2", "zcode-glm-max"]
    assert role_data["selection_policy"] == "most_headroom"
    assert role_data["timeout_hours"] == 36.0

    res = runner.invoke(cli.app, ["role", "show", "prover", "--json"])
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["role"]["role"] == "prover"

    res = runner.invoke(cli.app, ["role", "list", "--json"])
    assert res.exit_code == 0, res.output
    assert len(json.loads(res.output)["items"]) == 4


def test_account_github_routing_export_and_task_pin_cli(cli_env, monkeypatch: pytest.MonkeyPatch):
    ctx, tmp_path = cli_env
    runner = CliRunner()

    assert runner.invoke(cli.app, ["provider", "add", "--preset", "deepseek"]).exit_code == 0

    # Add inference accounts (metered api_key + zai_sub coding_plan_key)
    res = runner.invoke(
        cli.app,
        [
            "account",
            "add",
            "ds-acct-1",
            "--provider",
            "deepseek",
            "--api-key",
            "sk-ds-secret",
            "--priority",
            "40",
            "--daily-budget-usd",
            "25.0",
            "--json",
        ],
    )
    assert res.exit_code == 0, res.output
    acct_data = json.loads(res.output)["account"]
    assert acct_data["provider_id"] == "deepseek"
    assert acct_data["auth_method"] == "api_key"
    assert "sk-ds-secret" not in res.output

    res = runner.invoke(
        cli.app,
        [
            "account",
            "add",
            "zai-plan-1",
            "--provider",
            "zai_sub",
            "--coding-plan-key",
            "zai-cp-secret",
            "--region",
            "global",
            "--json",
        ],
    )
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["account"]["auth_method"] == "coding_plan_key"
    assert "zai-cp-secret" not in res.output

    # Test account connection
    monkeypatch.setattr(
        "tlmc.accounts.connection_test.probe_api_connection",
        lambda *_args, **_kwargs: {"ok": True, "status_code": 200, "latency_ms": 12, "message": "HTTP 200 OK"},
    )
    res = runner.invoke(cli.app, ["account", "test", "ds-acct-1", "--json"])
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["ok"] is True

    # Edit / disable / enable account
    res = runner.invoke(cli.app, ["account", "edit", "ds-acct-1", "--max-concurrent", "4", "--json"])
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["account"]["max_concurrent"] == 4

    assert runner.invoke(cli.app, ["account", "disable", "ds-acct-1", "--reason", "maint"]).exit_code == 0
    assert runner.invoke(cli.app, ["account", "enable", "ds-acct-1"]).exit_code == 0

    # GitHub account CRUD
    res = runner.invoke(
        cli.app,
        [
            "github",
            "add",
            "gh-main",
            "--github-id",
            "alice",
            "--fork",
            "alice/The-Last-Math-Competition",
            "--token",
            "ghp_secret_pat",
            "--sync",
            "--submit",
            "--json",
        ],
    )
    assert res.exit_code == 0, res.output
    gh_data = json.loads(res.output)["github_account"]
    assert gh_data["github_id"] == "alice"
    assert gh_data["can_submit"] is True
    assert "ghp_secret_pat" not in res.output

    monkeypatch.setattr(
        "tlmc.github_pool.GitHubAccountPool.test_token",
        lambda self, token, github_id=None, fork_repo=None, **kw: {
            "ok": True,
            "login": "alice",
            "github_id_matches": True,
            "rate_limit_remaining": 4990,
            "rate_limit_limit": 5000,
            "fork_accessible": True,
        },
    )
    res = runner.invoke(cli.app, ["github", "test", "gh-main", "--json"])
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["ok"] is True

    # Redacted vs encrypted routing export & import
    redacted_path = tmp_path / "routing-redacted.json"
    res = runner.invoke(cli.app, ["routing", "export", "-o", str(redacted_path)])
    assert res.exit_code == 0, res.output
    redacted_blob = json.loads(redacted_path.read_text(encoding="utf-8"))
    assert "accounts" not in redacted_blob
    assert "github_accounts" not in redacted_blob

    enc_path = tmp_path / "routing-encrypted.json"
    res = runner.invoke(cli.app, ["routing", "export", "-o", str(enc_path), "--with-encrypted-secrets"])
    assert res.exit_code == 0, res.output
    assert (enc_path.stat().st_mode & 0o777) == 0o600
    enc_text = enc_path.read_text(encoding="utf-8")
    assert "sk-ds-secret" not in enc_text
    assert "ghp_secret_pat" not in enc_text
    enc_blob = json.loads(enc_text)
    assert len(enc_blob["accounts"]) == 2
    assert len(enc_blob["github_accounts"]) == 1

    res = runner.invoke(cli.app, ["routing", "import", "-i", str(redacted_path), "--overwrite", "--json"])
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["summary"]["providers"] >= 1

    # Profile + task pin/unpin
    assert (
        runner.invoke(
            cli.app,
            [
                "profile",
                "add",
                "ds-prover",
                "--agent",
                "opencode",
                "--provider",
                "deepseek",
                "--model",
                "deepseek-reasoner",
            ],
        ).exit_code
        == 0
    )
    with session_scope(ctx.engine) as s:
        upsert_problems(s, [ProblemSnapshot("00000000001", "# 1", "a" * 64, "open", None, [])], utcnow())
        tid = create_task(s, "00000000001").id

    res = runner.invoke(
        cli.app,
        ["task", "pin", str(tid), "--profile", "ds-prover", "--account", "ds-acct-1", "--json"],
    )
    assert res.exit_code == 0, res.output
    pin_data = json.loads(res.output)
    assert pin_data["pinned_profile_name"] == "ds-prover"
    assert pin_data["pinned_account_name"] == "ds-acct-1"

    res = runner.invoke(cli.app, ["task", "unpin", str(tid), "--json"])
    assert res.exit_code == 0, res.output
    assert json.loads(res.output)["pinned_profile_name"] is None

    # Quota command
    res = runner.invoke(cli.app, ["quota", "--json"])
    assert res.exit_code == 0, res.output
    q_data = json.loads(res.output)
    assert "accounts" in q_data and "role_slots" in q_data
    assert isinstance(tid, uuid.UUID)
