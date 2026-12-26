"""Builds the real services from an AppContext."""

from __future__ import annotations

from collections.abc import Callable

from tlmc.agents.agy import AGY_HOME
from tlmc.agents.zcode import ZCODE_HOME
from tlmc.archiver.service import ArchiveRoots
from tlmc.config import load_settings
from tlmc.context import AppContext
from tlmc.paths import archive_dir
from tlmc.services.procs import Spawner
from tlmc.services.resumer import Resumer, ResumerDeps
from tlmc.services.scheduler import Scheduler, SchedulerDeps
from tlmc.sync.run import run_sync
from tlmc.wiring import build_account_pool, build_github_pool


def build_spawner() -> Spawner:
    return Spawner()


def make_sync_fn(ctx: AppContext) -> Callable[[], object]:
    gh_pool = build_github_pool(ctx)
    return lambda: run_sync(ctx.engine, load_settings(), ctx.mirror, ctx.gh, github_pool=gh_pool)


def build_scheduler(ctx: AppContext, spawner: Spawner) -> Scheduler:
    pool = build_account_pool(ctx)
    return Scheduler(
        SchedulerDeps(
            engine=ctx.engine,
            settings_fn=load_settings,
            redis_state=ctx.redis_state,
            sync_fn=make_sync_fn(ctx),
            spawner=spawner,
            account_pool=pool,
        )
    )


def build_resumer(ctx: AppContext, spawner: Spawner) -> Resumer:
    return Resumer(
        ResumerDeps(
            engine=ctx.engine,
            settings_fn=load_settings,
            redis_state=ctx.redis_state,
            spawner=spawner,
            account_pool=build_account_pool(ctx),
        )
    )


def archive_roots() -> ArchiveRoots:
    from pathlib import Path

    from tlmc.paths import accounts_dir

    return ArchiveRoots(
        archive=archive_dir(),
        zcode_cli=ZCODE_HOME / "cli",
        agy_home=AGY_HOME,
        accounts_base=accounts_dir(),
        codex_home=Path.home() / ".codex",
        opencode_data=Path.home() / ".local" / "share" / "opencode",
        mcode_home=Path.home() / ".minimax",
        claude_home=Path.home() / ".claude",
    )
