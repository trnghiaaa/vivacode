import uuid

from fastapi import APIRouter

from vivacode.api.deps import READ_ERRORS, WRITE_ERRORS, DbSession, StaffUser
from vivacode.schemas.teams import AddTeamMemberRequest, MoveTeamMemberRequest, TeamDetail
from vivacode.services import teams as team_service

router = APIRouter(prefix="/teams", tags=["teams"])


@router.get("/{team_id}", response_model=TeamDetail, responses=READ_ERRORS)
def get_team(team_id: uuid.UUID, user: StaffUser, session: DbSession) -> TeamDetail:
    """One team for Team and repo setup (L7)."""
    return team_service.get_team_detail(session, user, team_id)


@router.post("/{team_id}/members", status_code=204, responses=WRITE_ERRORS)
def add_member(
    team_id: uuid.UUID,
    payload: AddTeamMemberRequest,
    user: StaffUser,
    session: DbSession,
) -> None:
    """Add a course student who is in no team of this assignment yet."""
    team_service.add_member(session, user, team_id, payload)


@router.delete("/{team_id}/members/{user_id}", status_code=204, responses=WRITE_ERRORS)
def remove_member(
    team_id: uuid.UUID,
    user_id: uuid.UUID,
    user: StaffUser,
    session: DbSession,
) -> None:
    """Take a student out of the team; their open viva is cancelled."""
    team_service.remove_member(session, user, team_id, user_id)


@router.post("/{team_id}/members/{user_id}/move", status_code=204, responses=WRITE_ERRORS)
def move_member(
    team_id: uuid.UUID,
    user_id: uuid.UUID,
    payload: MoveTeamMemberRequest,
    user: StaffUser,
    session: DbSession,
) -> None:
    """Move a student, with their Git emails, to another team before questions are
    generated (M2)."""
    team_service.move_member(session, user, team_id, user_id, payload)
