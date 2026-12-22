"""Settings (config.json) and secrets (SK/sk.json) loading."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr

#: Redis logical database used by TLMC (keeps ``tlmc:*`` keys away from other apps on DB 0).
TLMC_REDIS_DB = 5


def repo_root() -> Path:
    """Return the repository root (override with TLMC_ROOT)."""
    env = os.environ.get("TLMC_ROOT")
    return Path(env) if env else Path(__file__).resolve().parents[2]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


AgentCliId = Literal["zcode", "agy", "codex"]
SelectionPolicy = Literal["earliest_reset_balanced", "most_headroom", "priority_drain"]


class RoleAgentSpec(_Strict):
    cli: AgentCliId
    model: str
    reasoning_level: str | None = None
    effort: str | None = None


class TriageCfg(_Strict):
    enabled: bool = True
    batch_size: int = Field(50, ge=1, le=200)
    cli: AgentCliId = "zcode"
    model: str = "GLM-5.4"
    reasoning_level: str = "low"
    effort: str | None = None
    selection_policy: SelectionPolicy | None = None
    fallbacks: list[RoleAgentSpec] = Field(default_factory=list)

    def chain(self) -> list[RoleAgentSpec]:
        primary = RoleAgentSpec(cli=self.cli, model=self.model, reasoning_level=self.reasoning_level, effort=self.effort)
        return [primary, *self.fallbacks]


class ProverCfg(_Strict):
    cli: AgentCliId = "zcode"
    model: str = "GLM-5.4"
    reasoning_level: str = "max"
    effort: str | None = None
    timeout_hours: float = Field(48, gt=0)
    session_db_per_task: bool = False
    selection_policy: SelectionPolicy | None = None
    fallbacks: list[RoleAgentSpec] = Field(default_factory=list)

    def chain(self) -> list[RoleAgentSpec]:
        primary = RoleAgentSpec(cli=self.cli, model=self.model, reasoning_level=self.reasoning_level, effort=self.effort)
        return [primary, *self.fallbacks]


class ReviewerCfg(_Strict):
    cli: AgentCliId = "agy"
    model: str = "gemini-4-carbon-high"
    effort: str | None = None  # Carbon tier is part of the model id; agy rejects --effort with it (spike S4)
    reasoning_level: str | None = None
    timeout_hours: float = Field(6, gt=0)
    isolated_project: bool = True
    selection_policy: SelectionPolicy | None = None
    fallbacks: list[RoleAgentSpec] = Field(default_factory=list)

    def chain(self) -> list[RoleAgentSpec]:
        primary = RoleAgentSpec(cli=self.cli, model=self.model, reasoning_level=self.reasoning_level, effort=self.effort)
        return [primary, *self.fallbacks]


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


class ResumerCfg(_Strict):
    interval_seconds: int = Field(60, ge=5)
    max_crash_retries: int = Field(3, ge=0)
    unknown_reset_probe_minutes: int = Field(15, ge=1)


class Settings(_Strict):
    max_parallel: int = Field(8, ge=1)
    adaptive_concurrency: bool = True
    pause: Literal["none", "drain", "stop"] = "none"
    dry_run: bool = False
    github_id: str
    fork_repo: str
    upstream_repo: str
    triage: TriageCfg = TriageCfg()
    prover: ProverCfg = ProverCfg()
    reviewer: ReviewerCfg = ReviewerCfg()
    review: ReviewCfg = ReviewCfg()
    quota: QuotaCfg = QuotaCfg()
    lean: LeanCfg
    submit: SubmitCfg = SubmitCfg()
    pr_tracker: PrTrackerCfg = PrTrackerCfg()
    resumer: ResumerCfg = ResumerCfg()
    accounts: AccountsCfg = AccountsCfg()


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


def _normalize_secrets(raw: dict[str, Any]) -> dict[str, Any]:
    """Map the shared SK/sk.json layout onto :class:`Secrets` fields.

    Explicit keys (``pg_url`` ...) win; otherwise values are derived from the personal
    credentials file layout (``rsi_the_last_math_competition_postgres``,
    ``personal_assistant_redis``, ``ZAI_API_KEY``).
    """
    out = dict(raw)
    pg = raw.get("rsi_the_last_math_competition_postgres")
    if "pg_url" not in out and isinstance(pg, dict) and pg.get("host_url"):
        out["pg_url"] = pg["host_url"]
    redis = raw.get("personal_assistant_redis")
    if "redis_url" not in out and isinstance(redis, dict) and redis.get("host_url"):
        out["redis_url"] = re.sub(r"/\d+$", "", redis["host_url"]) + f"/{TLMC_REDIS_DB}"
    if "zai_oauth_token" not in out and raw.get("ZAI_API_KEY"):
        out["zai_oauth_token"] = raw["ZAI_API_KEY"]
    return out


def load_settings(path: Path | None = None) -> Settings:
    p = path or repo_root() / "config.json"
    return Settings.model_validate(json.loads(p.read_text(encoding="utf-8")))


def load_secrets(path: Path | None = None) -> Secrets:
    p = path or repo_root() / "SK" / "sk.json"
    return Secrets.model_validate(_normalize_secrets(json.loads(p.read_text(encoding="utf-8"))))
