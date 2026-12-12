import uuid
from collections import Counter
from decimal import Decimal

from fastapi.testclient import TestClient
from pytest import MonkeyPatch
from sqlalchemy import delete, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from tests.factories import (
    add_course_member,
    add_team_member,
    create_assignment,
    create_course,
    create_function_unit,
    create_git_alias,
    create_job,
    create_repository,
    create_repository_file,
    create_team,
    create_user,
    csrf_headers,
    sign_in,
)
from tests.fixtures.build_repos import BuiltRepo

from vivacode.analysis.blame import encode_line_emails
from vivacode.config import Settings
from vivacode.errors import AppError
from vivacode.jobs.worker import JobWorker
from vivacode.models import (
    AnalysisFlag,
    Assignment,
    Course,
    HotSpot,
    Job,
    Question,
    Repository,
    User,
)
from vivacode.services import questions as questions_service
from vivacode.services.questions import make_question_generation_job_handler
from vivacode.services.repositories import make_import_job_handler

SOURCE = "def process_order(order):\n    return order\n"


def test_generate_endpoint_starts_one_job_per_assignment(
    client: TestClient,
    db_session: Session,
) -> None:
    lecturer = create_user(
        db_session,
        role="lecturer",
        email=f"question-route-owner-{uuid.uuid4()}@example.edu",
    )
    course = create_course(db_session, owner=lecturer)
    assignment = create_assignment(db_session, course=course)
    sign_in(client, lecturer)
    path = f"/api/v1/assignments/{assignment.id}/questions/generate"

    first = client.post(path, headers=csrf_headers(client))
    second = client.post(path, headers=csrf_headers(client))

    assert first.status_code == second.status_code == 202
    assert first.json()["id"] == second.json()["id"]
    assert first.json()["type"] == "generate"
    assert first.json()["status"] == "queued"
    assert first.json()["steps"] == ["generating", "validating"]
    jobs = db_session.scalars(
        select(Job).where(Job.type == "generate", Job.target_id == assignment.id)
    ).all()
    assert len(jobs) == 1


def _add_analysed_student_repo(
    db_session: Session,
) -> tuple[User, Assignment, Repository]:
    lecturer = create_user(db_session, role="lecturer", password=None)
    course = create_course(db_session, owner=lecturer)
    assignment = create_assignment(db_session, course=course)
    student, repository = _add_analysed_student_to_assignment(
        db_session,
        course=course,
        assignment=assignment,
    )
    return student, assignment, repository


def _add_analysed_student_to_assignment(
    db_session: Session,
    *,
    course: Course,
    assignment: Assignment,
) -> tuple[User, Repository]:
    student = create_user(db_session, role="student", password=None)
    add_course_member(db_session, course=course, user=student, role="student")
    team = create_team(db_session, assignment=assignment)
    add_team_member(db_session, team=team, user=student)
    repository = create_repository(db_session, team=team, status="analysed")
    create_git_alias(db_session, team=team, user=student, git_email=student.email)
    create_repository_file(
        db_session,
        repository=repository,
        file_path="src/orders.py",
        language="python",
        line_count=2,
        content=SOURCE,
        line_emails=encode_line_emails([student.email, student.email]),
    )
    unit = create_function_unit(
        db_session,
        repository=repository,
        file_path="src/orders.py",
        language="python",
        name="process_order",
        start_line=1,
        end_line=2,
    )
    db_session.add(
        HotSpot(
            function_id=unit.id,
            user_id=student.id,
            score=Decimal("0.900"),
            rank=1,
            signals={"ownership": 1.0},
        )
    )
    db_session.commit()
    return student, repository


