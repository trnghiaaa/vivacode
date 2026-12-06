"""Team members (M2, L7): add, remove and move students between teams."""

import uuid

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from vivacode.audit import write_audit
from vivacode.errors import AppError
from vivacode.models import (
    Assignment,
    Course,
    CourseMember,
    GitAlias,
    Team,
    TeamMember,
    User,
    VivaSession,
)
from vivacode.schemas.assignments import AssignmentSettings
from vivacode.schemas.common import CourseRole
from vivacode.schemas.teams import (
    AddTeamMemberRequest,
    MoveTeamMemberRequest,
    TeamAssignment,
    TeamCourse,
    TeamDetail,
    TeamMemberOut,
    TeamRef,
)
from vivacode.services.courses import Access, cancel_open_vivas, require_course_access


def _not_found() -> AppError:
    return AppError("not_found", "Not found.")


def get_team(
    session: Session,
    user: User,
    team_id: uuid.UUID,
    access: Access,
) -> tuple[Team, Assignment, Course, CourseRole]:
    team = session.get(Team, team_id)
    if team is None:
        raise _not_found()
    assignment = session.get(Assignment, team.assignment_id)
    if assignment is None:
        raise _not_found()
    course, role = require_course_access(
        session, user, session.get(Course, assignment.course_id), access
    )
    return team, assignment, course, role


def has_team_started_viva(
    session: Session,
    assignment_id: uuid.UUID,
    team_id: uuid.UUID,
) -> bool:
    """Return True if any current team member has started a viva for this assignment."""
    return bool(
        session.scalar(
            select(
                exists().where(
                    TeamMember.team_id == team_id,
                    TeamMember.assignment_id == assignment_id,
                    VivaSession.assignment_id == assignment_id,
                    VivaSession.user_id == TeamMember.user_id,
                    VivaSession.started_at.is_not(None),
                )
            )
        )
    )


def _viva_started(session: Session, assignment_id: uuid.UUID, user_ids: list[uuid.UUID]) -> bool:
    if not user_ids:
        return False
    return bool(
        session.scalar(
            select(
                exists().where(
                    VivaSession.assignment_id == assignment_id,
                    VivaSession.user_id.in_(user_ids),
                    VivaSession.started_at.is_not(None),
                )
            )
        )
    )


def _students(session: Session, course: Course, *conditions: object) -> list[TeamMemberOut]:
    rows = session.execute(
        select(User.id, User.display_name, CourseMember.student_number)
        .join(CourseMember, CourseMember.user_id == User.id)
        .where(CourseMember.course_id == course.id, CourseMember.role == "student", *conditions)
        .order_by(func.lower(User.display_name), User.email)
    ).all()
    return [
        TeamMemberOut(id=user_id, name=name, student_id=number or "")
        for user_id, name, number in rows
    ]


def get_team_detail(session: Session, user: User, team_id: uuid.UUID) -> TeamDetail:
    """One team for Team and repo setup (L7).

    The repository and import job stay empty, and questions_generated false,
    until the Repository, Job and Question tables exist.
    """
    team, assignment, course, role = get_team(session, user, team_id, "read")
    in_this_team = exists().where(TeamMember.team_id == team.id, TeamMember.user_id == User.id)
    in_any_team = exists().where(
        TeamMember.assignment_id == assignment.id, TeamMember.user_id == User.id
    )
    members = _students(session, course, in_this_team)
    other_teams = session.scalars(
        select(Team)
        .where(Team.assignment_id == assignment.id, Team.id != team.id)
        .order_by(Team.name)
    ).all()
    settings = AssignmentSettings.model_validate(assignment.settings)
    return TeamDetail(
        id=team.id,
        name=team.name,
        my_role=role,
        course=TeamCourse(id=course.id, code=course.code),
        assignment=TeamAssignment(
            id=assignment.id,
            title=assignment.title,
            exclude_patterns=settings.exclude_patterns,
        ),
        members=members,
        available=_students(session, course, ~in_any_team),
        other_teams=[TeamRef(id=t.id, name=t.name) for t in other_teams],
        repository=None,
        import_job=None,
        questions_generated=False,
        viva_started=_viva_started(session, assignment.id, [m.id for m in members]),
    )


