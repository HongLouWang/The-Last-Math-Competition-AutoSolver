"""Builds real dependencies from the AppContext."""

from __future__ import annotations

import os
from typing import Literal

from tlmc.accounts.adapters import build_default_adapters
from tlmc.accounts.crypto import CredentialDecryptionError, MasterKeyRing
from tlmc.accounts.models import AccountLease
from tlmc.accounts.pool import AccountPool
from tlmc.agents.agy import AgyRunner
from tlmc.agents.base import AgentRunner
from tlmc.agents.claudecode import ClaudeCodeRunner
from tlmc.agents.codex import CodexRunner
from tlmc.agents.mcode import MCodeRunner
from tlmc.agents.opencode import OpenCodeRunner
from tlmc.agents.zcode import ZCODE_LOG_DIR, ZCodeRunner
from tlmc.checker import run_checks
from tlmc.config import ProverCfg, ReviewerCfg, RoleAgentSpec, Settings, load_secrets, load_settings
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
    "opencode": "OpenCode CLI",
    "mcode": "MiniMax Code CLI",
    "claudecode": "Claude Code CLI",
}

AgentRoleKind = Literal["triage", "prover", "reviewer"]


def single_account_quota_provider(cli: str) -> str:
    """Map an AgentCliId onto its single-account QuotaGate provider key."""
    if cli == "zcode":
        return "glm"
    if cli == "agy":
        return "gemini"
    return cli


def build_keyring(ctx: AppContext) -> MasterKeyRing | None:
    env_key = os.environ.get("TLMC_ACCOUNT_MASTER_KEY", "").strip() or None
    secrets = getattr(ctx, "secrets", None)
    active = secrets.account_master_key.get_secret_value() if (secrets and secrets.account_master_key) else None
    extra = (
        {k: v.get_secret_value() for k, v in secrets.account_master_keys.items()}
        if (secrets and secrets.account_master_keys)
        else None
    )
    if not env_key and not active and secrets is not None:
        # Reload SK/sk.json if a master key was added after service startup.
        try:
            fresh = load_secrets(getattr(ctx, "secrets_path", None))
        except Exception:  # noqa: BLE001
            fresh = None
        if fresh is not None and fresh.account_master_key:
            ctx.secrets = fresh
            active = fresh.account_master_key.get_secret_value()
            extra = (
                {k: v.get_secret_value() for k, v in fresh.account_master_keys.items()}
                if fresh.account_master_keys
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


def runner_for_spec(
    settings: Settings,
    spec: RoleAgentSpec,
    *,
    role: AgentRoleKind = "prover",
    quota_probe=None,
) -> AgentRunner:
    """Instantiate an ``AgentRunner`` for ``spec`` and ``role`` across all 6 CLIs."""
    schema = templates_dir() / "review.schema.json"
    if spec.cli == "zcode":
        cfg = ProverCfg(
            cli="zcode",
            model=spec.model or settings.prover.model,
            reasoning_level=spec.reasoning_level or settings.prover.reasoning_level,
            timeout_hours=settings.prover.timeout_hours,
            session_db_per_task=settings.prover.session_db_per_task,
        )
        return ZCodeRunner(cfg, reasoning_level=cfg.reasoning_level)
    if spec.cli == "agy":
        rcfg = ReviewerCfg(
            cli="agy",
            model=spec.model or settings.reviewer.model,
            effort=spec.effort,
            reasoning_level=spec.reasoning_level,
            timeout_hours=settings.reviewer.timeout_hours,
            isolated_project=settings.reviewer.isolated_project,
        )
        return AgyRunner(rcfg, schema, quota_probe=quota_probe)
    if spec.cli == "codex":
        return CodexRunner(
            model=spec.model or "gpt-5.4",
            effort=spec.effort or "high",
            schema_path=schema,
            quota_probe=quota_probe,
        )
    if spec.cli == "opencode":
        return OpenCodeRunner(
            model=spec.model or None,
            reasoning_level=spec.reasoning_level,
            effort=spec.effort,
            schema_path=schema,
            quota_probe=quota_probe,
        )
    if spec.cli == "mcode":
        return MCodeRunner(
            model=spec.model or None,
            reasoning_level=spec.reasoning_level,
            effort=spec.effort,
            schema_path=schema,
            quota_probe=quota_probe,
        )
    if spec.cli == "claudecode":
        return ClaudeCodeRunner(
            model=spec.model or None,
            effort=spec.effort,
            schema_path=schema,
            quota_probe=quota_probe,
        )
    raise ValueError(f"unsupported agent CLI: {spec.cli}")


def runner_for_role(
    settings: Settings,
    role: AgentRoleKind,
    *,
    quota_probe=None,
) -> AgentRunner:
    """Build the configured primary ``AgentRunner`` for ``triage``, ``prover``, or ``reviewer``."""
    role_cfg = getattr(settings, role)
    spec = RoleAgentSpec(
        cli=role_cfg.cli,
        model=role_cfg.model,
        reasoning_level=role_cfg.reasoning_level,
        effort=role_cfg.effort,
    )
    return runner_for_spec(settings, spec, role=role, quota_probe=quota_probe)


def runner_for_lease(settings: Settings, lease: AccountLease) -> AgentRunner:
    role_cfg = settings.reviewer if lease.provider == "agy" else settings.prover
    spec = RoleAgentSpec(
        cli=lease.provider,
        model=lease.model or role_cfg.model,
        reasoning_level=lease.reasoning_level or getattr(role_cfg, "reasoning_level", None),
        effort=lease.effort if lease.effort is not None else getattr(role_cfg, "effort", None),
    )
    return runner_for_spec(settings, spec, role="reviewer" if lease.provider == "agy" else "prover")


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
    rev_probe = GeminiQuotaProbe() if s.reviewer.cli == "agy" else None
    return WorkerDeps(
        engine=ctx.engine,
        settings_fn=load_settings,
        redis_state=ctx.redis_state,
        prover=runner_for_role(s, "prover"),
        reviewer=runner_for_role(s, "reviewer", quota_probe=rev_probe),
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
