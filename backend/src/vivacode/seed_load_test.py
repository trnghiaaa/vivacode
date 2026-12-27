"""`python -m vivacode.seed --load-test`: 20 students with open vivas (engineering guide 7.3).

They get a course of their own, so the demo course, its lists and its students' home
pages stay as they are. Each team of two has a copy of the study-planner repo written
by its own two members, with the questions of demo students 3 and 4.

Running it again starts the load test over: the load-test students' vivas and their
audio are deleted and opened again. Nothing outside this course is touched.
"""

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from vivacode.config import Settings
from vivacode.models import (
    Assignment,
    Course,
    CourseMember,
    Question,
    Team,
    TeamMember,
    Turn,
    User,
    VivaSession,
)
from vivacode.repo_builder import Identity
from vivacode.seed_content import (
    Timeline,
    add_generation_job,
    add_questions,
    approve_questions,
    open_viva,
)
from vivacode.seed_repos import STUDY_PLANNER, import_demo_repo
from vivacode.services.passwords import hash_password
from vivacode.storage import AudioStorage, build_audio_storage

LOAD_TEST_STUDENTS = 20
LOAD_TEST_COURSE_CODE = "LOAD101"
LOAD_TEST_COURSE_NAME = "Load test"
LOAD_TEST_WINDOW = timedelta(days=21)
# The demo students whose code and questions each team's two members copy.
_WRITTEN_FOR = ("student3", "student4")


def load_test_email(number: int) -> str:
    return f"loadtest{number:02d}@vivacode.test"


def _ensure_students(session: Session, password: str, now: datetime) -> list[User]:
    password_hash = hash_password(password)
    students = []
    for number in range(1, LOAD_TEST_STUDENTS + 1):
        email = load_test_email(number)
        user = session.scalar(select(User).where(User.email == email))
        if user is None:
            # One word, so taking the names out of the code sent to an AI removes nothing.
            user = User(
                email=email,
                role="student",
                display_name=f"Loadtest{number:02d}",
                email_verified_at=now,
            )
            session.add(user)
        user.password_hash = password_hash
        user.failed_logins = 0
        user.locked_until = None
        students.append(user)
    session.flush()
    return students


def _create_course(
    session: Session, settings: Settings, lecturer: User, students: list[User], now: datetime
) -> Assignment:
    course = Course(
        name=LOAD_TEST_COURSE_NAME,
        code=LOAD_TEST_COURSE_CODE,
        term="Demo term",
        data_mode="demo",
        owner_id=lecturer.id,
    )
    session.add(course)
    session.flush()
    session.add(CourseMember(course_id=course.id, user_id=lecturer.id, role="lecturer"))
    for number, student in enumerate(students, start=1):
        session.add(
            CourseMember(
                course_id=course.id,
                user_id=student.id,
                role="student",
                student_number=f"LOAD{number:04d}",
            )
        )
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    assignment = Assignment(
        course_id=course.id,
        title="Load test",
        deadline=today - timedelta(days=1),
        viva_opens_at=today - timedelta(days=1),
        viva_closes_at=today + LOAD_TEST_WINDOW,
    )
    session.add(assignment)
    session.flush()

    timeline = Timeline.before(now, assignment)
    total = 0
    for index in range(0, len(students), 2):
        pair = students[index : index + 2]
        team = Team(assignment_id=assignment.id, name=f"Load team {index // 2 + 1:02d}")
        session.add(team)
        session.flush()
        for student in pair:
            session.add(
                TeamMember(team_id=team.id, assignment_id=assignment.id, user_id=student.id)
            )
        session.flush()
        import_demo_repo(
            session,
            settings,
            repo=STUDY_PLANNER,
            team=team,
            assignment=assignment,
            authors={
                name: Identity(student.display_name, student.email)
                for name, student in zip(_WRITTEN_FOR, pair, strict=True)
            },
            at=timeline.imported,
        )
        for name, student in zip(_WRITTEN_FOR, pair, strict=True):
            questions = add_questions(
                session, assignment, student, written_for=name, at=timeline.generated
            )
            approve_questions(
                session, assignment, student, questions, lecturer=lecturer, at=timeline.approved
            )
            total += len(questions)
    add_generation_job(session, assignment, at=timeline.generated, questions=total)
    return assignment


def _find_assignment(session: Session, students: list[User]) -> Assignment | None:
    """The load-test assignment, found by its questions: names and codes can be edited,
    and one whose data was deleted on Course settings can't be used again."""
    return session.scalar(
        select(Assignment)
        .join(Question, Question.assignment_id == Assignment.id)
        .where(Question.user_id.in_([student.id for student in students]))
        .order_by(Assignment.created_at)
        .limit(1)
    )


def seed_load_test(
    session: Session,
    settings: Settings,
    *,
    lecturer: User,
    password: str,
    now: datetime | None = None,
    storage: AudioStorage | None = None,
) -> list[str]:
    """Create or reset the load-test course; returns lines to print. The caller checks
    that this is a local setup with the fake AI provider."""
    now = now or datetime.now(UTC)
    students = _ensure_students(session, password, now)
    student_ids = [student.id for student in students]
    assignment = _find_assignment(session, students)
    created = assignment is None
    if assignment is None:
        assignment = _create_course(session, settings, lecturer, students, now)
    if assignment.viva_closes_at <= now:
        assignment.viva_closes_at = now + LOAD_TEST_WINDOW

    theirs = (VivaSession.assignment_id == assignment.id) & VivaSession.user_id.in_(student_ids)
    session.execute(select(VivaSession.id).where(theirs).with_for_update())
    audio_keys = [
        key
        for key in session.scalars(
            select(Turn.audio_key)
            .join(VivaSession, VivaSession.id == Turn.session_id)
            .where(theirs, Turn.audio_key.is_not(None))
        )
        if key is not None
    ]
    session.execute(delete(VivaSession).where(theirs))
    session.execute(
        update(Question)
        .where(Question.assignment_id == assignment.id, Question.user_id.in_(student_ids))
        .values(first_shown_at=None)
    )
    assignment.settings_locked_at = None
    opened_at = now - timedelta(hours=1)
    for student in students:
        open_viva(session, assignment, student, lecturer=lecturer, at=opened_at)
    if audio_keys:
        # Before the commit, like the privacy deletes: a failure here changes no rows.
        (storage or build_audio_storage(settings)).delete(audio_keys)
    session.commit()

    done = "Added" if created else "Reset"
    return [
        f"{done} the load test: course {LOAD_TEST_COURSE_CODE}, {len(students)} open vivas, "
        f"accounts {load_test_email(1)} to {load_test_email(LOAD_TEST_STUDENTS)}, "
        "with the same password as the demo accounts."
    ]
