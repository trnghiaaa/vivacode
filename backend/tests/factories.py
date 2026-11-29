from datetime import UTC, datetime, timedelta
from itertools import count
from typing import Any

from sqlalchemy.orm import Session

from vivacode.models import (
    Assignment,
    Course,
    CourseMember,
    GitAlias,
    Team,
    TeamMember,
    Turn,
    User,
    VivaSession,
)

_seq = count(1)


def _save[T](session: Session, row: T) -> T:
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def create_user(
    session: Session,
    *,
    email: str | None = None,
    role: str = "lecturer",
    display_name: str = "Test User",
) -> User:
    """Create a User with no password (sign-in tests set their own)."""
    n = next(_seq)
    user = User(
        email=(email or f"user{n}@example.edu").lower(),
        role=role,
        display_name=display_name,
    )
    return _save(session, user)


def create_course(
    session: Session,
    *,
    owner: User | None = None,
    name: str = "Software Engineering Project",
    code: str | None = None,
    term: str = "2026B",
    data_mode: str = "demo",
) -> Course:
    owner = owner or create_user(session, role="lecturer")
    course = Course(
        name=name,
        code=code or f"ISYS{2100 + next(_seq)}",
        term=term,
        owner_id=owner.id,
        data_mode=data_mode,
    )
    return _save(session, course)


def add_course_member(
    session: Session,
    *,
    course: Course,
    user: User | None = None,
    role: str = "student",
    student_number: str | None = None,
) -> CourseMember:
    user = user or create_user(session, role=role)
    member = CourseMember(
        course_id=course.id,
        user_id=user.id,
        role=role,
        student_number=student_number,
    )
    return _save(session, member)


def create_assignment(
    session: Session,
    *,
    course: Course | None = None,
    title: str = "Group project",
    deadline: datetime | None = None,
    viva_opens_at: datetime | None = None,
    viva_closes_at: datetime | None = None,
    settings: dict[str, Any] | None = None,
) -> Assignment:
    """Create an Assignment whose code deadline is in a week and whose viva window
    opens a day later and lasts a week."""
    course = course or create_course(session)
    deadline = deadline or datetime.now(UTC) + timedelta(days=7)
    viva_opens_at = viva_opens_at or deadline + timedelta(days=1)
    viva_closes_at = viva_closes_at or viva_opens_at + timedelta(days=7)
    assignment = Assignment(
        course_id=course.id,
        title=title,
        deadline=deadline,
        viva_opens_at=viva_opens_at,
        viva_closes_at=viva_closes_at,
    )
    if settings is not None:
        assignment.settings = settings
    return _save(session, assignment)


def create_team(
    session: Session,
    *,
    assignment: Assignment | None = None,
    name: str | None = None,
) -> Team:
    assignment = assignment or create_assignment(session)
    team = Team(assignment_id=assignment.id, name=name or f"Team {next(_seq)}")
    return _save(session, team)


def add_team_member(
    session: Session,
    *,
    team: Team,
    user: User | None = None,
) -> TeamMember:
    """Add a student to a team; assignment_id is copied from the team."""
    user = user or create_user(session, role="student")
    member = TeamMember(team_id=team.id, assignment_id=team.assignment_id, user_id=user.id)
    return _save(session, member)


def create_git_alias(
    session: Session,
    *,
    team: Team,
    user: User | None = None,
    git_email: str | None = None,
    git_name: str = "Test Author",
    ignored: bool = False,
) -> GitAlias:
    alias = GitAlias(
        team_id=team.id,
        user_id=user.id if user else None,
        git_email=git_email or f"author{next(_seq)}@example.edu",
        git_name=git_name,
        ignored=ignored,
    )
    return _save(session, alias)


def create_viva_session(
    session: Session,
    *,
    assignment: Assignment | None = None,
    user: User | None = None,
    attempt: int = 1,
    state: str = "not_open",
) -> VivaSession:
    assignment = assignment or create_assignment(session)
    user = user or create_user(session, role="student")
    viva = VivaSession(
        user_id=user.id,
        assignment_id=assignment.id,
        attempt=attempt,
        state=state,
    )
    return _save(session, viva)


def create_turn(
    session: Session,
    *,
    viva_session: VivaSession,
    seq: int = 1,
    kind: str = "question",
    text: str | None = "Explain what this function does.",
    reply_to: Turn | None = None,
) -> Turn:
    turn = Turn(
        session_id=viva_session.id,
        seq=seq,
        kind=kind,
        text=text,
        reply_to_turn_id=reply_to.id if reply_to else None,
    )
    return _save(session, turn)
