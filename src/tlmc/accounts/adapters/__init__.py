"""Provider adapter registry."""

from __future__ import annotations

from pathlib import Path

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
    OpenAICompatAdapter,
)
from tlmc.accounts.adapters.zcode import ZCodeAdapter
from tlmc.accounts.models import ProviderId
from tlmc.config import Settings
from tlmc.proc import Runner, run_cmd


def build_default_adapters(
    settings: Settings,
    runner: Runner = run_cmd,
    client: httpx.Client | None = None,
    ambient_zcode_skills: Path | None = None,
) -> dict[ProviderId, ProviderAdapter]:
    skills = ambient_zcode_skills if ambient_zcode_skills is not None else (Path.home() / ".zcode" / "skills")
    return {
        "agy": AgyAdapter(runner=runner),
        "claude_sub": ClaudeCodeAdapter(),
        "codex_sub": CodexAdapter(client=client),
        "zai": ZCodeAdapter(
            glm_base_url=settings.quota.glm_base_url,
            auth_header=settings.quota.glm_auth_header,
            ambient_skills_dir=skills,
            client=client,
        ),
        "minimax": MCodeAdapter(),
        "openai_compat": OpenAICompatAdapter(),
        "anthropic_compat": AnthropicCompatAdapter(),
        "gemini_api": GeminiApiAdapter(),
        "github": GitHubAdapter(client=client),
    }
