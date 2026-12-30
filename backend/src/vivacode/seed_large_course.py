"""`python -m vivacode.seed --large-course`: 200 students in 50 teams (engineering guide 7.3).

The largest course the design allows (section 14, Capacity), to check that the staff pages
stay usable. It is a course of its own, so the demo course stays as it is, and a second
run changes nothing.

Each team of 4 has a copy of the library-loans repo, and its members are at different steps:

1 and 2: viva submitted and scored.
3: questions waiting for review.
4: no commits, so no questions.
"""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from vivacode.config import Settings
from vivacode.models import Assignment, Course, CourseMember, Team, TeamMember, User
from vivacode.repo_builder import Identity
from vivacode.seed_content import (
    Timeline,
    add_finished_viva,
    add_generation_job,
    add_questions,
    approve_questions,
    open_viva,
)
from vivacode.seed_repos import LIBRARY_LOANS, import_demo_repo
from vivacode.services.passwords import hash_password

LARGE_COURSE_TEAMS = 50
LARGE_COURSE_CODE = "LARGE101"
LARGE_COURSE_WINDOW = timedelta(days=21)
TEAM_SIZE = 4
# The demo students whose code and questions a team's first three members copy.
_WRITTEN_FOR = ("student1", "student2", "student5")
_FINISHED = ("student1", "student2")


def large_course_email(number: int) -> str:
    return f"large{number:03d}@vivacode.test"


def _add_course(
    session: Session, lecturer: User, password: str, now: datetime
) -> tuple[Assignment, list[User]]:
    password_hash = hash_password(password)
    students = [
        User(
            email=large_course_email(number),
            password_hash=password_hash,
            role="student",
            display_name=f"Large{number:03d}",
            email_verified_at=now,
        )
        for number in range(1, LARGE_COURSE_TEAMS * TEAM_SIZE + 1)
    ]
    course = Course(
        name="Large course",
        code=LARGE_COURSE_CODE,
        term="Demo term",
        data_mode="demo",
        owner_id=lecturer.id,
    )
    session.add_all([course, *students])
    session.flush()
    session.add(CourseMember(course_id=course.id, user_id=lecturer.id, role="lecturer"))
    session.add_all(
        CourseMember(
            course_id=course.id,
            user_id=student.id,
            role="student",
            student_number=f"LARGE{number:04d}",
        )
        for number, student in enumerate(students, start=1)
    )
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    assignment = Assignment(
        course_id=course.id,
        title="Large course",
        deadline=today - timedelta(days=1),
        viva_opens_at=today - timedelta(days=1),
        viva_closes_at=today + LARGE_COURSE_WINDOW,
    )
    session.add(assignment)
    session.flush()
    return assignment, students


def seed_large_course(
    session: Session,
    settings: Settings,
    *,
    lecturer: User,
    password: str,
    now: datetime | None = None,
) -> list[str]:
    """Create the large course once; returns lines to print. The caller checks that this
    is a local setup with the fake AI provider."""
    if session.scalar(select(User.id).where(User.email == large_course_email(1))) is not None:
        return ["The large course was already there; nothing in it was changed."]

    now = now or datetime.now(UTC)
    assignment, students = _add_course(session, lecturer, password, now)
    timeline = Timeline.before(now, assignment)
    total = 0
    for index in range(0, len(students), TEAM_SIZE):
        members = students[index : index + TEAM_SIZE]
        team = Team(assignment_id=assignment.id, name=f"Large team {index // TEAM_SIZE + 1:02d}")
        session.add(team)
        session.flush()
        session.add_all(
            TeamMember(team_id=team.id, assignment_id=assignment.id, user_id=student.id)
            for student in members
        )
        session.flush()
        # The last member wrote nothing.
        writers = dict(zip(_WRITTEN_FOR, members, strict=False))
        import_demo_repo(
            session,
            settings,
            repo=LIBRARY_LOANS,
            team=team,
            assignment=assignment,
            authors={
                name: Identity(student.display_name, student.email)
                for name, student in writers.items()
            },
            at=timeline.imported,
        )
        for name, student in writers.items():
            questions = add_questions(
                session, assignment, student, written_for=name, at=timeline.generated
            )
            total += len(questions)
            if name not in _FINISHED:
                continue
            approve_questions(
                session, assignment, student, questions, lecturer=lecturer, at=timeline.approved
            )
            viva = open_viva(session, assignment, student, lecturer=lecturer, at=timeline.opened)
            add_finished_viva(
                session, assignment, viva, questions, started_at=timeline.viva_started
            )
    add_generation_job(session, assignment, at=timeline.generated, questions=total)
    session.commit()
    return [
        f"Added the large course {LARGE_COURSE_CODE}: {len(students)} students in "
        f"{LARGE_COURSE_TEAMS} teams, accounts {large_course_email(1)} to "
        f"{large_course_email(len(students))}, with the same password as the demo accounts."
    ]
