"""Extension points fired by the PR tracker. Intentionally empty in v1 (spec §10)."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tlmc.db.models import Submission


def on_pr_merged(submission: Submission) -> None:
    """Called once after a tracked PR is merged upstream."""


def on_pr_closed(submission: Submission) -> None:
    """Called once after a tracked PR is closed without being merged."""
