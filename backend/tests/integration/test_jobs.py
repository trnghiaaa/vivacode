import logging
import threading
import time
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from tests.factories import (
    add_course_member,
    add_team_member,
    create_assignment,
    create_course,
    create_job,
    create_repository,
    create_team,
    create_user,
    create_viva_session,
    csrf_headers,
    sign_in,
)

from vivacode.errors import AppError
from vivacode.jobs.handlers import (
    GENERIC_JOB_ERROR,
    MAX_UNEXPECTED_ERROR_DETAIL_CHARS,
    RESTART_RECOVERY_ERROR,
    JobContext,
    JobFailure,
)
from vivacode.jobs.worker import JobWorker
from vivacode.models import Course, Job, Repository, User
from vivacode.services import jobs as job_service


class _CommitTracker:
    """Create committed fixtures while tracking every ID immediately for teardown."""

    def __init__(self) -> None:
        self.job_ids: list[uuid.UUID] = []
        self.course_ids: list[uuid.UUID] = []
        self.user_ids: list[uuid.UUID] = []

    def user(self, session: Session, *, role: str = "lecturer") -> User:
        row = create_user(session, role=role)
        self.user_ids.append(row.id)
        return row

    def course(self, session: Session, *, owner: User | None = None) -> Course:
        row = create_course(session, owner=owner)
        self.course_ids.append(row.id)
        if row.owner_id not in self.user_ids:
            self.user_ids.append(row.owner_id)
        return row

    def job(
        self,
        session: Session,
        *,
        course: Course,
        job_type: str = "import",
        target_id: uuid.UUID | None = None,
        status: str = "queued",
        progress: int = 0,
        current_step: str | None = None,
        log: str = "",
        error: str | None = None,
        attempts: int = 0,
    ) -> Job:
        row = create_job(
            session,
            course=course,
            job_type=job_type,
            target_id=target_id,
            status=status,
            progress=progress,
            current_step=current_step,
            log=log,
            error=error,
            attempts=attempts,
        )
        self.job_ids.append(row.id)
        return row


@contextmanager
def _cleanup_committed_records(engine: Engine) -> Generator[_CommitTracker, None, None]:
    """Delete committed test rows (jobs -> courses -> users) after tests using real commits."""
    tracker = _CommitTracker()
    try:
        yield tracker
    finally:
        with sessionmaker(bind=engine, expire_on_commit=False)() as cleanup:
            if tracker.job_ids:
                cleanup.execute(delete(Job).where(Job.id.in_(tracker.job_ids)))
            if tracker.course_ids:
                cleanup.execute(delete(Job).where(Job.course_id.in_(tracker.course_ids)))
                cleanup.execute(delete(Course).where(Course.id.in_(tracker.course_ids)))
            if tracker.user_ids:
                cleanup.execute(delete(User).where(User.id.in_(tracker.user_ids)))
            cleanup.commit()


# Database constraints and enqueue_job ------------------------------------------------------


def test_job_table_enforces_check_constraints(db_session: Session) -> None:
    course = create_course(db_session)

    invalid_jobs = [
        Job(type="invalid", target_id=uuid.uuid4(), course_id=course.id),
        Job(type="import", target_id=uuid.uuid4(), course_id=course.id, status="invalid"),
        Job(type="import", target_id=uuid.uuid4(), course_id=course.id, progress=-1),
        Job(type="import", target_id=uuid.uuid4(), course_id=course.id, progress=101),
        Job(type="import", target_id=uuid.uuid4(), course_id=course.id, attempts=-1),
    ]
    for bad in invalid_jobs:
        with db_session.begin_nested():
            db_session.add(bad)
            with pytest.raises(IntegrityError):
                db_session.flush()


def test_job_course_delete_cascades(db_session: Session) -> None:
    course = create_course(db_session)
    job = create_job(db_session, course=course)
    job_id = job.id

    db_session.delete(course)
    db_session.commit()
    db_session.expire_all()

    assert db_session.get(Job, job_id) is None


def test_enqueue_job_does_not_commit_until_caller_commits(db_session: Session) -> None:
    course = create_course(db_session)
    target_id = uuid.uuid4()

    with db_session.begin_nested():
        job = job_service.enqueue_job(
            db_session,
            job_type="import",
            target_id=target_id,
            course_id=course.id,
        )
        job_id = job.id
        db_session.rollback()

    assert db_session.get(Job, job_id) is None

    persisted = job_service.enqueue_job(
        db_session,
        job_type="generate",
        target_id=target_id,
        course_id=course.id,
    )
    db_session.commit()
    assert db_session.get(Job, persisted.id) is not None


