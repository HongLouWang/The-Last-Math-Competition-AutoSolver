from tlmc.states import (
    COMPLETED_STATES,
    PAUSED_STATES,
    can_transition,
)
from tlmc.states import TaskState as S


def test_happy_path_is_allowed():
    path = [S.QUEUED, S.PROVING, S.CHECKING, S.REVIEWING, S.READY_TO_SUBMIT, S.SUBMITTED]
    assert all(can_transition(a, b) for a, b in zip(path, path[1:], strict=False))


def test_send_back_and_pause_paths():
    assert can_transition(S.CHECKING, S.PROVING)
    assert can_transition(S.REVIEWING, S.PROVING)
    assert can_transition(S.PROVING, S.PAUSED_QUOTA)
    assert can_transition(S.PAUSED_QUOTA, S.REVIEWING)
    assert can_transition(S.CRASHED, S.FAILED_CRASH)
    assert can_transition(S.PROVING, S.REVIEWING)  # gemini_only mode skips CHECKING


def test_completed_states_are_terminal():
    for done in COMPLETED_STATES:
        assert not any(can_transition(done, other) for other in S)


def test_paused_set():
    assert PAUSED_STATES == {S.PAUSED_QUOTA, S.PAUSED_MANUAL, S.CRASHED}


def test_illegal_jump():
    assert not can_transition(S.QUEUED, S.SUBMITTED)
