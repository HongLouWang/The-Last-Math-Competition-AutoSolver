"""CodingAgent capabilities, proprietary locks, and profile compatibility validation."""

from __future__ import annotations

import re
from typing import Any, Literal

CODING_AGENTS: tuple[str, ...] = ("zcode", "opencode", "mcode", "agy", "claudecode", "codex")
CodingAgentId = Literal["zcode", "opencode", "mcode", "agy", "claudecode", "codex"]

OPEN_CODING_AGENTS: tuple[CodingAgentId, ...] = ("zcode", "opencode", "mcode")

BUILTIN_PROPRIETARY_LOCKS: dict[CodingAgentId, str] = {
    "agy": "agy",
    "claudecode": "claude_sub",
    "codex": "codex_sub",
}

OPEN_SUBSCRIPTION_PROVIDERS: tuple[str, ...] = ("zai_sub", "minimax_sub")

# Legacy compatibility exports retained until accounts/models.py migrates in Task 5.
PROPRIETARY_ACCOUNT_PROVIDERS: tuple[str, ...] = ("agy", "claude_sub", "codex_sub")
OPEN_ACCOUNT_PROVIDERS: tuple[str, ...] = ("zai", "minimax", "openai_compat", "anthropic_compat", "gemini_api")
AGENT_ACCOUNT_PROVIDERS: tuple[str, ...] = (*PROPRIETARY_ACCOUNT_PROVIDERS, *OPEN_ACCOUNT_PROVIDERS)
ALL_ACCOUNT_PROVIDERS: tuple[str, ...] = (*AGENT_ACCOUNT_PROVIDERS, "github")
AccountProviderId = str

_LEGACY_ACCOUNT_PROVIDER_ALIASES: dict[str, str] = {
    "zcode": "zai_sub",
    "zai": "zai_sub",
    "mcode": "minimax_sub",
    "minimax": "minimax_sub",
    "codex": "codex_sub",
    "claudecode": "claude_sub",
    "opencode": "openai_compat",
}


def normalize_legacy_account_provider(provider: str) -> str:
    """Map legacy CLI-based account provider IDs to unified provider IDs."""
    return _LEGACY_ACCOUNT_PROVIDER_ALIASES.get(provider, provider)

NATIVE_THINKING_EFFORTS: dict[CodingAgentId, tuple[str, ...]] = {
    "agy": ("none", "low", "medium", "high", "xhigh", "max"),
    "claudecode": ("low", "medium", "high", "xhigh", "max"),
    "codex": ("none", "minimal", "low", "medium", "high", "xhigh"),
    "zcode": ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra_high"),
    "mcode": ("off", "minimal", "low", "medium", "high", "xhigh", "max"),
    "opencode": ("none", "minimal", "low", "medium", "high", "xhigh", "max"),
}

AGY_TIER_SUFFIXES: tuple[str, ...] = ("none", "low", "medium", "high", "xhigh", "max")
AGY_TIER_SUFFIX_RE = re.compile(r"-(?:none|low|medium|high|xhigh|max)$", re.IGNORECASE)

STRIPPED_SUBSCRIPTION_ENV_KEYS: tuple[str, ...] = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
)


def agy_model_has_tier_suffix(model: str | None) -> bool:
    """Return True when an Antigravity model ID embeds a tier suffix (e.g. `-high`, `-xhigh`)."""
    if not model:
        return False
    return bool(AGY_TIER_SUFFIX_RE.search(model.strip()))


def validate_profile_compatibility(
    *,
    coding_agent: CodingAgentId,
    provider_id: str,
    provider_kind: str,
    model_id: str,
    thinking_effort: str | None,
) -> str | None:
    """Validate `(coding_agent, provider_id, provider_kind, model_id, thinking_effort)`.

    Returns an error description string on incompatibility, or ``None`` when valid.
    """
    if coding_agent not in CODING_AGENTS:
        return f"unsupported coding_agent {coding_agent!r}; expected one of {CODING_AGENTS}"

    cleaned_model = model_id.strip()
    if not cleaned_model:
        return "model_id must not be empty"

    if coding_agent in BUILTIN_PROPRIETARY_LOCKS:
        required = BUILTIN_PROPRIETARY_LOCKS[coding_agent]
        if provider_id != required:
            return (
                f"coding_agent {coding_agent!r} is locked to its official subscription provider "
                f"{required!r} (got {provider_id!r})"
            )
    else:
        if provider_kind != "metered_api" and provider_id not in OPEN_SUBSCRIPTION_PROVIDERS:
            return (
                f"open coding_agent {coding_agent!r} only supports metered_api providers or "
                f"{OPEN_SUBSCRIPTION_PROVIDERS} (got {provider_id!r} with kind={provider_kind!r})"
            )

    if thinking_effort is not None:
        if coding_agent == "agy" and agy_model_has_tier_suffix(cleaned_model):
            return (
                f"agy model {cleaned_model!r} already embeds a tier suffix; thinking_effort must be null "
                "(or remove the suffix to pass --effort)"
            )
        allowed = NATIVE_THINKING_EFFORTS[coding_agent]
        if thinking_effort not in allowed:
            return (
                f"unsupported thinking_effort {thinking_effort!r} for {coding_agent!r}; "
                f"expected one of {allowed}"
            )

    return None


def agent_capabilities_payload() -> dict[str, Any]:
    """Return machine-readable coding agent capabilities for routing.capabilities / UI / TUI."""
    return {
        "coding_agents": list(CODING_AGENTS),
        "open_coding_agents": list(OPEN_CODING_AGENTS),
        "native_thinking_efforts": {k: list(v) for k, v in NATIVE_THINKING_EFFORTS.items()},
        "agy_tier_suffixes": list(AGY_TIER_SUFFIXES),
        "builtin_proprietary_locks": dict(BUILTIN_PROPRIETARY_LOCKS),
    }
