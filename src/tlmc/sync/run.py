"""Upstream sync (spec §6.1)."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy import Engine

from tlmc.config import Settings
from tlmc.db.models import SyncRun
from tlmc.db.repo import ProblemSnapshot, UpsertCounts, add_event, upsert_problems
from tlmc.db.session import session_scope, utcnow
from tlmc.gh import GhError
from tlmc.git_mirror import mirror_lock
from tlmc.github_pool import GitHubAccountPool
from tlmc.sync.parsers import UpstreamInfo, map_open_prs, parse_conjectures, parse_metadata

log = logging.getLogger(__name__)


@dataclass
class SyncResult:
    upstream_sha: str
    counts: UpsertCounts
    sync_run_id: int


def run_sync(
    engine: Engine,
    settings: Settings,
    mirror,
    gh,
    github_pool: GitHubAccountPool | None = None,
) -> SyncResult:
    from tlmc.gh import GhClient
    from tlmc.git_mirror import GitMirror

    started = utcnow()
    lease = None
    active_gh = gh
    active_mirror = mirror
    own_github_id = str(getattr(settings, "github_id", "") or "")

    if github_pool is not None and github_pool.has_accounts("sync"):
        lease, _, _ = github_pool.acquire("sync")
        if lease is not None:
            tok = lease.token
            own_github_id = lease.github_id or own_github_id
            active_gh = GhClient(tok)
            active_mirror = GitMirror(
                mirror.path,
                lease.fork_repo or getattr(mirror, "fork_repo", ""),
                mirror.upstream_repo,
                tok,
                runner=getattr(mirror, "_run", None),
                url_for=getattr(mirror, "_url_for", None),
            )

    submit_targets = github_pool.active_submit_targets() if github_pool is not None else []
    if not own_github_id and submit_targets:
        own_github_id = submit_targets[0][0]

    try:
        with mirror_lock(active_mirror.path):
            active_mirror.ensure()
            sha = active_mirror.fetch_upstream()
            active_mirror.checkout_upstream()
            meta = parse_metadata(active_mirror.path / "metadata.csv")
            conj = parse_conjectures(active_mirror.path / "conjectures")
        prs = map_open_prs(active_gh.list_open_prs(settings.upstream_repo), own_github_id)
        default = UpstreamInfo("open", None)
        snaps = [
            ProblemSnapshot(
                pid,
                md,
                digest,
                meta.get(pid, default).status,
                meta.get(pid, default).first_solver,
                prs.get(pid, []),
            )
            for pid, (md, digest) in conj.items()
        ]
        with session_scope(engine) as s:
            counts = upsert_problems(s, snaps, utcnow())
            run = SyncRun(
                started_at=started,
                finished_at=utcnow(),
                upstream_sha=sha,
                new_problems=counts.new,
                newly_solved=counts.newly_solved,
                statement_changed=counts.statement_changed,
                foreign_pr_problems=counts.foreign_pr,
            )
            s.add(run)
            s.flush()
            run_id = run.id
        if submit_targets:
            for _gid, fork_repo, tok, _acct_id, _acct_name in submit_targets:
                try:
                    GhClient(tok).repo_sync(fork_repo)
                except GhError as exc:
                    log.warning("fork sync failed for %s: %s", fork_repo, exc)
                    with session_scope(engine) as s:
                        add_event(s, "fork_sync_failed", {"fork": fork_repo, "error": str(exc)[:500]})
        else:
            legacy_fork = getattr(settings, "fork_repo", None) or getattr(active_mirror, "fork_repo", None)
            if legacy_fork:
                try:
                    active_gh.repo_sync(legacy_fork)
                except GhError as exc:
                    log.warning("fork sync failed: %s", exc)
                    with session_scope(engine) as s:
                        add_event(s, "fork_sync_failed", {"error": str(exc)[:500]})
        return SyncResult(sha, counts, run_id)
    finally:
        if lease is not None and github_pool is not None:
            github_pool.release(lease)
