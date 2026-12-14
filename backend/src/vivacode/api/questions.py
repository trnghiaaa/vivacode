import uuid
from typing import Annotated

from fastapi import APIRouter, Depends

from vivacode.api.deps import WRITE_ERRORS, DbSession, StaffUser, get_app_settings
from vivacode.config import Settings
from vivacode.errors import ErrorResponse
from vivacode.schemas.questions import PoolQuestion, QuestionChange
from vivacode.services import question_approval

router = APIRouter(prefix="/questions", tags=["questions"])


@router.patch("/{question_id}", response_model=PoolQuestion, responses=WRITE_ERRORS)
def change_question(
    question_id: uuid.UUID,
    payload: QuestionChange,
    user: StaffUser,
    session: DbSession,
) -> PoolQuestion:
    """Select, unselect, edit the text or drop one question (L9, M8). A new text
    is checked again by the validator; a failed question can't be selected.
    Refused with conflict once a student has seen the question, and for a
    selection change once the student's viva is open."""
    return question_approval.change_question(session, user, question_id, payload)


@router.post(
    "/{question_id}/regenerate",
    response_model=PoolQuestion,
    responses={**WRITE_ERRORS, 503: {"model": ErrorResponse}},
)
def regenerate_question(
    question_id: uuid.UUID,
    user: StaffUser,
    session: DbSession,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> PoolQuestion:
    """Replace one question with a new one of the same type and difficulty
    (L9, M8). Returns the new question; the old one is dropped. Conflict when
    no valid replacement could be built, ai_unavailable when the AI is down."""
    return question_approval.regenerate_question(session, user, settings, question_id)
