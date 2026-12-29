"""Demo data: `python -m vivacode.seed` (design section 18, Demo data).

Every laptop gets the same demo accounts, course, repos, questions and vivas, so the
whole team signs in with the same emails and one shared password, and a page looks the
same on every laptop. What is in it and how to use it: docs/demo-data.md. The backend
container runs this on every start (the dev stage of `backend/Dockerfile`).

It works in two steps, each saved on its own:

1. The accounts, course, assignment and teams. Missing rows are created and nothing is
   duplicated. The demo accounts get the shared password and their role back and any
   sign-in lockout is cleared. A closed viva window is opened again. The course,
   assignment and teams are not found by their names, which can be edited in the UI:
   the course is the demo lecturer's first course, the assignment is that course's
   first assignment, and the teams are created only while the assignment has none.
2. The repos, questions and vivas (seed_repos.py, seed_content.py), all or nothing.
   They are added once, while the assignment still has none and the teams are the
   demo's own. After that they belong to whoever uses the demo: a later run never
   changes, repairs or adds to them.

`--load-test` also adds a separate course for the load test (seed_load_test.py), and
`--large-course` one with 200 students (seed_large_course.py).

With --on-start (the backend container's start command) the seed never stops the server
from starting: outside a local setup, or when seeding fails, it prints a warning and
exits 0.
"""

import argparse
import getpass
import sys
import traceback
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from vivacode.config import Settings, get_settings
from vivacode.db import configure_database, get_session_factory
from vivacode.models import (
    Assignment,
    Course,
    CourseMember,
    Question,
    Repository,
    Team,
    TeamMember,
    User,
    VivaSession,
)
from vivacode.repo_builder import Identity
from vivacode.seed_content import Timeline, add_starting_points
from vivacode.seed_large_course import seed_large_course
from vivacode.seed_load_test import seed_load_test
from vivacode.seed_repos import LIBRARY_LOANS, STUDY_PLANNER, DemoRepo, import_demo_repo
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
    DemoUser("student5@vivacode.test", "Giang Vo", "student", "DEMO0005"),
)
DEMO_USERS = (DEMO_LECTURER, DEMO_TUTOR, *DEMO_STUDENTS)

DEMO_COURSE_NAME = "Object-Oriented Programming (demo)"
DEMO_COURSE_CODE = "DEMO101"
DEMO_COURSE_TERM = "Demo term"
DEMO_ASSIGNMENT_TITLE = "Team project"
DEMO_VIVA_WINDOW = timedelta(days=21)
DEMO_TEAMS: dict[str, tuple[DemoUser, ...]] = {
    "Team 1": (DEMO_STUDENTS[0], DEMO_STUDENTS[1], DEMO_STUDENTS[4]),
    "Team 2": (DEMO_STUDENTS[2], DEMO_STUDENTS[3]),
}
DEMO_TEAM_REPOS: dict[str, DemoRepo] = {"Team 1": LIBRARY_LOANS, "Team 2": STUDY_PLANNER}
# Joined in week 9, so a database seeded before that has a Team 1 without them.
LATE_STUDENT = DEMO_STUDENTS[4]

_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


@dataclass
class SeedResult:
    created: list[str]
    users: dict[str, User]
    course: Course
    assignment: Assignment
    # What the person running the seed should know besides the created rows.
    notes: list[str] = field(default_factory=list)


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
        user.role = demo.role
        user.failed_logins = 0
        user.locked_until = None
    return user


