import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from tlmc import config_store as cs
from tlmc.agents.spec import (
    NATIVE_THINKING_EFFORTS,
    AgentProfileSpec,
    agy_model_has_tier_suffix,
)
from tlmc.config import Settings, repo_root


def _base_raw(**overrides):
    raw = {
        "github_id": "tester",
        "fork_repo": "tester/The-Last-Math-Competition",
        "upstream_repo": "RSI-Labs/The-Last-Math-Competition",
        "lean": {"toolchain": "leanprover/lean4:v4.37.1", "mathlib_tag": "v4.37.1", "build_semaphore": 2},
    }
    raw.update(overrides)
    return raw


def test_proprietary_agents_lock_account_provider():
    p_codex = AgentProfileSpec(coding_agent="codex", model="gpt-5.4", thinking_effort="xhigh")
    assert p_codex.account_provider == "codex_sub"

    p_claude = AgentProfileSpec(coding_agent="claudecode", model="claude-opus-4-6", thinking_effort="max")
    assert p_claude.account_provider == "claude_sub"

    p_agy = AgentProfileSpec(coding_agent="agy", model="gemini-pro-orchestrator", thinking_effort="high")
    assert p_agy.account_provider == "agy"

    with pytest.raises(ValidationError, match="codex_sub"):
        AgentProfileSpec(coding_agent="codex", account_provider="openai_compat", model="gpt-5.4")

    with pytest.raises(ValidationError, match="claude_sub"):
        AgentProfileSpec(coding_agent="claudecode", account_provider="anthropic_compat", model="claude-sonnet-4-6")

    with pytest.raises(ValidationError, match="agy"):
        AgentProfileSpec(coding_agent="agy", account_provider="gemini_api", model="gemini-4-carbon-high")

    with pytest.raises(ValidationError, match="open"):
        AgentProfileSpec(coding_agent="zcode", account_provider="codex_sub", model="gpt-5.4")


def test_native_thinking_effort_strict_per_cli():
    assert "ultra_high" in NATIVE_THINKING_EFFORTS["zcode"]
    assert "off" in NATIVE_THINKING_EFFORTS["mcode"]
    assert "xhigh" in NATIVE_THINKING_EFFORTS["codex"]

    with pytest.raises(ValidationError, match="thinking_effort"):
        AgentProfileSpec(coding_agent="claudecode", model="opus", thinking_effort="minimal")

    with pytest.raises(ValidationError, match="thinking_effort"):
        AgentProfileSpec(coding_agent="codex", model="gpt-5.4", thinking_effort="max")

    with pytest.raises(ValidationError, match="thinking_effort"):
        AgentProfileSpec(coding_agent="agy", model="gemini-pro-orchestrator", thinking_effort="minimal")


def test_agy_tier_suffix_and_disable_thinking_effort_guard():
    assert agy_model_has_tier_suffix("gemini-4-carbon-high") is True
    assert agy_model_has_tier_suffix("gemini-4-neon-xhigh") is True
    assert agy_model_has_tier_suffix("gemini-pro-orchestrator") is False

    ok_agy = AgentProfileSpec(coding_agent="agy", model="gemini-4-carbon-high", thinking_effort=None)
    assert ok_agy.thinking_effort is None

    with pytest.raises(ValidationError, match="tier suffix"):
        AgentProfileSpec(coding_agent="agy", model="gemini-4-carbon-high", thinking_effort="high")

    with pytest.raises(ValidationError, match="disable_thinking_effort"):
        AgentProfileSpec(
            coding_agent="codex",
            model="gpt-5.4",
            disable_thinking_effort=True,
            thinking_effort="high",
        )


def test_same_coding_agent_different_models_and_profile_resolution():
    s = Settings.model_validate(
        _base_raw(
            agent_profiles={
                "zcode-fast": {
                    "coding_agent": "zcode",
                    "account_provider": "zai",
                    "model": "GLM-5.4-Air",
                    "thinking_effort": "low",
                },
                "zcode-deep": {
                    "coding_agent": "zcode",
                    "account_provider": "openai_compat",
                    "model": "deepseek-reasoner",
                    "thinking_effort": "max",
                    "accounts": ["ds-prod-1"],
                },
            },
            triage={"profile": "zcode-fast"},
            prover={"profile": "zcode-deep", "fallbacks": ["zcode-fast"]},
        )
    )
    triage_chain = s.resolve_chain("triage")
    prover_chain = s.resolve_chain("prover")
    assert len(triage_chain) == 1
    assert triage_chain[0].profile_name == "zcode-fast"
    assert triage_chain[0].coding_agent == "zcode"
    assert triage_chain[0].account_provider == "zai"
    assert triage_chain[0].model == "GLM-5.4-Air"
    assert triage_chain[0].thinking_effort == "low"

    assert len(prover_chain) == 2
    assert prover_chain[0].coding_agent == "zcode"
    assert prover_chain[0].account_provider == "openai_compat"
    assert prover_chain[0].model == "deepseek-reasoner"
    assert prover_chain[0].accounts == ("ds-prod-1",)
    assert prover_chain[1].profile_name == "zcode-fast"


def test_unknown_profile_reference_is_rejected():
    with pytest.raises(ValidationError, match="unknown agent profile"):
        Settings.model_validate(
            _base_raw(
                agent_profiles={},
                prover={"profile": "does-not-exist"},
            )
        )


def test_config_store_edits_agent_profiles_and_exposes_capabilities(tmp_path: Path):
    cfg = tmp_path / "config.json"
    cfg.write_text((repo_root() / "config.example.json").read_text(encoding="utf-8"), encoding="utf-8")

    schema = cs.schema()
    assert "agent_profiles" in schema["editable"]
    assert "agent_profiles." in schema["editable"]
    assert schema["agent_capabilities"]["proprietary_agent_providers"]["codex"] == "codex_sub"
    assert "xhigh" in schema["agent_capabilities"]["native_thinking_efforts"]["codex"]

    out = cs.apply_patch(
        None,
        {
            "agent_profiles.codex-pro": {
                "coding_agent": "codex",
                "model": "gpt-5.4",
                "thinking_effort": "xhigh",
            },
            "prover.profile": "codex-pro",
        },
        "session-1",
        path=cfg,
    )
    assert "agent_profiles.codex-pro" in out["changed"]
    loaded = json.loads(cfg.read_text(encoding="utf-8"))
    assert loaded["prover"]["profile"] == "codex-pro"
    assert loaded["agent_profiles"]["codex-pro"]["coding_agent"] == "codex"
