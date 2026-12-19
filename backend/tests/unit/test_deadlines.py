"""Unit tests for pure viva turn deadline and remaining-time helpers (PBI-20)."""

from datetime import UTC, datetime, timedelta

from vivacode.viva.deadlines import (
    UPLOAD_NETWORK_GRACE_SECONDS,
    compute_turn_timing,
    is_turn_expired,
    is_upload_accepted,
    remaining_seconds,
    viva_grace_deadline,
)
from vivacode.viva.timing import Timings, grace_minutes


def test_compute_turn_timing_uses_read_aloud_thinking_and_answer_limits() -> None:
    shown = datetime(2026, 12, 15, 10, 0, 0, tzinfo=UTC)
    question = " ".join(["word"] * 25)  # 25 words -> 10s read-aloud
    timings = Timings(thinking_seconds=10, answer_seconds=90)

    result = compute_turn_timing(question, timings, shown_at=shown)

    assert result.read_aloud_seconds == 10
    assert result.thinking_seconds == 10
    assert result.answer_seconds == 90
    assert result.shown_at == shown
    assert result.answer_deadline == shown + timedelta(seconds=110)
    assert result.seconds_left == 110


def test_compute_turn_timing_clamps_read_aloud_and_scales_extra_time() -> None:
    shown = datetime(2026, 12, 15, 10, 0, 0, tzinfo=UTC)
    short_question = "Why?"  # 1 word -> min 3s read-aloud
    long_question = " ".join(["word"] * 200)  # 200 words -> max 30s read-aloud
    timings = Timings(thinking_seconds=10, answer_seconds=90)

    short_result = compute_turn_timing(
        short_question,
        timings,
        shown_at=shown,
        now=shown + timedelta(seconds=15),
        extra_time_pct=50,
    )
    assert short_result.read_aloud_seconds == 3
    assert short_result.thinking_seconds == 15
    assert short_result.answer_seconds == 135
    assert short_result.answer_deadline == shown + timedelta(seconds=153)
    assert short_result.seconds_left == 138

    long_result = compute_turn_timing(long_question, timings, shown_at=shown)
    assert long_result.read_aloud_seconds == 30
    assert long_result.answer_deadline == shown + timedelta(seconds=130)


def test_remaining_seconds_rounds_up_and_clamps_to_zero() -> None:
    deadline = datetime(2026, 12, 15, 10, 1, 0, tzinfo=UTC)
    assert remaining_seconds(deadline - timedelta(seconds=10, milliseconds=200), deadline) == 11
    assert remaining_seconds(deadline, deadline) == 0
    assert remaining_seconds(deadline + timedelta(seconds=5), deadline) == 0


def test_upload_acceptance_and_turn_expiry_respect_grace_and_saved_reload() -> None:
    shown = datetime(2026, 12, 15, 9, 59, 0, tzinfo=UTC)
    deadline = datetime(2026, 12, 15, 10, 1, 0, tzinfo=UTC)
    viva_grace = datetime(2026, 12, 15, 10, 45, 0, tzinfo=UTC)
    within_grace = deadline + timedelta(seconds=UPLOAD_NETWORK_GRACE_SECONDS)
    past_grace = deadline + timedelta(seconds=UPLOAD_NETWORK_GRACE_SECONDS, milliseconds=1)

    assert is_upload_accepted(deadline, deadline) is True
    assert is_upload_accepted(within_grace, deadline) is True
    assert is_upload_accepted(past_grace, deadline) is False
    assert is_upload_accepted(past_grace, deadline, saved_before_reload=True) is False
    assert (
        is_upload_accepted(
            past_grace,
            deadline,
            saved_before_reload=True,
            shown_at=shown,
            recorded_at=shown - timedelta(seconds=1),
            viva_grace_deadline=viva_grace,
        )
        is False
    )
    assert (
        is_upload_accepted(
            past_grace,
            deadline,
            saved_before_reload=True,
            shown_at=shown,
            recorded_at=deadline + timedelta(seconds=1),
            viva_grace_deadline=viva_grace,
        )
        is False
    )
    assert (
        is_upload_accepted(
            viva_grace + timedelta(seconds=1),
            deadline,
            saved_before_reload=True,
            shown_at=shown,
            recorded_at=deadline - timedelta(seconds=15),
            viva_grace_deadline=viva_grace,
        )
        is False
    )
    assert (
        is_upload_accepted(
            past_grace,
            deadline,
            saved_before_reload=True,
            shown_at=shown,
            recorded_at=deadline - timedelta(seconds=15),
            viva_grace_deadline=viva_grace,
        )
        is True
    )

    assert is_turn_expired(deadline, deadline) is False
    assert is_turn_expired(within_grace, deadline) is False
    assert is_turn_expired(past_grace, deadline) is True


def test_viva_grace_deadline_uses_assignment_max_extra_time_not_turn_timing() -> None:
    closes = datetime(2026, 12, 20, 17, 0, 0, tzinfo=UTC)
    timings = Timings(thinking_seconds=10, answer_seconds=90)

    default_grace = viva_grace_deadline(closes, timings)
    assert default_grace == closes + timedelta(minutes=45)

    scaled_grace = viva_grace_deadline(closes, timings, max_extra_time_pct=50)
    expected_minutes = grace_minutes(timings, max_extra_time_pct=50)
    assert expected_minutes > 45
    assert scaled_grace == closes + timedelta(minutes=expected_minutes)

    # Individual turn timing stays independent of assignment_max_extra_time_pct.
    student_turn = compute_turn_timing("Why does this work?", timings, shown_at=closes)
    assert student_turn.thinking_seconds == 10
    assert student_turn.answer_seconds == 90
