"""Pure server-side turn deadline and remaining-time rules (design sections 6 & 10).

No database or API imports: shared by GET /vivas/{id}/next and POST /vivas/{id}/answers.
"""

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

from vivacode.viva.timing import (
    Timings,
    grace_minutes,
    read_aloud_seconds,
    with_extra_time,
    word_count,
)

# Extra seconds allowed for network upload after the answer deadline (guide §6.3).
UPLOAD_NETWORK_GRACE_SECONDS = 5
DEFAULT_REPLAYS = 1
# Minimum reopened window when resetting a viva without an explicit `closes_at` (M20).
DEFAULT_RESET_WINDOW = timedelta(hours=48)


@dataclass(frozen=True, slots=True)
class TurnTiming:
    """Timing values and server deadline for one question or follow-up turn."""

    thinking_seconds: int
    answer_seconds: int
    read_aloud_seconds: int
    shown_at: datetime
    answer_deadline: datetime
    seconds_left: int


def remaining_seconds(now: datetime, answer_deadline: datetime) -> int:
    """Whole seconds left until `answer_deadline`, clamped to 0."""
    delta = (answer_deadline - now).total_seconds()
    if delta <= 0:
        return 0
    return math.ceil(delta)


def compute_turn_timing(
    question_text: str,
    timings: Timings,
    *,
    shown_at: datetime,
    now: datetime | None = None,
    extra_time_pct: int = 0,
) -> TurnTiming:
    """Compute read-aloud, thinking, answer time, and fixed `answer_deadline` for a turn."""
    thinking = with_extra_time(timings.thinking_seconds, extra_time_pct)
    answer = with_extra_time(timings.answer_seconds, extra_time_pct)
    read_aloud = read_aloud_seconds(word_count(question_text))
    answer_deadline = shown_at + timedelta(seconds=read_aloud + thinking + answer)
    current = now if now is not None else shown_at
    return TurnTiming(
        thinking_seconds=thinking,
        answer_seconds=answer,
        read_aloud_seconds=read_aloud,
        shown_at=shown_at,
        answer_deadline=answer_deadline,
        seconds_left=remaining_seconds(current, answer_deadline),
    )


def is_upload_accepted(
    now: datetime,
    answer_deadline: datetime,
    *,
    grace_seconds: int = UPLOAD_NETWORK_GRACE_SECONDS,
    saved_before_reload: bool = False,
    shown_at: datetime | None = None,
    recorded_at: datetime | None = None,
    viva_grace_deadline: datetime | None = None,
) -> bool:
    """Whether an answer upload is accepted now.

    Within `answer_deadline + grace_seconds`, any upload is accepted.
    After that, only a `saved_before_reload` clip whose `recorded_at` falls
    within `[shown_at, answer_deadline]` (and before `viva_grace_deadline`,
    if provided) is accepted (guide §6.3).
    """
    if now <= answer_deadline + timedelta(seconds=grace_seconds):
        return True
    if not saved_before_reload:
        return False
    if viva_grace_deadline is not None and now > viva_grace_deadline:
        return False
    if recorded_at is None:
        return False
    if shown_at is not None and recorded_at < shown_at:
        return False
    return recorded_at <= answer_deadline


def is_turn_expired(
    now: datetime,
    answer_deadline: datetime,
    *,
    grace_seconds: int = UPLOAD_NETWORK_GRACE_SECONDS,
) -> bool:
    """Whether a turn with no uploaded answer should close as `no_answer`."""
    return now > answer_deadline + timedelta(seconds=grace_seconds)


def default_reset_close(
    base_close: datetime, date_before_reset: datetime | None, *, now: datetime
) -> datetime:
    """When a reset viva's new attempt closes if staff chose no date (M20).

    The latest of the assignment's closing date (or the student's extension),
    the reset attempt's own closing date, and 48 hours from now.
    """
    closes_at = max(base_close, now + DEFAULT_RESET_WINDOW)
    return closes_at if date_before_reset is None else max(closes_at, date_before_reset)


def viva_grace_deadline(
    effective_closes_at: datetime,
    timings: Timings,
    *,
    max_extra_time_pct: int = 0,
) -> datetime:
    """When a started (or waiting) viva closes after its window ends (design §6, §10).

    Uses the assignment's largest `extra_time_pct` (matching Assignment settings L6).
    Individual turn deadlines still use each student's own accommodation via
    `compute_turn_timing()`.
    """
    return effective_closes_at + timedelta(
        minutes=grace_minutes(timings, max_extra_time_pct=max_extra_time_pct)
    )
