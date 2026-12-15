import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, UploadFile

from vivacode.api.deps import (
    READ_ERRORS,
    WRITE_ERRORS,
    DbSession,
    MailerDep,
    StaffUser,
    StudentUser,
    get_app_settings,
)
from vivacode.config import Settings
from vivacode.errors import ErrorResponse
from vivacode.schemas.reviews import DecisionRequest, DecisionSaved, VivaReview
from vivacode.schemas.vivas import (
    ConsentRequest,
    MicCheckConfirmOut,
    MicCheckOut,
    VivaConsentOut,
)
from vivacode.services import reviews as review_service
from vivacode.services import vivas as viva_service
from vivacode.services.audio import read_audio_upload

router = APIRouter(prefix="/vivas", tags=["vivas"])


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


@router.post(
    "/{viva_id}/mic-check",
    response_model=MicCheckOut,
    responses=WRITE_ERRORS | {413: {"model": ErrorResponse}},
)
def mic_check(
    viva_id: uuid.UUID,
    upload: Annotated[UploadFile, File(alias="file")],
    user: StudentUser,
    session: DbSession,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> MicCheckOut:
    """Transcribe one mic-check clip; recordings are discarded after transcription."""
    audio, content_type, filename = read_audio_upload(upload)
    return viva_service.transcribe_mic_check(
        session,
        settings,
        user,
        viva_id,
        audio,
        filename=filename,
        content_type=content_type,
    )


@router.post(
    "/{viva_id}/mic-check/confirm",
    response_model=MicCheckConfirmOut,
    responses=WRITE_ERRORS,
)
def confirm_mic_check(
    viva_id: uuid.UUID,
    user: StudentUser,
    session: DbSession,
) -> MicCheckConfirmOut:
    """Store the student's confirmation that the transcript looks correct."""
    return viva_service.confirm_mic_check(session, user, viva_id)


@router.get("/{viva_id}/review", response_model=VivaReview, responses=READ_ERRORS)
def get_review(
    viva_id: uuid.UUID,
    user: StaffUser,
    session: DbSession,
) -> VivaReview:
    """Everything the review page shows (L11): transcript with audio links,
    code, flags, attempts, the decision and its `version`."""
    return review_service.get_review(session, user, viva_id)


@router.post("/{viva_id}/decision", response_model=DecisionSaved, responses=WRITE_ERRORS)
def save_decision(
    viva_id: uuid.UUID,
    payload: DecisionRequest,
    user: StaffUser,
    session: DbSession,
) -> DecisionSaved:
    """Record or change the decision on a submitted viva (M16). Send the
    `version` from the review; an outdated one gets conflict."""
    return review_service.save_decision(session, user, viva_id, payload)
