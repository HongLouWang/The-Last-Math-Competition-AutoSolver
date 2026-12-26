"""Tests for slimmed config_store, provider model discovery, providers_ops, and routing_ops."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import fakeredis
import httpx
import pytest
from sqlalchemy import create_engine, event

from tlmc import config_store as cs
from tlmc.accounts import connection_test as ct
from tlmc.config import load_settings, repo_root
from tlmc.control import providers_ops, routing_ops  # noqa: F401
from tlmc.control.registry import ACTIONS, ControlError
from tlmc.db.models import Base
from tlmc.db.session import session_scope
from tlmc.redis_state import RedisState
from tlmc.routing.cache import RoutingSnapshotCache
from tlmc.routing.presets import seed_builtin_routing


@pytest.fixture
def ctl_ctx(tmp_path: Path):
    eng = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})

    @event.listens_for(eng, "connect")
    def _fk(c, _):
        c.cursor().execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(eng)
    with session_scope(eng) as s:
        seed_builtin_routing(s)
    rs = RedisState(fakeredis.FakeRedis())
    settings = load_settings(repo_root() / "config.example.json")
    cache = RoutingSnapshotCache(eng, rs)
    return SimpleNamespace(
        engine=eng,
        redis_state=rs,
        settings=settings,
        settings_fn=lambda: settings,
        routing_cache=cache,
        secrets_path=tmp_path / "sk.json",
    )


def test_config_store_slimmed_editable_and_protected(tmp_path: Path):
    cfg_path = tmp_path / "config.json"
    shutil.copy(repo_root() / "config.example.json", cfg_path)

    s = cs.schema()
    assert "triage.batch_size" in s["editable"]
    assert "accounts.quota_cache_seconds" in s["editable"]
    assert "accounts.refresh_" in s["protected"]
    assert "accounts.rate_limit_" in s["protected"]

    # Legacy removed keys must be rejected as not_editable
    for legacy_key in ("agent_profiles", "prover.model", "reviewer.model", "quota.weekly_min", "github_id", "fork_repo"):
        assert legacy_key not in s["editable"]
        assert legacy_key not in s["protected"]
        with pytest.raises(cs.ConfigError) as exc:
            cs.apply_patch(None, {legacy_key: "x"}, "sess-1", path=cfg_path)
        assert exc.value.code == "not_editable"

    # Editable accounts.quota_cache_seconds works without confirm
    out = cs.apply_patch(None, {"accounts.quota_cache_seconds": 90, "triage.batch_size": 20}, "sess-1", path=cfg_path)
    assert out["changed"]["accounts.quota_cache_seconds"][1] == 90
    assert out["changed"]["triage.batch_size"][1] == 20

    # Protected accounts.refresh_* and accounts.rate_limit_* require confirm + reason
    with pytest.raises(cs.ConfigError) as exc:
        cs.apply_patch(None, {"accounts.refresh_interval_seconds": 120}, "sess-1", path=cfg_path)
    assert exc.value.code == "confirm_required"

    with pytest.raises(cs.ConfigError) as exc:
        cs.apply_patch(None, {"accounts.rate_limit_cooldown_seconds": 60}, "sess-1", path=cfg_path)
    assert exc.value.code == "confirm_required"

    out_prot = cs.apply_patch(
        None,
        {"accounts.refresh_interval_seconds": 120, "accounts.rate_limit_cooldown_seconds": 60},
        "sess-1",
        confirm=True,
        reason="tune timers",
        path=cfg_path,
    )
    assert out_prot["changed"]["accounts.refresh_interval_seconds"][1] == 120
    data = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert data["accounts"]["rate_limit_cooldown_seconds"] == 60


def test_discover_provider_models_and_probe_by_protocol():
    seen: list[tuple[str, str, dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, str(request.url), dict(request.headers)))
        url = str(request.url)
        if "anthropic.com" in url:
            assert request.headers["x-api-key"] == "sk-ant"
            assert request.headers["anthropic-version"] == "2023-06-01"
            assert request.headers["x-custom"] == "yes"
            return httpx.Response(200, json={"data": [{"id": "claude-opus-4-6"}, {"id": "claude-sonnet-4-6"}]})
        if "googleapis.com" in url:
            assert request.headers["x-goog-api-key"] == "gem-key"
            return httpx.Response(
                200,
                json={"models": [{"name": "models/gemini-2.5-pro"}, {"name": "models/gemini-2.5-flash"}]},
            )
        assert request.headers["authorization"] == "Bearer sk-oai"
        return httpx.Response(200, json={"data": [{"id": "deepseek-reasoner"}, {"id": "deepseek-chat"}]})

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as client:
        oai_models = ct.discover_provider_models(
            "openai_chat",
            "https://api.deepseek.com/v1",
            "sk-oai",
            client=client,
        )
        assert oai_models == ["deepseek-reasoner", "deepseek-chat"]

        ant_models = ct.discover_provider_models(
            "anthropic_messages",
            "https://api.anthropic.com",
            "sk-ant",
            custom_headers={"X-Custom": "yes"},
            client=client,
        )
        assert ant_models == ["claude-opus-4-6", "claude-sonnet-4-6"]
        assert any(u == "https://api.anthropic.com/v1/models" for _, u, _ in seen)

        gem_models = ct.discover_provider_models(
            "gemini",
            "https://generativelanguage.googleapis.com/v1beta",
            "gem-key",
            client=client,
        )
        assert gem_models == ["gemini-2.5-pro", "gemini-2.5-flash"]

        probe = ct.probe_api_connection(
            "deepseek",
            "sk-oai",
            protocol="openai_chat",
            base_url="https://api.deepseek.com/v1",
            custom_headers={"X-Title": "TLMC"},
            client=client,
        )
        assert probe["ok"] is True
        assert probe["status_code"] == 200


def test_providers_crud_and_six_rate_model_pricing_preserves_explicit_zero(ctl_ctx, monkeypatch):
    cap_act = ACTIONS["routing.capabilities"]
    caps = cap_act.handler(ctl_ctx, cap_act.model(), "sess-1")
    assert "deepseek" in {p["preset_id"] for p in caps["metered_presets"]}
    assert "coding_agents" in caps
    assert "open_coding_agents" in caps
    assert "native_thinking_efforts" in caps
    assert "agy_tier_suffixes" in caps
    assert "builtin_proprietary_locks" in caps
    assert "builtin_providers" in caps

    c_act = ACTIONS["providers.create"]
    created = c_act.handler(
        ctl_ctx,
        c_act.model(
            id="openrouter",
            display_name="OpenRouter",
            protocol="openai_chat",
            base_url="https://openrouter.ai/api/v1",
            custom_headers={"X-Title": "TLMC"},
        ),
        "sess-1",
    )
    assert created["provider"]["id"] == "openrouter"

    u_act = ACTIONS["providers.update"]
    updated = u_act.handler(
        ctl_ctx,
        u_act.model(id="openrouter", display_name="OpenRouter AI", enabled=True),
        "sess-1",
    )
    assert updated["provider"]["display_name"] == "OpenRouter AI"

    m_act = ACTIONS["providers.upsert_model"]
    upserted = m_act.handler(
        ctl_ctx,
        m_act.model(
            provider_id="openrouter",
            model_id="deepseek/deepseek-r1",
            input_per_1m_usd=0.55,
            output_per_1m_usd=2.19,
            cache_hit_per_1m_usd=0.14,
            cache_miss_per_1m_usd=None,
            cache_write_30m_per_1m_usd=0.0,
            cache_write_12h_per_1m_usd=0.55,
        ),
        "sess-1",
    )
    m = upserted["model"]
    assert m["cache_write_30m_per_1m_usd"] == 0.0
    assert m["cache_write_12h_per_1m_usd"] == 0.55
    assert m["cache_miss_per_1m_usd"] is None

    # Discover models merges new models without clobbering existing pricing
    monkeypatch.setattr(
        "tlmc.control.providers_ops.discover_provider_models",
        lambda protocol, base_url, api_key, custom_headers=None: [
            "deepseek/deepseek-r1",
            "anthropic/claude-opus-4.6",
        ],
    )
    disc_act = ACTIONS["providers.discover_models"]
    disc = disc_act.handler(
        ctl_ctx,
        disc_act.model(provider_id="openrouter", api_key="sk-or-test", save=True),
        "sess-1",
    )
    assert disc["discovered"] == ["deepseek/deepseek-r1", "anthropic/claude-opus-4.6"]
    assert disc["added_count"] == 1
    by_mid = {item["model_id"]: item for item in disc["models"]}
    assert by_mid["deepseek/deepseek-r1"]["cache_write_30m_per_1m_usd"] == 0.0
    assert "anthropic/claude-opus-4.6" in by_mid

    # providers.list includes models, accounts_count, profiles_count
    l_act = ACTIONS["providers.list"]
    listed = l_act.handler(ctl_ctx, l_act.model(), "sess-1")
    or_item = next(p for p in listed["items"] if p["id"] == "openrouter")
    assert or_item["accounts_count"] == 0
    assert or_item["profiles_count"] == 0
    assert len(or_item["models"]) == 2

    # Delete model succeeds when unused
    dm_act = ACTIONS["providers.delete_model"]
    dm_res = dm_act.handler(
        ctl_ctx,
        dm_act.model(provider_id="openrouter", model_id="anthropic/claude-opus-4.6"),
        "sess-1",
    )
    assert dm_res["deleted"]["model_id"] == "anthropic/claude-opus-4.6"

    # Built-in subscription provider cannot be deleted -> 409 in_use
    d_act = ACTIONS["providers.delete"]
    with pytest.raises(ControlError) as exc:
        d_act.handler(ctl_ctx, d_act.model(id="agy"), "sess-1")
    assert exc.value.status == 409
    assert exc.value.code == "in_use"


def test_profiles_roles_and_redacted_export_import_rpc(ctl_ctx):
    p_create = ACTIONS["providers.create"]
    p_create.handler(
        ctl_ctx,
        p_create.model(
            id="deepseek",
            display_name="DeepSeek",
            protocol="openai_chat",
            base_url="https://api.deepseek.com/v1",
        ),
        "sess-1",
    )

    prof_create = ACTIONS["profiles.create"]
    res = prof_create.handler(
        ctl_ctx,
        prof_create.model(
            name="ds-prover",
            coding_agent="opencode",
            provider_id="deepseek",
            model_id="deepseek-reasoner",
            thinking_effort="max",
            description="DeepSeek reasoner prover",
        ),
        "sess-1",
    )
    assert res["profile"]["model_id"] == "deepseek-reasoner"
    assert res["profile"]["provider_kind"] == "metered_api"

    # Model referenced by profile cannot be deleted -> 409 in_use
    dm_act = ACTIONS["providers.delete_model"]
    with pytest.raises(ControlError) as exc:
        dm_act.handler(
            ctl_ctx,
            dm_act.model(provider_id="deepseek", model_id="deepseek-reasoner"),
            "sess-1",
        )
    assert exc.value.status == 409
    assert exc.value.code == "in_use"

    # Update profile description & effort
    prof_upd = ACTIONS["profiles.update"]
    upd_res = prof_upd.handler(
        ctl_ctx,
        prof_upd.model(name="ds-prover", thinking_effort="high"),
        "sess-1",
    )
    assert upd_res["profile"]["thinking_effort"] == "high"
    assert upd_res["profile"]["model_id"] == "deepseek-reasoner"

    role_upd = ACTIONS["roles.update"]
    updated_role = role_upd.handler(
        ctl_ctx,
        role_upd.model(
            role="prover",
            steps=["ds-prover", "zcode-glm-max"],
            selection_policy="most_headroom",
            weekly_min=0.05,
            five_hour_min=0.12,
            timeout_hours=36.0,
        ),
        "sess-1",
    )
    assert updated_role["role"]["steps"] == ["ds-prover", "zcode-glm-max"]
    assert updated_role["role"]["effective_steps"] == ["ds-prover", "zcode-glm-max"]
    assert "available_slots" in updated_role["role"]

    # profiles.list shows referenced_by_roles
    prof_list = ACTIONS["profiles.list"]
    profs = prof_list.handler(ctl_ctx, prof_list.model(), "sess-1")["items"]
    ds_prof = next(p for p in profs if p["name"] == "ds-prover")
    assert ds_prof["referenced_by_roles"] == ["prover"]

    # roles.list includes all 4 roles and resolves rework -> triage effective_steps
    roles_list = ACTIONS["roles.list"]
    roles = roles_list.handler(ctl_ctx, roles_list.model(), "sess-1")["items"]
    assert [r["role"] for r in roles] == ["triage", "prover", "reviewer", "rework"]
    rework_role = next(r for r in roles if r["role"] == "rework")
    assert rework_role["follow_role"] == "triage"
    assert rework_role["effective_steps"] == ["zcode-glm-low"]

    # Referenced profile cannot be deleted -> 409 in_use
    prof_del = ACTIONS["profiles.delete"]
    with pytest.raises(ControlError) as exc:
        prof_del.handler(ctl_ctx, prof_del.model(name="ds-prover"), "sess-1")
    assert exc.value.status == 409
    assert exc.value.code == "in_use"

    # routing.export is strictly redacted
    exp_act = ACTIONS["routing.export"]
    exported = exp_act.handler(ctl_ctx, exp_act.model(), "sess-1")
    bundle = exported["bundle"]
    assert "accounts" not in bundle
    assert "github_accounts" not in bundle
    assert bundle["includes_encrypted_secrets"] is False
    assert any(p["name"] == "ds-prover" for p in bundle["profiles"])

    # routing.import rejects payloads containing accounts or github_accounts with 422 secrets_disallowed_over_rpc
    imp_act = ACTIONS["routing.import"]
    with pytest.raises(ControlError) as exc:
        imp_act.handler(
            ctl_ctx,
            imp_act.model(bundle={**bundle, "accounts": []}, overwrite=False),
            "sess-1",
        )
    assert exc.value.status == 422
    assert exc.value.code == "secrets_disallowed_over_rpc"

    with pytest.raises(ControlError) as exc:
        imp_act.handler(
            ctl_ctx,
            imp_act.model(bundle={**bundle, "github_accounts": []}, overwrite=False),
            "sess-1",
        )
    assert exc.value.status == 422
    assert exc.value.code == "secrets_disallowed_over_rpc"

    # Clean redacted bundle imports cleanly
    imp_res = imp_act.handler(ctl_ctx, imp_act.model(bundle=bundle, overwrite=True), "sess-1")
    assert imp_res["summary"]["profiles"] >= 1

    # routing.revisions lists recorded revisions
    rev_act = ACTIONS["routing.revisions"]
    revs = rev_act.handler(ctl_ctx, rev_act.model(limit=20, offset=0), "sess-1")
    assert revs["total"] >= 4
    assert len(revs["items"]) >= 4
    assert all("action" in item and "actor" in item and "ts" in item for item in revs["items"])
