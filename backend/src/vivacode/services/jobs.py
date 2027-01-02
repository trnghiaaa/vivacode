"""Background job enqueue, lookup, and retry rules (PBI-04)."""

import uuid
from collections.abc import Iterable

from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session

from vivacode.errors import AppError
from vivacode.jobs.handlers import JobType, steps_for_job_type
from vivacode.models import JOB_TYPES, Course, Job, Repository, Team, User
from vivacode.schemas.common import Job as JobOut
from vivacode.services.courses import Access, has_team_started_viva, require_course_access

MAX_JOB_RETRIES = 3
LECTURER_ONLY_RETRY_TYPES: frozenset[str] = frozenset({"import"})


def _not_found() -> AppError:
    return AppError("not_found", "Not found.")


def retries_left(job: Job) -> int:
    """How many more times POST /jobs/{id}/retry accepts this job's work."""
    return max(0, MAX_JOB_RETRIES - job.attempts)


def job_to_schema(job: Job) -> JobOut:
    """Serialize a Job row to the public API shape (never exposes internal log)."""
    return JobOut(
        id=job.id,
        type=job.type,  # type: ignore[arg-type]
        target_id=job.target_id,
        status=job.status,  # type: ignore[arg-type]
        progress=job.progress,
        current_step=job.current_step,
        steps=steps_for_job_type(job.type),
        error=job.error,
        retries_left=retries_left(job),
    )


def latest_jobs_by_target(
    session: Session,
    job_type: JobType,
    target_ids: Iterable[uuid.UUID],
) -> dict[uuid.UUID, Job]:
    """Return the newest Job row per target_id for `job_type` in one query."""
    ids = list(dict.fromkeys(target_ids))
    if not ids:
        return {}
    rows = session.scalars(
        select(Job)
        .where(Job.type == job_type, Job.target_id.in_(ids))
        .distinct(Job.target_id)
        .order_by(Job.target_id, Job.created_at.desc(), Job.attempts.desc(), Job.id.desc())
    ).all()
    return {job.target_id: job for job in rows}


def enqueue_job(
    session: Session,
    *,
    job_type: JobType,
    target_id: uuid.UUID,
    course_id: uuid.UUID | None,
) -> Job:
    """Create and flush a queued Job without committing so caller commits atomically."""
    if job_type not in JOB_TYPES:
        raise ValueError(f"Unknown job type: {job_type!r}")
    job = Job(
        type=job_type,
        target_id=target_id,
        course_id=course_id,
        status="queued",
        progress=0,
        attempts=0,
    )
    session.add(job)
    session.flush()
    return job


def _load_job_with_access(
    session: Session,
    user: User,
    job_id: uuid.UUID,
    *,
    access: Access,
) -> Job:
    job = session.get(Job, job_id)
    if job is None or job.course_id is None:
        raise _not_found()
    require_course_access(session, user, session.get(Course, job.course_id), access)
    return job


def get_job(session: Session, user: User, job_id: uuid.UUID) -> JobOut:
    """Return a background job's status and progress for staff of its course."""
    job = _load_job_with_access(session, user, job_id, access="read")
    return job_to_schema(job)


def retry_job(session: Session, user: User, job_id: uuid.UUID) -> JobOut:
    """Create a new queued Job row for a failed job (up to 3 retries)."""
    job = session.scalar(select(Job).where(Job.id == job_id).with_for_update())
    if job is None or job.course_id is None:
        raise _not_found()

    access: Access = "write" if job.type in LECTURER_ONLY_RETRY_TYPES else "read"
    require_course_access(session, user, session.get(Course, job.course_id), access)

    if job.status != "failed":
        raise AppError("conflict", "Only a failed job can be retried.")
    if retries_left(job) == 0:
        raise AppError("conflict", "This job has reached the maximum of 3 retries.")

    newer_exists = session.scalar(
        select(
            exists().where(
                Job.type == job.type,
                Job.target_id == job.target_id,
                Job.id != job.id,
                or_(
                    Job.status.in_(("queued", "running")),
                    Job.created_at > job.created_at,
                    Job.attempts > job.attempts,
                ),
            )
        )
    )
    if newer_exists:
        raise AppError("conflict", "A newer job has already been created for this item.")

    if job.type == "import":
        repo = session.scalar(
            select(Repository).where(Repository.id == job.target_id).with_for_update()
        )
        if repo is None:
            raise _not_found()
        team = session.get(Team, repo.team_id)
        if team is None:
            raise _not_found()
        if has_team_started_viva(session, team.assignment_id, team.id):
            raise AppError(
                "conflict",
                "This team cannot be re-imported because a member has already started a viva.",
            )
        repo.status = "pending"
        repo.error = None

    retried = Job(
        type=job.type,
        target_id=job.target_id,
        course_id=job.course_id,
        status="queued",
        progress=0,
        attempts=job.attempts + 1,
    )
    session.add(retried)
    session.commit()
    session.refresh(retried)
    return job_to_schema(retried)
