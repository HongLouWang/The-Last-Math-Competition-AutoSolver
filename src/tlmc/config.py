"""Settings (config.json) and secrets (SK/sk.json) loading."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote_plus

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, SecretStr, model_validator

from tlmc.agents.spec import (
    CODING_AGENTS,
    LEGACY_CLI_TO_ACCOUNT_PROVIDER,
    AgentAccountProviderId,
    AgentProfileSpec,
    CodingAgentId,
    ResolvedAgentSpec,
    agy_model_has_tier_suffix,
    validate_agent_profile_fields,
)


def repo_root() -> Path:
    """Return the repository root (override with TLMC_ROOT)."""
    env = os.environ.get("TLMC_ROOT")
    return Path(env) if env else Path(__file__).resolve().parents[2]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


AGENT_CLIS: tuple[str, ...] = CODING_AGENTS
AgentCliId = CodingAgentId
SelectionPolicy = Literal["earliest_reset_balanced", "most_headroom", "priority_drain"]
IsolationRole = Literal["triage", "prover", "reviewer"]

DEFAULT_BLOCKED_URLS: tuple[str, ...] = (
    "github.com/RSI-Labs/The-Last-Math-Competition",
    "github.com/HongLouWang/The-Last-Math-Competition-AutoSolver",
)


class RoleAgentSpec(_Strict):
    """Inline fallback or legacy agent spec supporting both old and decoupled field names."""

    cli: AgentCliId | None = None
    coding_agent: CodingAgentId | None = None
    account_provider: AgentAccountProviderId | None = None
    model: str
    thinking_effort: str | None = None
    disable_thinking_effort: bool = False
    reasoning_level: str | None = None
    effort: str | None = None
    accounts: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _normalize_and_validate(self) -> RoleAgentSpec:
        eff_cli = self.coding_agent or self.cli
        if eff_cli is None:
            raise ValueError("either coding_agent or cli is required")
        self.cli = eff_cli
        self.coding_agent = eff_cli
        eff_effort = self.thinking_effort
        if eff_effort is None:
            eff_effort = self.effort if self.effort is not None else self.reasoning_level
        if isinstance(eff_effort, str):
            eff_effort = eff_effort.strip() or None
        self.thinking_effort = eff_effort
        self.accounts = [a.strip() for a in self.accounts if a and a.strip()]
        if self.model.strip():
            self.account_provider = validate_agent_profile_fields(
                coding_agent=eff_cli,
                account_provider=self.account_provider,
                model=self.model.strip(),
                thinking_effort=eff_effort,
                disable_thinking_effort=self.disable_thinking_effort,
            )
        elif self.account_provider is None:
            self.account_provider = LEGACY_CLI_TO_ACCOUNT_PROVIDER[eff_cli]
        return self

    def to_resolved(self, profile_name: str | None = None) -> ResolvedAgentSpec:
        assert self.coding_agent is not None and self.account_provider is not None
        return ResolvedAgentSpec(
            profile_name=profile_name,
            coding_agent=self.coding_agent,
            account_provider=self.account_provider,
            model=self.model,
            thinking_effort=self.thinking_effort,
            disable_thinking_effort=self.disable_thinking_effort,
            accounts=tuple(self.accounts),
        )


FallbackEntry = str | AgentProfileSpec | RoleAgentSpec


def _resolve_fallback_entry(
    entry: FallbackEntry,
    profiles: dict[str, AgentProfileSpec],
    role_name: str,
) -> ResolvedAgentSpec:
    if isinstance(entry, str):
        prof = profiles.get(entry)
        if prof is None:
            raise ValueError(f"{role_name}.fallbacks references unknown agent profile {entry!r}")
        assert prof.account_provider is not None
        return ResolvedAgentSpec(
            profile_name=entry,
            coding_agent=prof.coding_agent,
            account_provider=prof.account_provider,
            model=prof.model,
            thinking_effort=prof.thinking_effort,
            disable_thinking_effort=prof.disable_thinking_effort,
            accounts=tuple(prof.accounts),
        )
    if isinstance(entry, AgentProfileSpec):
        assert entry.account_provider is not None
        return ResolvedAgentSpec(
            profile_name=None,
            coding_agent=entry.coding_agent,
            account_provider=entry.account_provider,
            model=entry.model,
            thinking_effort=entry.thinking_effort,
            disable_thinking_effort=entry.disable_thinking_effort,
            accounts=tuple(entry.accounts),
        )
    return entry.to_resolved()


class TriageCfg(_Strict):
    enabled: bool = True
    batch_size: int = Field(50, ge=1, le=200)
    profile: str | None = None
    cli: AgentCliId = "zcode"
    account_provider: AgentAccountProviderId | None = None
    model: str = "GLM-5.4"
    thinking_effort: str | None = None
    disable_thinking_effort: bool = False
    reasoning_level: str | None = "low"
    effort: str | None = None
    accounts: list[str] = Field(default_factory=list)
    selection_policy: SelectionPolicy | None = None
    fallbacks: list[FallbackEntry] = Field(default_factory=list)
    _profiles_ref: dict[str, AgentProfileSpec] = PrivateAttr(default_factory=dict)

    def chain(self, profiles: dict[str, AgentProfileSpec] | None = None) -> list[ResolvedAgentSpec]:
        prof_map = self._profiles_ref if profiles is None else profiles
        if self.profile:
            prof = prof_map.get(self.profile)
            if prof is None:
                raise ValueError(f"triage.profile references unknown agent profile {self.profile!r}")
            assert prof.account_provider is not None
            primary = ResolvedAgentSpec(
                profile_name=self.profile,
                coding_agent=prof.coding_agent,
                account_provider=prof.account_provider,
                model=prof.model,
                thinking_effort=prof.thinking_effort,
                disable_thinking_effort=prof.disable_thinking_effort,
                accounts=tuple(prof.accounts),
            )
        else:
            eff_effort = self.thinking_effort if self.thinking_effort is not None else (
                self.effort if self.effort is not None else self.reasoning_level
            )
            eff_provider = validate_agent_profile_fields(
                coding_agent=self.cli,
                account_provider=self.account_provider,
                model=self.model,
                thinking_effort=eff_effort,
                disable_thinking_effort=self.disable_thinking_effort,
            )
            primary = ResolvedAgentSpec(
                profile_name=None,
                coding_agent=self.cli,
                account_provider=eff_provider,
                model=self.model,
                thinking_effort=eff_effort,
                disable_thinking_effort=self.disable_thinking_effort,
                accounts=tuple(self.accounts),
            )
        return [primary, *(_resolve_fallback_entry(fb, prof_map, "triage") for fb in self.fallbacks)]


class ProverCfg(_Strict):
    profile: str | None = None
    cli: AgentCliId = "zcode"
    account_provider: AgentAccountProviderId | None = None
    model: str = "GLM-5.4"
    thinking_effort: str | None = None
    disable_thinking_effort: bool = False
    reasoning_level: str | None = "max"
    effort: str | None = None
    accounts: list[str] = Field(default_factory=list)
    timeout_hours: float = Field(48, gt=0)
    session_db_per_task: bool = False
    selection_policy: SelectionPolicy | None = None
    fallbacks: list[FallbackEntry] = Field(default_factory=list)
    _profiles_ref: dict[str, AgentProfileSpec] = PrivateAttr(default_factory=dict)

    def chain(self, profiles: dict[str, AgentProfileSpec] | None = None) -> list[ResolvedAgentSpec]:
        prof_map = self._profiles_ref if profiles is None else profiles
        if self.profile:
            prof = prof_map.get(self.profile)
            if prof is None:
                raise ValueError(f"prover.profile references unknown agent profile {self.profile!r}")
            assert prof.account_provider is not None
            primary = ResolvedAgentSpec(
                profile_name=self.profile,
                coding_agent=prof.coding_agent,
                account_provider=prof.account_provider,
                model=prof.model,
                thinking_effort=prof.thinking_effort,
                disable_thinking_effort=prof.disable_thinking_effort,
                accounts=tuple(prof.accounts),
            )
        else:
            eff_effort = self.thinking_effort if self.thinking_effort is not None else (
                self.effort if self.effort is not None else self.reasoning_level
            )
            eff_provider = validate_agent_profile_fields(
                coding_agent=self.cli,
                account_provider=self.account_provider,
                model=self.model,
                thinking_effort=eff_effort,
                disable_thinking_effort=self.disable_thinking_effort,
            )
            primary = ResolvedAgentSpec(
                profile_name=None,
                coding_agent=self.cli,
                account_provider=eff_provider,
                model=self.model,
                thinking_effort=eff_effort,
                disable_thinking_effort=self.disable_thinking_effort,
                accounts=tuple(self.accounts),
            )
        return [primary, *(_resolve_fallback_entry(fb, prof_map, "prover") for fb in self.fallbacks)]


class ReviewerCfg(_Strict):
    profile: str | None = None
    cli: AgentCliId = "agy"
    account_provider: AgentAccountProviderId | None = None
    model: str = "gemini-4-carbon-high"
    thinking_effort: str | None = None
    disable_thinking_effort: bool = False
    effort: str | None = None  # Carbon tier is part of the model id; agy rejects --effort with it (spike S4)
    reasoning_level: str | None = None
    accounts: list[str] = Field(default_factory=list)
    timeout_hours: float = Field(6, gt=0)
    isolated_project: bool = True
    selection_policy: SelectionPolicy | None = None
    fallbacks: list[FallbackEntry] = Field(default_factory=list)
    _profiles_ref: dict[str, AgentProfileSpec] = PrivateAttr(default_factory=dict)

    def chain(self, profiles: dict[str, AgentProfileSpec] | None = None) -> list[ResolvedAgentSpec]:
        prof_map = self._profiles_ref if profiles is None else profiles
        if self.profile:
            prof = prof_map.get(self.profile)
            if prof is None:
                raise ValueError(f"reviewer.profile references unknown agent profile {self.profile!r}")
            assert prof.account_provider is not None
            primary = ResolvedAgentSpec(
                profile_name=self.profile,
                coding_agent=prof.coding_agent,
                account_provider=prof.account_provider,
                model=prof.model,
                thinking_effort=prof.thinking_effort,
                disable_thinking_effort=prof.disable_thinking_effort,
                accounts=tuple(prof.accounts),
            )
        else:
            eff_effort = self.thinking_effort if self.thinking_effort is not None else (
                self.effort if self.effort is not None else self.reasoning_level
            )
            eff_provider = validate_agent_profile_fields(
                coding_agent=self.cli,
                account_provider=self.account_provider,
                model=self.model,
                thinking_effort=eff_effort,
                disable_thinking_effort=self.disable_thinking_effort,
            )
            primary = ResolvedAgentSpec(
                profile_name=None,
                coding_agent=self.cli,
                account_provider=eff_provider,
                model=self.model,
                thinking_effort=eff_effort,
                disable_thinking_effort=self.disable_thinking_effort,
                accounts=tuple(self.accounts),
            )
        return [primary, *(_resolve_fallback_entry(fb, prof_map, "reviewer") for fb in self.fallbacks)]


class ReviewCfg(_Strict):
    mode: Literal["layered_with_prior", "layered_fresh", "gemini_only"] = "layered_with_prior"
    max_rounds: int = Field(30, ge=1)
    require_distinct_provider: bool = True


class AccountsCfg(_Strict):
    selection_policy: SelectionPolicy = "earliest_reset_balanced"
    refresh_interval_seconds: int = Field(300, ge=10)
    refresh_lead_seconds: int = Field(900, ge=60)
    rate_limit_cooldown_seconds: int = Field(300, ge=10)
    rate_limit_max_cooldown_seconds: int = Field(3600, ge=30)
    github_min_remaining: float = Field(0.05, ge=0, le=1)


class IsolationCfg(_Strict):
    enabled: bool = True
    triage: bool = True
    resolve: bool = True
    filesystem: bool = True
    network: bool = True
    block_configured_repos: bool = True
    blocked_urls: list[str] = Field(default_factory=lambda: list(DEFAULT_BLOCKED_URLS))
    extra_blocked_paths: list[str] = Field(default_factory=list)

    def stage_active(self, role: IsolationRole) -> bool:
        if not self.enabled:
            return False
        return self.triage if role == "triage" else self.resolve

    def filesystem_active(self, role: IsolationRole) -> bool:
        return self.stage_active(role) and self.filesystem

    def network_active(self, role: IsolationRole) -> bool:
        return self.stage_active(role) and self.network


QuotaRole = Literal["triage", "prover", "reviewer"]


class QuotaThresholdCfg(_Strict):
    weekly_min: float | None = Field(None, ge=0, le=1)
    five_hour_min: float | None = Field(None, ge=0, le=1)


class QuotaCfg(_Strict):
    weekly_min: float = Field(0.05, ge=0, le=1)
    five_hour_min: float = Field(0.10, ge=0, le=1)
    triage: QuotaThresholdCfg = QuotaThresholdCfg()
    prover: QuotaThresholdCfg = QuotaThresholdCfg()
    reviewer: QuotaThresholdCfg = QuotaThresholdCfg()
    glm_token_source: Literal["sk_json"] = "sk_json"
    glm_auth_header: Literal["raw", "bearer"] = "raw"
    glm_base_url: str = "https://api.z.ai"
    cache_seconds: int = Field(60, ge=0)

    def thresholds_for(self, role: QuotaRole | None = None) -> tuple[float, float]:
        """Return ``(weekly_min, five_hour_min)`` for ``role``, falling back to defaults."""
        if role is None:
            return self.weekly_min, self.five_hour_min
        ov: QuotaThresholdCfg = getattr(self, role)
        return (
            self.weekly_min if ov.weekly_min is None else ov.weekly_min,
            self.five_hour_min if ov.five_hour_min is None else ov.five_hour_min,
        )


class LeanCfg(_Strict):
    toolchain: str
    mathlib_tag: str
    build_semaphore: int = Field(3, ge=1)


class SubmitCfg(_Strict):
    mode: Literal["auto", "manual"] = "auto"
    recheck_upstream: bool = True
    max_prs_per_hour: int = Field(6, ge=1)


class PrTrackerCfg(_Strict):
    poll_minutes: int = Field(10, ge=1)


class ReworkCfg(_Strict):
    enabled: bool = True
    mode: Literal["auto", "manual"] | None = None  # None = follow submit.mode
    detect: Literal["closed", "changes_requested", "both"] = "closed"
    resubmit_strategy: Literal["new_pr", "update_or_new", "reopen"] = "new_pr"
    max_submissions_per_problem: int = Field(10, ge=1)
    poll_minutes: int = Field(10, ge=1)

    def effective_mode(self, submit_mode: str) -> str:
        return self.mode or submit_mode


class ResumerCfg(_Strict):
    interval_seconds: int = Field(60, ge=5)
    max_crash_retries: int = Field(3, ge=0)
    unknown_reset_probe_minutes: int = Field(15, ge=1)


class ControlCfg(_Strict):
    read_workers: int = Field(4, ge=1, le=16)
    max_reply_bytes: int = Field(1048576, ge=4096)
    stream_maxlen: int = Field(10000, ge=100)
    clock_skew_seconds: int = Field(60, ge=5)


class Settings(_Strict):
    max_parallel: int = Field(8, ge=1)
    adaptive_concurrency: bool = True
    pause: Literal["none", "drain", "stop"] = "none"
    dry_run: bool = False
    github_id: str
    fork_repo: str
    upstream_repo: str
    agent_profiles: dict[str, AgentProfileSpec] = Field(default_factory=dict)
    triage: TriageCfg = TriageCfg()
    prover: ProverCfg = ProverCfg()
    reviewer: ReviewerCfg = ReviewerCfg()
    review: ReviewCfg = ReviewCfg()
    quota: QuotaCfg = QuotaCfg()
    lean: LeanCfg
    submit: SubmitCfg = SubmitCfg()
    pr_tracker: PrTrackerCfg = PrTrackerCfg()
    rework: ReworkCfg = ReworkCfg()
    resumer: ResumerCfg = ResumerCfg()
    accounts: AccountsCfg = AccountsCfg()
    isolation: IsolationCfg = IsolationCfg()
    control: ControlCfg = ControlCfg()

    @model_validator(mode="after")
    def _validate_and_sync_profiles(self) -> Settings:
        for role_name in ("triage", "prover", "reviewer"):
            role_cfg = getattr(self, role_name)
            role_cfg._profiles_ref = self.agent_profiles
            chain = role_cfg.chain(self.agent_profiles)
            if role_cfg.profile and chain:
                primary = chain[0]
                role_cfg.cli = primary.coding_agent
                role_cfg.account_provider = primary.account_provider
                role_cfg.model = primary.model
                role_cfg.thinking_effort = primary.thinking_effort
                role_cfg.disable_thinking_effort = primary.disable_thinking_effort
                role_cfg.accounts = list(primary.accounts)
                if primary.coding_agent == "zcode":
                    role_cfg.reasoning_level = primary.thinking_effort
                else:
                    role_cfg.effort = primary.thinking_effort
        return self

    def resolve_chain(self, role: Literal["triage", "prover", "reviewer"]) -> list[ResolvedAgentSpec]:
        """Resolve a role's primary AgentProfile + fallbacks into concrete ResolvedAgentSpec entries."""
        role_cfg = getattr(self, role)
        return role_cfg.chain(self.agent_profiles)

    def effective_blocked_urls(self) -> list[str]:
        """Return deduplicated network blocklist entries including configured repos when enabled."""
        out: list[str] = []
        seen: set[str] = set()

        def _add(entry: str) -> None:
            cleaned = entry.strip()
            if not cleaned:
                return
            key = cleaned.lower()
            if key not in seen:
                seen.add(key)
                out.append(cleaned)

        for item in self.isolation.blocked_urls:
            _add(item)
        if self.isolation.block_configured_repos:
            for repo in (self.upstream_repo, self.fork_repo):
                r = repo.strip().strip("/")
                if r and "your-github-id" not in r.lower():
                    _add(f"github.com/{r}")
        return out


