import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator

from vivacode.schemas.assignments import AssignmentSummary
from vivacode.schemas.common import CourseRole, Name100, Name200, PatchModel, ShortText
from vivacode.services.passwords import is_valid_email, normalize_email

DataMode = Literal["demo", "real"]
CourseSort = Literal["name", "-name", "code", "-code", "term", "-term", "created_at", "-created_at"]


class CourseSummary(BaseModel):
    """One item of GET /courses: a course with the counts Courses (L1) shows."""

    id: uuid.UUID
    code: str
    name: str
    term: str
    data_mode: DataMode
    my_role: CourseRole
    student_count: int
    assignment_count: int
    # Submitted vivas that no one has recorded a decision on yet.
    vivas_to_review: int


class CreateCourseRequest(BaseModel):
    """POST /courses. The creator becomes the owner; the retention date defaults."""

    model_config = ConfigDict(extra="forbid")

    name: Name200
    code: ShortText
    term: ShortText
    data_mode: DataMode


class UpdateCourseRequest(PatchModel):
    """PATCH /courses/{id}: Course settings (L4)."""

    name: Name200 | None = None
    code: ShortText | None = None
    term: ShortText | None = None
    data_mode: DataMode | None = None
    retention_until: date | None = None


class CourseStaffMember(BaseModel):
    """A lecturer or tutor of a course, for the line under the course title (L2)."""

    id: uuid.UUID
    display_name: str
    role: CourseRole


class CourseDetail(BaseModel):
    """GET /courses/{id}: the course with its staff (owner first) and its
    assignments (latest deadline first) (L2)."""

    id: uuid.UUID
    code: str
    name: str
    term: str
    data_mode: DataMode
    my_role: CourseRole
    retention_until: date
    staff: list[CourseStaffMember]
    assignments: list[AssignmentSummary]


InviteStatus = Literal["not_sent", "sent", "joined"]


class CourseStudent(BaseModel):
    """A student on People and invites (L3)."""

    id: uuid.UUID
    name: str
    student_id: str
    email: str
    # The student's team in the course's newest assignment, if it has teams.
    team: str | None
    invite_status: InviteStatus
    invite_id: uuid.UUID | None
    invite_sent_at: datetime | None


class CourseStaffEntry(BaseModel):
    """A lecturer or tutor on People and invites (L3)."""

    id: uuid.UUID
    display_name: str | None
    email: str
    role: CourseRole
    invite_status: Literal["sent", "joined"]
    invite_id: uuid.UUID | None
    invite_sent_at: datetime | None


class RemovedStudent(BaseModel):
    """Someone no longer in the course whose data is still in it. The student ID went
    with their membership, so the email tells two people with one name apart."""

    id: uuid.UUID
    name: str
    email: str


class CoursePeople(BaseModel):
    """GET /courses/{id}/people: students by name, and staff with the owner first."""

    students: list[CourseStudent]
    staff: list[CourseStaffEntry]
    # For deleting their data on Course settings (L4), so always empty for a tutor.
    removed_students: list[RemovedStudent]


class AddMemberRequest(BaseModel):
    """POST /courses/{id}/members: one student. The invite is sent separately;
    tutors and lecturers join through staff invites."""

    model_config = ConfigDict(extra="forbid")

    role: Literal["student"] = "student"
    name: Name100
    student_id: ShortText
    email: str

    @field_validator("email", mode="before")
    @classmethod
    def _normalize_and_validate_email(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("Enter a valid email address.")
        normalized = normalize_email(value)
        if not is_valid_email(normalized):
            raise ValueError("Enter a valid email address.")
        return normalized


class TransferOwnershipRequest(BaseModel):
    """POST /courses/{id}/transfer-ownership: the new owner must already be a co-owner.
    The old owner stays a co-owner."""

    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID


class StudentImportRow(BaseModel):
    """One row of a students CSV as the server read it (design section 5, CSV files)."""

    # The line in the file, counting the header as line 1.
    line: int
    name: str
    student_id: str
    email: str
    # add: a new student; update: the email is already in the course, so the
    # student's ID changes, and their name until they have joined.
    action: Literal["add", "update"]
    # The name a student who has joined keeps, when the file has another one.
    kept_name: str | None
    # Each invalid column with a message; empty when the row is fine.
    errors: dict[Literal["name", "student_id", "email"], str]


class StudentImportPreview(BaseModel):
    """POST /courses/{id}/students/import with dry_run: what importing would do."""

    rows: list[StudentImportRow]


class StudentImportResult(BaseModel):
    """POST /courses/{id}/students/import: what was saved. `skipped` are the bad rows."""

    added: int
    updated: int
    skipped: int
