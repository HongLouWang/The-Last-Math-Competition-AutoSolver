import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from tlmc.config import load_secrets, load_settings, repo_root


def test_repo_config_json_loads_with_spec_defaults():
    s = load_settings(repo_root() / "config.example.json")
    assert 1 <= s.max_parallel <= 8
    assert s.dry_run is True
    assert s.submit.mode == "manual"
    assert s.review.max_rounds == 30
    assert s.prover.timeout_hours == 48
    assert s.reviewer.timeout_hours == 6
    assert s.reviewer.model == "gemini-4-carbon-high" and s.reviewer.effort is None
    assert s.quota.weekly_min == 0.05
    assert s.quota.five_hour_min == 0.10
    assert s.submit.recheck_upstream is True
    assert s.review.mode == "layered_with_prior"
    assert s.lean.mathlib_tag == "v4.37.1"
    assert s.isolation.enabled is True
    assert s.isolation.triage is True
    assert s.isolation.resolve is True
    assert s.isolation.filesystem is True
    assert s.isolation.network is True
    assert "github.com/RSI-Labs/The-Last-Math-Competition" in s.effective_blocked_urls()
    assert "github.com/HongLouWang/The-Last-Math-Competition-AutoResolver" in s.effective_blocked_urls()


def test_unknown_key_is_rejected(tmp_path: Path):
    data = json.loads((repo_root() / "config.example.json").read_text())
    data["max_paralel"] = 3
    p = tmp_path / "config.json"
    p.write_text(json.dumps(data))
    with pytest.raises(ValidationError):
        load_settings(p)


def test_per_role_quota_thresholds_default_and_override(tmp_path: Path):
    base = load_settings(repo_root() / "config.example.json")
    for role in (None, "triage", "prover", "reviewer"):
        assert base.quota.thresholds_for(role) == (0.05, 0.10)

    data = json.loads((repo_root() / "config.example.json").read_text())
    data["quota"]["triage"] = {"weekly_min": 0.20, "five_hour_min": 0.25}
    data["quota"]["prover"] = {"weekly_min": 0.08}
    data["quota"]["reviewer"] = {"five_hour_min": 0.15}
    p = tmp_path / "config.json"
    p.write_text(json.dumps(data))
    s = load_settings(p)
    assert s.quota.thresholds_for("triage") == (0.20, 0.25)
    assert s.quota.thresholds_for("prover") == (0.08, 0.10)
    assert s.quota.thresholds_for("reviewer") == (0.05, 0.15)

    data["quota"]["triage"]["weekly_min"] = 1.5
    p.write_text(json.dumps(data))
    with pytest.raises(ValidationError):
        load_settings(p)


def test_secrets_are_masked(tmp_path: Path):
    p = tmp_path / "sk.json"
    p.write_text(json.dumps({
        "pg_url": "postgresql://u:pw@h:5432/db",
        "redis_url": "redis://:pw@127.0.0.1:6379/5",
        "github_token": "ghp_secret",
        "unrelated_key": "ignored",
    }))
    sec = load_secrets(p)
    assert sec.github_token.get_secret_value() == "ghp_secret"
    assert "ghp_secret" not in repr(sec)
    assert sec.zai_oauth_token is None


def test_zai_api_key_is_an_alias_of_zai_oauth_token(tmp_path: Path):
    p = tmp_path / "sk.json"
    p.write_text(json.dumps({
        "pg_url": "postgresql://u:pw@h:5432/db",
        "redis_url": "redis://:pw@127.0.0.1:6379/5",
        "ZAI_API_KEY": "zkey",
    }))
    sec = load_secrets(p)
    assert sec.pg_url.get_secret_value() == "postgresql://u:pw@h:5432/db"
    assert sec.redis_url.get_secret_value() == "redis://:pw@127.0.0.1:6379/5"
    assert sec.zai_oauth_token.get_secret_value() == "zkey"
    assert sec.github_token is None
    assert "pw" not in repr(sec)