# GET /jobs/{id} ---------------------------------------------------------------------------


def test_get_job_returns_public_shape_for_lecturer_and_tutor_without_log(
    client: TestClient,
    db_session: Session,
) -> None:
    owner = create_user(db_session, role="lecturer")
    tutor = create_user(db_session, role="tutor")
    course = create_course(db_session, owner=owner)
    add_course_member(db_session, course=course, user=tutor, role="tutor")
    job = create_job(
        db_session,
        course=course,
        job_type="import",
        status="running",
        progress=40,
        current_step="mapping",
        log="secret internal log line",
    )

    for staff in (owner, tutor):
        sign_in(client, staff)
        resp = client.get(f"/api/v1/jobs/{job.id}")
        assert resp.status_code == 200
        body = resp.json()
        assert body == {
            "id": str(job.id),
            "type": "import",
            "target_id": str(job.target_id),
            "status": "running",
            "progress": 40,
            "current_step": "mapping",
            "steps": ["cloning", "mapping", "picking_hot_spots"],
            "error": None,
            "retries_left": 3,
        }
        assert "log" not in body


def test_get_job_returns_not_found_for_student_outsider_missing_or_null_course(
    client: TestClient,
    db_session: Session,
) -> None:
    course = create_course(db_session)
    student = create_user(db_session, role="student")
    add_course_member(db_session, course=course, user=student, role="student")
    other_lecturer = create_user(db_session, role="lecturer")
    create_course(db_session, owner=other_lecturer)
    job = create_job(db_session, course=course)

    orphan_job = Job(type="import", target_id=uuid.uuid4(), course_id=None)
    db_session.add(orphan_job)
    db_session.commit()

    sign_in(client, student)
    assert client.get(f"/api/v1/jobs/{job.id}").status_code == 404

    sign_in(client, other_lecturer)
    for target in (job.id, uuid.uuid4(), orphan_job.id):
        resp = client.get(f"/api/v1/jobs/{target}")
        assert resp.status_code == 404
        assert resp.json()["error"]["code"] == "not_found"


# POST /jobs/{id}/retry --------------------------------------------------------------------


def test_retry_job_creates_new_queued_job_up_to_three_times_then_conflicts(
    client: TestClient,
    db_session: Session,
) -> None:
    owner = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=owner)
    assignment = create_assignment(db_session, course=course)
    team = create_team(db_session, assignment=assignment)
    repo = create_repository(db_session, team=team, status="failed", error="Clone failed.")
    target_id = repo.id
    current_job = create_job(
        db_session,
        course=course,
        job_type="import",
        target_id=target_id,
        status="failed",
        progress=35,
        current_step="mapping",
        error="Clone failed.",
        attempts=0,
    )
    sign_in(client, owner)

    seen_ids = [current_job.id]
    for expected_attempt in (1, 2, 3):
        resp = client.post(
            f"/api/v1/jobs/{current_job.id}/retry",
            headers=csrf_headers(client),
        )
        assert resp.status_code == 202
        body = resp.json()
        new_id = uuid.UUID(body["id"])
        assert new_id not in seen_ids
        seen_ids.append(new_id)
        assert body == {
            "id": str(new_id),
            "type": "import",
            "target_id": str(target_id),
            "status": "queued",
            "progress": 0,
            "current_step": None,
            "steps": ["cloning", "mapping", "picking_hot_spots"],
            "error": None,
            "retries_left": 3 - expected_attempt,
        }
        new_row = db_session.get(Job, new_id)
        assert new_row is not None
        assert new_row.attempts == expected_attempt
        db_session.refresh(repo)
        assert repo.status == "pending"
        assert repo.error is None
        # Simulate this attempt failing so the next retry can run.
        new_row.status = "failed"
        repo.status = "failed"
        repo.error = "Clone failed."
        db_session.commit()
        current_job = new_row

    last = client.get(f"/api/v1/jobs/{current_job.id}").json()
    assert (last["status"], last["retries_left"]) == ("failed", 0)
    fourth = client.post(
        f"/api/v1/jobs/{current_job.id}/retry",
        headers=csrf_headers(client),
    )
    assert fourth.status_code == 409
    assert fourth.json()["error"]["code"] == "conflict"


