"""Builds real dependencies from the AppContext."""

from __future__ import annotations

from functools import partial

from tlmc.agents.agy import AgyRunner
from tlmc.agents.zcode import ZCODE_LOG_DIR, ZCodeRunner
from tlmc.checker import run_checks
from tlmc.config import load_settings
from tlmc.context import AppContext
from tlmc.lean_template import ensure_template
from tlmc.paths import archive_dir, mirror_dir, reviews_dir, runs_dir, templates_dir
from tlmc.quota.gate import QuotaGate
from tlmc.quota.gemini import GeminiQuotaProbe
from tlmc.quota.glm import GlmQuotaProbe
from tlmc.workspace import rules_excerpt
from tlmc.worker import Submitter, WorkerDeps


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
    return WorkerDeps(
        engine=ctx.engine,
        settings_fn=load_settings,
        redis_state=ctx.redis_state,
        prover=ZCodeRunner(s.prover),
        reviewer=AgyRunner(s.reviewer, templates_dir() / "review.schema.json", quota_probe=GeminiQuotaProbe()),
        quota=build_quota_gate(ctx),
        checker=lambda ws, thm: run_checks(ws, thm, load_settings(), ctx.redis_state),
        submitter=submitter,
        lean_template=template,
        runs_base=runs_dir(),
        reviews_base=reviews_dir(),
        archive_base=archive_dir(),
        rules_md=rules_excerpt(readme),
    )
