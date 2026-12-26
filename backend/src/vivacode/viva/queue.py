"""Concurrency cap and waiting-room queue rules (design section 5 M19, section 10).

Pure functions with no database access, shared by the viva services and the
scheduled task that releases queue places held by interrupted sessions.
"""

from datetime import datetime, timedelta

from vivacode.viva.timing import Timings, standard_viva_minutes

# States that occupy a concurrency slot while a viva is actively running.
SLOT_HOLDING_ACTIVE_STATES: frozenset[str] = frozenset(
    {"question_shown", "thinking", "recording", "transcribing", "deciding"}
)

# An interrupted viva keeps its place for 10 minutes before releasing it (M19, §18).
# The same 10-minute grace applies after an open turn's answer_deadline (or after
# last activity when no turn is open) if a student closes their tab without returning.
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


def session_holds_slot(
    *,
    state: str,
    started_at: datetime | None,
    interrupted_at: datetime | None,
    has_turns: bool,
    open_prompt_deadline: datetime | None,
    last_activity_at: datetime | None,
    now: datetime,
) -> bool:
    """True when a viva session currently occupies a concurrency slot at `now`.

    Handles all abandonment paths so a closed laptop never blocks the queue until
    the assignment closes:
    - `interrupted`: 10 minutes from `interrupted_at`.
    - Active state with no turns yet (newly started/promoted): 2 minutes from `started_at`.
    - Active state with an open unanswered prompt: until 10 minutes after `open_prompt_deadline`.
    - Active state with all prompts answered (e.g. `deciding`): 10 minutes from `last_activity_at`.
    """
    if state == "interrupted":
        return interrupted_holds_slot(interrupted_at, now)
    if state not in SLOT_HOLDING_ACTIVE_STATES:
        return False
    if not has_turns:
        return unclaimed_holds_slot(started_at, has_turns=False, now=now)
    if open_prompt_deadline is not None:
        return (now - open_prompt_deadline) < INTERRUPTED_SLOT_HOLD
    if last_activity_at is None:
        return False
    return (now - last_activity_at) < INTERRUPTED_SLOT_HOLD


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