def test_retry_import_job_guards_missing_repo_and_started_viva(
    client: TestClient,
    db_session: Session,
) -> None:
    owner = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=owner)
    assignment = create_assignment(db_session, course=course)
    team = create_team(db_session, assignment=assignment)
    student = create_user(db_session, role="student")
    add_course_member(db_session, course=course, user=student, role="student")
    add_team_member(db_session, team=team, user=student)
    sign_in(client, owner)

    orphan_import = create_job(
        db_session,
        course=course,
        job_type="import",
        target_id=uuid.uuid4(),
        status="failed",
    )
    missing_resp = client.post(
        f"/api/v1/jobs/{orphan_import.id}/retry",
        headers=csrf_headers(client),
    )
    assert missing_resp.status_code == 404

    repo = create_repository(db_session, team=team, status="failed", error="Temporary outage.")
    failed_import = create_job(
        db_session,
        course=course,
        job_type="import",
        target_id=repo.id,
        status="failed",
        error="Temporary outage.",
    )
    # Never-started expired session does not block retry.
    viva = create_viva_session(
        db_session,
        assignment=assignment,
        user=student,
        state="expired",
        started_at=None,
    )
    ok_retry = client.post(
        f"/api/v1/jobs/{failed_import.id}/retry",
        headers=csrf_headers(client),
    )
    assert ok_retry.status_code == 202
    db_session.refresh(repo)
    assert repo.status == "pending"
    assert repo.error is None

    second_failed = db_session.get(Job, uuid.UUID(ok_retry.json()["id"]))
    assert second_failed is not None
    second_failed.status = "failed"
    repo.status = "failed"
    repo.error = "Failed again."
    viva.state = "question_shown"
    viva.started_at = datetime.now(UTC)
    db_session.commit()

    blocked_retry = client.post(
        f"/api/v1/jobs/{second_failed.id}/retry",
        headers=csrf_headers(client),
    )
    assert blocked_retry.status_code == 409
    assert blocked_retry.json()["error"]["code"] == "conflict"
    db_session.refresh(repo)
    assert repo.status == "failed"


def test_retry_job_non_failed_or_superseded_returns_conflict(
    client: TestClient,
    db_session: Session,
) -> None:
    owner = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=owner)
    sign_in(client, owner)

    for status in ("queued", "running", "done"):
        job = create_job(db_session, course=course, status=status)
        resp = client.post(f"/api/v1/jobs/{job.id}/retry", headers=csrf_headers(client))
        assert resp.status_code == 409
        assert resp.json()["error"]["code"] == "conflict"

    target_id = uuid.uuid4()
    older_failed = create_job(
        db_session,
        course=course,
        job_type="generate",
        target_id=target_id,
        status="failed",
        attempts=0,
    )
    create_job(
        db_session,
        course=course,
        job_type="generate",
        target_id=target_id,
        status="queued",
        attempts=1,
    )
    superseded = client.post(
        f"/api/v1/jobs/{older_failed.id}/retry",
        headers=csrf_headers(client),
    )
    assert superseded.status_code == 409
    assert superseded.json()["error"]["code"] == "conflict"


def test_retry_job_refuses_when_higher_attempts_exists_with_earlier_or_equal_timestamp(
    client: TestClient,
    db_session: Session,
) -> None:
    owner = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=owner)
    sign_in(client, owner)
    base_time = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)

    for offset in (timedelta(0), timedelta(minutes=-5)):
        target_id = uuid.uuid4()
        older_failed = create_job(
            db_session,
            course=course,
            job_type="generate",
            target_id=target_id,
            status="failed",
            attempts=0,
        )
        higher_attempt = create_job(
            db_session,
            course=course,
            job_type="generate",
            target_id=target_id,
            status="done",
            attempts=1,
        )
        older_failed.created_at = base_time
        higher_attempt.created_at = base_time + offset
        db_session.commit()

        resp = client.post(
            f"/api/v1/jobs/{older_failed.id}/retry",
            headers=csrf_headers(client),
        )
        assert resp.status_code == 409
        assert resp.json()["error"]["code"] == "conflict"


