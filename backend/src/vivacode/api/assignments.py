import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile

from vivacode.api.deps import (
    READ_ERRORS,
    WRITE_ERRORS,
    DbSession,
    LecturerUser,
    MailerDep,
    StaffUser,
    get_app_settings,
)
from vivacode.config import Settings
from vivacode.errors import ErrorResponse
from vivacode.schemas.assignments import (
    AddTeamRequest,
    AssignmentDetail,
    TeamCreated,
    TimingEstimate,
    TimingEstimateQuery,
    UpdateAssignmentRequest,
)
from vivacode.schemas.common import Job
from vivacode.schemas.questions import OpenVivasRequest, OpenVivasResponse
from vivacode.schemas.reviews import VivaList
from vivacode.schemas.teams import TeamImportPreview, TeamImportResult
from vivacode.services import assignments as assignment_service
from vivacode.services import csv_import as csv_import_service
from vivacode.services import question_approval
from vivacode.services import questions as question_service
from vivacode.services import reviews as review_service
from vivacode.services import vivas_export as export_service

router = APIRouter(prefix="/assignments", tags=["assignments"])


@router.get("/{assignment_id}", response_model=AssignmentDetail, responses=READ_ERRORS)
def get_assignment(
    assignment_id: uuid.UUID,
    user: StaffUser,
    session: DbSession,
) -> AssignmentDetail:
    """Details, settings, the team pipeline and the students (L5)."""
    return assignment_service.get_assignment_detail(session, user, assignment_id)


@router.post(
    "/{assignment_id}/questions/generate",
    status_code=202,
    response_model=Job,
    responses=WRITE_ERRORS,
)
def generate_questions(
    assignment_id: uuid.UUID,
    user: StaffUser,
    session: DbSession,
) -> Job:
    """Start one question-generation job for every student in the assignment (M6)."""
    return question_service.enqueue_question_generation(session, user, assignment_id)


@router.get(
    "/{assignment_id}/timing-estimate",
    response_model=TimingEstimate,
    responses={**READ_ERRORS, 422: WRITE_ERRORS[422]},
)
def get_timing_estimate(
    assignment_id: uuid.UUID,
    query: Annotated[TimingEstimateQuery, Query()],
    user: StaffUser,
    session: DbSession,
) -> TimingEstimate:
    """Viva length, slot length, grace period and suggested cap for the timings
    given (L6 live estimate). Out-of-range timings return validation_error."""
    return assignment_service.timing_estimate(session, user, assignment_id, query)


@router.patch("/{assignment_id}", response_model=AssignmentDetail, responses=WRITE_ERRORS)
def update_assignment(
    assignment_id: uuid.UUID,
    payload: UpdateAssignmentRequest,
    user: StaffUser,
    session: DbSession,
) -> AssignmentDetail:
    """Edit title, dates and settings (L6). Timings lock once a viva has started."""
    return assignment_service.update_assignment(session, user, assignment_id, payload)


@router.delete(
    "/{assignment_id}",
    status_code=204,
    response_class=Response,
    responses=WRITE_ERRORS,
)
def delete_assignment(
    assignment_id: uuid.UUID,
    user: LecturerUser,
    session: DbSession,
) -> Response:
    """Delete the assignment with its teams, repositories, questions and unstarted
    vivas (L6). Owner and co-owners; refused once any student has started a viva."""
    assignment_service.delete_assignment(session, user, assignment_id)
    return Response(status_code=204)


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


@router.post(
    "/{assignment_id}/teams/import",
    response_model=TeamImportPreview | TeamImportResult,
    responses={**WRITE_ERRORS, 413: {"model": ErrorResponse}},
)
def import_teams(
    assignment_id: uuid.UUID,
    file: Annotated[UploadFile, File()],
    user: StaffUser,
    session: DbSession,
    settings: Annotated[Settings, Depends(get_app_settings)],
    dry_run: Annotated[bool, Form()] = False,
    skip_invalid: Annotated[bool, Form()] = False,
) -> TeamImportPreview | TeamImportResult:
    """Import teams from a CSV file (L5): team, email, one row per student.
    `dry_run` saves nothing and returns every row; without `skip_invalid`, one
    bad row means nothing is saved. Owner and co-owners."""
    return csv_import_service.import_teams(
        session,
        user,
        assignment_id,
        file,
        settings,
        dry_run=dry_run,
        skip_invalid=skip_invalid,
    )


@router.post(
    "/{assignment_id}/vivas/open",
    response_model=OpenVivasResponse,
    responses=WRITE_ERRORS,
)
def open_vivas(
    assignment_id: uuid.UUID,
    payload: OpenVivasRequest,
    user: StaffUser,
    session: DbSession,
    mailer: MailerDep,
) -> OpenVivasResponse:
    """Open the chosen students' vivas and send each the "Vivas are open" email
    (L5). Lecturers only. Every chosen student needs approved questions (M8),
    or nothing opens (conflict); after the window closes, viva_window_closed."""
    return question_approval.open_vivas(session, mailer, user, assignment_id, payload)


@router.get("/{assignment_id}/vivas", response_model=VivaList, responses=READ_ERRORS)
def list_vivas(
    assignment_id: uuid.UUID,
    user: StaffUser,
    session: DbSession,
) -> VivaList:
    """Each student's latest viva with its status and decision, and how many
    are running, waiting or paused (L10). Scores and viva flags come with their
    tables."""
    return review_service.list_vivas(session, user, assignment_id)


@router.get(
    "/{assignment_id}/export.csv",
    response_class=Response,
    responses={
        **READ_ERRORS,
        200: {
            "description": "The CSV file",
            "content": {"text/csv": {"schema": {"type": "string"}}},
        },
    },
)
def export_vivas(
    assignment_id: uuid.UUID,
    user: StaffUser,
    session: DbSession,
) -> Response:
    """The assignment's vivas as a CSV file that opens in Excel (S7): the whole
    class, one row per student per attempt."""
    export = export_service.export_vivas(session, user, assignment_id)
    return Response(
        export.content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{export.filename}"',
            # Names, emails and scores: neither a browser nor a proxy may keep a copy.
            "Cache-Control": "private, no-store",
        },
    )
