import uuid
from typing import Annotated

from fastapi import APIRouter, Query

from vivacode.api.deps import READ_ERRORS, WRITE_ERRORS, DbSession, StaffUser
from vivacode.schemas.common import Job
from vivacode.schemas.questions import (
    AccommodationOut,
    AccommodationRequest,
    NewQuestion,
    PoolQuestion,
    QuestionPool,
    SelectionRequest,
)
from vivacode.services import question_approval

router = APIRouter(prefix="/students", tags=["questions"])

AssignmentQuery = Annotated[uuid.UUID, Query(alias="assignment")]


@router.get(
    "/{student_id}/questions",
    response_model=QuestionPool,
    responses={**READ_ERRORS, 422: WRITE_ERRORS[422]},
)
def get_question_pool(
    student_id: uuid.UUID,
    assignment_id: AssignmentQuery,
    user: StaffUser,
    session: DbSession,
) -> QuestionPool:
    """One student's question pool with its code, status and mix (L9)."""
    return question_approval.get_question_pool(session, user, student_id, assignment_id)


@router.post(
    "/{student_id}/questions",
    status_code=201,
    response_model=PoolQuestion,
    responses=WRITE_ERRORS,
)
def add_question(
    student_id: uuid.UUID,
    assignment_id: AssignmentQuery,
    payload: NewQuestion,
    user: StaffUser,
    session: DbSession,
) -> PoolQuestion:
    """Add a question written by hand to one student's pool (S8), unselected. It is
    checked by the same validator as an AI question; one that fails is not saved."""
    return question_approval.add_question(session, user, student_id, assignment_id, payload)


@router.post(
    "/{student_id}/questions/regenerate",
    status_code=202,
    response_model=Job,
    responses=WRITE_ERRORS,
)
def regenerate_pool(
    student_id: uuid.UUID,
    assignment_id: AssignmentQuery,
    user: StaffUser,
    session: DbSession,
) -> Job:
    """Build a new pool for one student as a job (L9). The old questions stay
    until it succeeds. Repeating it while the job runs returns that job."""
    return question_approval.regenerate_pool(session, user, student_id, assignment_id)


@router.post(
    "/{student_id}/questions/selection",
    response_model=QuestionPool,
    responses=WRITE_ERRORS,
)
def change_selection(
    student_id: uuid.UUID,
    assignment_id: AssignmentQuery,
    payload: SelectionRequest,
    user: StaffUser,
    session: DbSession,
) -> QuestionPool:
    """`auto` selects the questions that best fit the mix; `approve` approves
    the selection once it fits the mix (M8). Refused once the viva is open."""
    return question_approval.change_selection(
        session, user, student_id, assignment_id, payload.action
    )


@router.put(
    "/{student_id}/accommodation",
    response_model=AccommodationOut,
    responses=WRITE_ERRORS,
)
def set_accommodation(
    student_id: uuid.UUID,
    assignment_id: AssignmentQuery,
    payload: AccommodationRequest,
    user: StaffUser,
    session: DbSession,
) -> AccommodationOut:
    """Approve a shorter viva of the selected questions (3 to 7) for a student
    with the Low contribution flag, or withdraw it with null (M5). Lecturers
    only. Extra time, a later deadline and text mode (S5) are not built."""
    return question_approval.set_accommodation(session, user, student_id, assignment_id, payload)
