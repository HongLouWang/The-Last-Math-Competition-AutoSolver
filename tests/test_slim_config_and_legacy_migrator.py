from __future__ import annotations

import json

from sqlalchemy import create_engine, event, select

from tlmc.agents.spec import (
    BUILTIN_PROPRIETARY_LOCKS,
    agent_capabilities_payload,
    validate_profile_compatibility,
)
from tlmc.config import load_settings, repo_root
from tlmc.db.models import AgentProfile, Base, ProviderModel, RoleRoute, RoleRouteStep
from tlmc.db.session import session_scope
from tlmc.routing.legacy_migrator import is_legacy_config, migrate_legacy_config_if_needed
from tlmc.routing.presets import seed_builtin_routing


def _make_engine():
    eng = create_engine("sqlite:///:memory:", execution_options={"schema_translate_map": {"tlmc": None}})

    @event.listens_for(eng, "connect")
    def _fk(c, _):
        c.cursor().execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(eng)
    return eng


def test_config_example_json_matches_slimmed_settings():
    s = load_settings(repo_root() / "config.example.json")
    assert s.dry_run is True
    assert s.submit.mode == "manual"
    assert s.triage.batch_size == 10
    assert s.review.independence == "distinct_provider"
    assert s.accounts.quota_cache_seconds == 60
    assert not hasattr(s, "agent_profiles")
    assert not hasattr(s, "prover")
    assert not hasattr(s, "reviewer")
    assert not hasattr(s, "quota")
    assert not hasattr(s, "github_id")
    assert not hasattr(s, "fork_repo")
    assert "github.com/RSI-Labs/The-Last-Math-Competition" in s.effective_blocked_urls()


def test_spec_validate_profile_compatibility_and_capabilities():
    assert BUILTIN_PROPRIETARY_LOCKS == {
        "agy": "agy",
        "claudecode": "claude_sub",
        "codex": "codex_sub",
    }

    # Valid proprietary locks
    assert validate_profile_compatibility(
        coding_agent="agy",
        provider_id="agy",
        provider_kind="subscription",
        model_id="gemini-4-carbon-high",
        thinking_effort=None,
    ) is None
    assert validate_profile_compatibility(
        coding_agent="claudecode",
        provider_id="claude_sub",
        provider_kind="subscription",
        model_id="claude-opus-4-6",
        thinking_effort="high",
    ) is None
    assert validate_profile_compatibility(
        coding_agent="codex",
        provider_id="codex_sub",
        provider_kind="subscription",
        model_id="gpt-5.4",
        thinking_effort="xhigh",
    ) is None

    # Proprietary lock violation
    err = validate_profile_compatibility(
        coding_agent="agy",
        provider_id="zai_sub",
        provider_kind="subscription",
        model_id="GLM-5.4",
        thinking_effort=None,
    )
    assert err is not None and "agy" in err

    # Tier-suffixed agy model with non-null thinking_effort
    err = validate_profile_compatibility(
        coding_agent="agy",
        provider_id="agy",
        provider_kind="subscription",
        model_id="gemini-4-carbon-high",
        thinking_effort="high",
    )
    assert err is not None and "tier suffix" in err

    # Open CLI with metered_api and zai_sub/minimax_sub
    assert validate_profile_compatibility(
        coding_agent="opencode",
        provider_id="deepseek",
        provider_kind="metered_api",
        model_id="deepseek-reasoner",
        thinking_effort="high",
    ) is None
    assert validate_profile_compatibility(
        coding_agent="zcode",
        provider_id="zai_sub",
        provider_kind="subscription",
        model_id="GLM-5.4",
        thinking_effort="max",
    ) is None
    # Open CLI rejected on proprietary subscription provider
    err = validate_profile_compatibility(
        coding_agent="zcode",
        provider_id="claude_sub",
        provider_kind="subscription",
        model_id="claude-opus-4-6",
        thinking_effort="high",
    )
    assert err is not None

    # Invalid thinking effort
    err = validate_profile_compatibility(
        coding_agent="codex",
        provider_id="codex_sub",
        provider_kind="subscription",
        model_id="gpt-5.4",
        thinking_effort="ultra_high",
    )
    assert err is not None

    caps = agent_capabilities_payload()
    assert "coding_agents" in caps
    assert "open_coding_agents" in caps
    assert "native_thinking_efforts" in caps
    assert "agy_tier_suffixes" in caps
    assert caps["builtin_proprietary_locks"] == BUILTIN_PROPRIETARY_LOCKS


