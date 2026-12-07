"""Demo data: `python -m vivacode.seed` (design section 18, Demo data).

Every laptop gets the same demo accounts, course, assignment and teams, so the whole
team signs in with the same emails and one shared password, and a page looks the same
on every laptop. Docker Compose runs this on every backend start (docker-compose.yml).

Running it again is safe: missing rows are created and nothing is duplicated. The demo
accounts get the shared password back and any sign-in lockout is cleared, so a demo
account that someone changed or locked works again after a restart.

Still to come in week 9 (PBI-43): the 2 sample repos, their question pools, one finished
viva to review, and --load-test.
"""

import argparse
import getpass
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from vivacode.config import get_settings
from vivacode.db import configure_database, get_session_factory
from vivacode.models import Assignment, Course, CourseMember, Team, TeamMember, User
from vivacode.services.passwords import hash_password, normalize_email, validate_password_error

# Published in the repo on purpose: it only ever protects local and CI data. The seed
# refuses to use it anywhere else (see _is_local).
DEMO_PASSWORD = "VivaCode-Demo-2026"


@dataclass(frozen=True)
class DemoUser:
    email: str
    display_name: str
    role: str
    student_number: str | None = None


DEMO_LECTURER = DemoUser("lecturer@vivacode.test", "Demo Lecturer", "lecturer")
DEMO_TUTOR = DemoUser("tutor@vivacode.test", "Demo Tutor", "tutor")
DEMO_STUDENTS = (
    DemoUser("student1@vivacode.test", "An Nguyen", "student", "DEMO0001"),
    DemoUser("student2@vivacode.test", "Binh Tran", "student", "DEMO0002"),
    DemoUser("student3@vivacode.test", "Chi Le", "student", "DEMO0003"),
    DemoUser("student4@vivacode.test", "Dung Pham", "student", "DEMO0004"),
)
DEMO_USERS = (DEMO_LECTURER, DEMO_TUTOR, *DEMO_STUDENTS)

DEMO_COURSE_NAME = "Object-Oriented Programming (demo)"
DEMO_COURSE_CODE = "DEMO101"
DEMO_COURSE_TERM = "Demo term"
DEMO_ASSIGNMENT_TITLE = "Team project"
# Two teams of two; week 9 gives each team one of the sample repos.
DEMO_TEAMS: dict[str, tuple[DemoUser, ...]] = {
    "Team 1": DEMO_STUDENTS[:2],
    "Team 2": DEMO_STUDENTS[2:],
}

_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


@dataclass
class SeedResult:
    created: list[str]
    users: dict[str, User]
    course: Course
    assignment: Assignment


def _is_local(frontend_url: str) -> bool:
    """True for a laptop or CI, where FRONTEND_URL points at this machine."""
    return (urlsplit(frontend_url).hostname or "") in _LOCAL_HOSTS


def _ensure_user(
    session: Session, demo: DemoUser, password_hash: str, now: datetime, created: list[str]
) -> User:
    email = normalize_email(demo.email)
    user = session.scalar(select(User).where(User.email == email))
    if user is None:
        user = User(
            email=email,
            password_hash=password_hash,
            role=demo.role,
            display_name=demo.display_name,
            email_verified_at=now,
        )
        session.add(user)
        session.flush()
        created.append(f"{demo.role} {email}")
    else:
        user.password_hash = password_hash
        user.failed_logins = 0
        user.locked_until = None
    return user


def _ensure_member(
    session: Session, course: Course, user: User, demo: DemoUser, created: list[str]
) -> None:
    exists = session.scalar(
        select(CourseMember.id).where(
            CourseMember.course_id == course.id, CourseMember.user_id == user.id
        )
    )
    if exists is None:
        session.add(
            CourseMember(
                course_id=course.id,
                user_id=user.id,
                role=demo.role,
                student_number=demo.student_number,
            )
        )
        created.append(f"{demo.role} {user.email} in {course.code}")


