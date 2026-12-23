"""Enumerations and the task state machine (spec §5)."""

from enum import StrEnum


class TaskState(StrEnum):
    QUEUED = "QUEUED"
    PROVING = "PROVING"
    CHECKING = "CHECKING"
    REVIEWING = "REVIEWING"
    READY_TO_SUBMIT = "READY_TO_SUBMIT"
    SUBMITTED = "SUBMITTED"
    UNPROVABLE = "UNPROVABLE"
    FAILED_BUDGET = "FAILED_BUDGET"
    FAILED_CRASH = "FAILED_CRASH"
    ABORTED = "ABORTED"
    PAUSED_QUOTA = "PAUSED_QUOTA"
    PAUSED_MANUAL = "PAUSED_MANUAL"
    CRASHED = "CRASHED"


class LocalStatus(StrEnum):
    available = "available"
    in_progress = "in_progress"
    ready_to_submit = "ready_to_submit"
    submitted = "submitted"
    merged = "merged"
    pr_closed = "pr_closed"
    resubmit_exhausted = "resubmit_exhausted"
    unprovable = "unprovable"
    solved_upstream = "solved_upstream"


class UpstreamStatus(StrEnum):
    open = "open"
    proven = "proven"
    disproven = "disproven"


class Outcome(StrEnum):
    proved = "proved"
    disproved = "disproved"
    unprovable = "unprovable"


class UnprovableCategory(StrEnum):
    ill_defined = "ill_defined"
    equivalent_to_open_problem = "equivalent_to_open_problem"
    missing_mathlib_infra = "missing_mathlib_infra"
    beyond_budget = "beyond_budget"
    other = "other"


class Pause(StrEnum):
    none = "none"
    drain = "drain"
    stop = "stop"


S = TaskState

RUNNING_STATES = frozenset({S.QUEUED, S.PROVING, S.CHECKING, S.REVIEWING, S.READY_TO_SUBMIT})
PAUSED_STATES = frozenset({S.PAUSED_QUOTA, S.PAUSED_MANUAL, S.CRASHED})
COMPLETED_STATES = frozenset({S.SUBMITTED, S.UNPROVABLE, S.FAILED_BUDGET, S.FAILED_CRASH, S.ABORTED})

_INTERRUPTS = {S.PAUSED_MANUAL, S.CRASHED, S.ABORTED}

_TRANSITIONS: dict[TaskState, frozenset[TaskState]] = {
    S.QUEUED: frozenset({S.PROVING} | _INTERRUPTS),
    S.PROVING: frozenset(
        {S.PROVING, S.CHECKING, S.REVIEWING, S.UNPROVABLE, S.FAILED_BUDGET, S.PAUSED_QUOTA} | _INTERRUPTS
    ),
    S.CHECKING: frozenset({S.PROVING, S.REVIEWING, S.FAILED_BUDGET} | _INTERRUPTS),
    S.REVIEWING: frozenset({S.PROVING, S.READY_TO_SUBMIT, S.FAILED_BUDGET, S.PAUSED_QUOTA} | _INTERRUPTS),
    S.READY_TO_SUBMIT: frozenset({S.SUBMITTED} | _INTERRUPTS),
    S.PAUSED_QUOTA: frozenset({S.PROVING, S.REVIEWING, S.PAUSED_MANUAL, S.ABORTED}),
    S.PAUSED_MANUAL: frozenset({S.PROVING, S.CHECKING, S.REVIEWING, S.READY_TO_SUBMIT, S.ABORTED}),
    S.CRASHED: frozenset({S.PROVING, S.CHECKING, S.REVIEWING, S.READY_TO_SUBMIT, S.FAILED_CRASH, S.ABORTED}),
}


def can_transition(src: TaskState, dst: TaskState) -> bool:
    return dst in _TRANSITIONS.get(src, frozenset())
