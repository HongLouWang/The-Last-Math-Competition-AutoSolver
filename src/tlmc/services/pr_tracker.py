"""PR tracker service (spec §10)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime

from sqlalchemy import Engine, select

from tlmc import hooks
from tlmc.db.models import Problem, Submission
from tlmc.db.repo import add_event
from tlmc.db.session import session_scope, utcnow
from tlmc.gh import GhError
from tlmc.github_pool import GitHubAccountPool
from tlmc.states import LocalStatus

log = logging.getLogger(__name__)


def _ts(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def collect_comments(view: dict) -> list[dict]:
    out = [
        {
            "type": "comment",
            "author": (c.get("author") or {}).get("login"),
            "body": c.get("body", ""),
            "created_at": c.get("createdAt"),
        }
        for c in view.get("comments") or []
    ]
    out += [
        {
            "type": "review",
            "author": (r.get("author") or {}).get("login"),
            "state": r.get("state"),
            "body": r.get("body", ""),
            "created_at": r.get("submittedAt"),
        }
        for r in view.get("reviews") or []
    ]
    return out


def poll_once(
    engine: Engine,
    gh,
    upstream_repo: str,
    clock: Callable[[], datetime] = utcnow,
    merged_hook: Callable[[Submission], None] | None = None,
    closed_hook: Callable[[Submission], None] | None = None,
    github_pool: GitHubAccountPool | None = None,
) -> dict[str, int]:
    from tlmc.gh import GhClient

    lease = None
    active_gh = gh
    if github_pool is not None and github_pool.has_accounts("sync"):
        lease, _, _ = github_pool.acquire("sync")
        if lease is not None:
            active_gh = GhClient(lease.token)
    try:
        rep = dict.fromkeys(("polled", "merged", "closed", "errors"), 0)
        with session_scope(engine) as s:
            open_subs = [
                (x.id, x.pr_number)
                for x in s.scalars(
                    select(Submission)
                    .where(Submission.pr_state == "open", Submission.pr_number.is_not(None))
                    .order_by(Submission.id)
                )
            ]
        for sub_id, number in open_subs:
            try:
                view = active_gh.pr_view(upstream_repo, number)
            except GhError as exc:
                log.warning("gh pr view #%s failed: %s", number, exc)
                rep["errors"] += 1
                continue
            rep["polled"] += 1
            state = str(view.get("state", "")).upper()
            hook = None
            with session_scope(engine) as s:
                sub = s.get(Submission, sub_id)
                sub.pr_comments = collect_comments(view)
                sub.last_polled_at = clock()
                if state == "MERGED":
                    sub.pr_state, sub.merged_at = "merged", _ts(view.get("mergedAt")) or clock()
                    s.get(Problem, sub.problem_id).local_status = LocalStatus.merged
                    add_event(s, "pr_merged", {"pr": number}, task_id=sub.task_id, problem_id=sub.problem_id)
                    hook = merged_hook or hooks.on_pr_merged
                    rep["merged"] += 1
                elif state == "CLOSED":
                    sub.pr_state, sub.closed_at = "closed", _ts(view.get("closedAt")) or clock()
                    s.get(Problem, sub.problem_id).local_status = LocalStatus.pr_closed
                    add_event(s, "pr_closed", {"pr": number}, task_id=sub.task_id, problem_id=sub.problem_id)
                    hook = closed_hook or hooks.on_pr_closed
                    rep["closed"] += 1
            if hook is not None:
                try:
                    hook(sub)
                except Exception:  # noqa: BLE001 - hooks must never break tracking
                    log.exception("PR hook failed for #%s", number)
        return rep
    finally:
        if lease is not None and github_pool is not None:
            github_pool.release(lease)