def seed_demo_data(
    session: Session,
    *,
    password: str = DEMO_PASSWORD,
    now: datetime | None = None,
) -> SeedResult:
    """Create the demo rows that are missing and reset the demo accounts' passwords."""
    now = now or datetime.now(UTC)
    created: list[str] = []
    # One hash for every account: Argon2 is slow on purpose, and the seed runs on each start.
    password_hash = hash_password(password)

    users = {d.email: _ensure_user(session, d, password_hash, now, created) for d in DEMO_USERS}
    lecturer = users[DEMO_LECTURER.email]

    course = session.scalar(
        select(Course).where(Course.owner_id == lecturer.id, Course.code == DEMO_COURSE_CODE)
    )
    if course is None:
        course = Course(
            name=DEMO_COURSE_NAME,
            code=DEMO_COURSE_CODE,
            term=DEMO_COURSE_TERM,
            data_mode="demo",
            owner_id=lecturer.id,
        )
        session.add(course)
        session.flush()
        created.append(f"course {DEMO_COURSE_CODE}")
    for demo in DEMO_USERS:
        _ensure_member(session, course, users[demo.email], demo, created)

    assignment = session.scalar(
        select(Assignment).where(
            Assignment.course_id == course.id, Assignment.title == DEMO_ASSIGNMENT_TITLE
        )
    )
    if assignment is None:
        # The deadline has passed and the viva window is open, so the student pages
        # (consent, mic check) can be tried straight away.
        today = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        assignment = Assignment(
            course_id=course.id,
            title=DEMO_ASSIGNMENT_TITLE,
            deadline=today - timedelta(days=1),
            viva_opens_at=today - timedelta(days=1),
            viva_closes_at=today + timedelta(days=21),
        )
        session.add(assignment)
        session.flush()
        created.append(f"assignment {DEMO_ASSIGNMENT_TITLE}")

    for team_name, members in DEMO_TEAMS.items():
        team = session.scalar(
            select(Team).where(Team.assignment_id == assignment.id, Team.name == team_name)
        )
        if team is None:
            team = Team(assignment_id=assignment.id, name=team_name)
            session.add(team)
            session.flush()
            created.append(f"team {team_name}")
        for demo in members:
            student = users[demo.email]
            # A student someone moved to another team in the UI stays where they are.
            in_a_team = session.scalar(
                select(TeamMember.id).where(
                    TeamMember.assignment_id == assignment.id, TeamMember.user_id == student.id
                )
            )
            if in_a_team is None:
                session.add(
                    TeamMember(team_id=team.id, assignment_id=assignment.id, user_id=student.id)
                )
                created.append(f"{student.email} in {team_name}")

    session.commit()
    return SeedResult(created=created, users=users, course=course, assignment=assignment)


def _ask_password() -> str | None:
    password = getpass.getpass("Password for the demo accounts: ")
    if password != getpass.getpass("Confirm password: "):
        print("Error: Passwords do not match.", file=sys.stderr)
        return None
    error = validate_password_error(password)
    if error is not None:
        print(f"Error: {error}", file=sys.stderr)
        return None
    return password


def _print_summary(result: SeedResult, password: str, shared: bool, frontend_url: str) -> None:
    if result.created:
        print(f"Created {len(result.created)} demo rows:")
        for line in result.created:
            print(f"  - {line}")
    else:
        print("Demo data was already there; nothing new was created.")
    print()
    print(f"Sign in at {frontend_url} with any of these accounts:")
    for demo in DEMO_USERS:
        print(f"  {demo.role:<9} {demo.email:<26} {demo.display_name}")
    if shared:
        print(f"Password for every demo account: {password}")
    else:
        print("Password for every demo account: the one you just typed.")
    print(f"Course: {DEMO_COURSE_CODE} {DEMO_COURSE_NAME}, with {len(DEMO_TEAMS)} teams.")


def main(argv: Sequence[str] | None = None, *, session: Session | None = None) -> int:
    """CLI entrypoint for `python -m vivacode.seed`."""
    parser = argparse.ArgumentParser(description="Create the VivaCode demo data.")
    parser.add_argument(
        "--ask-password",
        action="store_true",
        help="Type a password for the demo accounts instead of the shared local one "
        "(required outside a laptop or CI).",
    )
    parser.add_argument(
        "--load-test",
        action="store_true",
        help="Add load-test students and vivas to the demo course (not built yet).",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    settings = get_settings()
    local = _is_local(settings.frontend_url)
    if args.ask_password:
        password = _ask_password()
        if password is None:
            return 1
    elif local:
        password = DEMO_PASSWORD
    else:
        print(
            f"Error: FRONTEND_URL is {settings.frontend_url}, so this is not a local setup. "
            "The shared demo password is published in the repo; run again with "
            "--ask-password to choose another one.",
            file=sys.stderr,
        )
        return 1

    owns_session = session is None
    if owns_session:
        configure_database(settings.database_url)
        db_session = get_session_factory()()
    else:
        db_session = session
    try:
        result = seed_demo_data(db_session, password=password)
    except Exception:
        if owns_session:
            db_session.rollback()
        raise
    finally:
        if owns_session:
            db_session.close()

    shared = not args.ask_password
    _print_summary(result, password, shared=shared, frontend_url=settings.frontend_url)
    if args.load_test:
        print()
        print("--load-test is not built yet (week 9, PBI-43); only the demo data was created.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
