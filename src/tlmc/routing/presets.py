"""Built-in subscription provider seeds, metered API presets, and idempotent routing bootstrap."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tlmc.db.models import AgentProfile, Provider, ProviderModel, RoleRoute, RoleRouteStep

BUILTIN_SUBSCRIPTION_PROVIDERS: tuple[dict[str, Any], ...] = (
    {
        "id": "agy",
        "display_name": "Google Antigravity",
        "kind": "subscription",
        "is_builtin": True,
        "protocol": "agy",
        "base_url": None,
        "custom_headers": {},
        "enabled": True,
    },
    {
        "id": "claude_sub",
        "display_name": "Claude Subscription",
        "kind": "subscription",
        "is_builtin": True,
        "protocol": "claude_sub",
        "base_url": None,
        "custom_headers": {},
        "enabled": True,
    },
    {
        "id": "codex_sub",
        "display_name": "ChatGPT / Codex Subscription",
        "kind": "subscription",
        "is_builtin": True,
        "protocol": "codex_sub",
        "base_url": None,
        "custom_headers": {},
        "enabled": True,
    },
    {
        "id": "zai_sub",
        "display_name": "Z.ai / BigModel Coding Plan",
        "kind": "subscription",
        "is_builtin": True,
        "protocol": "zai_sub",
        "base_url": None,
        "custom_headers": {},
        "enabled": True,
    },
    {
        "id": "minimax_sub",
        "display_name": "MiniMax Coding Plan",
        "kind": "subscription",
        "is_builtin": True,
        "protocol": "minimax_sub",
        "base_url": None,
        "custom_headers": {},
        "enabled": True,
    },
)

METERED_PROVIDER_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "id": "deepseek",
        "display_name": "DeepSeek",
        "kind": "metered_api",
        "protocol": "openai_chat",
        "base_url": "https://api.deepseek.com/v1",
        "custom_headers": {},
        "models": (
            {
                "model_id": "deepseek-reasoner",
                "display_name": "DeepSeek Reasoner",
                "input_per_1m_usd": 0.55,
                "output_per_1m_usd": 2.19,
                "cache_hit_per_1m_usd": 0.14,
                "cache_miss_per_1m_usd": 0.55,
                "cache_write_30m_per_1m_usd": 0.0,
                "cache_write_12h_per_1m_usd": 0.0,
            },
            {
                "model_id": "deepseek-chat",
                "display_name": "DeepSeek Chat",
                "input_per_1m_usd": 0.27,
                "output_per_1m_usd": 1.10,
                "cache_hit_per_1m_usd": 0.07,
                "cache_miss_per_1m_usd": 0.27,
                "cache_write_30m_per_1m_usd": 0.0,
                "cache_write_12h_per_1m_usd": 0.0,
            },
        ),
    },
    {
        "id": "openrouter",
        "display_name": "OpenRouter",
        "kind": "metered_api",
        "protocol": "openai_chat",
        "base_url": "https://openrouter.ai/api/v1",
        "custom_headers": {"X-Title": "TLMC AutoSolver"},
        "models": (
            {
                "model_id": "deepseek/deepseek-r1",
                "display_name": "DeepSeek R1 (OpenRouter)",
            },
            {
                "model_id": "anthropic/claude-opus-4.6",
                "display_name": "Claude Opus 4.6 (OpenRouter)",
            },
        ),
    },
    {
        "id": "zai_api_global",
        "display_name": "Z.ai Open Platform (Global)",
        "kind": "metered_api",
        "protocol": "openai_chat",
        "base_url": "https://api.z.ai/api/paas/v4",
        "custom_headers": {},
        "models": (
            {"model_id": "GLM-5.4", "display_name": "GLM-5.4"},
            {"model_id": "GLM-5.4-Air", "display_name": "GLM-5.4 Air"},
        ),
    },
    {
        "id": "zai_api_cn",
        "display_name": "Z.ai / BigModel Open Platform (CN)",
        "kind": "metered_api",
        "protocol": "openai_chat",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "custom_headers": {},
        "models": (
            {"model_id": "GLM-5.4", "display_name": "GLM-5.4"},
            {"model_id": "GLM-5.4-Air", "display_name": "GLM-5.4 Air"},
        ),
    },
    {
        "id": "minimax_api_global",
        "display_name": "MiniMax Open Platform (Global)",
        "kind": "metered_api",
        "protocol": "anthropic_messages",
        "base_url": "https://api.minimax.io/anthropic",
        "custom_headers": {},
        "models": (
            {"model_id": "MiniMax-M2", "display_name": "MiniMax M2"},
        ),
    },
    {
        "id": "minimax_api_cn",
        "display_name": "MiniMax Open Platform (CN)",
        "kind": "metered_api",
        "protocol": "anthropic_messages",
        "base_url": "https://api.minimaxi.com/anthropic",
        "custom_headers": {},
        "models": (
            {"model_id": "MiniMax-M2", "display_name": "MiniMax M2"},
        ),
    },
    {
        "id": "openai",
        "display_name": "OpenAI API",
        "kind": "metered_api",
        "protocol": "openai_responses",
        "base_url": "https://api.openai.com/v1",
        "custom_headers": {},
        "models": (
            {"model_id": "gpt-5.4", "display_name": "GPT-5.4"},
            {"model_id": "o3", "display_name": "o3"},
        ),
    },
    {
        "id": "anthropic",
        "display_name": "Anthropic API",
        "kind": "metered_api",
        "protocol": "anthropic_messages",
        "base_url": "https://api.anthropic.com/v1",
        "custom_headers": {},
        "models": (
            {"model_id": "claude-opus-4-6", "display_name": "Claude Opus 4.6"},
            {"model_id": "claude-sonnet-4-6", "display_name": "Claude Sonnet 4.6"},
        ),
    },
    {
        "id": "gemini",
        "display_name": "Google Gemini AI Studio",
        "kind": "metered_api",
        "protocol": "gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "custom_headers": {},
        "models": (
            {"model_id": "gemini-2.5-pro", "display_name": "Gemini 2.5 Pro"},
            {"model_id": "gemini-2.5-flash", "display_name": "Gemini 2.5 Flash"},
        ),
    },
)

DEFAULT_SEED_MODELS: tuple[dict[str, Any], ...] = (
    {"provider_id": "zai_sub", "model_id": "GLM-5.4", "display_name": "GLM-5.4", "source": "seed"},
    {"provider_id": "agy", "model_id": "gemini-4-carbon-high", "display_name": "Gemini 4 Carbon High", "source": "seed"},
    {"provider_id": "codex_sub", "model_id": "gpt-5.4", "display_name": "GPT-5.4", "source": "seed"},
    {"provider_id": "claude_sub", "model_id": "claude-opus-4-6", "display_name": "Claude Opus 4.6", "source": "seed"},
    {"provider_id": "minimax_sub", "model_id": "MiniMax-M2", "display_name": "MiniMax M2", "source": "seed"},
)

DEFAULT_SEED_PROFILES: tuple[dict[str, Any], ...] = (
    {
        "name": "zcode-glm-low",
        "coding_agent": "zcode",
        "provider_id": "zai_sub",
        "model_id": "GLM-5.4",
        "thinking_effort": "low",
        "description": "Default triage profile using Z.ai Coding Plan (low effort)",
    },
    {
        "name": "zcode-glm-max",
        "coding_agent": "zcode",
        "provider_id": "zai_sub",
        "model_id": "GLM-5.4",
        "thinking_effort": "max",
        "description": "Default prover profile using Z.ai Coding Plan (max effort)",
    },
    {
        "name": "agy-carbon-high",
        "coding_agent": "agy",
        "provider_id": "agy",
        "model_id": "gemini-4-carbon-high",
        "thinking_effort": None,
        "description": "Default reviewer profile using Google Antigravity",
    },
)

DEFAULT_ROLE_ROUTES: tuple[dict[str, Any], ...] = (
    {
        "role": "triage",
        "enabled": True,
        "follow_role": None,
        "selection_policy": "earliest_reset_balanced",
        "weekly_min": 0.05,
        "five_hour_min": 0.10,
        "timeout_hours": 0.25,
        "extra_options": {},
        "steps": ("zcode-glm-low",),
    },
    {
        "role": "prover",
        "enabled": True,
        "follow_role": None,
        "selection_policy": "earliest_reset_balanced",
        "weekly_min": 0.05,
        "five_hour_min": 0.10,
        "timeout_hours": 48.0,
        "extra_options": {"session_db_per_task": False},
        "steps": ("zcode-glm-max",),
    },
    {
        "role": "reviewer",
        "enabled": True,
        "follow_role": None,
        "selection_policy": "earliest_reset_balanced",
        "weekly_min": 0.05,
        "five_hour_min": 0.10,
        "timeout_hours": 6.0,
        "extra_options": {"isolated_project": True},
        "steps": ("agy-carbon-high",),
    },
    {
        "role": "rework",
        "enabled": True,
        "follow_role": "triage",
        "selection_policy": "earliest_reset_balanced",
        "weekly_min": 0.05,
        "five_hour_min": 0.10,
        "timeout_hours": 0.25,
        "extra_options": {},
        "steps": (),
    },
)


def seed_builtin_routing(session: Session) -> None:
    """Idempotently seed the 5 built-in subscription providers, seed models, default profiles, and role routes."""
    for pdata in BUILTIN_SUBSCRIPTION_PROVIDERS:
        if session.get(Provider, pdata["id"]) is None:
            session.add(Provider(**pdata))
    session.flush()

    for mdata in DEFAULT_SEED_MODELS:
        if session.get(ProviderModel, (mdata["provider_id"], mdata["model_id"])) is None:
            session.add(ProviderModel(**mdata))
    session.flush()

    profile_count = session.scalar(select(func.count()).select_from(AgentProfile)) or 0
    if profile_count == 0:
        for prof in DEFAULT_SEED_PROFILES:
            session.add(AgentProfile(**prof))
        session.flush()

    role_count = session.scalar(select(func.count()).select_from(RoleRoute)) or 0
    if role_count == 0:
        for rdata in DEFAULT_ROLE_ROUTES:
            steps = rdata["steps"]
            route_fields = {k: v for k, v in rdata.items() if k != "steps"}
            session.add(RoleRoute(**route_fields))
            session.flush()
            for idx, prof_name in enumerate(steps):
                if session.get(AgentProfile, prof_name) is not None:
                    session.add(RoleRouteStep(role=rdata["role"], step_idx=idx, profile_name=prof_name))
        session.flush()
