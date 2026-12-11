"""Viva states and transitions (design section 10).

Every change to VivaSession.state goes through this module.
"""

from datetime import datetime

from vivacode.errors import AppError
from vivacode.models.vivas import VIVA_STATES, VivaSession

CANCELLED = "cancelled"
DECLINED = "declined"
MIC_CHECK = "mic_check"

ALL_STATES: frozenset[str] = frozenset(VIVA_STATES)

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

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "not_open": frozenset({"ready", CANCELLED}),
    "ready": frozenset({"consent", MIC_CHECK, DECLINED, "expired", CANCELLED}),
    "consent": frozenset({MIC_CHECK, DECLINED, "expired", CANCELLED}),
    "declined": frozenset({MIC_CHECK, "expired", CANCELLED}),
    "mic_check": frozenset({"waiting", "question_shown", "expired", CANCELLED}),
    # Still queued when the grace period ends: no question was seen, so nothing
    # to score; the lecturer can reset an expired viva.
    "waiting": frozenset({"question_shown", "expired", "reset", CANCELLED}),
    "question_shown": frozenset(
        {
            "thinking",
            "recording",
            "transcribing",
            "deciding",
            "interrupted",
            "paused",
            "scoring",
            "reset",
            CANCELLED,
        }
    ),
    "thinking": frozenset(
        {
            "recording",
            "transcribing",
            "deciding",
            "interrupted",
            "paused",
            "scoring",
            "reset",
            CANCELLED,
        }
    ),
    "recording": frozenset(
        {
            "transcribing",
            "deciding",
            "interrupted",
            "paused",
            "scoring",
            "reset",
            CANCELLED,
        }
    ),
    "transcribing": frozenset(
        {
            "deciding",
            "interrupted",
            "paused",
            "scoring",
            "reset",
            CANCELLED,
        }
    ),
    "deciding": frozenset(
        {
            "question_shown",
            "scoring",
            "interrupted",
            "paused",
            "reset",
            CANCELLED,
        }
    ),
    "interrupted": frozenset(
        {
            "question_shown",
            "thinking",
            "recording",
            "transcribing",
            "deciding",
            "paused",
            "scoring",
            "reset",
            CANCELLED,
        }
    ),
    "paused": frozenset(
        {
            "question_shown",
            "deciding",
            "interrupted",
            "scoring",
            "reset",
            CANCELLED,
        }
    ),
    "scoring": frozenset({"submitted", "reset"}),
    "submitted": frozenset({"reviewed", "reset"}),
    "reviewed": frozenset({"reset"}),
    "expired": frozenset({"reset"}),
    "reset": frozenset(),
    "cancelled": frozenset(),
}


def can_transition(from_state: str, to_state: str) -> bool:
    """Return True when moving from `from_state` to `to_state` is allowed by §10."""
    return to_state in ALLOWED_TRANSITIONS.get(from_state, frozenset())


def transition(
    viva: VivaSession,
    to_state: str,
    *,
    message: str | None = None,
) -> str:
    """Move `viva` to `to_state`, or raise conflict without mutating `viva.state`."""
    if not can_transition(viva.state, to_state):
        raise AppError(
            "conflict",
            message or "This action is not allowed in the viva's current state.",
        )
    previous = viva.state
    viva.state = to_state
    return previous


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
    return transition(viva, CANCELLED)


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
    transition(viva, MIC_CHECK)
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
    transition(viva, DECLINED)
