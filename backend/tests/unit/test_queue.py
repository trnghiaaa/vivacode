"""Unit tests for pure concurrency-cap and waiting-room queue rules (M19, PBI-34)."""

from datetime import UTC, datetime, timedelta

import pytest

from vivacode.viva.queue import (
    INTERRUPTED_SLOT_HOLD,
    PROMOTED_CLAIM_WINDOW,
    available_slots,
    estimate_wait_seconds,
    interrupted_hold_cutoff,
    interrupted_holds_slot,
    promoted_claim_cutoff,
    session_holds_slot,
    unclaimed_holds_slot,
)
from vivacode.viva.timing import Timings


def test_interrupted_hold_boundary_at_ten_minutes() -> None:
    t0 = datetime(2026, 12, 20, 10, 0, 0, tzinfo=UTC)
    assert timedelta(minutes=10) == INTERRUPTED_SLOT_HOLD
    assert interrupted_hold_cutoff(t0 + timedelta(minutes=10)) == t0

    assert interrupted_holds_slot(t0, t0) is True
    assert interrupted_holds_slot(t0, t0 + timedelta(minutes=9, seconds=59)) is True
    assert interrupted_holds_slot(t0, t0 + timedelta(minutes=10)) is False
    assert interrupted_holds_slot(t0, t0 + timedelta(minutes=15)) is False
    assert interrupted_holds_slot(None, t0) is False


def test_unclaimed_promoted_slot_boundary_at_two_minutes() -> None:
    t0 = datetime(2026, 12, 20, 10, 0, 0, tzinfo=UTC)
    assert timedelta(minutes=2) == PROMOTED_CLAIM_WINDOW
    assert promoted_claim_cutoff(t0 + timedelta(minutes=2)) == t0

    assert unclaimed_holds_slot(t0, has_turns=False, now=t0) is True
    assert (
        unclaimed_holds_slot(t0, has_turns=False, now=t0 + timedelta(minutes=1, seconds=59)) is True
    )
    assert unclaimed_holds_slot(t0, has_turns=False, now=t0 + timedelta(minutes=2)) is False
    assert unclaimed_holds_slot(None, has_turns=False, now=t0) is False
    # Once Question 1 has been served, the turn keeps holding the slot past 2 minutes.
    assert unclaimed_holds_slot(t0, has_turns=True, now=t0 + timedelta(minutes=10)) is True


def test_session_holds_slot_covers_open_prompt_deciding_unclaimed_and_interrupted() -> None:
    t0 = datetime(2026, 12, 20, 10, 0, 0, tzinfo=UTC)
    deadline = t0 + timedelta(seconds=104)

    # Non-active states never hold a slot.
    for state in ("waiting", "paused", "scoring", "submitted", "expired", "cancelled"):
        assert (
            session_holds_slot(
                state=state,
                started_at=t0,
                interrupted_at=t0,
                has_turns=True,
                open_prompt_deadline=deadline,
                last_activity_at=t0,
                now=t0,
            )
            is False
        )

    # Interrupted: 10-minute window from interrupted_at.
    assert (
        session_holds_slot(
            state="interrupted",
            started_at=t0,
            interrupted_at=t0,
            has_turns=True,
            open_prompt_deadline=deadline,
            last_activity_at=t0,
            now=t0 + timedelta(minutes=9, seconds=59),
        )
        is True
    )
    assert (
        session_holds_slot(
            state="interrupted",
            started_at=t0,
            interrupted_at=t0,
            has_turns=True,
            open_prompt_deadline=deadline,
            last_activity_at=t0,
            now=t0 + timedelta(minutes=10),
        )
        is False
    )

    # Active with no turns yet: 2-minute claim window from started_at.
    assert (
        session_holds_slot(
            state="question_shown",
            started_at=t0,
            interrupted_at=None,
            has_turns=False,
            open_prompt_deadline=None,
            last_activity_at=None,
            now=t0 + timedelta(minutes=1, seconds=59),
        )
        is True
    )
    assert (
        session_holds_slot(
            state="question_shown",
            started_at=t0,
            interrupted_at=None,
            has_turns=False,
            open_prompt_deadline=None,
            last_activity_at=None,
            now=t0 + timedelta(minutes=2),
        )
        is False
    )

    # Active with an open prompt: holds slot until 10 minutes after answer_deadline.
    assert (
        session_holds_slot(
            state="question_shown",
            started_at=t0,
            interrupted_at=None,
            has_turns=True,
            open_prompt_deadline=deadline,
            last_activity_at=None,
            now=deadline + timedelta(minutes=9, seconds=59),
        )
        is True
    )
    assert (
        session_holds_slot(
            state="question_shown",
            started_at=t0,
            interrupted_at=None,
            has_turns=True,
            open_prompt_deadline=deadline,
            last_activity_at=None,
            now=deadline + timedelta(minutes=10),
        )
        is False
    )

    # Active with all turns answered (e.g. deciding): holds slot 10 minutes from last_activity_at.
    assert (
        session_holds_slot(
            state="deciding",
            started_at=t0,
            interrupted_at=None,
            has_turns=True,
            open_prompt_deadline=None,
            last_activity_at=t0,
            now=t0 + timedelta(minutes=9, seconds=59),
        )
        is True
    )
    assert (
        session_holds_slot(
            state="deciding",
            started_at=t0,
            interrupted_at=None,
            has_turns=True,
            open_prompt_deadline=None,
            last_activity_at=t0,
            now=t0 + timedelta(minutes=10),
        )
        is False
    )
    assert (
        session_holds_slot(
            state="deciding",
            started_at=t0,
            interrupted_at=None,
            has_turns=True,
            open_prompt_deadline=None,
            last_activity_at=None,
            now=t0,
        )
        is False
    )


@pytest.mark.parametrize(
    ("cap", "active", "expected"),
    [
        (4, 0, 4),
        (4, 2, 2),
        (4, 4, 0),
        (4, 5, 0),
        (1, 0, 1),
        (1, 1, 0),
    ],
)
def test_available_slots_clamps_at_zero(cap: int, active: int, expected: int) -> None:
    assert available_slots(cap, active) == expected


def test_estimate_wait_seconds_default_and_custom_timings() -> None:
    # Default timings: standard_viva_minutes == 17 -> 1020 s per viva.
    defaults = Timings()
    assert estimate_wait_seconds(0, cap=4, timings=defaults) == 0
    assert estimate_wait_seconds(-1, cap=4, timings=defaults) == 0
    assert estimate_wait_seconds(1, cap=4, timings=defaults) == 255
    assert estimate_wait_seconds(2, cap=4, timings=defaults) == 510
    assert estimate_wait_seconds(3, cap=4, timings=defaults) == 765
    assert estimate_wait_seconds(4, cap=4, timings=defaults) == 1020
    assert estimate_wait_seconds(1, cap=1, timings=defaults) == 1020
    assert estimate_wait_seconds(2, cap=1, timings=defaults) == 2040

    # Shorter timings produce shorter estimates.
    short = Timings(
        thinking_seconds=0,
        answer_seconds=45,
        follow_ups_per_question=0,
        follow_ups_per_viva=0,
    )
    assert estimate_wait_seconds(1, cap=2, timings=short) < estimate_wait_seconds(
        1, cap=2, timings=defaults
    )
