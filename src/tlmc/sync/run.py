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
from tlmc.sync.parsers import UpstreamInfo, map_open_prs, parse_conjectures, parse_metadata

log = logging.getLogger(__name__)


@dataclass
class SyncResult:
    upstream_sha: str
    counts: UpsertCounts
    sync_run_id: int


def run_sync(engine: Engine, settings: Settings, mirror, gh, account_pool=None) -> SyncResult:
    from tlmc.gh import GhClient
    from tlmc.git_mirror import GitMirror

    started = utcnow()
    lease = None
    active_gh = gh
    active_mirror = mirror
    if account_pool is not None and account_pool.has_github_accounts("sync"):
        lease, _, _ = account_pool.acquire_github("sync")
        if lease is not None:
            tok = str(lease.credentials["token"])
            active_gh = GhClient(tok)
            active_mirror = GitMirror(mirror.path, mirror.fork_repo, mirror.upstream_repo, tok,
                                      runner=mirror._run, url_for=mirror._url_for)
    try:
        with mirror_lock(active_mirror.path):
            active_mirror.ensure()
            sha = active_mirror.fetch_upstream()
            active_mirror.checkout_upstream()
            meta = parse_metadata(active_mirror.path / "metadata.csv")
            conj = parse_conjectures(active_mirror.path / "conjectures")
        prs = map_open_prs(active_gh.list_open_prs(settings.upstream_repo), settings.github_id)
        default = UpstreamInfo("open", None)
        snaps = [
            ProblemSnapshot(pid, md, digest, meta.get(pid, default).status, meta.get(pid, default).first_solver,
                            prs.get(pid, []))
            for pid, (md, digest) in conj.items()
        ]
        with session_scope(engine) as s:
            counts = upsert_problems(s, snaps, utcnow())
            run = SyncRun(started_at=started, finished_at=utcnow(), upstream_sha=sha, new_problems=counts.new,
                          newly_solved=counts.newly_solved, statement_changed=counts.statement_changed,
                          foreign_pr_problems=counts.foreign_pr)
            s.add(run)
            s.flush()
            run_id = run.id
        submit_targets = account_pool.active_github_submit_targets() if account_pool is not None else []
        if submit_targets:
            for fork_repo, tok in submit_targets:
                try:
                    GhClient(tok).repo_sync(fork_repo)
                except GhError as exc:
                    log.warning("fork sync failed for %s: %s", fork_repo, exc)
                    with session_scope(engine) as s:
                        add_event(s, "fork_sync_failed", {"fork": fork_repo, "error": str(exc)[:500]})
        else:
            try:
                active_gh.repo_sync(settings.fork_repo)
            except GhError as exc:
                log.warning("fork sync failed: %s", exc)
                with session_scope(engine) as s:
                    add_event(s, "fork_sync_failed", {"error": str(exc)[:500]})
        return SyncResult(sha, counts, run_id)
    finally:
        if lease is not None:
            account_pool.release_github(lease)
