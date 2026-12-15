import uuid

from fastapi import APIRouter
from fastapi.responses import FileResponse, RedirectResponse, Response

from vivacode.api.deps import READ_ERRORS, WRITE_ERRORS, AudioStorageDep, DbSession, StaffUser
from vivacode.schemas.reviews import TurnChange, TurnOut
from vivacode.services import reviews as review_service
from vivacode.services import turns as turn_service
from vivacode.storage import AUDIO_CONTENT_TYPES, SignedLink

router = APIRouter(prefix="/turns", tags=["review"])

# A signed link expires in minutes, so neither the redirect nor the file may be cached.
_NO_STORE = {"Cache-Control": "private, no-store"}


@router.get(
    "/{turn_id}/audio",
    response_class=Response,
    responses={
        **READ_ERRORS,
        200: {
            "description": "The audio itself, in local development",
            "content": {content_type: {} for content_type in AUDIO_CONTENT_TYPES},
        },
        307: {"description": "A redirect to a signed link that works for 5 minutes"},
    },
)
def get_turn_audio(
    turn_id: uuid.UUID,
    user: StaffUser,
    session: DbSession,
    storage: AudioStorageDep,
) -> Response:
    """An answer's audio for staff of its course (L10). The review page uses this
    route as the audio src, so every play gets a fresh signed link (5 minutes).
    Locally the file is sent directly, with range requests for seeking."""
    playback = turn_service.answer_audio(session, user, turn_id, storage)
    if isinstance(playback, SignedLink):
        return RedirectResponse(playback.url, status_code=307, headers=_NO_STORE)
    return FileResponse(playback.path, media_type=playback.media_type, headers=_NO_STORE)


@router.patch("/{turn_id}", response_model=TurnOut, responses=WRITE_ERRORS)
def change_turn(
    turn_id: uuid.UUID,
    payload: TurnChange,
    user: StaffUser,
    session: DbSession,
) -> TurnOut:
    """Mark an answer's transcript "not accurate", or clear the mark (L11)."""
    return review_service.change_turn(session, user, turn_id, payload)
