import uuid
from collections import Counter
from datetime import datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pytest import MonkeyPatch
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from tests.factories import (
    add_course_member,
    add_team_member,
    cleanup_committed_records,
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
    setup_committed_repo,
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
    FunctionUnit,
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
    assert flag is None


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
    assert flag is None


@pytest.mark.parametrize(
    "fixture_name,students,low_contribution_emails",
    [
        ("single_author", [("An Nguyen", "an.nguyen@example.test")], set()),
        (
            "even_split",
            [("Binh Tran", "binh.tran@example.test"), ("Chi Le", "chi.le@example.test")],
            set(),
        ),
        (
            "moved_code",
            [("Dung Pham", "dung.pham@example.test"), ("Em Vo", "em.vo@example.test")],
            set(),
        ),
        (
            "squashed_merge",
            [
                ("Giang Ho", "giang.ho@example.test"),
                ("Hoa Dang", "hoa.dang@example.test"),
                ("Khanh Bui", "khanh.bui@example.test"),
            ],
            {"khanh.bui@example.test"},
        ),
        (
            "late_large_commit",
            [("Lan Phan", "lan.phan@example.test"), ("Minh Do", "minh.do@example.test")],
            set(),
        ),
    ],
)
def test_fixture_repositories_generate_question_pools_from_the_picker(
    db_engine: Engine,
    fixture_repos: dict[str, BuiltRepo],
    test_settings: Settings,
    fixture_name: str,
    students: list[tuple[str, str]],
    low_contribution_emails: set[str],
) -> None:
    """The generation job builds each pool from the HotSpot rows the real picker
    wrote during import, not from a fixture's expected.yaml (M6)."""
    fixture = fixture_repos[fixture_name]
    commit_kind = fixture.expected.get("commit_ref", "hash")
    commit_ref = (
        None
        if commit_kind == "before_deadline"
        else fixture.commits[fixture.expected["assessed_commit"]]
    )
    deadline = (
        datetime.fromisoformat(fixture.expected["deadline"])
        if "deadline" in fixture.expected
        else None
    )
    session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)

    with cleanup_committed_records(db_engine) as tracker:
        setup = setup_committed_repo(
            db_engine,
            tracker,
            students=students,
            commit_ref_kind=commit_kind,
            commit_ref=commit_ref,
            deadline=deadline,
        )
        import_worker = JobWorker(
            session_factory=session_factory,
            handlers={
                "import": make_import_job_handler(
                    test_settings, _clone_source_resolver=lambda _repo: fixture.path
                )
            },
        )
        assert import_worker.run_once()

        with session_factory() as session:
            import_job = session.get(Job, setup.import_job_id)
            assert import_job is not None
            assert import_job.status == "done"
            repo = session.get(Repository, setup.repo_id)
            assert repo is not None
            assert repo.status == "analysed"

            course = session.get(Course, setup.course_id)
            assert course is not None
            generation_job = create_job(
                session, course=course, job_type="generate", target_id=setup.assignment_id
            )
            generation_job_id = generation_job.id

        generation_worker = JobWorker(
            session_factory=session_factory,
            handlers={"generate": make_question_generation_job_handler(test_settings)},
        )
        assert generation_worker.run_once()

        with session_factory() as session:
            generation_job = session.get(Job, generation_job_id)
            assert generation_job is not None
            assert generation_job.status == "done"

            for email, student_id in setup.student_ids.items():
                student_hotspots = list(
                    session.execute(
                        select(HotSpot, FunctionUnit)
                        .join(FunctionUnit, FunctionUnit.id == HotSpot.function_id)
                        .where(
                            FunctionUnit.repository_id == setup.repo_id,
                            HotSpot.user_id == student_id,
                        )
                    ).all()
                )
                questions = list(
                    session.scalars(
                        select(Question).where(
                            Question.assignment_id == setup.assignment_id,
                            Question.user_id == student_id,
                            Question.status == "pool",
                        )
                    ).all()
                )
                if email in low_contribution_emails:
                    assert len(student_hotspots) == 0
                    assert len(questions) == 0
                    for source in ("analysis", "question_generation"):
                        flag = session.scalar(
                            select(AnalysisFlag).where(
                                AnalysisFlag.repository_id == setup.repo_id,
                                AnalysisFlag.user_id == student_id,
                                AnalysisFlag.type == "low_contribution",
                                AnalysisFlag.source == source,
                            )
                        )
                        assert flag is not None
                else:
                    assert len(student_hotspots) > 0
                    picked_hotspot_ids = {hs.id for hs, _ in student_hotspots}
                    picked_files = {unit.file_path for _, unit in student_hotspots}

                    assert len(questions) == 12
                    assert all(q.attempts_used == 0 for q in questions)
                    assert {q.hotspot_id for q in questions} == picked_hotspot_ids
                    if len(picked_files) >= 2:
                        assert len({q.file_path for q in questions}) >= 2
                    assert Counter(q.type for q in questions) == {
                        "explain": 3,
                        "why": 4,
                        "what_if": 3,
                        "trace": 2,
                    }
                    assert Counter(q.difficulty for q in questions) == {
                        "easy": 4,
                        "medium": 4,
                        "hard": 4,
                    }

                    if fixture_name == "even_split" and email == "binh.tran@example.test":
                        shared_hotspots = [
                            (hs, unit)
                            for hs, unit in student_hotspots
                            if isinstance(hs.signals, dict) and hs.signals.get("shared")
                        ]
                        assert len(shared_hotspots) == 1
                        shared_hs, shared_unit = shared_hotspots[0]
                        assert shared_unit.name == "total"
                        assert any(q.hotspot_id == shared_hs.id for q in questions)
                        picker_flag = session.scalar(
                            select(AnalysisFlag).where(
                                AnalysisFlag.repository_id == setup.repo_id,
                                AnalysisFlag.user_id == student_id,
                                AnalysisFlag.type == "low_contribution",
                                AnalysisFlag.source == "analysis",
                            )
                        )
                        assert picker_flag is None


