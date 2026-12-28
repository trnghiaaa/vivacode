import uuid
from typing import Annotated

from fastapi import APIRouter, File, Form, Query, Response, UploadFile

from vivacode.api.deps import (
    READ_ERRORS,
    WRITE_ERRORS,
    AudioStorageDep,
    DbSession,
    LecturerUser,
    MailerDep,
    StaffUser,
)
from vivacode.errors import ErrorResponse
from vivacode.schemas.assignments import AssignmentSummary, CreateAssignmentRequest
from vivacode.schemas.audit import AuditLogPage, AuditType
from vivacode.schemas.common import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, Page
from vivacode.schemas.courses import (
    AddMemberRequest,
    CourseDetail,
    CoursePeople,
    CourseSort,
    CourseStudent,
    CourseSummary,
    CreateCourseRequest,
    StudentImportPreview,
    StudentImportResult,
    TransferOwnershipRequest,
    UpdateCourseRequest,
)
from vivacode.schemas.invites import (
    SendInvitesRequest,
    SendInvitesResponse,
    StaffInviteRequest,
)
from vivacode.services import assignments as assignment_service
from vivacode.services import audit_log as audit_log_service
from vivacode.services import courses as course_service
from vivacode.services import csv_import as csv_import_service
from vivacode.services import invites as invite_service
from vivacode.services import privacy as privacy_service

router = APIRouter(prefix="/courses", tags=["courses"])


@router.get(
    "",
    response_model=Page[CourseSummary],
    responses={**READ_ERRORS, 422: {"model": ErrorResponse}},
)
def list_courses(
    user: StaffUser,
    session: DbSession,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    sort: CourseSort = "-created_at",
) -> Page[CourseSummary]:
    """The signed-in person's courses with their counts (L1)."""
    return course_service.list_courses(session, user, page=page, page_size=page_size, sort=sort)


@router.post("", status_code=201, response_model=CourseSummary, responses=WRITE_ERRORS)
def create_course(
    payload: CreateCourseRequest,
    user: LecturerUser,
    session: DbSession,
) -> CourseSummary:
    """Create a course; the creator becomes its owner."""
    return course_service.create_course(session, user, payload)


@router.get("/{course_id}", response_model=CourseDetail, responses=READ_ERRORS)
def get_course(course_id: uuid.UUID, user: StaffUser, session: DbSession) -> CourseDetail:
    """The course with its staff and its assignments with progress (L2)."""
    return course_service.get_course_detail(session, user, course_id)


@router.patch("/{course_id}", response_model=CourseDetail, responses=WRITE_ERRORS)
def update_course(
    course_id: uuid.UUID,
    payload: UpdateCourseRequest,
    user: StaffUser,
    session: DbSession,
) -> CourseDetail:
    """Edit name, code, term, data mode and retention date (L4). Owner and co-owners."""
    return course_service.update_course(session, user, course_id, payload)


@router.delete(
    "/{course_id}",
    status_code=204,
    response_class=Response,
    responses=WRITE_ERRORS,
)
def delete_course(
    course_id: uuid.UUID,
    user: LecturerUser,
    session: DbSession,
) -> Response:
    """Delete the course and everything in it (L4). Owner only; refused once any
    student has started a viva in it."""
    course_service.delete_course(session, user, course_id)
    return Response(status_code=204)


@router.get("/{course_id}/people", response_model=CoursePeople, responses=READ_ERRORS)
def get_people(course_id: uuid.UUID, user: StaffUser, session: DbSession) -> CoursePeople:
    """Students with their invite status, and staff (L3)."""
    return course_service.get_people(session, user, course_id)


@router.post(
    "/{course_id}/members",
    status_code=201,
    response_model=CourseStudent,
    responses=WRITE_ERRORS,
)
def add_member(
    course_id: uuid.UUID,
    payload: AddMemberRequest,
    user: StaffUser,
    session: DbSession,
) -> CourseStudent:
    """Add one student, without sending the invite. Staff join through staff invites."""
    return course_service.add_student(session, user, course_id, payload)


@router.post(
    "/{course_id}/students/import",
    response_model=StudentImportPreview | StudentImportResult,
    responses={**WRITE_ERRORS, 413: {"model": ErrorResponse}},
)
def import_students(
    course_id: uuid.UUID,
    file: Annotated[UploadFile, File()],
    user: StaffUser,
    session: DbSession,
    dry_run: Annotated[bool, Form()] = False,
    skip_invalid: Annotated[bool, Form()] = False,
) -> StudentImportPreview | StudentImportResult:
    """Import students from a CSV file (L3): name, student_id, email. `dry_run`
    saves nothing and returns every row; without `skip_invalid`, one bad row
    means nothing is saved. Owner and co-owners."""
    return csv_import_service.import_students(
        session, user, course_id, file, dry_run=dry_run, skip_invalid=skip_invalid
    )


