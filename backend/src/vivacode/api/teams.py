import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from vivacode.api.deps import (
    READ_ERRORS,
    WRITE_ERRORS,
    DbSession,
    LecturerUser,
    StaffUser,
    get_app_settings,
)
from vivacode.config import Settings
from vivacode.schemas.common import Job
from vivacode.schemas.repositories import SaveRepositoryRequest
from vivacode.schemas.teams import AddTeamMemberRequest, MoveTeamMemberRequest, TeamDetail
from vivacode.services import repositories as repository_service
from vivacode.services import teams as team_service

router = APIRouter(prefix="/teams", tags=["teams"])


@router.get("/{team_id}", response_model=TeamDetail, responses=READ_ERRORS)
def get_team(team_id: uuid.UUID, user: StaffUser, session: DbSession) -> TeamDetail:
    """One team for Team and repo setup (L7)."""
    return team_service.get_team_detail(session, user, team_id)


@router.delete(
    "/{team_id}",
    status_code=204,
    response_class=Response,
    responses=WRITE_ERRORS,
)
def delete_team(
    team_id: uuid.UUID,
    user: LecturerUser,
    session: DbSession,
) -> Response:
    """Delete the team with its repository and its students' questions and unstarted
    vivas for the assignment (L7). Owner and co-owners; once any student in the
    assignment has started a viva, refused unless the team has no members and no repo."""
    team_service.delete_team(session, user, team_id)
    return Response(status_code=204)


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
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> None:
    """Take a student out of the team; their open viva is cancelled."""
    team_service.remove_member(session, user, team_id, user_id, settings)


@router.post("/{team_id}/members/{user_id}/move", status_code=204, responses=WRITE_ERRORS)
def move_member(
    team_id: uuid.UUID,
    user_id: uuid.UUID,
    payload: MoveTeamMemberRequest,
    user: StaffUser,
    session: DbSession,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> None:
    """Move a student, with their Git emails, to another team before questions are
    generated (M2)."""
    team_service.move_member(session, user, team_id, user_id, payload, settings)


@router.post("/{team_id}/repository", status_code=202, response_model=Job, responses=WRITE_ERRORS)
def save_repository(
    team_id: uuid.UUID,
    payload: SaveRepositoryRequest,
    request: Request,
    user: StaffUser,
    session: DbSession,
) -> Job:
    """Save a team's repository URL, optional token, and commit, and queue an import job."""
    return repository_service.save_repository_and_queue_import(
        session,
        user,
        team_id,
        payload,
        request.app.state.settings,
    )
