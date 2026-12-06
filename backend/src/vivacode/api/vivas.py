import uuid

from fastapi import APIRouter

from vivacode.api.deps import WRITE_ERRORS, DbSession, MailerDep, StudentUser
from vivacode.schemas.vivas import ConsentRequest, VivaConsentOut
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
