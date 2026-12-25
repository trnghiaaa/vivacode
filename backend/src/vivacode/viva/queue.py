"""Concurrency cap and waiting-room queue rules (design section 5 M19, section 10).

Pure functions with no database access, shared by the viva services and the
scheduled task that releases queue places held by interrupted sessions.
"""

from datetime import datetime, timedelta

from vivacode.viva.timing import Timings, standard_viva_minutes

# States that always occupy a concurrency slot while a viva is actively running.
SLOT_HOLDING_ACTIVE_STATES: frozenset[str] = frozenset(
    {"question_shown", "thinking", "recording", "transcribing", "deciding"}
)
# States that only occur once a turn has been served (always occupy a slot).
SLOT_HOLDING_POST_TURN_STATES: frozenset[str] = frozenset(
    {"thinking", "recording", "transcribing", "deciding"}
)

# An interrupted viva keeps its place for 10 minutes before releasing it (M19, §18).
INTERRUPTED_SLOT_HOLD = timedelta(minutes=10)
# A promoted (or newly started) `question_shown` viva with no turn yet only holds
# its slot for 2 minutes so an abandoned waiting-room tab cannot block the queue.
PROMOTED_CLAIM_WINDOW = timedelta(minutes=2)


def interrupted_hold_cutoff(now: datetime) -> datetime:
    """Any interrupted session with `interrupted_at <= cutoff` has reached the 10-minute limit."""
    return now - INTERRUPTED_SLOT_HOLD


def interrupted_holds_slot(interrupted_at: datetime | None, now: datetime) -> bool:
    """True when an interrupted session still holds its concurrency slot at `now`."""
    if interrupted_at is None:
        return False
    return (now - interrupted_at) < INTERRUPTED_SLOT_HOLD


def promoted_claim_cutoff(now: datetime) -> datetime:
    """Any `question_shown` viva with no turns and `started_at <= cutoff` is unclaimed."""
    return now - PROMOTED_CLAIM_WINDOW


def unclaimed_holds_slot(
    started_at: datetime | None,
    *,
    has_turns: bool,
    now: datetime,
) -> bool:
    """True when a `question_shown` viva holds a concurrency slot at `now`."""
    if has_turns:
        return True
    if started_at is None:
        return False
    return (now - started_at) < PROMOTED_CLAIM_WINDOW


def available_slots(cap: int, active_count: int) -> int:
    """How many waiting vivas can be promoted right now (never negative)."""
    return max(0, cap - active_count)


def estimate_wait_seconds(position: int, *, cap: int, timings: Timings) -> int:
    """Steady-state wait estimate in whole seconds for a 1-indexed queue position.

    With `cap` vivas running concurrently and each taking roughly
    `standard_viva_minutes(timings)` minutes, one place opens every
    `standard_seconds / cap` seconds on average.
    """
    if position <= 0:
        return 0
    effective_cap = max(1, cap)
    standard_seconds = standard_viva_minutes(timings) * 60
    return -(-(position * standard_seconds) // effective_cap)
