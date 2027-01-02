import uuid

from fastapi import APIRouter

from vivacode.api.deps import WRITE_ERRORS, DbSession, StaffUser
from vivacode.schemas.appeals import AppealReplyRequest
from vivacode.schemas.reviews import ReviewAppeal
from vivacode.services import appeals as appeal_service

router = APIRouter(prefix="/appeals", tags=["appeals"])


@router.post("/{appeal_id}/reply", response_model=ReviewAppeal, responses=WRITE_ERRORS)
def reply_to_appeal(
    appeal_id: uuid.UUID,
    payload: AppealReplyRequest,
    user: StaffUser,
    session: DbSession,
) -> ReviewAppeal:
    """Reply once to a student's appeal (S19); the student sees the reply on ST1.
    Refused with conflict when it already has a reply or the attempt was reset."""
    return appeal_service.reply_to_appeal(session, user, appeal_id, payload)