class Secrets(BaseModel):
    """Secrets from SK/sk.json. Unknown keys are ignored."""

    model_config = ConfigDict(extra="ignore")

    pg_url: SecretStr
    redis_url: SecretStr
    #: GitHub token; ``None`` means "rely on the ambient ``gh auth`` login".
    github_token: SecretStr | None = None
    #: z.ai credential for the quota endpoint (``SK/sk.json:ZAI_API_KEY``).
    zai_oauth_token: SecretStr | None = None
    #: AES-256-GCM master key for encrypting ``tlmc.accounts`` credentials.
    account_master_key: SecretStr | None = None
    #: Optional keyring of historical master keys for key rotation.
    account_master_keys: dict[str, SecretStr] = Field(default_factory=dict)
    #: Shared 64-hex HMAC key for the Redis control channel.
    control_hmac_key: SecretStr | None = None


_ENV_SECRET_MAP: tuple[tuple[str, str], ...] = (
    ("TLMC_PG_URL", "pg_url"),
    ("TLMC_REDIS_URL", "redis_url"),
    ("TLMC_GITHUB_TOKEN", "github_token"),
    ("TLMC_ZAI_OAUTH_TOKEN", "zai_oauth_token"),
    ("TLMC_ACCOUNT_MASTER_KEY", "account_master_key"),
    ("TLMC_CONTROL_HMAC_KEY", "control_hmac_key"),
)


