import json
import uuid
from pathlib import Path

import fakeredis

from tlmc.accounts.models import AccountLease, AccountRecord
from tlmc.agents.agy import AgyRunner
from tlmc.agents.claudecode import ClaudeCodeRunner
from tlmc.agents.codex import CodexRunner
from tlmc.agents.mcode import MCodeRunner
from tlmc.agents.opencode import OpenCodeRunner
from tlmc.agents.zcode import ZCodeRunner
from tlmc.config import load_settings, repo_root
from tlmc.context import AppContext
from tlmc.redis_state import RedisState
from tlmc.wiring import (
    CLI_LABELS,
    build_quota_gate,
    runner_for_lease,
    runner_for_role,
    single_account_quota_provider,
)


def test_build_quota_gate_has_both_providers():
    ctx = AppContext(load_settings(repo_root() / "config.example.json"), None, None,
                     RedisState(fakeredis.FakeRedis()), None, None)
    gate = build_quota_gate(ctx)
    assert set(gate._probes) == {"glm", "gemini"}


def test_quota_gate_allows_unprobed_single_account_clis():
    ctx = AppContext(load_settings(repo_root() / "config.example.json"), None, None,
                     RedisState(fakeredis.FakeRedis()), None, None)
    gate = build_quota_gate(ctx)
    for cli in ("codex", "opencode", "mcode", "claudecode"):
        st = gate.check(single_account_quota_provider(cli), role="prover")
        assert st.ok is True
    assert single_account_quota_provider("zcode") == "glm"
    assert single_account_quota_provider("agy") == "gemini"


def test_runner_for_role_and_lease_supports_all_six_clis(tmp_path: Path):
    raw = json.loads((repo_root() / "config.example.json").read_text(encoding="utf-8"))
    expected = {
        "zcode": ZCodeRunner,
        "agy": AgyRunner,
        "codex": CodexRunner,
        "opencode": OpenCodeRunner,
        "mcode": MCodeRunner,
        "claudecode": ClaudeCodeRunner,
    }
    assert set(CLI_LABELS) == set(expected)

    for cli, runner_cls in expected.items():
        cfg_data = json.loads(json.dumps(raw))
        for role_k in ("triage", "prover", "reviewer"):
            cfg_data[role_k].pop("profile", None)
            cfg_data[role_k]["cli"] = cli
            cfg_data[role_k]["model"] = "test-model"
            cfg_data[role_k]["reasoning_level"] = None
            cfg_data[role_k]["effort"] = None
            cfg_data[role_k]["thinking_effort"] = None
        cfg_path = tmp_path / f"cfg-{cli}.json"
        cfg_path.write_text(json.dumps(cfg_data), encoding="utf-8")
        settings = load_settings(cfg_path)

        for role in ("triage", "prover", "reviewer"):
            r = runner_for_role(settings, role)
            assert isinstance(r, runner_cls)
            assert r.name == cli

        acct = AccountRecord(
            id=uuid.uuid4(),
            name=f"{cli}-1",
            provider=cli,
            subject=None,
            roles=["triage", "prover", "reviewer"],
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
            provider=cli,
            model="test-model",
            reasoning_level=None,
            effort=None,
            sandbox_home=tmp_path,
            env_overrides={},
            credentials={},
        )
        lr = runner_for_lease(settings, lease)
        assert isinstance(lr, runner_cls)