def test_legacy_personal_layout_is_not_special_cased(tmp_path: Path):
    p = tmp_path / "sk.json"
    p.write_text(json.dumps({"rsi_the_last_math_competition_postgres": {"host_url": "postgresql://u:pw@h/db"}}))
    with pytest.raises(ValidationError):
        load_secrets(p)


def test_missing_config_and_secrets_give_actionable_errors(tmp_path: Path):
    with pytest.raises(FileNotFoundError, match="config.example.json"):
        load_settings(tmp_path / "config.json")
    with pytest.raises(FileNotFoundError, match="sk.json.example"):
        load_secrets(tmp_path / "sk.json")


def test_multi_provider_fallback_chains_and_accounts_defaults(tmp_path: Path):
    data = json.loads((repo_root() / "config.example.json").read_text(encoding="utf-8"))
    data["prover"]["fallbacks"] = [{"cli": "codex", "model": "gpt-5.4", "effort": "high"}]
    data["reviewer"]["fallbacks"] = [{"cli": "codex", "model": "gpt-5.4", "effort": "high"}]
    data["accounts"] = {"selection_policy": "most_headroom", "refresh_interval_seconds": 180}
    p = tmp_path / "config.json"
    p.write_text(json.dumps(data), encoding="utf-8")

    s = load_settings(p)
    assert s.review.require_distinct_provider is True
    assert s.accounts.selection_policy == "most_headroom"
    assert s.accounts.refresh_interval_seconds == 180
    p_chain = s.prover.chain()
    assert [(x.cli, x.model) for x in p_chain] == [("zcode", s.prover.model), ("codex", "gpt-5.4")]


def test_secrets_load_purely_from_env_without_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TLMC_ROOT", str(tmp_path))
    monkeypatch.setenv("TLMC_PG_URL", "postgresql://env_u:env_p@db:5432/tlmc")
    monkeypatch.setenv("TLMC_REDIS_URL", "redis://redis:6379/0")
    monkeypatch.setenv("TLMC_GITHUB_TOKEN", "ghp_env")
    monkeypatch.setenv("TLMC_ZAI_OAUTH_TOKEN", "zai_env")
    monkeypatch.setenv("TLMC_ACCOUNT_MASTER_KEY", "master_env")

    sec = load_secrets()
    assert sec.pg_url.get_secret_value() == "postgresql://env_u:env_p@db:5432/tlmc"
    assert sec.redis_url.get_secret_value() == "redis://redis:6379/0"
    assert sec.github_token.get_secret_value() == "ghp_env"
    assert sec.zai_oauth_token.get_secret_value() == "zai_env"
    assert sec.account_master_key.get_secret_value() == "master_env"


def test_env_overrides_sk_json_and_config_and_var_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from tlmc.paths import var_dir

    cfg_data = json.loads((repo_root() / "config.example.json").read_text(encoding="utf-8"))
    cfg_data["max_parallel"] = 2
    cfg_path = tmp_path / "custom-config.json"
    cfg_path.write_text(json.dumps(cfg_data), encoding="utf-8")

    sk_path = tmp_path / "custom-sk.json"
    sk_path.write_text(json.dumps({
        "pg_url": "postgresql://file:pw@h:5432/db",
        "redis_url": "redis://file:6379/5",
        "github_token": "ghp_file",
    }), encoding="utf-8")

    monkeypatch.setenv("TLMC_CONFIG", str(cfg_path))
    monkeypatch.setenv("TLMC_SECRETS", str(sk_path))
    monkeypatch.setenv("TLMC_PG_URL", "postgresql://override:pw@h:5432/db")
    monkeypatch.setenv("ZAI_API_KEY", "zai_from_env")
    monkeypatch.setenv("TLMC_VAR_DIR", str(tmp_path / "runtime-var"))

    assert load_settings().max_parallel == 2
    sec = load_secrets()
    assert sec.pg_url.get_secret_value() == "postgresql://override:pw@h:5432/db"
    assert sec.redis_url.get_secret_value() == "redis://file:6379/5"
    assert sec.github_token.get_secret_value() == "ghp_file"
    assert sec.zai_oauth_token.get_secret_value() == "zai_from_env"
    assert var_dir() == tmp_path / "runtime-var"