def test_retry_job_enforces_roles_per_type_and_cross_course_isolation(
    client: TestClient,
    db_session: Session,
) -> None:
    owner = create_user(db_session, role="lecturer")
    tutor = create_user(db_session, role="tutor")
    student = create_user(db_session, role="student")
    course = create_course(db_session, owner=owner)
    add_course_member(db_session, course=course, user=tutor, role="tutor")
    add_course_member(db_session, course=course, user=student, role="student")

    other_lecturer = create_user(db_session, role="lecturer")
    other_tutor = create_user(db_session, role="tutor")
    other_course = create_course(db_session, owner=other_lecturer)
    add_course_member(db_session, course=other_course, user=other_tutor, role="tutor")

    # Import jobs: lecturer only; tutor and student get 404.
    import_job = create_job(db_session, course=course, job_type="import", status="failed")
    sign_in(client, tutor)
    assert (
        client.post(
            f"/api/v1/jobs/{import_job.id}/retry",
            headers=csrf_headers(client),
        ).status_code
        == 404
    )
    sign_in(client, student)
    assert (
        client.post(
            f"/api/v1/jobs/{import_job.id}/retry",
            headers=csrf_headers(client),
        ).status_code
        == 404
    )

    # Non-import jobs: both lecturer and tutor may retry; student and other courses get 404.
    for job_type in ("generate", "top_up", "score", "export"):
        tutor_job = create_job(db_session, course=course, job_type=job_type, status="failed")
        sign_in(client, other_tutor)
        assert (
            client.post(
                f"/api/v1/jobs/{tutor_job.id}/retry",
                headers=csrf_headers(client),
            ).status_code
            == 404
        )
        sign_in(client, tutor)
        assert (
            client.post(
                f"/api/v1/jobs/{tutor_job.id}/retry",
                headers=csrf_headers(client),
            ).status_code
            == 202
        )

        lecturer_job = create_job(db_session, course=course, job_type=job_type, status="failed")
        sign_in(client, other_lecturer)
        assert (
            client.post(
                f"/api/v1/jobs/{lecturer_job.id}/retry",
                headers=csrf_headers(client),
            ).status_code
            == 404
        )
        sign_in(client, owner)
        # Missing CSRF header is rejected with 403.
        assert client.post(f"/api/v1/jobs/{lecturer_job.id}/retry").status_code == 403
        assert (
            client.post(
                f"/api/v1/jobs/{lecturer_job.id}/retry",
                headers=csrf_headers(client),
            ).status_code
            == 202
        )


def test_retry_job_parallel_requests_create_exactly_one_new_job(db_engine: Engine) -> None:
    session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with _cleanup_committed_records(db_engine) as tracker:
        with session_factory() as setup_session:
            owner = tracker.user(setup_session, role="lecturer")
            course = tracker.course(setup_session, owner=owner)
            target_id = uuid.uuid4()
            failed = tracker.job(
                setup_session,
                course=course,
                job_type="generate",
                target_id=target_id,
                status="failed",
                attempts=0,
            )

        barrier = threading.Barrier(2)
        results: list[tuple[str, object]] = []
        results_lock = threading.Lock()

        def _worker() -> None:
            with session_factory() as s:
                user = s.get(User, owner.id)
                assert user is not None
                barrier.wait(timeout=5)
                try:
                    out = job_service.retry_job(s, user, failed.id)
                    outcome = ("ok", out.id)
                except AppError as exc:
                    s.rollback()
                    outcome = ("err", exc.code)
                with results_lock:
                    results.append(outcome)

        t1 = threading.Thread(target=_worker)
        t2 = threading.Thread(target=_worker)
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)

        assert sorted(kind for kind, _ in results) == ["err", "ok"]
        assert ("err", "conflict") in results
        with session_factory() as verify:
            all_jobs = verify.scalars(
                select(Job).where(Job.type == "generate", Job.target_id == target_id)
            ).all()
            assert len(all_jobs) == 2
            retried_rows = [j for j in all_jobs if j.id != failed.id]
            assert len(retried_rows) == 1
            assert retried_rows[0].attempts == 1
            assert retried_rows[0].status == "queued"


# Worker behavior (real commits) -----------------------------------------------------------


