"""Viva states and transitions (design section 10).

Every change to VivaSession.state goes through this module. The full state
machine comes with the viva routes; for now it holds the one transition the
course and team routes need: cancelling a removed student's open viva.
"""

from vivacode.models.vivas import VivaSession

CANCELLED = "cancelled"

# A viva counts as open in any state before scoring, and when declined: the
# student can still consent while the window is open. Scoring, submitted,
# reviewed, reset, expired and cancelled sessions are finished and kept as they are.
OPEN_STATES: frozenset[str] = frozenset(
    {
        "not_open",
        "ready",
        "consent",
        "mic_check",
        "waiting",
        "question_shown",
        "thinking",
        "recording",
        "transcribing",
        "deciding",
        "interrupted",
        "paused",
        "declined",
    }
)


def is_open(viva: VivaSession) -> bool:
    """True while the viva can still go on, so removing its student must cancel it."""
    return viva.state in OPEN_STATES


def cancel(viva: VivaSession) -> str | None:
    """Cancel an open viva (student removed from the course or team).

    Returns the state it was in, or None when it was not open and is left as it is.
    The caller writes the audit row and commits.
    """
    if not is_open(viva):
        return None
    previous = viva.state
    viva.state = CANCELLED
    return previous
