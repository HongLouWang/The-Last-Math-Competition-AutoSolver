import json
from pathlib import Path

from tlmc.accounts.onboarding import default_roles_for, discover_ambient_entries


def test_discover_ambient_entries_reads_zai_agy_codex_sub_and_github(tmp_path: Path):
    home = tmp_path / "root"
    z_v2 = home / ".zcode" / "v2"
    z_v2.mkdir(parents=True)
    (z_v2 / "credentials.json").write_text(json.dumps({"oauth:active_provider": "zai"}), encoding="utf-8")
    (z_v2 / "provider_config.json").write_text(json.dumps({"p": 1}), encoding="utf-8")

    agy_dir = home / ".gemini" / "antigravity-cli"
    agy_dir.mkdir(parents=True)
    (agy_dir / "antigravity-oauth-token-unified").write_text(
        json.dumps({"token": {"access_token": "ya29.x", "refresh_token": "1//r"}, "id_token_email": "me@g.com"}),
        encoding="utf-8",
    )

    cx_dir = home / ".codex"
    cx_dir.mkdir(parents=True)
    (cx_dir / "auth.json").write_text(
        json.dumps({"auth_mode": "chatgpt", "tokens": {"access_token": "at", "refresh_token": "rt", "account_id": "acc_1"}}),
        encoding="utf-8",
    )

    sk = tmp_path / "sk.json"
    sk.write_text(json.dumps({"ZAI_API_KEY": "zai_k", "github_token": "ghp_tok"}), encoding="utf-8")

    entries = discover_ambient_entries(home, sk, "HongLouWang", "HongLouWang/The-Last-Math-Competition", prefix="amb")
    by_prov = {e.provider: e for e in entries}
    assert set(by_prov) == {"zai", "agy", "codex_sub", "github"}
    assert by_prov["zai"].credentials["zai_api_key"] == "zai_k"
    assert by_prov["zai"].roles == ["triage", "prover"]
    assert by_prov["agy"].subject == "me@g.com"
    assert by_prov["codex_sub"].subject == "acc_1"
    assert by_prov["github"].roles == ["sync", "submit"]
    assert default_roles_for("github", has_fork=False) == ["sync"]


def test_discover_ambient_entries_reads_minimax_and_claude_sub_and_skips_codex_apikey(tmp_path: Path):
    home = tmp_path / "root"
    (home / ".codex").mkdir(parents=True)
    (home / ".codex" / "auth.json").write_text(json.dumps({"auth_mode": "apikey", "OPENAI_API_KEY": "sk-no"}), encoding="utf-8")

    (home / ".minimax").mkdir(parents=True)
    (home / ".minimax" / "auth.json").write_text(json.dumps({"email": "m@minimax.io"}), encoding="utf-8")

    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {"subscriptionType": "pro"}}), encoding="utf-8")
    (home / ".claude.json").write_text(json.dumps({"oauthAccount": {"emailAddress": "c@anthropic.com"}}), encoding="utf-8")

    sk = tmp_path / "missing-sk.json"
    entries = discover_ambient_entries(home, sk, "HongLouWang", "HongLouWang/The-Last-Math-Competition", prefix="amb")
    by_prov = {e.provider: e for e in entries}
    assert set(by_prov) == {"minimax", "claude_sub"}
    assert by_prov["minimax"].roles == ["triage", "prover", "reviewer"]
    assert by_prov["claude_sub"].subject == "c@anthropic.com"
    assert by_prov["claude_sub"].roles == ["triage", "prover", "reviewer"]