@router.delete("/{course_id}/members/{user_id}", status_code=204, responses=WRITE_ERRORS)
def remove_member(
    course_id: uuid.UUID,
    user_id: uuid.UUID,
    user: StaffUser,
    session: DbSession,
) -> None:
    """Remove a person from the course; a student's open vivas are cancelled."""
    course_service.remove_member(session, user, course_id, user_id)


@router.post(
    "/{course_id}/invites",
    response_model=SendInvitesResponse,
    responses={**WRITE_ERRORS, 429: {"model": ErrorResponse}},
)
def send_invites(
    course_id: uuid.UUID,
    payload: SendInvitesRequest,
    user: StaffUser,
    session: DbSession,
    mailer: MailerDep,
) -> SendInvitesResponse:
    """Create or rotate student invites and email them (L3)."""
    return invite_service.send_student_invites(session, mailer, user, course_id, payload)


@router.post(
    "/{course_id}/staff-invites",
    status_code=201,
    response_class=Response,
    responses={**WRITE_ERRORS, 429: {"model": ErrorResponse}},
)
def invite_staff(
    course_id: uuid.UUID,
    payload: StaffInviteRequest,
    user: StaffUser,
    session: DbSession,
    mailer: MailerDep,
) -> Response:
    """Invite another lecturer (co-owner) or a tutor to the course (L3)."""
    invite_service.create_staff_invite(session, mailer, user, course_id, payload)
    return Response(status_code=201)


@router.post(
    "/{course_id}/assignments",
    status_code=201,
    response_model=AssignmentSummary,
    responses=WRITE_ERRORS,
)
def create_assignment(
    course_id: uuid.UUID,
    payload: CreateAssignmentRequest,
    user: StaffUser,
    session: DbSession,
) -> AssignmentSummary:
    """Create an assignment with the default timings (L2)."""
    return assignment_service.create_assignment(session, user, course_id, payload)


# Privacy controls (L4, design section 15) -------------------------------------------------


@router.delete(
    "/{course_id}/students/{student_id}/data",
    status_code=204,
    response_class=Response,
    responses=WRITE_ERRORS,
)
def delete_student_data(
    course_id: uuid.UUID,
    student_id: uuid.UUID,
    user: LecturerUser,
    session: DbSession,
    storage: AudioStorageDep,
) -> Response:
    """Delete one student's vivas, audio, questions and authorship in the course.
    Owner and co-owners."""
    privacy_service.delete_student_data(session, storage, user, course_id, student_id)
    return Response(status_code=204)


@router.delete(
    "/{course_id}/data",
    status_code=204,
    response_class=Response,
    responses=WRITE_ERRORS,
)
def delete_course_data(
    course_id: uuid.UUID,
    user: LecturerUser,
    session: DbSession,
    storage: AudioStorageDep,
) -> Response:
    """Delete all course data now: vivas, audio, questions and repository analysis.
    The course, its people and its settings stay. Owner only."""
    privacy_service.delete_course_data(session, storage, user, course_id)
    return Response(status_code=204)


@router.post(
    "/{course_id}/transfer-ownership",
    status_code=204,
    response_class=Response,
    responses=WRITE_ERRORS,
)
def transfer_ownership(
    course_id: uuid.UUID,
    payload: TransferOwnershipRequest,
    user: LecturerUser,
    session: DbSession,
) -> Response:
    """Make a co-owner the course owner; the old owner stays a co-owner. Owner only."""
    privacy_service.transfer_ownership(session, user, course_id, payload.user_id)
    return Response(status_code=204)


# Audit log (L4, M18) ---------------------------------------------------------------------


@router.get(
    "/{course_id}/audit-log",
    response_model=AuditLogPage,
    responses={**READ_ERRORS, 422: {"model": ErrorResponse}},
)
def get_audit_log(
    course_id: uuid.UUID,
    user: LecturerUser,
    session: DbSession,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)] = DEFAULT_PAGE_SIZE,
    actor: uuid.UUID | None = None,
    type: AuditType | None = None,
) -> AuditLogPage:
    """What changed in the course, who did it and when, newest first. Filter by the
    person (`actor`) and the type of change. Owner and co-owners. Read-only: no route
    edits or deletes an entry."""
    return audit_log_service.list_audit_log(
        session, user, course_id, page=page, page_size=page_size, actor=actor, audit_type=type
    )
