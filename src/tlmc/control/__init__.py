"""Signed Redis Streams control channel for AutoResolver (no HTTP server)."""

from __future__ import annotations


def register_all() -> None:
    """Import query and write action modules so all handlers register in ACTIONS."""
    from tlmc.control import accounts_ops, actions, artifacts_ops, ctx_ops, queries, system_ops  # noqa: F401
