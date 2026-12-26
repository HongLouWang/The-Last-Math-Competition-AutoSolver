import base64
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from tlmc.accounts.adapters.agy import AgyAdapter
from tlmc.accounts.adapters.base import jwt_exp_utc
from tlmc.accounts.adapters.claudecode import ClaudeCodeAdapter
from tlmc.accounts.adapters.codex import CodexAdapter
from tlmc.accounts.adapters.github import GitHubAdapter
from tlmc.accounts.adapters.mcode import MCodeAdapter
from tlmc.accounts.adapters.opencode import OpenCodeAdapter
from tlmc.accounts.adapters.zcode import ZCodeAdapter
from tlmc.accounts.models import AccountRecord, AuthRevokedError
from tlmc.proc import CmdResult


def _make_jwt(exp: datetime, sub: str = "user_1") -> str:
    hdr = base64.urlsafe_b64encode(b'{"alg":"none"}').decode().rstrip("=")
    body = base64.urlsafe_b64encode(json.dumps({"exp": int(exp.timestamp()), "sub": sub}).encode()).decode().rstrip("=")
    return f"{hdr}.{body}.sig"


def _dummy_account(provider: str) -> AccountRecord:
    return AccountRecord(
        id=uuid.uuid4(),
        name=f"{provider}-1",
        provider_id=provider,
        auth_method="cli_oauth",
        region=None,
        subject=None,
        priority=100,
        status="active",
        status_reason=None,
        cooldown_until=None,
        consecutive_rate_limits=0,
        max_concurrent=2,
        weekly_min=None,
        five_hour_min=None,
        daily_token_limit=None,
        weekly_token_limit=None,
        daily_budget_usd=None,
        weekly_budget_usd=None,
        daily_request_limit=None,
        encrypted_credentials="v1:default:a:b",
        credentials_sha256="0" * 64,
        credentials_version=1,
        token_expires_at=None,
        last_refreshed_at=None,
        last_quota_at=None,
        last_used_at=None,
    )


def test_codex_oauth_refresh_rotation_and_wham_usage_probe(tmp_path: Path):
    now = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)
    soon_jwt = _make_jwt(now + timedelta(minutes=5))
    fresh_jwt = _make_jwt(now + timedelta(hours=1))

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "https://auth.openai.com/oauth/token":
            payload = json.loads(request.content.decode())
            assert payload["grant_type"] == "refresh_token"
            assert payload["client_id"] == "app_EMoamEEZ73f0CkXaXp7hrann"
            assert payload["refresh_token"] == "rt_old"
            return httpx.Response(200, json={"access_token": fresh_jwt, "refresh_token": "rt_new"})
        if str(request.url) == "https://chatgpt.com/backend-api/wham/usage":
            assert request.headers["ChatGPT-Account-Id"] == "acct_abc"
            return httpx.Response(200, json={
                "rate_limit": {
                    "primary_window": {"used_percent": 25, "reset_at": int((now + timedelta(hours=3)).timestamp())},
                    "secondary_window": {"used_percent": 40, "reset_at": int((now + timedelta(days=4)).timestamp())},
                }
            })
        raise AssertionError(f"unexpected URL {request.url}")

    adapter = CodexAdapter(client=httpx.Client(transport=httpx.MockTransport(handler)))
    creds = {
        "auth_json": {
            "auth_mode": "chatgpt",
            "OPENAI_API_KEY": None,
            "tokens": {
                "access_token": soon_jwt,
                "refresh_token": "rt_old",
                "account_id": "acct_abc",
                "oauth_provenance": {"issuer": "https://auth.openai.com", "client_id": "app_EMoamEEZ73f0CkXaXp7hrann"},
            },
            "last_refresh": "2026-12-23T02:00:00Z",
        }
    }
    acct = _dummy_account("codex")
    home = tmp_path / "codex_home"
    adapter.materialize(home, creds)
    env = adapter.build_env(home, creds, {"PATH": "/usr/bin"})
    assert env["CODEX_HOME"] == str(home / ".codex")

    out = adapter.refresh_if_needed(acct, home, creds, now=now, lead_s=900)
    assert out.refreshed is True
    assert out.credentials["auth_json"]["tokens"]["refresh_token"] == "rt_new"
    assert out.token_expires_at == jwt_exp_utc(fresh_jwt)

    readings = adapter.probe_quota(acct, home, out.credentials)
    by_win = {r.window: r.remaining for r in readings}
    assert by_win == {"5h": 0.75, "weekly": 0.60}


