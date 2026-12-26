import json
from pathlib import Path

from tlmc.accounts.onboarding import discover_ambient_entries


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

    inf_entries, gh_entries = discover_ambient_entries(
        home, sk, "HongLouWang", "HongLouWang/The-Last-Math-Competition", prefix="amb"
    )
    by_prov = {e.provider_id: e for e in inf_entries}
    assert set(by_prov) == {"zai_sub", "agy", "codex_sub"}
    assert by_prov["zai_sub"].credentials["zai_api_key"] == "zai_k"
    assert by_prov["agy"].subject == "me@g.com"
    assert by_prov["codex_sub"].subject == "acc_1"
    assert len(gh_entries) == 1
    assert gh_entries[0]["github_id"] == "HongLouWang"
    assert gh_entries[0]["can_sync"] is True
    assert gh_entries[0]["can_submit"] is True


def test_discover_ambient_entries_reads_minimax_and_claude_sub_and_skips_codex_apikey(tmp_path: Path):
    home = tmp_path / "root"
    (home / ".codex").mkdir(parents=True)
    (home / ".codex" / "auth.json").write_text(
        json.dumps({"auth_mode": "apikey", "OPENAI_API_KEY": "sk-no"}), encoding="utf-8"
    )

    (home / ".minimax").mkdir(parents=True)
    (home / ".minimax" / "auth.json").write_text(json.dumps({"email": "m@minimax.io"}), encoding="utf-8")

    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / ".credentials.json").write_text(
        json.dumps({"claudeAiOauth": {"subscriptionType": "pro"}}), encoding="utf-8"
    )
    (home / ".claude.json").write_text(json.dumps({"oauthAccount": {"emailAddress": "c@anthropic.com"}}), encoding="utf-8")

    sk = tmp_path / "missing-sk.json"
    inf_entries, gh_entries = discover_ambient_entries(
        home, sk, "HongLouWang", "HongLouWang/The-Last-Math-Competition", prefix="amb"
    )
    by_prov = {e.provider_id: e for e in inf_entries}
    assert set(by_prov) == {"minimax_sub", "claude_sub"}
    assert by_prov["claude_sub"].subject == "c@anthropic.com"
    assert gh_entries == []
