"""Tests for inference-only accounts_ops and dedicated github_ops control RPC handlers."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import fakeredis
import pytest
from sqlalchemy import create_engine, event

from tlmc.config import load_settings, repo_root
from tlmc.control import register_all
from tlmc.control.registry import ACTIONS, ControlError
from tlmc.db.models import Base
from tlmc.db.session import session_scope
from tlmc.redis_state import RedisState
from tlmc.routing.cache import RoutingSnapshotCache
from tlmc.routing.presets import seed_builtin_routing


@pytest.fixture
def acct_ctx(tmp_path: Path):
    register_all()
    eng = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})

    @event.listens_for(eng, "connect")
    def _fk(c, _):
        c.cursor().execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(eng)
    with session_scope(eng) as s:
        seed_builtin_routing(s)
    rs = RedisState(fakeredis.FakeRedis())
    settings = load_settings(repo_root() / "config.example.json")
    return SimpleNamespace(
        engine=eng,
        redis_state=rs,
        settings=settings,
        settings_fn=lambda: settings,
        routing_cache=RoutingSnapshotCache(eng, rs),
        secrets_path=tmp_path / "sk.json",
        sandboxes_dir=tmp_path / "accounts",
        ambient_home=tmp_path / "home",
    )


def test_zai_sub_coding_plan_account_and_dedicated_github_account_crud(acct_ctx, monkeypatch):
    create_acct = ACTIONS["accounts.create"]
    res = create_acct.handler(
        acct_ctx,
        create_acct.model(
            name="zai-plan-1",
            provider_id="zai_sub",
            auth_method="coding_plan_key",
            coding_plan_key="zai-cp-secret",
            region="global",
            weekly_min=0.05,
            five_hour_min=0.10,
        ),
        "sess-1",
    )
    acct = res["account"]
    assert acct["provider_id"] == "zai_sub"
    assert acct["provider_kind"] == "subscription"
    assert acct["auth_method"] == "coding_plan_key"
    assert acct["region"] == "global"
    assert set(acct["compatible_agents"]) == {"zcode", "opencode", "mcode"}
    assert "roles" not in acct
    assert "pricing" not in acct
    assert "zai-cp-secret" not in str(acct)

    # accounts.list filters by provider_id and always returns mode="managed"
    list_act = ACTIONS["accounts.list"]
    listed = list_act.handler(acct_ctx, list_act.model(provider_id="zai_sub"), "sess-1")
    assert listed["mode"] == "managed"
    assert len(listed["accounts"]) == 1
    assert listed["accounts"][0]["name"] == "zai-plan-1"

    # accounts.update updates priority, limits, budgets, region, and rotates key
    upd_act = ACTIONS["accounts.update"]
    updated = upd_act.handler(
        acct_ctx,
        upd_act.model(
            name="zai-plan-1",
            priority=50,
            max_concurrent=4,
            region="cn",
            daily_budget_usd=25.0,
            weekly_budget_usd=100.0,
            coding_plan_key="zai-cp-rotated",
        ),
        "sess-1",
    )
    u_acct = updated["account"]
    assert u_acct["priority"] == 50
    assert u_acct["max_concurrent"] == 4
    assert u_acct["region"] == "cn"
    assert u_acct["daily_budget_usd"] == 25.0
    assert u_acct["weekly_budget_usd"] == 100.0
    assert "zai-cp-rotated" not in str(u_acct)

    # accounts.disable and accounts.enable
    dis_act = ACTIONS["accounts.disable"]
    disabled = dis_act.handler(acct_ctx, dis_act.model(name="zai-plan-1", reason="maintenance"), "sess-1")
    assert disabled["account"]["status"] == "disabled"
    assert disabled["account"]["status_reason"] == "maintenance"

    en_act = ACTIONS["accounts.enable"]
    enabled = en_act.handler(acct_ctx, en_act.model(name="zai-plan-1"), "sess-1")
    assert enabled["account"]["status"] == "active"

    # accounts.get returns account details without secrets
    get_act = ACTIONS["accounts.get"]
    got = get_act.handler(acct_ctx, get_act.model(name="zai-plan-1"), "sess-1")
    assert got["account"]["name"] == "zai-plan-1"
    assert "zai-cp-rotated" not in str(got)

    # accounts.test_connection probes against provider config
    monkeypatch.setattr(
        "tlmc.control.accounts_ops.probe_api_connection",
        lambda provider, api_key, **kw: {
            "ok": True,
            "status_code": 200,
            "latency_ms": 12,
            "endpoint": kw.get("base_url") or "https://api.z.ai/api/paas/v4",
            "model": None,
            "message": "HTTP 200 OK",
        },
    )
    tc_act = ACTIONS["accounts.test_connection"]
    tc_res = tc_act.handler(acct_ctx, tc_act.model(name="zai-plan-1"), "sess-1")
    assert tc_res["ok"] is True

    # Dedicated GitHub account CRUD
    gh_create = ACTIONS["github.create"]
    gh_res = gh_create.handler(
        acct_ctx,
        gh_create.model(
            name="gh-primary",
            github_id="alice",
            fork_repo="alice/The-Last-Math-Competition",
            token="ghp_secret_pat",
            can_sync=True,
            can_submit=True,
        ),
        "sess-1",
    )
    gh = gh_res["github_account"]
    assert gh["name"] == "gh-primary"
    assert gh["github_id"] == "alice"
    assert gh["fork_repo"] == "alice/The-Last-Math-Competition"
    assert gh["can_sync"] is True
    assert gh["can_submit"] is True
    assert "ghp_secret_pat" not in str(gh)
    assert "encrypted_token" not in gh
    assert "token" not in gh

    gh_list = ACTIONS["github.list"]
    listed_gh = gh_list.handler(acct_ctx, gh_list.model(), "sess-1")
    assert listed_gh["upstream_repo"] == acct_ctx.settings.upstream_repo
    assert len(listed_gh["items"]) == 1
    assert "ghp_secret_pat" not in str(listed_gh)

    gh_upd = ACTIONS["github.update"]
    updated_gh = gh_upd.handler(
        acct_ctx,
        gh_upd.model(name="gh-primary", priority=10, max_concurrent=4, can_submit=False),
        "sess-1",
    )
    assert updated_gh["github_account"]["priority"] == 10
    assert updated_gh["github_account"]["max_concurrent"] == 4
    assert updated_gh["github_account"]["can_submit"] is False

    gh_dis = ACTIONS["github.disable"]
    dis_gh = gh_dis.handler(acct_ctx, gh_dis.model(name="gh-primary", reason="paused"), "sess-1")
    assert dis_gh["github_account"]["status"] == "disabled"

    gh_en = ACTIONS["github.enable"]
    en_gh = gh_en.handler(acct_ctx, gh_en.model(name="gh-primary"), "sess-1")
    assert en_gh["github_account"]["status"] == "active"

    # github.test uses GitHubAccountPool.test_token
    monkeypatch.setattr(
        "tlmc.github_pool.GitHubAccountPool.test_token",
        lambda self, token, github_id=None, fork_repo=None, **kw: {
            "ok": True,
            "login": "alice",
            "github_id_matches": True,
            "rate_limit_remaining": 4999,
            "rate_limit_limit": 5000,
            "rate_limit_reset_at": None,
            "fork_accessible": True,
        },
    )
    gh_test = ACTIONS["github.test"]
    test_res = gh_test.handler(acct_ctx, gh_test.model(name="gh-primary"), "sess-1")
    assert test_res["ok"] is True
    assert test_res["login"] == "alice"

    gh_rm = ACTIONS["github.remove"]
    rm_res = gh_rm.handler(acct_ctx, gh_rm.model(name="gh-primary"), "sess-1")
    assert rm_res["removed"] == "gh-primary"


def test_account_remove_in_use_by_profile_accounts_and_force(acct_ctx):
    p_create = ACTIONS["providers.create"]
    p_create.handler(
        acct_ctx,
        p_create.model(
            id="deepseek",
            display_name="DeepSeek",
            protocol="openai_chat",
            base_url="https://api.deepseek.com/v1",
        ),
        "sess-1",
    )

    a_create = ACTIONS["accounts.create"]
    a_create.handler(
        acct_ctx,
        a_create.model(
            name="ds-key-1",
            provider_id="deepseek",
            api_key="sk-ds-secret",
            daily_budget_usd=10.0,
        ),
        "sess-1",
    )

    prof_create = ACTIONS["profiles.create"]
    prof_create.handler(
        acct_ctx,
        prof_create.model(
            name="ds-pinned-prof",
            coding_agent="opencode",
            provider_id="deepseek",
            model_id="deepseek-reasoner",
            allowed_accounts=["ds-key-1"],
        ),
        "sess-1",
    )

    a_rm = ACTIONS["accounts.remove"]
    with pytest.raises(ControlError) as exc:
        a_rm.handler(acct_ctx, a_rm.model(name="ds-key-1", force=False), "sess-1")
    assert exc.value.status == 409
    assert exc.value.code == "in_use"

    rm_ok = a_rm.handler(acct_ctx, a_rm.model(name="ds-key-1", force=True), "sess-1")
    assert rm_ok["removed"] == "ds-key-1"


def test_accounts_import_ambient_imports_inference_and_github(acct_ctx):
    home = acct_ctx.ambient_home
    (home / ".codex").mkdir(parents=True)
    (home / ".codex" / "auth.json").write_text(
        json.dumps({"auth_mode": "chatgpt", "tokens": {"account_id": "acct-codex-1", "access_token": "tok"}}),
        encoding="utf-8",
    )
    acct_ctx.secrets_path.write_text(
        json.dumps({"github_token": "ghp_ambient_secret_123"}),
        encoding="utf-8",
    )

    imp_act = ACTIONS["accounts.import_ambient"]
    res = imp_act.handler(acct_ctx, imp_act.model(prefix="amb", overwrite=True), "sess-1")
    assert res["mode"] == "managed"
    assert res["count"] == 1
    assert res["imported"][0]["name"] == "amb-codex"
    assert res["imported"][0]["provider_id"] == "codex_sub"
    assert res["github_count"] == 1
    assert res["github_imported"][0]["name"] == "amb-github"
    assert "ghp_ambient_secret_123" not in str(res)