def test_worker_claims_queued_jobs_fifo_one_at_a_time(db_engine: Engine) -> None:
    session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with _cleanup_committed_records(db_engine) as tracker:
        with session_factory() as s:
            owner = tracker.user(s, role="lecturer")
            course = tracker.course(s, owner=owner)
            first = tracker.job(s, course=course, job_type="export")
            second = tracker.job(s, course=course, job_type="score")

        seen_order: list[uuid.UUID] = []

        def _record(ctx: JobContext) -> None:
            seen_order.append(ctx.job_id)

        worker = JobWorker(
            session_factory=session_factory,
            handlers={"export": _record, "score": _record},
        )
        assert worker.run_once() is True
        assert seen_order == [first.id]
        assert worker.run_once() is True
        assert seen_order == [first.id, second.id]
        assert worker.run_once() is False


def test_worker_skip_locked_skips_locked_queued_job(db_engine: Engine) -> None:
    session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with _cleanup_committed_records(db_engine) as tracker:
        with session_factory() as s:
            owner = tracker.user(s, role="lecturer")
            course = tracker.course(s, owner=owner)
            locked_job = tracker.job(s, course=course, job_type="export")
            free_job = tracker.job(s, course=course, job_type="export")

        seen: list[uuid.UUID] = []
        worker = JobWorker(
            session_factory=session_factory,
            handlers={"export": lambda ctx: seen.append(ctx.job_id)},
        )

        with session_factory() as locker:
            locked_row = locker.scalar(select(Job).where(Job.id == locked_job.id).with_for_update())
            assert locked_row is not None
            assert worker.run_once() is True
            assert seen == [free_job.id]
            locker.rollback()


def test_worker_saves_live_progress_steps_and_redacted_log(db_engine: Engine) -> None:
    session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with _cleanup_committed_records(db_engine) as tracker:
        with session_factory() as s:
            owner = tracker.user(s, role="lecturer")
            course = tracker.course(s, owner=owner)
            job = tracker.job(s, course=course, job_type="import")

        snapshots: list[tuple[str, str | None, int]] = []

        def _handler(ctx: JobContext) -> None:
            ctx.set_step("cloning", 20, "Cloning repo for student@example.edu")
            with session_factory() as observer:
                row = observer.get(Job, ctx.job_id)
                assert row is not None
                snapshots.append((row.status, row.current_step, row.progress))
            ctx.set_step("mapping", 60, "Mapping functions")
            ctx.set_step("picking_hot_spots", 90)

        worker = JobWorker(session_factory=session_factory, handlers={"import": _handler})
        assert worker.run_once() is True
        assert snapshots == [("running", "cloning", 20)]

        with session_factory() as s:
            done = s.get(Job, job.id)
            assert done is not None
            assert done.status == "done"
            assert done.progress == 100
            assert done.current_step == "picking_hot_spots"
            assert done.started_at is not None
            assert done.finished_at is not None
            assert done.error is None
            assert "student@example.edu" not in done.log
            assert "[REDACTED_EMAIL]" in done.log
            assert "Mapping functions" in done.log


def test_worker_records_job_failure_with_safe_error_and_redacted_log(db_engine: Engine) -> None:
    session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with _cleanup_committed_records(db_engine) as tracker:
        with session_factory() as s:
            owner = tracker.user(s, role="lecturer")
            course = tracker.course(s, owner=owner)
            job = tracker.job(s, course=course, job_type="import")

        def _failing(ctx: JobContext) -> None:
            ctx.set_step("cloning", 15, "Starting clone")
            raise JobFailure(
                "Repository failed for student@example.edu with ghp_secret123.",
                "git clone failed for https://user:ghp_secret123@github.com/org/repo.git",
            )

        worker = JobWorker(session_factory=session_factory, handlers={"import": _failing})
        assert worker.run_once() is True

        with session_factory() as s:
            failed = s.get(Job, job.id)
            assert failed is not None
            assert failed.status == "failed"
            assert failed.progress == 15
            assert failed.current_step == "cloning"
            assert failed.error is not None
            assert "student@example.edu" not in failed.error
            assert "ghp_secret123" not in failed.error
            assert "[REDACTED_EMAIL]" in failed.error
            assert "[REDACTED_TOKEN]" in failed.error
            assert failed.finished_at is not None
            assert "ghp_secret123" not in failed.log
            assert "https://[REDACTED]@github.com/org/repo.git" in failed.log


