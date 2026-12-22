"""Returns the submitter for the worker. Plan 3 replaces the body with the real Submitter."""

from tlmc.context import AppContext


def maybe_submitter(ctx: AppContext):
    return None
