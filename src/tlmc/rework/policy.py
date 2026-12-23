"""Pure rejection-detection rules."""

from __future__ import annotations

_DECISION_STATES = frozenset({"CHANGES_REQUESTED", "APPROVED", "DISMISSED"})


def has_changes_requested(comments: list[dict]) -> bool:
    """Return True if any reviewer's latest decision review is CHANGES_REQUESTED."""
    latest: dict[str, str] = {}
    for c in comments or []:
        if c.get("type") == "review" and c.get("state") in _DECISION_STATES:
            latest[str(c.get("author"))] = str(c["state"])
    return any(v == "CHANGES_REQUESTED" for v in latest.values())


def should_detect(detect: str, pr_state: str, comments: list[dict]) -> str | None:
    """Return the rejection kind ('closed' or 'changes_requested'), or None."""
    if pr_state == "closed" and detect in ("closed", "both"):
        return "closed"
    if pr_state == "open" and detect in ("changes_requested", "both") and has_changes_requested(comments):
        return "changes_requested"
    return None
