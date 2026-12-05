"""Consent transitions in the viva state machine (M9, design section 10)."""

from datetime import UTC, datetime

import pytest

from vivacode.errors import AppError
from vivacode.models import VivaSession
from vivacode.viva import state_machine

NOW = datetime(2026, 12, 5, 2, 0, tzinfo=UTC)
ALL_STATES = sorted(
    state_machine.OPEN_STATES
    | {"scoring", "submitted", "reviewed", "reset", "expired", "cancelled"}
)


def _viva(state: str, *, consented: bool = False) -> VivaSession:
    viva = VivaSession(state=state)
    if consented:
        viva.consent_at = NOW
        viva.consent_version = "2026-11-v1"
    return viva


@pytest.mark.parametrize("state", ["ready", "consent", "declined"])
def test_give_consent_moves_to_mic_check_and_stores_time_and_version(state: str) -> None:
    viva = _viva(state)

    assert state_machine.consent_given(viva) is False
    state_machine.give_consent(viva, version="2026-11-v1", now=NOW)

    assert viva.state == "mic_check"
    assert viva.consent_at == NOW
    assert viva.consent_version == "2026-11-v1"


def test_consent_given_is_true_once_consent_was_recorded() -> None:
    viva = _viva("mic_check", consented=True)

    assert state_machine.consent_given(viva) is True
    with pytest.raises(AppError) as caught:
        state_machine.give_consent(viva, version="2026-11-v1", now=NOW)
    assert caught.value.code == "conflict"


@pytest.mark.parametrize(
    "state", [s for s in ALL_STATES if s not in {"ready", "consent", "declined", "mic_check"}]
)
def test_consent_refused_with_conflict_in_other_states(state: str) -> None:
    viva = _viva(state)

    with pytest.raises(AppError) as caught:
        state_machine.consent_given(viva)
    assert caught.value.code == "conflict"
    assert viva.state == state


def test_mic_check_without_stored_consent_is_a_conflict() -> None:
    with pytest.raises(AppError) as caught:
        state_machine.consent_given(_viva("mic_check"))
    assert caught.value.code == "conflict"


def test_not_open_says_the_viva_is_not_open_yet() -> None:
    with pytest.raises(AppError) as caught:
        state_machine.consent_declined(_viva("not_open"))
    assert caught.value.message == "This viva isn't open yet."


@pytest.mark.parametrize("state", ["ready", "consent"])
def test_decline_moves_to_declined_without_consent(state: str) -> None:
    viva = _viva(state)

    assert state_machine.consent_declined(viva) is False
    state_machine.decline_consent(viva)

    assert viva.state == "declined"
    assert viva.consent_at is None


def test_consent_declined_is_true_when_already_declined() -> None:
    viva = _viva("declined")

    assert state_machine.consent_declined(viva) is True
    with pytest.raises(AppError):
        state_machine.decline_consent(viva)


@pytest.mark.parametrize(
    "state", [s for s in ALL_STATES if s not in {"ready", "consent", "declined"}]
)
def test_decline_refused_with_conflict_in_other_states(state: str) -> None:
    viva = _viva(state, consented=state == "mic_check")

    with pytest.raises(AppError) as caught:
        state_machine.consent_declined(viva)
    assert caught.value.code == "conflict"
    assert viva.state == state


def test_declined_is_still_an_open_viva() -> None:
    assert state_machine.is_open(_viva("declined"))
