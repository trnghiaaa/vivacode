"""Viva states and transitions (design section 10).

Every change to VivaSession.state goes through this module. The full state
machine comes with the viva routes; for now it holds cancelling a removed
student's open viva, and giving or declining consent (M9).
"""

from datetime import datetime

from vivacode.errors import AppError
from vivacode.models.vivas import VivaSession

CANCELLED = "cancelled"
DECLINED = "declined"
MIC_CHECK = "mic_check"

# Consent is asked on ST2 while the viva is ready (or on the consent step), and
# again after a decline: the student can still consent while the window is open.
CONSENT_FROM: frozenset[str] = frozenset({"ready", "consent", DECLINED})
# Declining is refused once consent is given; withdrawing it is not designed yet.
DECLINE_FROM: frozenset[str] = frozenset({"ready", "consent"})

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


def _wrong_state(viva: VivaSession) -> AppError:
    if viva.state == "not_open":
        return AppError("conflict", "This viva isn't open yet.")
    return AppError("conflict", "This viva is past the consent step. Reload the page.")


def consent_given(viva: VivaSession) -> bool:
    """Whether consent can be recorded: False when it can, True when it already was
    (a repeated request, which changes nothing). Raises conflict in any other state."""
    if viva.state == MIC_CHECK and viva.consent_at is not None:
        return True
    if viva.state not in CONSENT_FROM:
        raise _wrong_state(viva)
    return False


def give_consent(viva: VivaSession, *, version: str, now: datetime) -> None:
    """Record consent and move the viva to the mic check.

    The caller checks consent_given() first, then the window and the version,
    writes the audit row and commits.
    """
    if consent_given(viva):
        raise AppError("conflict", "Consent was already given for this viva.")
    viva.state = MIC_CHECK
    viva.consent_at = now
    viva.consent_version = version


def consent_declined(viva: VivaSession) -> bool:
    """Whether the viva can be declined: False when it can, True when it already is
    (a repeated request, which changes nothing). Raises conflict in any other state."""
    if viva.state == DECLINED:
        return True
    if viva.state not in DECLINE_FROM:
        raise _wrong_state(viva)
    return False


def decline_consent(viva: VivaSession) -> None:
    """Mark the viva declined (the student does not consent). The caller checks
    consent_declined() and the window first, writes the audit row and commits."""
    if consent_declined(viva):
        raise AppError("conflict", "This viva is already declined.")
    viva.state = DECLINED