def _ensure_member(
    session: Session, course: Course, user: User, demo: DemoUser, created: list[str]
) -> None:
    member = session.scalar(
        select(CourseMember).where(
            CourseMember.course_id == course.id, CourseMember.user_id == user.id
        )
    )
    if member is not None:
        member.role = demo.role
    else:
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
    """Step 1: the accounts, course, assignment and teams; resets the demo passwords."""
    now = now or datetime.now(UTC)
    today = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    created: list[str] = []
    notes: list[str] = []
    # One hash for every account: Argon2 is slow on purpose, and the seed runs on each start.
    password_hash = hash_password(password)

    users = {d.email: _ensure_user(session, d, password_hash, now, created) for d in DEMO_USERS}
    lecturer = users[DEMO_LECTURER.email]

    # Found by owner, not by code: the code can be edited on L4.
    course = session.scalar(
        select(Course)
        .where(Course.owner_id == lecturer.id)
        .order_by(Course.created_at, Course.id)
        .limit(1)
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

    # Found by course, not by title: the title can be edited.
    assignment = session.scalar(
        select(Assignment)
        .where(Assignment.course_id == course.id)
        .order_by(Assignment.created_at, Assignment.id)
        .limit(1)
    )
    if assignment is None:
        # The deadline has passed and the viva window is open, so the student pages
        # (consent, mic check) can be tried straight away.
        assignment = Assignment(
            course_id=course.id,
            title=DEMO_ASSIGNMENT_TITLE,
            deadline=today - timedelta(days=1),
            viva_opens_at=today - timedelta(days=1),
            viva_closes_at=today + DEMO_VIVA_WINDOW,
        )
        session.add(assignment)
        session.flush()
        created.append(f"assignment {DEMO_ASSIGNMENT_TITLE}")
    elif assignment.viva_closes_at <= now:
        assignment.viva_closes_at = today + DEMO_VIVA_WINDOW
        notes.append(
            "The viva window had closed; it is open again until "
            f"{assignment.viva_closes_at:%Y-%m-%d}."
        )

    # Teams are created only while the assignment has none, so renamed teams and
    # students moved between teams in the UI stay as they are.
    has_teams = session.scalar(select(Team.id).where(Team.assignment_id == assignment.id).limit(1))
    if has_teams is None:
        for team_name, members in DEMO_TEAMS.items():
            team = Team(assignment_id=assignment.id, name=team_name)
            session.add(team)
            session.flush()
            created.append(f"team {team_name}")
            for demo in members:
                student = users[demo.email]
                session.add(
                    TeamMember(team_id=team.id, assignment_id=assignment.id, user_id=student.id)
                )
                created.append(f"{student.email} in {team_name}")

    session.commit()
    return SeedResult(
        created=created, users=users, course=course, assignment=assignment, notes=notes
    )


def _demo_teams(session: Session, result: SeedResult) -> dict[str, Team] | None:
    """The demo's own two teams, found by who is in them, or None when they changed.

    The student who joined the demo later may still be without a team.
    """
    members: dict[uuid.UUID, set[uuid.UUID]] = {}
    for team_id, user_id in session.execute(
        select(Team.id, TeamMember.user_id)
        .outerjoin(TeamMember, TeamMember.team_id == Team.id)
        .where(Team.assignment_id == result.assignment.id)
    ):
        members.setdefault(team_id, set())
        if user_id is not None:
            members[team_id].add(user_id)
    late = result.users[LATE_STUDENT.email].id
    teams: dict[str, Team] = {}
    for name, demo_members in DEMO_TEAMS.items():
        full = {result.users[demo.email].id for demo in demo_members}
        for team_id, user_ids in members.items():
            if user_ids == full or (late in full and user_ids == full - {late}):
                team = session.get(Team, team_id)
                assert team is not None
                teams[name] = team
    in_teams = set().union(*members.values()) if members else set()
    in_demo_teams = set().union(*(members[team.id] for team in teams.values()))
    if len(teams) != len(DEMO_TEAMS) or (late in in_teams and late not in in_demo_teams):
        return None
    return teams


def _content_blocker(session: Session, result: SeedResult) -> str | None:
    """Why the repos, questions and vivas can't be added, or None when they can."""
    assignment_id = result.assignment.id
    team_ids = select(Team.id).where(Team.assignment_id == assignment_id)
    if session.scalar(select(exists().where(Repository.team_id.in_(team_ids)))):
        return "a team already has a repository"
    if session.scalar(select(exists().where(Question.assignment_id == assignment_id))):
        return "there are already questions"
    if session.scalar(select(exists().where(VivaSession.assignment_id == assignment_id))):
        return "a viva was already opened"
    if _demo_teams(session, result) is None:
        return "the teams were changed"
    return None


def _has_demo_repos(session: Session, assignment: Assignment) -> bool:
    """True once step 2 ran, whatever was changed or deleted in the app since."""
    urls = [repo.url for repo in DEMO_TEAM_REPOS.values()]
    return bool(
        session.scalar(
            select(
                exists().where(
                    Repository.url.in_(urls),
                    Repository.team_id.in_(
                        select(Team.id).where(Team.assignment_id == assignment.id)
                    ),
                )
            )
        )
    )


def seed_demo_content(
    session: Session,
    settings: Settings,
    result: SeedResult,
    *,
    now: datetime | None = None,
) -> None:
    """Step 2: the repos, questions and vivas, once and all or nothing."""
    now = now or datetime.now(UTC)
    assignment = result.assignment
    if _has_demo_repos(session, assignment):
        return
    # Held until the commit, so nobody opens a viva or adds a team in between.
    session.refresh(assignment, with_for_update={"key_share": True})
    blocker = _content_blocker(session, result)
    if blocker is not None:
        result.notes.append(
            f"The demo repos, questions and vivas were not added, because {blocker} in "
            f"{assignment.title!r}. To get them, start from an empty database "
            "(this deletes everything in it): docker compose down -v, then "
            "docker compose up -d."
        )
        return
    teams = _demo_teams(session, result)
    assert teams is not None

    late = result.users[LATE_STUDENT.email]
    in_team = session.scalar(
        select(TeamMember.id).where(
            TeamMember.assignment_id == assignment.id, TeamMember.user_id == late.id
        )
    )
    if in_team is None:
        session.add(
            TeamMember(team_id=teams["Team 1"].id, assignment_id=assignment.id, user_id=late.id)
        )
        session.flush()
        result.created.append(f"{late.email} in {teams['Team 1'].name}")

    timeline = Timeline.before(now, assignment)
    students = {demo.email.partition("@")[0]: result.users[demo.email] for demo in DEMO_STUDENTS}
    authors = {
        demo.email.partition("@")[0]: Identity(demo.display_name, demo.email)
        for demo in DEMO_STUDENTS
    }
    for name, repo in DEMO_TEAM_REPOS.items():
        import_demo_repo(
            session,
            settings,
            repo=repo,
            team=teams[name],
            assignment=assignment,
            authors=authors,
            at=timeline.imported,
        )
        result.created.append(f"repo {repo.folder} for {teams[name].name}")
    add_starting_points(
        session,
        assignment,
        students,
        lecturer=result.users[DEMO_LECTURER.email],
        timeline=timeline,
    )
    result.created.append("questions for every student")
    result.created.append("a finished viva (student1) and an open one (student2)")
    session.commit()


def _seed_all(
    session: Session, settings: Settings, password: str, *, load_test: bool, large_course: bool
) -> SeedResult:
    result = seed_demo_data(session, password=password)
    seed_demo_content(session, settings, result)
    if load_test:
        lines = seed_load_test(
            session, settings, lecturer=result.users[DEMO_LECTURER.email], password=password
        )
        result.notes.extend(lines)
    if large_course:
        lines = seed_large_course(
            session, settings, lecturer=result.users[DEMO_LECTURER.email], password=password
        )
        result.notes.extend(lines)
    return result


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
    for note in result.notes:
        print(f"Note: {note}")
    print()
    print(f"Sign in at {frontend_url} with any of these accounts:")
    for demo in DEMO_USERS:
        print(f"  {demo.role:<9} {demo.email:<26} {demo.display_name}")
    if shared:
        print(f"Password for every demo account: {password}")
    else:
        print("Password for every demo account: the one you just typed.")
    print(f"Course: {result.course.code} {result.course.name}.")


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
        "--on-start",
        action="store_true",
        help="Used by the backend container on every start: outside a local setup, or "
        "when seeding fails, print a warning and exit 0 so the server still starts.",
    )
    parser.add_argument(
        "--load-test",
        action="store_true",
        help="Also add a separate course with 20 students and open vivas for the load "
        "test, or reset it. Only on a laptop or CI, with LLM_PROVIDER_OVERRIDE=fake.",
    )
    parser.add_argument(
        "--large-course",
        action="store_true",
        help="Also add a separate course with 200 students in 50 teams, to check the staff "
        "pages with a full course. Same limits as --load-test.",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    settings = get_settings()
    local = _is_local(settings.frontend_url)
    if (args.load_test or args.large_course) and not (
        local and settings.llm_provider_override == "fake"
    ):
        print(
            "Error: --load-test and --large-course only run on a laptop or CI (FRONTEND_URL "
            "on this machine) with LLM_PROVIDER_OVERRIDE=fake, so they can never reach real "
            "students or a real AI provider. Nothing was created.",
            file=sys.stderr,
        )
        return 1
    if args.ask_password:
        password = _ask_password()
        if password is None:
            return 1
    elif local:
        password = DEMO_PASSWORD
    elif args.on_start:
        print(
            f"Warning: FRONTEND_URL is {settings.frontend_url}, so this is not a local setup "
            "and the demo data was not created (the shared demo password is published in "
            "the repo). The server starts anyway. To create the demo data, run "
            "python -m vivacode.seed --ask-password.",
            file=sys.stderr,
        )
        return 0
    else:
        print(
            f"Error: FRONTEND_URL is {settings.frontend_url}, so this is not a local setup. "
            "The shared demo password is published in the repo; run again with "
            "--ask-password to choose another one.",
            file=sys.stderr,
        )
        return 1

    try:
        result = _run_seed(
            session, settings, password, load_test=args.load_test, large_course=args.large_course
        )
    except Exception:
        if not args.on_start:
            raise
        traceback.print_exc()
        print(
            "Warning: the demo data is not complete (see the error above). The server "
            "starts anyway; run python -m vivacode.seed to try again.",
            file=sys.stderr,
        )
        return 0

    shared = not args.ask_password
    _print_summary(result, password, shared=shared, frontend_url=settings.frontend_url)
    return 0


def _run_seed(
    session: Session | None,
    settings: Settings,
    password: str,
    *,
    load_test: bool,
    large_course: bool,
) -> SeedResult:
    if session is not None:
        return _seed_all(
            session, settings, password, load_test=load_test, large_course=large_course
        )
    configure_database(settings.database_url)
    db_session = get_session_factory()()
    try:
        return _seed_all(
            db_session, settings, password, load_test=load_test, large_course=large_course
        )
    except Exception:
        db_session.rollback()
        raise
    finally:
        db_session.close()


if __name__ == "__main__":
    raise SystemExit(main())
