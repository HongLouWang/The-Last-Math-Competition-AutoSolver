"""Decoupled CodingAgent, AccountProvider, AgentProfile, and native thinking_effort specs."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

CODING_AGENTS: tuple[str, ...] = ("zcode", "opencode", "mcode", "agy", "claudecode", "codex")
CodingAgentId = Literal["zcode", "opencode", "mcode", "agy", "claudecode", "codex"]

PROPRIETARY_ACCOUNT_PROVIDERS: tuple[str, ...] = ("agy", "claude_sub", "codex_sub")
OPEN_ACCOUNT_PROVIDERS: tuple[str, ...] = ("zai", "minimax", "openai_compat", "anthropic_compat", "gemini_api")
AGENT_ACCOUNT_PROVIDERS: tuple[str, ...] = (*PROPRIETARY_ACCOUNT_PROVIDERS, *OPEN_ACCOUNT_PROVIDERS)
ALL_ACCOUNT_PROVIDERS: tuple[str, ...] = (*AGENT_ACCOUNT_PROVIDERS, "github")

AccountProviderId = Literal[
    "agy",
    "claude_sub",
    "codex_sub",
    "zai",
    "minimax",
    "openai_compat",
    "anthropic_compat",
    "gemini_api",
    "github",
]
AgentAccountProviderId = Literal[
    "agy",
    "claude_sub",
    "codex_sub",
    "zai",
    "minimax",
    "openai_compat",
    "anthropic_compat",
    "gemini_api",
]

PROPRIETARY_AGENT_PROVIDERS: dict[str, AgentAccountProviderId] = {
    "agy": "agy",
    "claudecode": "claude_sub",
    "codex": "codex_sub",
}

OPEN_CODING_AGENTS: tuple[CodingAgentId, ...] = ("zcode", "opencode", "mcode")

LEGACY_CLI_TO_ACCOUNT_PROVIDER: dict[str, AgentAccountProviderId] = {
    "zcode": "zai",
    "mcode": "minimax",
    "agy": "agy",
    "codex": "codex_sub",
    "claudecode": "claude_sub",
    "opencode": "openai_compat",
}

LEGACY_ACCOUNT_PROVIDER_ALIASES: dict[str, AccountProviderId] = {
    "zcode": "zai",
    "mcode": "minimax",
    "codex": "codex_sub",
    "claudecode": "claude_sub",
    "opencode": "openai_compat",
}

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


def normalize_legacy_account_provider(provider: str) -> str:
    """Map legacy CLI-based account provider IDs to decoupled AccountProviderId values."""
    return LEGACY_ACCOUNT_PROVIDER_ALIASES.get(provider, provider)


def agent_capabilities_payload() -> dict[str, Any]:
    """Return machine-readable capabilities metadata for config.schema / UI / TUI."""
    return {
        "coding_agents": list(CODING_AGENTS),
        "open_coding_agents": list(OPEN_CODING_AGENTS),
        "account_providers": list(ALL_ACCOUNT_PROVIDERS),
        "agent_account_providers": list(AGENT_ACCOUNT_PROVIDERS),
        "proprietary_agent_providers": dict(PROPRIETARY_AGENT_PROVIDERS),
        "open_account_providers": list(OPEN_ACCOUNT_PROVIDERS),
        "native_thinking_efforts": {k: list(v) for k, v in NATIVE_THINKING_EFFORTS.items()},
        "agy_tier_suffixes": list(AGY_TIER_SUFFIXES),
    }


def validate_agent_profile_fields(
    *,
    coding_agent: CodingAgentId,
    account_provider: AgentAccountProviderId | None,
    model: str,
    thinking_effort: str | None,
    disable_thinking_effort: bool,
) -> AgentAccountProviderId:
    """Validate (coding_agent, account_provider, model, thinking_effort) and return effective account_provider."""
    if coding_agent in PROPRIETARY_AGENT_PROVIDERS:
        required = PROPRIETARY_AGENT_PROVIDERS[coding_agent]
        if account_provider is None:
            eff_provider: AgentAccountProviderId = required
        elif account_provider != required:
            raise ValueError(
                f"coding_agent {coding_agent!r} only supports its own subscription provider {required!r} "
                f"(got {account_provider!r})"
            )
        else:
            eff_provider = account_provider
    else:
        if account_provider is None:
            eff_provider = LEGACY_CLI_TO_ACCOUNT_PROVIDER[coding_agent]
        elif account_provider not in OPEN_ACCOUNT_PROVIDERS:
            raise ValueError(
                f"coding_agent {coding_agent!r} only accepts open account providers "
                f"{OPEN_ACCOUNT_PROVIDERS} (got {account_provider!r})"
            )
        else:
            eff_provider = account_provider

    if disable_thinking_effort and thinking_effort is not None:
        raise ValueError("thinking_effort must be null when disable_thinking_effort is true")

    if coding_agent == "agy" and agy_model_has_tier_suffix(model) and thinking_effort is not None:
        raise ValueError(
            f"agy model {model!r} already embeds a tier suffix; thinking_effort must be null "
            "(or remove the suffix to use --effort)"
        )

    if thinking_effort is not None:
        allowed = NATIVE_THINKING_EFFORTS[coding_agent]
        if thinking_effort not in allowed:
            raise ValueError(
                f"unsupported thinking_effort {thinking_effort!r} for {coding_agent!r}; "
                f"expected one of {allowed}"
            )

    return eff_provider


class AgentProfileSpec(BaseModel):
    """Named reusable CodingAgent + AccountProvider + Model + ThinkingEffort profile."""

    model_config = ConfigDict(extra="forbid")

    coding_agent: CodingAgentId
    account_provider: AgentAccountProviderId | None = None
    model: str = Field(..., min_length=1, max_length=128)
    thinking_effort: str | None = None
    disable_thinking_effort: bool = False
    accounts: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_compatibility(self) -> AgentProfileSpec:
        self.model = self.model.strip()
        if not self.model:
            raise ValueError("model must not be empty")
        if isinstance(self.thinking_effort, str):
            self.thinking_effort = self.thinking_effort.strip() or None
        self.accounts = [a.strip() for a in self.accounts if a and a.strip()]
        self.account_provider = validate_agent_profile_fields(
            coding_agent=self.coding_agent,
            account_provider=self.account_provider,
            model=self.model,
            thinking_effort=self.thinking_effort,
            disable_thinking_effort=self.disable_thinking_effort,
        )
        return self


@dataclass(frozen=True)
class ResolvedAgentSpec:
    """Resolved execution target passed to AccountPool and runner factories."""

    profile_name: str | None
    coding_agent: CodingAgentId
    account_provider: AgentAccountProviderId
    model: str
    thinking_effort: str | None = None
    disable_thinking_effort: bool = False
    accounts: tuple[str, ...] = ()

    # Legacy compatibility properties
    @property
    def cli(self) -> CodingAgentId:
        return self.coding_agent

    @property
    def reasoning_level(self) -> str | None:
        return self.thinking_effort

    @property
    def effort(self) -> str | None:
        return self.thinking_effort
