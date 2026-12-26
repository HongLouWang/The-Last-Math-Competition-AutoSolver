"""Provider adapter registry and dynamic provider-snapshot resolution."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import httpx

from tlmc.accounts.adapters.agy import AgyAdapter
from tlmc.accounts.adapters.base import ProviderAdapter
from tlmc.accounts.adapters.claudecode import ClaudeCodeAdapter
from tlmc.accounts.adapters.codex import CodexAdapter
from tlmc.accounts.adapters.github import GitHubAdapter
from tlmc.accounts.adapters.mcode import MCodeAdapter
from tlmc.accounts.adapters.open_api import (
    AnthropicCompatAdapter,
    GeminiApiAdapter,
    MeteredApiAdapter,
    OpenAICompatAdapter,
)
from tlmc.accounts.adapters.zcode import ZCodeAdapter
from tlmc.accounts.models import ProviderId, RuntimeProtocol
from tlmc.config import Settings
from tlmc.proc import Runner, run_cmd

if TYPE_CHECKING:
    from tlmc.routing.cache import ProviderSnapshot

_VALID_RUNTIME_PROTOCOLS: frozenset[str] = frozenset(
    {"openai_chat", "openai_responses", "anthropic_messages", "gemini"}
)


def build_default_adapters(
    settings: Settings | None = None,
    runner: Runner = run_cmd,
    client: httpx.Client | None = None,
    ambient_zcode_skills: Path | None = None,
) -> dict[ProviderId, ProviderAdapter]:
    """Build the default registry of built-in subscription and protocol adapters."""
    del settings  # Reserved for future adapter knobs; slimmed Settings has no quota URL block.
    skills = ambient_zcode_skills if ambient_zcode_skills is not None else (Path.home() / ".zcode" / "skills")
    zcode_adapter = ZCodeAdapter(ambient_skills_dir=skills, client=client)
    mcode_adapter = MCodeAdapter()
    return {
        "agy": AgyAdapter(runner=runner),
        "claude_sub": ClaudeCodeAdapter(),
        "codex_sub": CodexAdapter(client=client),
        "zai_sub": zcode_adapter,
        "minimax_sub": mcode_adapter,
        "openai_compat": OpenAICompatAdapter(),
        "anthropic_compat": AnthropicCompatAdapter(),
        "gemini_api": GeminiApiAdapter(),
        "github": GitHubAdapter(client=client),
    }


def resolve_adapter(
    provider: ProviderSnapshot | str,
    *,
    protocol: str | None = None,
    base_url: str | None = None,
    custom_headers: dict[str, str] | None = None,
    runner: Runner = run_cmd,
    client: httpx.Client | None = None,
    ambient_zcode_skills: Path | None = None,
) -> ProviderAdapter:
    """Resolve the :class:`ProviderAdapter` for a built-in subscription or custom ``metered_api`` provider."""
    if isinstance(provider, str):
        pid = provider.strip()
        eff_protocol = protocol
        eff_base_url = base_url
        eff_headers = custom_headers
    else:
        pid = provider.id
        eff_protocol = protocol or provider.protocol
        eff_base_url = base_url if base_url is not None else provider.base_url
        eff_headers = custom_headers if custom_headers is not None else provider.custom_headers

    skills = ambient_zcode_skills if ambient_zcode_skills is not None else (Path.home() / ".zcode" / "skills")

    if pid == "agy":
        return AgyAdapter(runner=runner)
    if pid in ("claude_sub", "claudecode"):
        return ClaudeCodeAdapter()
    if pid in ("codex_sub", "codex"):
        return CodexAdapter(client=client)
    if pid in ("zai_sub", "zai", "zcode"):
        return ZCodeAdapter(ambient_skills_dir=skills, client=client)
    if pid in ("minimax_sub", "minimax", "mcode"):
        return MCodeAdapter()
    if pid == "github":
        return GitHubAdapter(client=client)
    if pid == "openai_compat" and eff_protocol is None and eff_base_url is None and not eff_headers:
        return OpenAICompatAdapter()
    if pid == "anthropic_compat" and eff_protocol is None and eff_base_url is None and not eff_headers:
        return AnthropicCompatAdapter()
    if pid == "gemini_api" and eff_protocol is None and eff_base_url is None and not eff_headers:
        return GeminiApiAdapter()

    proto_str = eff_protocol or "openai_chat"
    if proto_str not in _VALID_RUNTIME_PROTOCOLS:
        raise ValueError(
            f"unsupported metered_api protocol {proto_str!r} for provider {pid!r}; "
            f"expected one of {sorted(_VALID_RUNTIME_PROTOCOLS)}"
        )
    runtime_proto: RuntimeProtocol = proto_str  # type: ignore[assignment]
    return MeteredApiAdapter(
        provider_id=pid,
        protocol=runtime_proto,
        base_url=eff_base_url,
        custom_headers=eff_headers,
    )
