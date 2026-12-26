import json
from pathlib import Path

import fakeredis
import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from sqlalchemy.schema import CreateIndex, CreateTable

from tlmc.accounts.crypto import generate_master_key
from tlmc.config import Settings, repo_root
from tlmc.control import register_all
from tlmc.control.registry import ACTIONS, ControlError
from tlmc.db.models import Base
from tlmc.db.session import session_scope
from tlmc.redis_state import RedisState
from tlmc.routing.cache import RoutingSnapshotCache
from tlmc.routing.presets import seed_builtin_routing


def dispatch(ctx, action: str, body: dict, actor: str):
    act = ACTIONS[action]
    return act.handler(ctx, act.model.model_validate(body), actor)


@pytest.fixture
def ctl_ctx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TLMC_VAR_DIR", str(tmp_path / "var"))
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        execution_options={"schema_translate_map": {"tlmc": None}},
    )
    with engine.begin() as conn:
        for table in [t for t in Base.metadata.sorted_tables if t.name != "agent_steps"]:
            ddl = (
                str(CreateTable(table).compile(engine))
                .replace("::jsonb", "")
                .replace("tlmc.", "")
                .replace("id BIGINT NOT NULL", "id INTEGER NOT NULL")
            )
            conn.exec_driver_sql(ddl)
            for idx in table.indexes:
                conn.exec_driver_sql(str(CreateIndex(idx).compile(engine)).replace("tlmc.", ""))
    with session_scope(engine) as s:
        seed_builtin_routing(s)
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text((repo_root() / "config.example.json").read_text(encoding="utf-8"), encoding="utf-8")
    sk_path = tmp_path / "sk.json"
    sk_path.write_text(
        json.dumps(
            {
                "pg_url": "postgresql://u:p@h/db",
                "redis_url": "redis://localhost/0",
                "account_master_key": generate_master_key(),
            }
        ),
        encoding="utf-8",
    )
    settings = Settings.model_validate(json.loads(cfg_path.read_text(encoding="utf-8")))
    rs = RedisState(fakeredis.FakeRedis())
    register_all()

    class _Ctx:
        pass

    ctx = _Ctx()
    ctx.engine = engine
    ctx.settings = settings
    ctx.settings_fn = lambda: Settings.model_validate(json.loads(cfg_path.read_text(encoding="utf-8")))
    ctx.redis_state = rs
    ctx.routing_cache = RoutingSnapshotCache(engine, rs)
    ctx.config_path = cfg_path
    ctx.secrets_path = sk_path
    ctx.sandboxes_dir = tmp_path / "accounts"
    return ctx


def test_control_accounts_create_enforces_subscription_only_and_supports_open_api(ctl_ctx):
    # codex_sub and claude_sub reject direct api_key creation
    with pytest.raises(ControlError) as e1:
        dispatch(ctl_ctx, "accounts.create", {"name": "cx1", "provider_id": "codex_sub", "api_key": "sk-no"}, "op")
    assert e1.value.status == 422

    with pytest.raises(ControlError) as e2:
        dispatch(ctl_ctx, "accounts.create", {"name": "cc1", "provider_id": "claude_sub", "api_key": "sk-ant-no"}, "op")
    assert e2.value.status == 422

    # claude_sub accepts subscription oauth_token
    res_cc = dispatch(
        ctl_ctx,
        "accounts.create",
        {"name": "claude-pro-1", "provider_id": "claude_sub", "oauth_token": "claude-sub-tok"},
        "op",
    )
    assert res_cc["account"]["provider_id"] == "claude_sub"
    assert res_cc["account"]["compatible_agents"] == ["claudecode"]
    assert "claude-sub-tok" not in json.dumps(res_cc)

    # Custom metered provider accepts api_key and is compatible with all 3 open CLIs
    dispatch(
        ctl_ctx,
        "providers.create",
        {
            "id": "deepseek",
            "display_name": "DeepSeek",
            "protocol": "openai_chat",
            "base_url": "https://api.deepseek.com/v1",
        },
        "op",
    )
    res_oa = dispatch(
        ctl_ctx,
        "accounts.create",
        {
            "name": "deepseek-prod",
            "provider_id": "deepseek",
            "api_key": "sk-ds-secret",
            "daily_budget_usd": 20.0,
        },
        "op",
    )
    acct = res_oa["account"]
    assert acct["provider_id"] == "deepseek"
    assert acct["compatible_agents"] == ["mcode", "opencode", "zcode"]
    assert acct["daily_budget_usd"] == 20.0
    assert "sk-ds-secret" not in json.dumps(res_oa)

    # Update budget via accounts.update
    res_upd = dispatch(
        ctl_ctx,
        "accounts.update",
        {"name": "deepseek-prod", "daily_budget_usd": 50.0},
        "op",
    )
    assert res_upd["account"]["daily_budget_usd"] == 50.0


def test_control_profiles_create_rejects_agy_suffix_with_thinking_effort(ctl_ctx):
    with pytest.raises(ControlError) as exc:
        dispatch(
            ctl_ctx,
            "profiles.create",
            {
                "name": "bad-agy",
                "coding_agent": "agy",
                "provider_id": "agy",
                "model_id": "gemini-4-carbon-high",
                "thinking_effort": "high",
            },
            "op",
        )
    assert exc.value.status == 422
    assert "tier suffix" in exc.value.detail