def test_codex_refresh_invalid_grant_raises_auth_revoked(tmp_path: Path):
    now = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)
    client = httpx.Client(transport=httpx.MockTransport(
        lambda req: httpx.Response(400, json={"error": "invalid_grant"})
    ))
    adapter = CodexAdapter(client=client)
    creds = {
        "auth_json": {
            "auth_mode": "chatgpt",
            "tokens": {
                "access_token": _make_jwt(now + timedelta(minutes=2)),
                "refresh_token": "rt_revoked",
                "oauth_provenance": {"issuer": "https://auth.openai.com", "client_id": "cid"},
            },
        }
    }
    with pytest.raises(AuthRevokedError):
        adapter.refresh_if_needed(_dummy_account("codex"), tmp_path, creds, now=now, lead_s=900)


def test_agy_refresh_updates_token_from_usage_cli_and_parses_buckets(tmp_path: Path):
    now = datetime(2026, 12, 23, 3, 0, tzinfo=UTC)
    usage_fixture = Path("tests/fixtures/agy_usage.json").read_text(encoding="utf-8")

    def fake_runner(args, cwd=None, env=None, **kwargs):
        tok_path = Path(env["HOME"]) / ".gemini" / "antigravity-cli" / "antigravity-oauth-token-unified"
        session_path = Path(env["HOME"]) / ".gemini" / "antigravity-cli" / "antigravity-oauth-token-unified-session"
        assert session_path.is_file()
        data = json.loads(tok_path.read_text(encoding="utf-8"))
        data["token"]["access_token"] = "ya29.refreshed"
        data["token"]["expiry"] = "2026-12-23T05:00:00Z"
        tok_path.write_text(json.dumps(data), encoding="utf-8")
        return CmdResult(args, 0, usage_fixture, "", False, False, now, now)

    adapter = AgyAdapter(runner=fake_runner)
    creds = {
        "oauth_unified": {
            "token": {"access_token": "ya29.old", "refresh_token": "1//rt", "expiry": "2026-12-23T03:05:00Z"},
            "id_token_email": "alice@example.com",
        }
    }
    home = tmp_path / "agy_home"
    adapter.materialize(home, creds)
    acct = _dummy_account("agy")
    out = adapter.refresh_if_needed(acct, home, creds, now=now, lead_s=900)
    assert out.refreshed is True
    assert out.credentials["oauth_unified"]["token"]["access_token"] == "ya29.refreshed"
    assert out.subject == "alice@example.com"
    readings = adapter.probe_quota(acct, home, out.credentials)
    assert {r.window for r in readings} == {"5h", "weekly"}


def test_github_rate_limit_and_token_expiration_header():
    reset_epoch = int(datetime(2026, 12, 23, 4, 0, tzinfo=UTC).timestamp())
    client = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(
        200,
        headers={"github-authentication-token-expiration": "2027-02-01 00:00:00 UTC"},
        json={
            "resources": {
                "core": {"limit": 5000, "remaining": 4000, "reset": reset_epoch},
                "graphql": {"limit": 5000, "remaining": 4500, "reset": reset_epoch},
            }
        },
    )))
    adapter = GitHubAdapter(client=client)
    creds = {"token": "github_pat_123", "github_id": "HongLouWang", "fork_repo": "HongLouWang/The-Last-Math-Competition"}
    acct = _dummy_account("github")
    out = adapter.refresh_if_needed(acct, None, creds, now=datetime(2026, 12, 23, 3, 0, tzinfo=UTC), force=True)
    assert out.token_expires_at == datetime(2027, 2, 1, 0, 0, tzinfo=UTC)
    readings = adapter.probe_quota(acct, None, creds)
    assert {r.window: r.remaining for r in readings} == {"1h_core": 0.8, "1h_graphql": 0.9}