def test_generation_job_persists_a_grounded_twelve_question_pool(
    db_session: Session,
    test_settings: Settings,
) -> None:
    _student, assignment, _repository = _add_analysed_student_repo(db_session)
    course = db_session.get(Course, assignment.course_id)
    assert course is not None
    job = create_job(
        db_session,
        course=course,
        job_type="generate",
        target_id=assignment.id,
    )
    factory = sessionmaker(
        bind=db_session.connection(),
        autoflush=False,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    worker = JobWorker(
        session_factory=factory,
        handlers={"generate": make_question_generation_job_handler(test_settings)},
    )

    assert worker.run_once()

    db_session.refresh(job)
    assert job.status == "done"
    questions = list(
        db_session.scalars(select(Question).where(Question.assignment_id == assignment.id)).all()
    )
    assert len(questions) == 12
    assert all(question.status == "pool" for question in questions)
    assert all(question.prompt_version == "question_generation.v1" for question in questions)
    assert all(len(question.validation_log) == 5 for question in questions)
    assert Counter(question.type for question in questions) == {
        "explain": 3,
        "why": 4,
        "what_if": 3,
        "trace": 2,
    }
    assert Counter(question.difficulty for question in questions) == {
        "easy": 4,
        "medium": 4,
        "hard": 4,
    }


def test_generation_job_continues_when_one_student_fails(
    db_session: Session,
    test_settings: Settings,
    monkeypatch: MonkeyPatch,
) -> None:
    first_student, assignment, first_repo = _add_analysed_student_repo(db_session)
    course = db_session.get(Course, assignment.course_id)
    assert course is not None
    second_student, second_repo = _add_analysed_student_to_assignment(
        db_session,
        course=course,
        assignment=assignment,
    )
    ordered_students = sorted(
        [(first_student, first_repo), (second_student, second_repo)],
        key=lambda item: item[0].id,
    )
    failing_student, failing_repo = ordered_students[0]
    passing_student, _ = ordered_students[1]

    original_generate = questions_service.generate_question_pool
    attempts = 0

    def fail_first_student(router, prompt, context, hotspots, *, course_id):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise AppError("ai_unavailable", "AI services are temporarily unavailable.")
        return original_generate(router, prompt, context, hotspots, course_id=course_id)

    monkeypatch.setattr(questions_service, "generate_question_pool", fail_first_student)

    job = create_job(
        db_session,
        course=course,
        job_type="generate",
        target_id=assignment.id,
    )
    factory = sessionmaker(
        bind=db_session.connection(),
        autoflush=False,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    worker = JobWorker(
        session_factory=factory,
        handlers={"generate": make_question_generation_job_handler(test_settings)},
    )

    assert worker.run_once()

    db_session.refresh(job)
    assert job.status == "done"
    assert f"Question generation failed for student {failing_student.id}" in job.log

    questions = list(
        db_session.scalars(select(Question).where(Question.assignment_id == assignment.id)).all()
    )
    assert len(questions) == 12
    assert all(question.user_id == passing_student.id for question in questions)
    assert all(question.status == "pool" for question in questions)

    flag = db_session.scalar(
        select(AnalysisFlag).where(
            AnalysisFlag.repository_id == failing_repo.id,
            AnalysisFlag.user_id == failing_student.id,
            AnalysisFlag.type == "low_contribution",
        )
    )
    assert flag is not None
    assert "0 valid questions" in flag.detail


def test_generation_job_fails_when_all_students_fail(
    db_session: Session,
    test_settings: Settings,
    monkeypatch: MonkeyPatch,
) -> None:
    student, assignment, repository = _add_analysed_student_repo(db_session)
    course = db_session.get(Course, assignment.course_id)
    assert course is not None

    def fail_always(*args, **kwargs):
        raise AppError("ai_unavailable", "AI services are temporarily unavailable.")

    monkeypatch.setattr(questions_service, "generate_question_pool", fail_always)

    job = create_job(
        db_session,
        course=course,
        job_type="generate",
        target_id=assignment.id,
    )
    factory = sessionmaker(
        bind=db_session.connection(),
        autoflush=False,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    worker = JobWorker(
        session_factory=factory,
        handlers={"generate": make_question_generation_job_handler(test_settings)},
    )

    assert worker.run_once()

    db_session.refresh(job)
    assert job.status == "failed"
    assert job.error == "No valid questions could be generated for this assignment."
    flag = db_session.scalar(
        select(AnalysisFlag).where(
            AnalysisFlag.repository_id == repository.id,
            AnalysisFlag.user_id == student.id,
            AnalysisFlag.type == "low_contribution",
        )
    )
    assert flag is not None
    assert "0 valid questions" in flag.detail


def test_fixture_repository_generates_question_pool_after_import(
    db_engine: Engine,
    fixture_repos: dict[str, BuiltRepo],
    test_settings: Settings,
) -> None:
    fixture = fixture_repos["single_author"]
    factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    user_ids: list[uuid.UUID] = []
    course_id: uuid.UUID | None = None
    assignment_id: uuid.UUID | None = None
    try:
        with factory() as session:
            lecturer = create_user(
                session,
                role="lecturer",
                email=f"question-owner-{uuid.uuid4()}@example.edu",
            )
            user_ids.append(lecturer.id)
            course = create_course(session, owner=lecturer)
            assignment = create_assignment(session, course=course)
            team = create_team(session, assignment=assignment, name="Question Fixture")
            student = create_user(
                session,
                role="student",
                display_name="An Nguyen",
                email="an.nguyen@example.test",
            )
            user_ids.append(student.id)
            add_course_member(session, course=course, user=student, role="student")
            add_team_member(session, team=team, user=student)
            repository = create_repository(session, team=team, status="pending")
            import_job = create_job(
                session,
                course=course,
                job_type="import",
                target_id=repository.id,
            )
            import_job_id = import_job.id
            course_id = course.id
            assignment_id = assignment.id

        import_worker = JobWorker(
            session_factory=factory,
            handlers={
                "import": make_import_job_handler(
                    test_settings,
                    _clone_source_resolver=lambda _repo: fixture.path,
                )
            },
        )
        assert import_worker.run_once()
        with factory() as session:
            import_job = session.get(Job, import_job_id)
            assert import_job is not None
            assert import_job.status == "done"
            course = session.get(Course, course_id)
            assert course is not None
            generation_job = create_job(
                session,
                course=course,
                job_type="generate",
                target_id=assignment_id,
            )
            generation_job_id = generation_job.id

        generation_worker = JobWorker(
            session_factory=factory,
            handlers={"generate": make_question_generation_job_handler(test_settings)},
        )
        assert generation_worker.run_once()
        with factory() as session:
            generation_job = session.get(Job, generation_job_id)
            assert generation_job is not None
            questions = list(
                session.scalars(
                    select(Question).where(Question.assignment_id == assignment_id)
                ).all()
            )
            assert generation_job.status == "done"
            assert len(questions) == 12
            assert all(question.status == "pool" for question in questions)
            assert len({question.file_path for question in questions}) >= 1
            assert Counter(question.type for question in questions) == {
                "explain": 3,
                "why": 4,
                "what_if": 3,
                "trace": 2,
            }
            assert Counter(question.difficulty for question in questions) == {
                "easy": 4,
                "medium": 4,
                "hard": 4,
            }
    finally:
        if course_id is not None:
            with factory() as cleanup:
                cleanup.execute(delete(Job).where(Job.course_id == course_id))
                cleanup.execute(delete(Course).where(Course.id == course_id))
                if user_ids:
                    cleanup.execute(delete(User).where(User.id.in_(user_ids)))
                cleanup.commit()