def test_worker_records_unexpected_exception_without_leaking_details(db_engine: Engine) -> None:
    session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with _cleanup_committed_records(db_engine) as tracker:
        with session_factory() as s:
            owner = tracker.user(s, role="lecturer")
            course = tracker.course(s, owner=owner)
            job = tracker.job(s, course=course, job_type="score")

        long_suffix = "x" * 600

        def _boom(_ctx: JobContext) -> None:
            raise RuntimeError(
                f"boom https://user:ghp_secret123@github.com/org/repo.git "
                f"for secret@example.edu {long_suffix}"
            )

        worker = JobWorker(session_factory=session_factory, handlers={"score": _boom})
        assert worker.run_once() is True

        with session_factory() as s:
            failed = s.get(Job, job.id)
            assert failed is not None
            assert failed.status == "failed"
            assert failed.error == GENERIC_JOB_ERROR
            assert "secret@example.edu" not in failed.log
            assert "ghp_secret123" not in failed.log
            assert "https://[REDACTED]@github.com/org/repo.git" in failed.log
            assert "[REDACTED_EMAIL]" in failed.log
            detail_body = failed.log.split("RuntimeError: ", 1)[1]
            assert len(detail_body) == MAX_UNEXPECTED_ERROR_DETAIL_CHARS


def test_worker_startup_recovery_marks_running_jobs_failed(db_engine: Engine) -> None:
    session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with _cleanup_committed_records(db_engine) as tracker:
        with session_factory() as s:
            owner = tracker.user(s, role="lecturer")
            course = tracker.course(s, owner=owner)
            stale = tracker.job(
                s, course=course, job_type="generate", status="running", progress=50
            )
            queued = tracker.job(s, course=course, job_type="generate", status="queued")

        worker = JobWorker(session_factory=session_factory)
        assert worker.recover_running_jobs() == 1

        with session_factory() as s:
            stale_after = s.get(Job, stale.id)
            queued_after = s.get(Job, queued.id)
            assert stale_after is not None and stale_after.status == "failed"
            assert stale_after.error == RESTART_RECOVERY_ERROR
            assert stale_after.finished_at is not None
            assert queued_after is not None and queued_after.status == "queued"