def _build_pg_url_from_prefix(prefix: str) -> str | None:
    """Synthesize a PostgreSQL URL from ``{prefix}HOST/PORT/USER/PASSWORD/DB`` when HOST is set."""
    host = os.environ.get(f"{prefix}HOST", "").strip()
    if not host:
        return None
    port = os.environ.get(f"{prefix}PORT", "").strip() or "5432"
    user = os.environ.get(f"{prefix}USER", "").strip() or "tlmc"
    password = os.environ.get(f"{prefix}PASSWORD", "").strip()
    db = os.environ.get(f"{prefix}DB", "").strip() or "tlmc"
    auth = f"{quote_plus(user)}:{quote_plus(password)}" if password else quote_plus(user)
    return f"postgresql://{auth}@{host}:{port}/{quote_plus(db)}"


def _build_redis_url_from_prefix(prefix: str) -> str | None:
    """Synthesize a Redis URL from ``{prefix}HOST/PORT/USER/PASSWORD/DB`` when HOST is set."""
    host = os.environ.get(f"{prefix}HOST", "").strip()
    if not host:
        return None
    port = os.environ.get(f"{prefix}PORT", "").strip() or "6379"
    user = os.environ.get(f"{prefix}USER", "").strip()
    password = os.environ.get(f"{prefix}PASSWORD", "").strip()
    db = os.environ.get(f"{prefix}DB", "").strip() or "0"
    if user:
        auth = f"{quote_plus(user)}:{quote_plus(password)}@"
    elif password:
        auth = f":{quote_plus(password)}@"
    else:
        auth = ""
    return f"redis://{auth}{host}:{port}/{db}"


