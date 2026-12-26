"""Builds the PR submitter used by workers."""

from __future__ import annotations

from tlmc.config import load_settings
from tlmc.context import AppContext
from tlmc.submitter import PrSubmitter
from tlmc.sync.run import run_sync
from tlmc.wiring import build_github_pool


def maybe_submitter(ctx: AppContext) -> PrSubmitter | None:
    if ctx.mirror is None or ctx.gh is None:
        return None
    gh_pool = build_github_pool(ctx)
    return PrSubmitter(
        ctx.engine,
        load_settings,
        ctx.redis_state,
        ctx.mirror,
        ctx.gh,
        sync_fn=lambda: run_sync(ctx.engine, load_settings(), ctx.mirror, ctx.gh, github_pool=gh_pool),
        github_pool=gh_pool,
    )
