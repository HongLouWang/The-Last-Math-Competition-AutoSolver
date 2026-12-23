"""Collect raw PR feedback (comments, reviews, inline comments, failed check logs)."""

from __future__ import annotations

import re

from tlmc.gh import GhError

RUN_RE = re.compile(r"/actions/runs/(\d+)")
_FAILED_CONCLUSIONS = frozenset({"FAILURE", "TIMED_OUT", "CANCELLED"})


def collect_raw(gh, repo: str, number: int) -> dict:
    """Gather all available rejection evidence for PR ``#number`` in ``repo``."""
    view = gh.pr_view(repo, number)
    try:
        inline = gh.pr_inline_comments(repo, number)
    except GhError:
        inline = []
    failed: list[dict] = []
    for chk in view.get("statusCheckRollup") or []:
        if str(chk.get("conclusion", "")).upper() not in _FAILED_CONCLUSIONS:
            continue
        match = RUN_RE.search(chk.get("detailsUrl") or "")
        run_id = match.group(1) if match else None
        log_text = ""
        if run_id:
            try:
                log_text = gh.pr_failed_log(repo, run_id)
            except GhError:
                log_text = ""
        failed.append({"name": chk.get("name"), "run_id": run_id, "log": log_text})
    return {
        "state": view.get("state"),
        "comments": [
            {"author": (c.get("author") or {}).get("login"), "body": c.get("body", "")}
            for c in view.get("comments") or []
        ],
        "reviews": [
            {"author": (r.get("author") or {}).get("login"), "state": r.get("state"), "body": r.get("body", "")}
            for r in view.get("reviews") or []
        ],
        "inline": [
            {"author": (c.get("user") or {}).get("login"), "path": c.get("path"), "body": c.get("body", "")}
            for c in inline
        ],
        "failed_checks": failed,
    }
