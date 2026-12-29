"""Signed Redis Streams control channel for AutoSolver (no HTTP server)."""

from __future__ import annotations


def register_all() -> None:
    """Import query and write action modules so all handlers register in ACTIONS."""
    from tlmc.control import (  # noqa: F401
        accounts_ops,
        actions,
        artifacts_ops,
        ctx_ops,
        github_ops,
        providers_ops,
        queries,
        routing_ops,
        stats_ops,
        system_ops,
    )