def test_worker_startup_recovery_retries_until_success_before_polling(
    db_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with _cleanup_committed_records(db_engine) as tracker:
        with session_factory() as s:
            owner = tracker.user(s, role="lecturer")
            course = tracker.course(s, owner=owner)
            stale = tracker.job(s, course=course, job_type="export", status="running", progress=50)
            tracker.job(s, course=course, job_type="export", status="queued")

        ran_queued = threading.Event()
        worker = JobWorker(
            session_factory=session_factory,
            poll_interval=0.05,
            handlers={"export": lambda _ctx: ran_queued.set()},
        )
        real_recover = worker.recover_running_jobs
        attempts = 0

        def _flaky_recover() -> int:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("db warming up")
            return real_recover()

        monkeypatch.setattr(worker, "recover_running_jobs", _flaky_recover)
        worker.start()
        try:
            assert ran_queued.wait(timeout=5)
        finally:
            worker.stop(timeout=5.0)

        assert attempts >= 2
        with session_factory() as s:
            stale_after = s.get(Job, stale.id)
            assert stale_after is not None and stale_after.status == "failed"
            assert stale_after.error == RESTART_RECOVERY_ERROR


def test_worker_stops_promptly_when_startup_recovery_keeps_failing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    def _always_fail(_self: JobWorker) -> int:
        nonlocal calls
        calls += 1
        raise RuntimeError("database offline")

    worker = JobWorker(session_factory=sessionmaker(), poll_interval=5.0)
    monkeypatch.setattr(JobWorker, "recover_running_jobs", _always_fail)
    worker.start()
    try:
        time.sleep(0.2)
        start = time.perf_counter()
        worker.stop(timeout=2.0)
        elapsed = time.perf_counter() - start
    finally:
        if worker.is_running:
            worker.stop(timeout=2.0)

    assert calls >= 1
    assert not worker.is_running
    assert elapsed < 1.0


def test_worker_loop_survives_claim_db_error_and_continues(
    db_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with _cleanup_committed_records(db_engine) as tracker:
        with session_factory() as s:
            owner = tracker.user(s, role="lecturer")
            course = tracker.course(s, owner=owner)
            tracker.job(s, course=course, job_type="export")

        done_event = threading.Event()
        worker = JobWorker(
            session_factory=session_factory,
            poll_interval=0.05,
            handlers={"export": lambda _ctx: done_event.set()},
        )
        real_claim = worker.claim_next_job
        calls = 0

        def _flaky_claim() -> tuple[uuid.UUID, str, uuid.UUID, uuid.UUID | None] | None:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("transient db error")
            return real_claim()

        monkeypatch.setattr(worker, "claim_next_job", _flaky_claim)
        worker.start()
        try:
            assert done_event.wait(timeout=5)
            assert worker.is_running
        finally:
            worker.stop(timeout=5.0)
        assert not worker.is_running


def test_worker_handles_job_deleted_while_running_via_course_cascade(db_engine: Engine) -> None:
    session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with _cleanup_committed_records(db_engine) as tracker:
        with session_factory() as s:
            owner = tracker.user(s, role="lecturer")
            doomed_course = tracker.course(s, owner=owner)
            surviving_course = tracker.course(s, owner=owner)
            doomed_job = tracker.job(s, course=doomed_course, job_type="export")
            next_job = tracker.job(s, course=surviving_course, job_type="export")

        second_ran = threading.Event()

        def _handler(ctx: JobContext) -> None:
            if ctx.job_id == doomed_job.id:
                with session_factory() as deleter:
                    course = deleter.get(Course, doomed_course.id)
                    assert course is not None
                    deleter.delete(course)
                    deleter.commit()
                # Also verify calling set_step on a deleted job raises JobDeletedError cleanly.
                ctx.set_step("exporting", 50)
            else:
                second_ran.set()

        worker = JobWorker(
            session_factory=session_factory,
            poll_interval=0.05,
            handlers={"export": _handler},
        )
        worker.start()
        try:
            assert second_ran.wait(timeout=5)
            assert worker.is_running
        finally:
            worker.stop(timeout=5.0)

        with session_factory() as s:
            assert s.get(Job, doomed_job.id) is None
            finished = s.get(Job, next_job.id)
            deadline = time.monotonic() + 2.0
            while (
                finished is not None and finished.status != "done" and time.monotonic() < deadline
            ):
                s.expire_all()
                finished = s.get(Job, next_job.id)
                time.sleep(0.02)
            assert finished is not None and finished.status == "done"


@pytest.mark.parametrize("phase", ["step_update", "mark_done", "mark_failed"])
def test_worker_handles_stale_data_error_when_course_deleted_before_commit(
    db_engine: Engine,
    caplog: pytest.LogCaptureFixture,
    phase: str,
) -> None:
    local_factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with _cleanup_committed_records(db_engine) as tracker:
        with local_factory() as s:
            owner = tracker.user(s, role="lecturer")
            course = tracker.course(s, owner=owner)
            job = tracker.job(s, course=course, job_type="export")

        armed = {"delete_next": False}

        def _delete_course_now() -> None:
            with sessionmaker(bind=db_engine, expire_on_commit=False)() as deleter:
                deleter.execute(delete(Course).where(Course.id == course.id))
                deleter.commit()

        def _delete_course_before_commit(_session: Session) -> None:
            if not armed["delete_next"]:
                return
            armed["delete_next"] = False
            _delete_course_now()

        def _handler(ctx: JobContext) -> None:
            if phase == "step_update":
                armed["delete_next"] = True
                ctx.set_step("exporting", 50)
            elif phase == "mark_done":
                _delete_course_now()
            else:
                _delete_course_now()
                raise JobFailure("Safe failure message", "detail")

        worker = JobWorker(session_factory=local_factory, handlers={"export": _handler})
        event.listen(local_factory, "before_commit", _delete_course_before_commit)
        try:
            with caplog.at_level(logging.INFO):
                assert worker.run_once() is True
        finally:
            event.remove(local_factory, "before_commit", _delete_course_before_commit)

        assert str(job.id) in caplog.text
        with local_factory() as verify:
            assert verify.get(Job, job.id) is None


def test_worker_thread_processes_job_and_stops_cleanly(db_engine: Engine) -> None:
    session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with _cleanup_committed_records(db_engine) as tracker:
        with session_factory() as s:
            owner = tracker.user(s, role="lecturer")
            course = tracker.course(s, owner=owner)
            job = tracker.job(s, course=course, job_type="export")

        finished_event = threading.Event()

        def _handler(ctx: JobContext) -> None:
            ctx.set_step("exporting", 50, "Building CSV")
            finished_event.set()

        worker = JobWorker(
            session_factory=session_factory,
            poll_interval=0.05,
            handlers={"export": _handler},
        )
        worker.start()
        try:
            assert worker.is_running
            assert finished_event.wait(timeout=5)
        finally:
            worker.stop(timeout=5.0)

        assert not worker.is_running
        with session_factory() as s:
            row = s.get(Job, job.id)
            assert row is not None and row.status == "done"
            assert row.progress == 100


def test_worker_mark_done_does_not_overwrite_restart_failed_job(db_engine: Engine) -> None:
    session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with _cleanup_committed_records(db_engine) as tracker:
        with session_factory() as s:
            owner = tracker.user(s, role="lecturer")
            course = tracker.course(s, owner=owner)
            job = tracker.job(s, course=course, job_type="export")

        worker = JobWorker(session_factory=session_factory)

        def _handler(ctx: JobContext) -> None:
            ctx.set_step("exporting", 50)
            # Simulate a concurrent startup recovery marking the running job failed.
            assert worker.recover_running_jobs() == 1

        worker = JobWorker(session_factory=session_factory, handlers={"export": _handler})
        assert worker.run_once() is True

        with session_factory() as s:
            row = s.get(Job, job.id)
            assert row is not None
            assert row.status == "failed"
            assert row.error == RESTART_RECOVERY_ERROR
            assert row.progress == 50


def test_worker_mark_failed_does_not_overwrite_already_failed_job(db_engine: Engine) -> None:
    session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with _cleanup_committed_records(db_engine) as tracker:
        with session_factory() as s:
            owner = tracker.user(s, role="lecturer")
            course = tracker.course(s, owner=owner)
            job = tracker.job(s, course=course, job_type="export")

        worker = JobWorker(session_factory=session_factory)

        def _handler(ctx: JobContext) -> None:
            ctx.set_step("exporting", 50)
            assert worker.recover_running_jobs() == 1
            raise JobFailure("Late handler failure should not overwrite", "late detail")

        worker = JobWorker(session_factory=session_factory, handlers={"export": _handler})
        assert worker.run_once() is True

        with session_factory() as s:
            row = s.get(Job, job.id)
            assert row is not None
            assert row.status == "failed"
            assert row.error == RESTART_RECOVERY_ERROR
            assert "Late handler failure" not in (row.error or "")
            assert "late detail" not in row.log


def test_recover_running_jobs_marks_stale_import_repository_failed(db_engine: Engine) -> None:
    session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with _cleanup_committed_records(db_engine) as tracker:
        with session_factory() as s:
            owner = tracker.user(s, role="lecturer")
            course = tracker.course(s, owner=owner)
            assignment = create_assignment(s, course=course)
            importing_team = create_team(s, assignment=assignment, name="Importing Team")
            importing_repo = create_repository(s, team=importing_team, status="importing")
            stale_job = tracker.job(
                s,
                course=course,
                job_type="import",
                target_id=importing_repo.id,
                status="running",
                progress=40,
                current_step="cloning",
            )

            analysed_team = create_team(s, assignment=assignment, name="Analysed Team")
            analysed_repo = create_repository(
                s,
                team=analysed_team,
                status="analysed",
                analysed_at=datetime.now(UTC),
            )
            tracker.job(
                s,
                course=course,
                job_type="import",
                target_id=analysed_repo.id,
                status="running",
                progress=95,
                current_step="picking_hot_spots",
            )

        worker = JobWorker(session_factory=session_factory)
        assert worker.recover_running_jobs() == 2

        with session_factory() as s:
            recovered_job = s.get(Job, stale_job.id)
            recovered_repo = s.get(Repository, importing_repo.id)
            kept_repo = s.get(Repository, analysed_repo.id)
            assert recovered_job is not None and recovered_job.status == "failed"
            assert recovered_job.error == RESTART_RECOVERY_ERROR
            assert recovered_repo is not None
            assert recovered_repo.status == "failed"
            assert recovered_repo.error == RESTART_RECOVERY_ERROR
            assert kept_repo is not None
            assert kept_repo.status == "analysed"
            assert kept_repo.error is None