def _env_secrets() -> dict[str, str]:
    out: dict[str, str] = {}
    for env_key, field_name in _ENV_SECRET_MAP:
        val = os.environ.get(env_key, "").strip()
        if val:
            out[field_name] = val
    if "pg_url" not in out:
        pg_url = _build_pg_url_from_prefix("TLMC_PG_")
        if pg_url:
            out["pg_url"] = pg_url
    if "redis_url" not in out:
        redis_url = _build_redis_url_from_prefix("TLMC_REDIS_")
        if redis_url:
            out["redis_url"] = redis_url
    if "zai_oauth_token" not in out:
        zai = os.environ.get("ZAI_API_KEY", "").strip()
        if zai:
            out["zai_oauth_token"] = zai
    return out


def _default_container_secrets() -> dict[str, str]:
    """Return container-bundled connection fallbacks when no explicit config is provided."""
    out: dict[str, str] = {}
    pg_url = os.environ.get("TLMC_DEFAULT_PG_URL", "").strip() or _build_pg_url_from_prefix("TLMC_DEFAULT_PG_")
    if pg_url:
        out["pg_url"] = pg_url
    redis_url = os.environ.get("TLMC_DEFAULT_REDIS_URL", "").strip() or _build_redis_url_from_prefix("TLMC_DEFAULT_REDIS_")
    if redis_url:
        out["redis_url"] = redis_url
    return out


