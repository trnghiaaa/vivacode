"""Answer audio for the review page (design section 12 Review, section 15)."""

import uuid

from sqlalchemy.orm import Session

from vivacode.errors import AppError
from vivacode.models import Assignment, Course, Turn, User, VivaSession
from vivacode.services.courses import require_course_access
from vivacode.storage import AudioStorage, Playback


def audio_url(turn_id: uuid.UUID) -> str:
    """The review page's audio_url for an answer: it plays this route directly."""
    return f"/api/v1/turns/{turn_id}/audio"


def answer_audio(
    session: Session,
    user: User,
    turn_id: uuid.UUID,
    storage: AudioStorage,
) -> Playback:
    """How to play an answer's audio, for staff of the viva's course only.

    Everyone else gets not_found, as do turns without audio (questions, text
    mode, a failed upload) and practice vivas, whose audio is never kept.
    """
    turn = session.get(Turn, turn_id)
    viva = session.get(VivaSession, turn.session_id) if turn is not None else None
    assignment = (
        session.get(Assignment, viva.assignment_id)
        if viva is not None and viva.assignment_id is not None
        else None
    )
    course = session.get(Course, assignment.course_id) if assignment is not None else None
    require_course_access(session, user, course, "read")

    playback = storage.playback(turn.audio_key) if turn and turn.audio_key else None
    if playback is None:
        raise AppError("not_found", "Not found.")
    return playback
