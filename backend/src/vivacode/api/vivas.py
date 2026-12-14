import uuid

from fastapi import APIRouter

from vivacode.api.deps import (
    READ_ERRORS,
    WRITE_ERRORS,
    DbSession,
    MailerDep,
    StaffUser,
    StudentUser,
)
from vivacode.schemas.reviews import DecisionRequest, DecisionSaved, VivaReview
from vivacode.schemas.vivas import ConsentRequest, VivaConsentOut
from vivacode.services import reviews as review_service
from vivacode.services import vivas as viva_service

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