def test_generation_job_accepts_four_shared_hotspots_without_low_contribution_flag(
    db_session: Session,
    test_settings: Settings,
) -> None:
    """Four shared-fallback hot spots (>=30% each) have no low_contribution flag
    from M5, yet M7 still validates their questions at the 30% threshold."""
    lecturer = create_user(db_session, role="lecturer", password=None)
    course = create_course(db_session, owner=lecturer)
    assignment = create_assignment(db_session, course=course)
    student = create_user(db_session, role="student", password=None)
    teammate = create_user(db_session, role="student", password=None)
    add_course_member(db_session, course=course, user=student, role="student")
    add_course_member(db_session, course=course, user=teammate, role="student")
    team = create_team(db_session, assignment=assignment)
    add_team_member(db_session, team=team, user=student)
    add_team_member(db_session, team=team, user=teammate)
    repository = create_repository(db_session, team=team, status="analysed")
    create_git_alias(db_session, team=team, user=student, git_email=student.email)
    create_git_alias(db_session, team=team, user=teammate, git_email=teammate.email)

    shared_source = (
        "def shared_fn(value):\n"
        "    total = value + 1\n"
        "    if total > 10:\n"
        "        return total * 2\n"
        "    return total\n"
    )
    # 2 of 5 lines (40%) belong to `student`: valid under M5's 30% shared fallback,
    # below the normal 60% ownership threshold.
    line_emails = encode_line_emails(
        [student.email, student.email, teammate.email, teammate.email, teammate.email]
    )
    hotspot_ids: set[uuid.UUID] = set()
    for index in range(1, 5):
        file_path = f"src/shared_{index}.py"
        create_repository_file(
            db_session,
            repository=repository,
            file_path=file_path,
            language="python",
            line_count=5,
            content=shared_source,
            line_emails=line_emails,
        )
        unit = create_function_unit(
            db_session,
            repository=repository,
            file_path=file_path,
            language="python",
            name=f"shared_fn_{index}",
            start_line=1,
            end_line=5,
        )
        hotspot = HotSpot(
            function_id=unit.id,
            user_id=student.id,
            score=Decimal("0.600"),
            rank=index,
            signals={"shared": True, "ownership": 0.4},
        )
        db_session.add(hotspot)
        db_session.flush()
        hotspot_ids.add(hotspot.id)
    db_session.commit()

    job = create_job(db_session, course=course, job_type="generate", target_id=assignment.id)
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
        db_session.scalars(
            select(Question).where(
                Question.assignment_id == assignment.id,
                Question.user_id == student.id,
                Question.status == "pool",
            )
        ).all()
    )
    assert len(questions) == 12
    assert all(q.attempts_used == 0 for q in questions)
    assert {q.hotspot_id for q in questions} == hotspot_ids
