import uuid

from pydantic import BaseModel, ConfigDict

from vivacode.schemas.common import CourseRole, Job
from vivacode.schemas.repositories import RepositoryInfo


class TeamMemberOut(BaseModel):
    """A student as Team and repo setup (L7) lists them."""

    id: uuid.UUID
    name: str
    student_id: str


class TeamCourse(BaseModel):
    id: uuid.UUID
    code: str


class TeamAssignment(BaseModel):
    id: uuid.UUID
    title: str
    exclude_patterns: list[str]


class TeamRef(BaseModel):
    id: uuid.UUID
    name: str


class TeamDetail(BaseModel):
    """GET /teams/{id}: Team and repo setup (L7). `available` are course students
    in no team of this assignment yet; `other_teams` are where a member can move.
    Moving is allowed until questions are generated (M2); re-importing, until a
    member starts a viva."""

    id: uuid.UUID
    name: str
    my_role: CourseRole
    course: TeamCourse
    assignment: TeamAssignment
    members: list[TeamMemberOut]
    available: list[TeamMemberOut]
    other_teams: list[TeamRef]
    repository: RepositoryInfo | None
    # The latest import job, while queued, running or failed, or the last done one.
    import_job: Job | None
    questions_generated: bool
    viva_started: bool


class AddTeamMemberRequest(BaseModel):
    """POST /teams/{id}/members: a course student who is in no team of this assignment."""

    model_config = ConfigDict(extra="forbid")

    user_id: uuid.UUID


class MoveTeamMemberRequest(BaseModel):
    """POST /teams/{id}/members/{userId}/move: the team to move to, in the same assignment."""

    model_config = ConfigDict(extra="forbid")

    team_id: uuid.UUID