def test_zcode_adapter_materializes_env_and_probes_glm_quota(tmp_path: Path):
    glm_fixture = json.loads(Path("tests/fixtures/glm_quota.json").read_text(encoding="utf-8"))
    client = httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=glm_fixture)))
    adapter = ZCodeAdapter(client=client)
    creds = {
        "credentials_json": {"oauth:active_provider": "enc_1"},
        "provider_config_json": {"default": "zai"},
        "zai_api_key": "zai_key_1",
    }
    home = tmp_path / "zcode_home"
    adapter.materialize(home, creds)
    env = adapter.build_env(home, creds, {"PATH": "/usr/bin", "ZCODE_CREDENTIAL_SECRET_FILE": "/run/sec"})
    assert env["ZCODE_DATA_BASE_DIR"] == str(home)
    assert env["ZCODE_HOME"] == str(home / ".zcode")
    readings = adapter.probe_quota(_dummy_account("zcode"), home, creds)
    assert {r.window for r in readings} == {"5h", "weekly"}


def test_opencode_mcode_claudecode_adapters_materialize_env_and_sync_back(tmp_path: Path):
    # OpenCode
    oc = OpenCodeAdapter()
    oc_home = tmp_path / "oc"
    oc_creds = {"auth_json": {"anthropic": {"email": "oc@example.com"}}, "api_key": "oc_key"}
    oc.materialize(oc_home, oc_creds)
    oc_env = oc.build_env(oc_home, oc_creds, {"PATH": "/usr/bin"})
    assert oc_env["OPENCODE_DATA_DIR"] == str(oc_home / ".local" / "share" / "opencode")
    assert oc_env["OPENCODE_API_KEY"] == "oc_key"
    assert oc.infer_subject(oc_creds) == "oc@example.com"
    (oc_home / ".local" / "share" / "opencode" / "auth.json").write_text(
        json.dumps({"anthropic": {"email": "updated@example.com"}}),
        encoding="utf-8",
    )
    assert oc.extract_from_sandbox(oc_home, oc_creds)["auth_json"]["anthropic"]["email"] == "updated@example.com"
    assert {r.window for r in oc.probe_quota(_dummy_account("opencode"), oc_home, oc_creds)} == {"5h", "weekly"}

    # MCode
    mc = MCodeAdapter()
    mc_home = tmp_path / "mc"
    mc_creds = {"auth_json": {"email": "mc@example.com"}, "credentials_json": {}, "api_key": "mc_key"}
    mc.materialize(mc_home, mc_creds)
    mc_env = mc.build_env(mc_home, mc_creds, {"PATH": "/usr/bin"})
    assert mc_env["MINIMAX_DATA_DIR"] == str(mc_home / ".minimax")
    assert mc_env["MCODE_PROVIDER_API_KEY"] == "mc_key"
    assert mc.infer_subject(mc_creds) == "mc@example.com"
    assert mc.extract_from_sandbox(mc_home, mc_creds)["auth_json"]["email"] == "mc@example.com"
    assert {r.window for r in mc.probe_quota(_dummy_account("mcode"), mc_home, mc_creds)} == {"5h", "weekly"}

    # Claude Code
    cc = ClaudeCodeAdapter()
    cc_home = tmp_path / "cc"
    exp_ms = int(datetime(2027, 1, 1, 0, 0, tzinfo=UTC).timestamp() * 1000)
    cc_creds = {
        "credentials_json": {"claudeAiOauth": {"expiresAt": exp_ms, "subscriptionType": "max"}},
        "claude_json": {"oauthAccount": {"emailAddress": "cc@example.com"}},
        "oauth_token": "tok_oauth",
    }
    cc.materialize(cc_home, cc_creds)
    cc_env = cc.build_env(cc_home, cc_creds, {"PATH": "/usr/bin"})
    assert cc_env["CLAUDE_CONFIG_DIR"] == str(cc_home / ".claude")
    assert cc_env["CLAUDE_CODE_OAUTH_TOKEN"] == "tok_oauth"
    assert cc.infer_subject(cc_creds) == "cc@example.com"
    assert cc.infer_expiry(cc_creds) == datetime(2027, 1, 1, 0, 0, tzinfo=UTC)
    assert cc.extract_from_sandbox(cc_home, cc_creds)["credentials_json"]["claudeAiOauth"]["subscriptionType"] == "max"
    assert {r.window for r in cc.probe_quota(_dummy_account("claudecode"), cc_home, cc_creds)} == {"5h", "weekly"}
