import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Form, UploadFile
from pydantic import BaseModel, ConfigDict

from vivacode.ai.router import get_router
from vivacode.api.deps import (
    WRITE_ERRORS,
    DbSession,
    MailerDep,
    StudentUser,
    get_app_settings,
)
from vivacode.config import Settings
from vivacode.errors import AppError
from vivacode.models.vivas import MIC_CHECK_MAX_TRIES, Turn, VivaSession
from vivacode.schemas.vivas import ConsentRequest, VivaConsentOut
from vivacode.services import vivas as viva_service

router = APIRouter(prefix="/vivas", tags=["vivas"])
MAX_AUDIO_BYTES = 5 * 1024 * 1024


class ConfirmMicCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    clip_id: str


def _owned_viva(session: DbSession, viva_id: uuid.UUID, user: StudentUser) -> VivaSession:
    viva = session.get(VivaSession, viva_id)
    if viva is None or viva.user_id != user.id:
        raise AppError("not_found", "Viva not found.")
    return viva


def _validate_audio(file: UploadFile) -> None:
    content_type = (file.content_type or "").lower()
    if not content_type.startswith("audio/"):
        raise AppError(
            "validation_error",
            "The uploaded file must be an audio file.",
            fields={"file": "Must be an audio file."},
        )


async def _read_audio(file: UploadFile) -> bytes:
    _validate_audio(file)
    audio = await file.read(MAX_AUDIO_BYTES + 1)
    if len(audio) > MAX_AUDIO_BYTES:
        raise AppError("file_too_large", "The audio upload may not exceed 5 MB.")
    if not audio:
        raise AppError(
            "validation_error",
            "The uploaded audio file is empty.",
            fields={"file": "Must not be empty."},
        )
    return audio


def _mic_clip_id(viva: VivaSession) -> str | None:
    if viva.mic_check_transcript is None:
        return None
    return str(
        uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"vivacode:mic-check:{viva.id}:{viva.mic_check_tries}",
        )
    )


@router.post("/{viva_id}/mic-check", responses=WRITE_ERRORS)
async def mic_check(
    viva_id: uuid.UUID,
    file: UploadFile,
    user: StudentUser,
    session: DbSession,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> dict[str, object]:
    viva = _owned_viva(session, viva_id, user)
    if viva.state not in {"consent", "mic_check"}:
        raise AppError("conflict", "The microphone check is not available in this viva state.")
    if viva.mic_check_tries >= MIC_CHECK_MAX_TRIES:
        raise AppError("conflict", "No microphone check tries remain.")

    audio = await _read_audio(file)
    transcript = get_router(session, settings=settings).transcribe(
        audio,
        "en",
        filename=file.filename or "mic-check.webm",
        content_type=file.content_type or "audio/webm",
    )

    viva.mic_check_tries += 1
    viva.mic_check_transcript = transcript.text.strip()
    viva.mic_check_confirmed_at = None
    session.commit()
    session.refresh(viva)

    return {
        "clip_id": _mic_clip_id(viva),
        "transcript": viva.mic_check_transcript,
        "tries_left": MIC_CHECK_MAX_TRIES - viva.mic_check_tries,
    }


@router.post("/{viva_id}/mic-check/confirm", responses=WRITE_ERRORS)
def confirm_mic_check(
    viva_id: uuid.UUID,
    payload: ConfirmMicCheckRequest,
    user: StudentUser,
    session: DbSession,
) -> dict[str, object]:
    viva = _owned_viva(session, viva_id, user)
    if viva.mic_check_transcript is None:
        raise AppError("conflict", "Transcribe a microphone check clip first.")
    if not payload.clip_id.strip():
        raise AppError(
            "validation_error",
            "A clip id is required.",
            fields={"clip_id": "Must not be empty."},
        )
    if payload.clip_id != _mic_clip_id(viva):
        raise AppError("conflict", "This microphone check clip is no longer current.")

    viva.mic_check_confirmed_at = datetime.now(UTC)
    session.commit()
    session.refresh(viva)

    return {
        "clip_id": payload.clip_id,
        "confirmed": True,
        "confirmed_at": viva.mic_check_confirmed_at,
    }


@router.post("/{viva_id}/answers", responses=WRITE_ERRORS)
async def submit_answer(
    viva_id: uuid.UUID,
    user: StudentUser,
    session: DbSession,
    settings: Annotated[Settings, Depends(get_app_settings)],
    file: UploadFile,
    turn_id: Annotated[uuid.UUID, Form()],
    duration_ms: Annotated[int | None, Form()] = None,
    speech_start_ms: Annotated[int | None, Form()] = None,
    longest_pause_ms: Annotated[int | None, Form()] = None,
) -> dict[str, str]:
    viva = _owned_viva(session, viva_id, user)
    turn = session.get(Turn, turn_id)
    if turn is None or turn.session_id != viva.id:
        raise AppError("not_found", "Answer turn not found.")
    if turn.kind != "answer":
        raise AppError("conflict", "This turn is not an answer turn.")

    audio = await _read_audio(file)
    transcript = get_router(session, settings=settings).transcribe(
        audio,
        "en",
        filename=file.filename or "answer.webm",
        content_type=file.content_type or "audio/webm",
    )

    turn.text = transcript.text.strip()
    if duration_ms is not None:
        turn.audio_seconds = Decimal(max(duration_ms, 0)) / Decimal(1000)
    turn.speech_start_ms = (
        speech_start_ms if speech_start_ms is not None and speech_start_ms >= 0 else None
    )
    turn.longest_pause_ms = (
        longest_pause_ms if longest_pause_ms is not None and longest_pause_ms >= 0 else None
    )
    session.commit()
    session.refresh(turn)

    return {"transcript": turn.text or ""}


@router.post("/{viva_id}/consent", response_model=VivaConsentOut, responses=WRITE_ERRORS)
def give_consent(
    viva_id: uuid.UUID,
    payload: ConsentRequest,
    user: StudentUser,
    session: DbSession,
) -> VivaConsentOut:
    """Record consent to the consent text version shown (ST2, M9); the mic check follows.
    Refused with conflict when that version is out of date, and with
    viva_window_closed outside the viva window. Repeating it is safe."""
    return viva_service.give_consent(session, user, viva_id, payload)


@router.post(
    "/{viva_id}/decline-consent",
    response_model=VivaConsentOut,
    responses=WRITE_ERRORS,
)
def decline_consent(
    viva_id: uuid.UUID,
    user: StudentUser,
    session: DbSession,
    mailer: MailerDep,
) -> VivaConsentOut:
    """The student does not consent (ST2); the course lecturers are emailed.
    Repeating it is safe, and the student can still consent later while the
    window is open."""
    return viva_service.decline_consent(session, mailer, user, viva_id)