def add_member(
    session: Session,
    user: User,
    team_id: uuid.UUID,
    payload: AddTeamMemberRequest,
) -> None:
    """Add a course student who is in no team of this assignment yet."""
    team, assignment, course, _ = get_team(session, user, team_id, "write")
    is_student = session.scalar(
        select(CourseMember.id).where(
            CourseMember.course_id == course.id,
            CourseMember.user_id == payload.user_id,
            CourseMember.role == "student",
        )
    )
    if is_student is None:
        raise _not_found()
    current_team = session.scalar(
        select(Team.name)
        .join(TeamMember, TeamMember.team_id == Team.id)
        .where(TeamMember.assignment_id == assignment.id, TeamMember.user_id == payload.user_id)
    )
    if current_team is not None:
        raise AppError("conflict", f"This student is already in {current_team}.")
    session.add(TeamMember(team_id=team.id, assignment_id=assignment.id, user_id=payload.user_id))
    session.commit()


def _team_member(session: Session, team: Team, member_user_id: uuid.UUID) -> TeamMember:
    member = session.scalar(
        select(TeamMember).where(
            TeamMember.team_id == team.id,
            TeamMember.user_id == member_user_id,
        )
    )
    if member is None:
        raise _not_found()
    return member


def remove_member(
    session: Session,
    user: User,
    team_id: uuid.UUID,
    member_user_id: uuid.UUID,
) -> None:
    """Take a student out of the team and cancel their open viva for this
    assignment (design section 10, "Student removed")."""
    team, assignment, course, _ = get_team(session, user, team_id, "write")
    member = _team_member(session, team, member_user_id)
    cancel_open_vivas(
        session,
        course_id=course.id,
        actor_id=user.id,
        user_id=member_user_id,
        assignment_ids=[assignment.id],
        reason="removed_from_team",
    )
    write_audit(
        session,
        course_id=course.id,
        actor_id=user.id,
        entity="TeamMember",
        entity_id=member.id,
        action="remove",
        before={"team_id": str(team.id), "user_id": str(member_user_id)},
        after=None,
    )
    session.delete(member)
    session.commit()


def move_member(
    session: Session,
    user: User,
    team_id: uuid.UUID,
    member_user_id: uuid.UUID,
    payload: MoveTeamMemberRequest,
) -> None:
    """Move a student to another team of the same assignment, with their mapped
    Git emails, before questions are generated (M2)."""
    team, assignment, course, _ = get_team(session, user, team_id, "write")
    target = session.get(Team, payload.team_id)
    if target is None or target.assignment_id != assignment.id:
        raise _not_found()
    if target.id == team.id:
        raise AppError(
            "validation_error",
            "Invalid request.",
            fields={"team_id": "The student is already in this team."},
        )
    member = _team_member(session, team, member_user_id)
    # A viva can only start once questions exist, so this refuses every move after
    # one has started. The check on generated questions comes with the Question table.
    if _viva_started(session, assignment.id, [member_user_id]):
        raise AppError(
            "conflict",
            "This student can't move: their questions have already been generated.",
        )

    aliases = session.scalars(
        select(GitAlias).where(GitAlias.team_id == team.id, GitAlias.user_id == member_user_id)
    ).all()
    for alias in aliases:
        existing = session.scalar(
            select(GitAlias).where(
                GitAlias.team_id == target.id,
                GitAlias.git_email == alias.git_email,
            )
        )
        if existing is None:
            alias.team_id = target.id
        else:
            # The new team's repo already has this email: map it there, drop the old row.
            existing.user_id = member_user_id
            existing.ignored = False
            session.delete(alias)

    member.team_id = target.id
    write_audit(
        session,
        course_id=course.id,
        actor_id=user.id,
        entity="TeamMember",
        entity_id=member.id,
        action="move",
        before={"team_id": str(team.id)},
        after={"team_id": str(target.id), "git_aliases": len(aliases)},
    )
    session.commit()
