import uuid

from fastapi import APIRouter

from vivacode.api.deps import READ_ERRORS, WRITE_ERRORS, DbSession, StaffUser
from vivacode.schemas.assignments import (
    AddTeamRequest,
    AssignmentDetail,
    TeamCreated,
    UpdateAssignmentRequest,
)
from vivacode.services import assignments as assignment_service

router = APIRouter(prefix="/assignments", tags=["assignments"])


@router.get("/{assignment_id}", response_model=AssignmentDetail, responses=READ_ERRORS)
def get_assignment(
    assignment_id: uuid.UUID,
    user: StaffUser,
    session: DbSession,
) -> AssignmentDetail:
    """Details, settings, the team pipeline and the students (L5)."""
    return assignment_service.get_assignment_detail(session, user, assignment_id)


@router.patch("/{assignment_id}", response_model=AssignmentDetail, responses=WRITE_ERRORS)
def update_assignment(
    assignment_id: uuid.UUID,
    payload: UpdateAssignmentRequest,
    user: StaffUser,
    session: DbSession,
) -> AssignmentDetail:
    """Edit title, dates and settings (L6). Timings lock once a viva has started."""
    return assignment_service.update_assignment(session, user, assignment_id, payload)


@router.post(
    "/{assignment_id}/teams",
    status_code=201,
    response_model=TeamCreated,
    responses=WRITE_ERRORS,
)
def add_team(
    assignment_id: uuid.UUID,
    payload: AddTeamRequest,
    user: StaffUser,
    session: DbSession,
) -> TeamCreated:
    """Add one team (L5)."""
    return assignment_service.add_team(session, user, assignment_id, payload)
