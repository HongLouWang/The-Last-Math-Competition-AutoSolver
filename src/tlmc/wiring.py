"""Builds real dependencies from the AppContext."""

from __future__ import annotations

import os
from typing import Any, Literal

from tlmc.accounts.crypto import CredentialDecryptionError, MasterKeyRing
from tlmc.accounts.models import AccountLease
from tlmc.accounts.pool import AccountPool
from tlmc.agents.agy import AgyRunner
from tlmc.agents.base import AgentRunner
from tlmc.agents.claudecode import ClaudeCodeRunner
from tlmc.agents.codex import CodexRunner
from tlmc.agents.mcode import MCodeRunner
from tlmc.agents.opencode import OpenCodeRunner
from tlmc.agents.zcode import ZCodeRunner
from tlmc.checker import run_checks
from tlmc.config import Settings, load_secrets, load_settings
from tlmc.context import AppContext
from tlmc.github_pool import GitHubAccountPool
from tlmc.lean_template import ensure_template
from tlmc.paths import accounts_dir, archive_dir, mirror_dir, reviews_dir, runs_dir, templates_dir
from tlmc.routing.cache import RoutingSnapshotCache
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

AgentRoleKind = Literal["triage", "prover", "reviewer", "rework"]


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


def build_routing_cache(ctx: AppContext) -> RoutingSnapshotCache:
    return RoutingSnapshotCache(ctx.engine, ctx.redis_state)


def build_account_pool(ctx: AppContext) -> AccountPool:
    return AccountPool(
        engine=ctx.engine,
        settings_fn=load_settings,
        redis_state=ctx.redis_state,
        keyring=build_keyring(ctx),
        sandboxes_dir=accounts_dir(),
        routing_cache=build_routing_cache(ctx),
    )


def build_github_pool(ctx: AppContext) -> GitHubAccountPool:
    return GitHubAccountPool(
        engine=ctx.engine,
        redis_state=ctx.redis_state,
        keyring=build_keyring(ctx),
        routing_cache=build_routing_cache(ctx),
    )


def runner_for_lease(
    settings: Settings,
    lease: AccountLease,
    *,
    role: AgentRoleKind = "prover",
    quota_probe=None,
    timeout_hours: float | None = None,
    extra_options: dict[str, Any] | None = None,
) -> AgentRunner:
    """Instantiate an ``AgentRunner`` for ``lease`` using clean keyword arguments."""
    _ = settings
    schema = templates_dir() / "review.schema.json"
    cli = lease.coding_agent
    eff = lease.thinking_effort
    opts = extra_options or {}
    if cli == "zcode":
        return ZCodeRunner(
            model=lease.model or "GLM-5.4",
            thinking_effort=eff,
            timeout_hours=timeout_hours if timeout_hours is not None else 48.0,
            session_db_per_task=bool(opts.get("session_db_per_task", False)),
            runtime_overlay=lease.runtime_overlay,
        )
    if cli == "agy":
        return AgyRunner(
            schema_path=schema,
            quota_probe=quota_probe,
            model=lease.model or "gemini-4-carbon-high",
            thinking_effort=eff,
            timeout_hours=timeout_hours if timeout_hours is not None else 6.0,
            isolated_project=bool(opts.get("isolated_project", True)),
        )
    if cli == "codex":
        return CodexRunner(
            model=lease.model or "gpt-5.4",
            effort=eff,
            schema_path=schema,
            quota_probe=quota_probe,
        )
    if cli == "opencode":
        return OpenCodeRunner(
            model=lease.model or None,
            thinking_effort=eff,
            schema_path=schema,
            quota_probe=quota_probe,
            runtime_overlay=lease.runtime_overlay,
        )
    if cli == "mcode":
        return MCodeRunner(
            model=lease.model or None,
            thinking_effort=eff,
            schema_path=schema,
            quota_probe=quota_probe,
            runtime_overlay=lease.runtime_overlay,
        )
    if cli == "claudecode":
        return ClaudeCodeRunner(
            model=lease.model or None,
            effort=eff,
            schema_path=schema,
            quota_probe=quota_probe,
        )
    raise ValueError(f"unsupported agent CLI: {cli}")


def build_worker_deps(ctx: AppContext, submitter: Submitter | None = None) -> WorkerDeps:
    s = ctx.settings
    template = ensure_template(s.lean)
    readme = (mirror_dir() / "README.md").read_text(encoding="utf-8")
    pool = build_account_pool(ctx)
    return WorkerDeps(
        engine=ctx.engine,
        settings_fn=load_settings,
        redis_state=ctx.redis_state,
        account_pool=pool,
        runner_factory=lambda lease, *, role="prover", timeout_hours=None, extra_options=None: runner_for_lease(
            load_settings(),
            lease,
            role=role,
            timeout_hours=timeout_hours,
            extra_options=extra_options,
        ),
        checker=lambda ws, thm: run_checks(ws, thm, load_settings(), ctx.redis_state),
        submitter=submitter,
        lean_template=template,
        runs_base=runs_dir(),
        reviews_base=reviews_dir(),
        archive_base=archive_dir(),
        rules_md=rules_excerpt(readme),
    )
