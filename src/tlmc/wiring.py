"""Builds real dependencies from the AppContext."""

from __future__ import annotations

import os

from tlmc.accounts.adapters import build_default_adapters
from tlmc.accounts.crypto import CredentialDecryptionError, MasterKeyRing
from tlmc.accounts.models import AccountLease
from tlmc.accounts.pool import AccountPool
from tlmc.agents.agy import AgyRunner
from tlmc.agents.base import AgentRunner
from tlmc.agents.codex import CodexRunner
from tlmc.agents.zcode import ZCODE_LOG_DIR, ZCodeRunner
from tlmc.checker import run_checks
from tlmc.config import ProverCfg, ReviewerCfg, Settings, load_settings
from tlmc.context import AppContext
from tlmc.lean_template import ensure_template
from tlmc.paths import accounts_dir, archive_dir, mirror_dir, reviews_dir, runs_dir, templates_dir
from tlmc.quota.gate import QuotaGate
from tlmc.quota.gemini import GeminiQuotaProbe
from tlmc.quota.glm import GlmQuotaProbe
from tlmc.worker import Submitter, WorkerDeps
from tlmc.workspace import rules_excerpt

CLI_LABELS: dict[str, str] = {
    "zcode": "ZCode CLI",
    "agy": "Antigravity CLI",
    "codex": "Codex CLI",
}


def build_keyring(ctx: AppContext) -> MasterKeyRing | None:
    env_key = os.environ.get("TLMC_ACCOUNT_MASTER_KEY", "").strip() or None
    active = ctx.secrets.account_master_key.get_secret_value() if (ctx.secrets and ctx.secrets.account_master_key) else None
    extra = (
        {k: v.get_secret_value() for k, v in ctx.secrets.account_master_keys.items()}
        if (ctx.secrets and ctx.secrets.account_master_keys)
        else None
    )
    if not env_key and not active:
        return None
    try:
        return MasterKeyRing.from_sources(env_key, active, extra)
    except CredentialDecryptionError:
        return None


def build_account_pool(ctx: AppContext) -> AccountPool:
    return AccountPool(
        engine=ctx.engine,
        settings_fn=load_settings,
        redis_state=ctx.redis_state,
        keyring=build_keyring(ctx),
        adapters=build_default_adapters(ctx.settings),
        sandboxes_dir=accounts_dir(),
    )


def runner_for_lease(settings: Settings, lease: AccountLease) -> AgentRunner:
    schema = templates_dir() / "review.schema.json"
    if lease.provider == "zcode":
        cfg = ProverCfg(
            cli="zcode",
            model=lease.model or settings.prover.model,
            reasoning_level=lease.reasoning_level or settings.prover.reasoning_level,
            timeout_hours=settings.prover.timeout_hours,
            session_db_per_task=settings.prover.session_db_per_task,
        )
        return ZCodeRunner(cfg, reasoning_level=cfg.reasoning_level)
    if lease.provider == "agy":
        rcfg = ReviewerCfg(
            cli="agy",
            model=lease.model or settings.reviewer.model,
            effort=lease.effort,
            timeout_hours=settings.reviewer.timeout_hours,
            isolated_project=settings.reviewer.isolated_project,
        )
        return AgyRunner(rcfg, schema)
    if lease.provider == "codex":
        return CodexRunner(
            model=lease.model or "gpt-5.4",
            effort=lease.effort or "high",
            schema_path=schema,
        )
    raise ValueError(f"unsupported agent provider on lease: {lease.provider}")


def build_quota_gate(ctx: AppContext) -> QuotaGate:
    q = ctx.settings.quota
    token = ctx.secrets.zai_oauth_token.get_secret_value() if ctx.secrets and ctx.secrets.zai_oauth_token else ""
    probes = {
        "glm": GlmQuotaProbe(token, q.glm_auth_header, q.glm_base_url, ZCODE_LOG_DIR),
        "gemini": GeminiQuotaProbe(),
    }
    return QuotaGate(probes, load_settings, ctx.redis_state, ctx.engine)


def build_worker_deps(ctx: AppContext, submitter: Submitter | None = None) -> WorkerDeps:
    s = ctx.settings
    template = ensure_template(s.lean)
    readme = (mirror_dir() / "README.md").read_text(encoding="utf-8")
    pool = build_account_pool(ctx)
    return WorkerDeps(
        engine=ctx.engine,
        settings_fn=load_settings,
        redis_state=ctx.redis_state,
        prover=ZCodeRunner(s.prover),
        reviewer=AgyRunner(s.reviewer, templates_dir() / "review.schema.json", quota_probe=GeminiQuotaProbe()),
        quota=build_quota_gate(ctx),
        account_pool=pool,
        runner_factory=lambda lease: runner_for_lease(load_settings(), lease),
        checker=lambda ws, thm: run_checks(ws, thm, load_settings(), ctx.redis_state),
        submitter=submitter,
        lean_template=template,
        runs_base=runs_dir(),
        reviews_base=reviews_dir(),
        archive_base=archive_dir(),
        rules_md=rules_excerpt(readme),
    )
