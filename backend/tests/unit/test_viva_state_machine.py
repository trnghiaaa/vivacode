"""Exhaustive tests for the viva state machine (M10, design section 10)."""

from itertools import product

import pytest

from vivacode.errors import AppError
from vivacode.models.vivas import VIVA_STATES, VivaSession
from vivacode.viva import state_machine

ALLOWED_PAIRS: list[tuple[str, str]] = [
    (from_state, to_state)
    for from_state, targets in state_machine.ALLOWED_TRANSITIONS.items()
    for to_state in sorted(targets)
]

FORBIDDEN_PAIRS: list[tuple[str, str]] = [
    (from_state, to_state)
    for from_state, to_state in product(VIVA_STATES, VIVA_STATES)
    if to_state not in state_machine.ALLOWED_TRANSITIONS[from_state]
]


def test_allowed_transitions_keys_and_targets_match_viva_states() -> None:
    assert set(state_machine.ALLOWED_TRANSITIONS) == set(VIVA_STATES)
    assert set(VIVA_STATES) == state_machine.ALL_STATES
    for from_state, targets in state_machine.ALLOWED_TRANSITIONS.items():
        assert targets <= state_machine.ALL_STATES
        assert from_state not in targets
    assert {
        state
        for state, targets in state_machine.ALLOWED_TRANSITIONS.items()
        if state_machine.CANCELLED in targets
    } == state_machine.OPEN_STATES
    assert {
        state
        for state, targets in state_machine.ALLOWED_TRANSITIONS.items()
        if state_machine.MIC_CHECK in targets
    } == state_machine.CONSENT_FROM
    assert {
        state
        for state, targets in state_machine.ALLOWED_TRANSITIONS.items()
        if state_machine.DECLINED in targets
    } == state_machine.DECLINE_FROM


@pytest.mark.parametrize(("from_state", "to_state"), ALLOWED_PAIRS)
def test_can_transition_allowed_pair_returns_true(from_state: str, to_state: str) -> None:
    assert state_machine.can_transition(from_state, to_state) is True


@pytest.mark.parametrize(("from_state", "to_state"), ALLOWED_PAIRS)
def test_transition_allowed_pair_updates_state_and_returns_previous(
    from_state: str, to_state: str
) -> None:
    viva = VivaSession(state=from_state)

    previous = state_machine.transition(viva, to_state)

    assert previous == from_state
    assert viva.state == to_state


@pytest.mark.parametrize(("from_state", "to_state"), FORBIDDEN_PAIRS)
def test_can_transition_forbidden_pair_returns_false(from_state: str, to_state: str) -> None:
    assert state_machine.can_transition(from_state, to_state) is False


@pytest.mark.parametrize(("from_state", "to_state"), FORBIDDEN_PAIRS)
def test_transition_forbidden_pair_raises_conflict_and_leaves_state_unchanged(
    from_state: str, to_state: str
) -> None:
    viva = VivaSession(state=from_state)

    with pytest.raises(AppError) as caught:
        state_machine.transition(viva, to_state)

    assert caught.value.code == "conflict"
    assert viva.state == from_state


@pytest.mark.parametrize(
    ("from_state", "to_state"),
    [
        ("bogus", "ready"),
        ("ready", "bogus"),
        ("bogus", "still_bogus"),
    ],
)
def test_can_transition_unknown_state_returns_false(from_state: str, to_state: str) -> None:
    assert state_machine.can_transition(from_state, to_state) is False


@pytest.mark.parametrize(
    ("from_state", "to_state"),
    [
        ("bogus", "ready"),
        ("ready", "bogus"),
        ("bogus", "still_bogus"),
    ],
)
def test_transition_unknown_state_raises_conflict(from_state: str, to_state: str) -> None:
    viva = VivaSession(state=from_state)

    with pytest.raises(AppError) as caught:
        state_machine.transition(viva, to_state)

    assert caught.value.code == "conflict"
    assert viva.state == from_state


def test_transition_uses_custom_conflict_message() -> None:
    viva = VivaSession(state="submitted")

    with pytest.raises(AppError) as caught:
        state_machine.transition(viva, "recording", message="Already submitted.")

    assert caught.value.code == "conflict"
    assert caught.value.message == "Already submitted."
    assert viva.state == "submitted"


@pytest.mark.parametrize("state", sorted(state_machine.OPEN_STATES))
def test_cancel_open_viva_moves_to_cancelled_and_returns_previous(state: str) -> None:
    viva = VivaSession(state=state)

    previous = state_machine.cancel(viva)

    assert previous == state
    assert viva.state == "cancelled"


@pytest.mark.parametrize(
    "state",
    sorted(state_machine.ALL_STATES - state_machine.OPEN_STATES),
)
def test_cancel_non_open_viva_returns_none_and_leaves_state_unchanged(state: str) -> None:
    viva = VivaSession(state=state)

    assert state_machine.cancel(viva) is None
    assert viva.state == state
