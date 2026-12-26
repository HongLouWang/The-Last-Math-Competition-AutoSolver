import uuid
from pathlib import Path

from tlmc.accounts.models import AccountLease, AccountRecord
from tlmc.agents.agy import AgyRunner
from tlmc.agents.claudecode import ClaudeCodeRunner
from tlmc.agents.codex import CodexRunner
from tlmc.agents.mcode import MCodeRunner
from tlmc.agents.opencode import OpenCodeRunner
from tlmc.agents.zcode import ZCodeRunner
from tlmc.config import load_settings, repo_root
from tlmc.wiring import CLI_LABELS, runner_for_lease


def test_runner_for_lease_supports_all_six_clis(tmp_path: Path):
    settings = load_settings(repo_root() / "config.example.json")
    expected = {
        "zcode": ("zai_sub", ZCodeRunner),
        "agy": ("agy", AgyRunner),
        "codex": ("codex_sub", CodexRunner),
        "opencode": ("deepseek", OpenCodeRunner),
        "mcode": ("minimax_sub", MCodeRunner),
        "claudecode": ("claude_sub", ClaudeCodeRunner),
    }
    assert set(CLI_LABELS) == set(expected)

    for cli, (prov_id, runner_cls) in expected.items():
        acct = AccountRecord(
            id=uuid.uuid4(),
            name=f"{cli}-1",
            provider_id=prov_id,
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
        lease = AccountLease(
            lease_id="l1",
            account=acct,
            coding_agent=cli,  # type: ignore[arg-type]
            provider_id=prov_id,
            provider_kind="subscription" if prov_id != "deepseek" else "metered_api",
            agent_profile=f"prof-{cli}",
            model="test-model",
            thinking_effort=None,
            sandbox_home=tmp_path,
            env_overrides={},
            credentials={},
        )
        lr = runner_for_lease(settings, lease)
        assert isinstance(lr, runner_cls)
        assert lr.name == cli
