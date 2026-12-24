import uuid

from fastapi import APIRouter

from vivacode.api.deps import WRITE_ERRORS, DbSession, StaffUser
from vivacode.schemas.reviews import FlagChange, FlagOut
from vivacode.services import reviews as review_service

router = APIRouter(prefix="/flags", tags=["review"])


@router.patch("/{flag_id}", response_model=FlagOut, responses=WRITE_ERRORS)
def change_flag(
    flag_id: uuid.UUID,
    payload: FlagChange,
    user: StaffUser,
    session: DbSession,
) -> FlagOut:
    """Mark a viva flag "not useful", or clear the mark (L11)."""
    return review_service.change_flag(session, user, flag_id, payload)