def test_is_legacy_config_detection():
    slim_raw = json.loads((repo_root() / "config.example.json").read_text(encoding="utf-8"))
    assert is_legacy_config(slim_raw) is False
    assert is_legacy_config({**slim_raw, "agent_profiles": {}}) is True
    assert is_legacy_config({**slim_raw, "prover": {"cli": "zcode"}}) is True
    assert is_legacy_config({**slim_raw, "quota": {"weekly_min": 0.05}}) is True
    assert is_legacy_config({**slim_raw, "github_id": "alice"}) is True
    assert is_legacy_config({**slim_raw, "triage": {"batch_size": 10, "profile": "p"}}) is True
    assert is_legacy_config({**slim_raw, "review": {"mode": "layered_with_prior", "require_distinct_provider": True}}) is True
    assert is_legacy_config({**slim_raw, "accounts": {"selection_policy": "most_headroom"}}) is True


def test_legacy_config_migrates_to_postgres_and_writes_backup(tmp_path):
    eng = _make_engine()
    with session_scope(eng) as s:
        seed_builtin_routing(s)

    legacy_cfg = {
        "max_parallel": 6,
        "adaptive_concurrency": True,
        "pause": "none",
        "dry_run": True,
        "github_id": "alice",
        "fork_repo": "alice/The-Last-Math-Competition",
        "upstream_repo": "RSI-Labs/The-Last-Math-Competition",
        "agent_profiles": {
            "custom-zcode": {
                "coding_agent": "zcode",
                "account_provider": "zai",
                "model": "GLM-5.4-Air",
                "thinking_effort": "high",
                "disable_thinking_effort": False,
                "accounts": [],
            }
        },
        "triage": {"enabled": True, "batch_size": 25, "profile": "custom-zcode"},
        "prover": {
            "cli": "zcode",
            "model": "GLM-5.4",
            "reasoning_level": "max",
            "timeout_hours": 36,
            "selection_policy": "most_headroom",
            "fallbacks": ["custom-zcode"],
        },
        "reviewer": {"profile": "agy-carbon-high", "timeout_hours": 4},
        "review": {"mode": "layered_with_prior", "max_rounds": 20, "require_distinct_provider": False},
        "quota": {"weekly_min": 0.08, "five_hour_min": 0.15, "cache_seconds": 90},
        "lean": {"toolchain": "leanprover/lean4:v4.37.1", "mathlib_tag": "v4.37.1", "build_semaphore": 3},
        "submit": {"mode": "manual", "recheck_upstream": True, "max_prs_per_hour": 6},
    }
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(json.dumps(legacy_cfg, indent=2), encoding="utf-8")

    migrated = migrate_legacy_config_if_needed(eng, cfg_path)
    assert migrated is True
    bak_path = tmp_path / "config.json.pre-v2.bak"
    assert bak_path.is_file()
    assert json.loads(bak_path.read_text(encoding="utf-8"))["github_id"] == "alice"

    slim = load_settings(cfg_path)
    assert slim.max_parallel == 6
    assert slim.triage.batch_size == 25
    assert slim.review.independence == "none"
    assert slim.review.max_rounds == 20
    assert slim.accounts.quota_cache_seconds == 90

    with session_scope(eng) as s:
        prof = s.get(AgentProfile, "custom-zcode")
        assert prof is not None
        assert prof.provider_id == "zai_sub"
        assert prof.model_id == "GLM-5.4-Air"
        assert prof.thinking_effort == "high"

        pm = s.get(ProviderModel, ("zai_sub", "GLM-5.4-Air"))
        assert pm is not None

        prover_route = s.get(RoleRoute, "prover")
        assert prover_route is not None
        assert prover_route.timeout_hours == 36.0
        assert prover_route.weekly_min == 0.08
        assert prover_route.five_hour_min == 0.15
        assert prover_route.selection_policy == "most_headroom"

        steps = list(
            s.scalars(select(RoleRouteStep).where(RoleRouteStep.role == "prover").order_by(RoleRouteStep.step_idx))
        )
        assert len(steps) == 2
        assert steps[1].profile_name == "custom-zcode"

        rework_route = s.get(RoleRoute, "rework")
        assert rework_route is not None
        assert rework_route.follow_role == "triage"

    # Idempotent on second run
    assert migrate_legacy_config_if_needed(eng, cfg_path) is False