def test_discrete_env_vars_synthesize_urls_and_encode_passwords(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("TLMC_ROOT", str(tmp_path))
    monkeypatch.setenv("TLMC_PG_HOST", "pg.internal")
    monkeypatch.setenv("TLMC_PG_PORT", "5435")
    monkeypatch.setenv("TLMC_PG_USER", "tlmc_user")
    monkeypatch.setenv("TLMC_PG_PASSWORD", "p@ss:w/rd#1")
    monkeypatch.setenv("TLMC_PG_DB", "tlmc_db")
    monkeypatch.setenv("TLMC_REDIS_HOST", "redis.internal")
    monkeypatch.setenv("TLMC_REDIS_PORT", "6385")
    monkeypatch.setenv("TLMC_REDIS_PASSWORD", "r@d!s/pw")
    monkeypatch.setenv("TLMC_REDIS_DB", "3")

    sec = load_secrets()
    assert sec.pg_url.get_secret_value() == "postgresql://tlmc_user:p%40ss%3Aw%2Frd%231@pg.internal:5435/tlmc_db"
    assert sec.redis_url.get_secret_value() == "redis://:r%40d%21s%2Fpw@redis.internal:6385/3"


def test_password_without_host_does_not_clobber_sk_json_and_defaults_only_fill_placeholders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    sk_dir = tmp_path / "SK"
    sk_dir.mkdir()
    sk_path = sk_dir / "sk.json"
    sk_path.write_text(
        json.dumps(
            {
                "pg_url": "postgresql://real_u:real_p@custom-pg:5432/tlmc",
                "redis_url": "redis://:CHANGE_ME@127.0.0.1:6379/5",
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setenv("TLMC_ROOT", str(tmp_path))
    monkeypatch.setenv("TLMC_PG_PASSWORD", "ignored-without-host")
    monkeypatch.setenv("TLMC_DEFAULT_PG_HOST", "postgres")
    monkeypatch.setenv("TLMC_DEFAULT_PG_PASSWORD", "tlmc")
    monkeypatch.setenv("TLMC_DEFAULT_REDIS_HOST", "redis")
    monkeypatch.setenv("TLMC_DEFAULT_REDIS_PASSWORD", "bundled_pw")

    sec = load_secrets()
    # Real user value in SK/sk.json is preserved over TLMC_DEFAULT_* and orphan TLMC_PG_PASSWORD.
    assert sec.pg_url.get_secret_value() == "postgresql://real_u:real_p@custom-pg:5432/tlmc"
    # Placeholder CHANGE_ME value in SK/sk.json falls back to bundled container defaults.
    assert sec.redis_url.get_secret_value() == "redis://:bundled_pw@redis:6379/0"

    # Explicit TLMC_PG_URL / TLMC_PG_HOST still overrides everything.
    monkeypatch.setenv("TLMC_PG_HOST", "override-host")
    sec2 = load_secrets()
    assert sec2.pg_url.get_secret_value() == "postgresql://tlmc:ignored-without-host@override-host:5432/tlmc"


def test_rework_defaults_and_effective_mode():
    from tlmc.config import ReworkCfg

    cfg = ReworkCfg()
    assert (cfg.enabled, cfg.detect, cfg.resubmit_strategy) == (True, "closed", "new_pr")
    assert cfg.max_submissions_per_problem == 10 and cfg.poll_minutes == 10
    assert cfg.effective_mode("auto") == "auto"
    assert cfg.effective_mode("manual") == "manual"
    assert ReworkCfg(mode="manual").effective_mode("auto") == "manual"
    assert ReworkCfg(mode="auto").effective_mode("manual") == "auto"


def test_rework_rejects_bad_values():
    from tlmc.config import ReworkCfg

    with pytest.raises(ValidationError):
        ReworkCfg(max_submissions_per_problem=0)
    with pytest.raises(ValidationError):
        ReworkCfg(detect="always")
    with pytest.raises(ValidationError):
        ReworkCfg(resubmit_strategy="force")
    with pytest.raises(ValidationError):
        ReworkCfg(poll_minutes=0)
