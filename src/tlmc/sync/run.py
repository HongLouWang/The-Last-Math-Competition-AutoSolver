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


def run_sync(engine: Engine, settings: Settings, mirror, gh) -> SyncResult:
    started = utcnow()
    with mirror_lock(mirror.path):
        mirror.ensure()
        sha = mirror.fetch_upstream()
        mirror.checkout_upstream()
        meta = parse_metadata(mirror.path / "metadata.csv")
        conj = parse_conjectures(mirror.path / "conjectures")
    prs = map_open_prs(gh.list_open_prs(settings.upstream_repo), settings.github_id)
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
    try:
        gh.repo_sync(settings.fork_repo)
    except GhError as exc:
        log.warning("fork sync failed: %s", exc)
        with session_scope(engine) as s:
            add_event(s, "fork_sync_failed", {"error": str(exc)[:500]})
    return SyncResult(sha, counts, run_id)