def _normalize_secrets(raw: dict[str, Any]) -> dict[str, Any]:
    """Map the documented ``SK/sk.json`` layout onto :class:`Secrets` fields.

    ``ZAI_API_KEY`` is accepted as an alias of ``zai_oauth_token``; explicit keys win.
    """
    out = dict(raw)
    if "zai_oauth_token" not in out and raw.get("ZAI_API_KEY"):
        out["zai_oauth_token"] = raw["ZAI_API_KEY"]
    return out


def settings_path(path: Path | None = None) -> Path:
    if path is not None:
        return path
    env = os.environ.get("TLMC_CONFIG", "").strip()
    return Path(env) if env else repo_root() / "config.json"


def secrets_path(path: Path | None = None) -> Path:
    if path is not None:
        return path
    env = os.environ.get("TLMC_SECRETS", "").strip()
    return Path(env) if env else repo_root() / "SK" / "sk.json"


def load_settings(path: Path | None = None) -> Settings:
    p = settings_path(path)
    if not p.is_file():
        raise FileNotFoundError(f"{p} not found; copy config.example.json to config.json and edit it")
    return Settings.model_validate(json.loads(p.read_text(encoding="utf-8")))


def load_secrets(path: Path | None = None) -> Secrets:
    p = secrets_path(path)
    if path is not None:
        if p.is_file():
            return Secrets.model_validate(_normalize_secrets(json.loads(p.read_text(encoding="utf-8"))))
        raise FileNotFoundError(
            f"{p} not found; copy SK/sk.json.example to SK/sk.json or set TLMC_PG_URL and TLMC_REDIS_URL"
        )

    file_vals = _normalize_secrets(json.loads(p.read_text(encoding="utf-8"))) if p.is_file() else {}
    env_vals = _env_secrets()
    merged = dict(file_vals)
    merged.update(env_vals)

    defaults = _default_container_secrets()
    for field in ("pg_url", "redis_url"):
        if field not in env_vals and field in defaults:
            current = merged.get(field)
            if field not in merged or "CHANGE_ME" in str(current or ""):
                merged[field] = defaults[field]

    if p.is_file():
        return Secrets.model_validate(merged)
    if not os.environ.get("TLMC_SECRETS", "").strip() and (env_vals or "pg_url" in merged or "redis_url" in merged):
        return Secrets.model_validate(merged)
    raise FileNotFoundError(
        f"{p} not found; copy SK/sk.json.example to SK/sk.json or set TLMC_PG_URL and TLMC_REDIS_URL"
    )
