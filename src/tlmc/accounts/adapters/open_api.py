"""Open protocol API account adapters (generic MeteredApiAdapter + legacy compat aliases)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from tlmc.accounts.models import (
    AccountRecord,
    ProviderId,
    RefreshOutcome,
    RuntimeProtocol,
    RuntimeProviderOverlay,
)
from tlmc.agents.spec import CodingAgentId
from tlmc.quota.base import QuotaReading

OPEN_CLI_AGENTS: frozenset[CodingAgentId] = frozenset({"zcode", "opencode", "mcode"})

_OPENAI_COMPAT_ENDPOINT_SUFFIXES: tuple[str, ...] = ("/chat/completions", "/responses")

_DEFAULT_BASE_URL_BY_PROTOCOL: dict[RuntimeProtocol, str] = {
    "openai_chat": "https://api.openai.com/v1",
    "openai_responses": "https://api.openai.com/v1",
    "anthropic_messages": "https://api.anthropic.com",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
}


def normalize_openai_compat_base_url(raw: str | None) -> str | None:
    """Strip trailing endpoint paths (/chat/completions, /responses) from an OpenAI-compatible base URL."""
    val = (raw or "").strip().rstrip("/")
    if not val:
        return None
    while True:
        low = val.lower()
        matched = next((s for s in _OPENAI_COMPAT_ENDPOINT_SUFFIXES if low.endswith(s)), None)
        if matched is None:
            break
        val = val[: -len(matched)].rstrip("/")
    return val or None


def _clean_base_url(raw: str | None, default: str) -> str:
    val = (raw or "").strip().rstrip("/")
    return val or default


def _url_host(url: str) -> str | None:
    try:
        parsed = urlparse(url)
        return parsed.netloc or None
    except ValueError:
        return None


class _BaseOpenApiAdapter:
    provider: ProviderId
    default_base_url: str
    default_protocol: RuntimeProtocol
    _custom_headers: dict[str, str]

    def watched_files(self, home: Path) -> dict[str, Path]:
        return {}

    def materialize(self, home: Path, creds: dict[str, Any]) -> dict[str, Path]:
        return {}

    def extract_from_sandbox(self, home: Path, prior_creds: dict[str, Any]) -> dict[str, Any] | None:
        return None

    def compatible_coding_agents(
        self,
        creds: dict[str, Any],
        metadata: dict[str, Any] | None = None,
    ) -> frozenset[CodingAgentId]:
        api_key = str(creds.get("api_key") or "").strip()
        if not api_key:
            return frozenset()
        return OPEN_CLI_AGENTS

    def _protocol_for(self, creds: dict[str, Any], metadata: dict[str, Any] | None = None) -> RuntimeProtocol:
        return self.default_protocol

    def _normalize_base_url(self, raw: str | None) -> str:
        return _clean_base_url(raw, self.default_base_url)

    def build_runtime_overlay(
        self,
        creds: dict[str, Any],
        metadata: dict[str, Any] | None = None,
    ) -> RuntimeProviderOverlay | None:
        api_key = str(creds.get("api_key") or "").strip()
        if not api_key:
            return None
        meta = metadata or {}
        base_url = self._normalize_base_url(creds.get("base_url") or meta.get("base_url"))
        merged_headers: dict[str, str] = dict(getattr(self, "_custom_headers", {}) or {})
        raw_headers = creds.get("headers") if isinstance(creds.get("headers"), dict) else {}
        for k, v in raw_headers.items():
            if k and v is not None:
                merged_headers[str(k)] = str(v)
        return RuntimeProviderOverlay(
            provider_id="tlmc-runtime",
            protocol=self._protocol_for(creds, meta),
            base_url=base_url,
            api_key=api_key,
            headers=merged_headers,
        )

    def build_env(
        self,
        home: Path | None,
        creds: dict[str, Any],
        base_env: dict[str, str],
        coding_agent: CodingAgentId | None = None,
    ) -> dict[str, str]:
        env = dict(base_env)
        if home is not None:
            if coding_agent == "zcode":
                env["ZCODE_DATA_BASE_DIR"] = str(home)
                env["ZCODE_HOME"] = str(home / ".zcode")
            elif coding_agent == "opencode":
                env["HOME"] = str(home)
                env["XDG_DATA_HOME"] = str(home / ".local" / "share")
                env["XDG_CONFIG_HOME"] = str(home / ".config")
                env["XDG_STATE_HOME"] = str(home / ".local" / "state")
                env["OPENCODE_DATA_DIR"] = str(home / ".local" / "share" / "opencode")
                env.setdefault("OPENCODE_PERMISSION", '{"*":"allow"}')
            elif coding_agent == "mcode":
                env["HOME"] = str(home)
                env["MINIMAX_DATA_DIR"] = str(home / ".minimax")
            else:
                env["HOME"] = str(home)
        return env

    def infer_expiry(self, creds: dict[str, Any]) -> datetime | None:
        return None

    def infer_subject(self, creds: dict[str, Any]) -> str | None:
        base_url = self._normalize_base_url(creds.get("base_url"))
        host = _url_host(base_url)
        return host or str(self.provider)

    def refresh_if_needed(
        self,
        account: AccountRecord | None,
        home: Path | None,
        creds: dict[str, Any],
        now: datetime,
        lead_s: int = 900,
        force: bool = False,
    ) -> RefreshOutcome:
        return RefreshOutcome(False, creds, None, self.infer_subject(creds))

    def probe_quota(
        self,
        account: AccountRecord | None,
        home: Path | None,
        creds: dict[str, Any],
    ) -> list[QuotaReading]:
        return [
            QuotaReading(str(self.provider), "5h", 1.0, None),
            QuotaReading(str(self.provider), "weekly", 1.0, None),
        ]


class MeteredApiAdapter(_BaseOpenApiAdapter):
    """Generic parameterized adapter for any named ``metered_api`` provider."""

    def __init__(
        self,
        provider_id: str,
        protocol: RuntimeProtocol = "openai_chat",
        base_url: str | None = None,
        custom_headers: dict[str, str] | None = None,
    ):
        self.provider: ProviderId = provider_id
        self.default_protocol: RuntimeProtocol = protocol
        fallback_base = _DEFAULT_BASE_URL_BY_PROTOCOL.get(protocol, "https://api.openai.com/v1")
        self.default_base_url: str = self._normalize_for_protocol(protocol, base_url, fallback_base)
        self._custom_headers: dict[str, str] = {
            str(k): str(v) for k, v in (custom_headers or {}).items() if k and v is not None
        }

    @staticmethod
    def _normalize_for_protocol(protocol: RuntimeProtocol, raw: str | None, fallback: str) -> str:
        if protocol in ("openai_chat", "openai_responses"):
            return normalize_openai_compat_base_url(raw) or fallback
        return _clean_base_url(raw, fallback)

    def _normalize_base_url(self, raw: str | None) -> str:
        return self._normalize_for_protocol(self.default_protocol, raw, self.default_base_url)


class OpenAICompatAdapter(_BaseOpenApiAdapter):
    provider: ProviderId = "openai_compat"
    default_base_url = "https://api.openai.com/v1"
    default_protocol: RuntimeProtocol = "openai_chat"

    def _normalize_base_url(self, raw: str | None) -> str:
        return normalize_openai_compat_base_url(raw) or self.default_base_url

    def _protocol_for(self, creds: dict[str, Any], metadata: dict[str, Any] | None = None) -> RuntimeProtocol:
        meta = metadata or {}
        wire = str(creds.get("wire_api") or meta.get("wire_api") or "chat_completions").strip().lower()
        if wire in ("responses", "openai_responses", "openai-responses"):
            return "openai_responses"
        return "openai_chat"


class AnthropicCompatAdapter(_BaseOpenApiAdapter):
    provider: ProviderId = "anthropic_compat"
    default_base_url = "https://api.anthropic.com"
    default_protocol: RuntimeProtocol = "anthropic_messages"


class GeminiApiAdapter(_BaseOpenApiAdapter):
    provider: ProviderId = "gemini_api"
    default_base_url = "https://generativelanguage.googleapis.com/v1beta"
    default_protocol: RuntimeProtocol = "gemini"
