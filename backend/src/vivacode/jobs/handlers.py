"""Background job step definitions, log hygiene, and handler registry."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.exc import StaleDataError

from vivacode.errors import redact_sensitive_text
from vivacode.models.courses import Course
from vivacode.models.ops import Job

JobType = Literal["import", "generate", "top_up", "score", "export"]

JOB_STEPS: dict[str, tuple[str, ...]] = {
    "import": ("cloning", "mapping", "picking_hot_spots"),
    "generate": ("generating", "validating"),
    "top_up": ("generating", "validating"),
    "score": ("scoring",),
    "export": ("exporting",),
}

MAX_JOB_LOG_BYTES = 65_536
MAX_UNEXPECTED_ERROR_DETAIL_CHARS = 500
GENERIC_JOB_ERROR = "This job failed due to an unexpected error. Try again or contact support."
UNREGISTERED_HANDLER_ERROR = "This job type is not available yet."
RESTART_RECOVERY_ERROR = "The server restarted while this job was running. Please retry."


def steps_for_job_type(job_type: str) -> list[str]:
    """Return the fixed step list for a job type (never stored in the DB)."""
    steps = JOB_STEPS.get(job_type)
    if steps is None:
        raise ValueError(f"Unknown job type: {job_type!r}")
    return list(steps)


def append_job_log(
    existing: str,
    line: str,
    *,
    max_bytes: int = MAX_JOB_LOG_BYTES,
) -> str:
    """Redact sensitive text from `line`, append it, and keep the tail within `max_bytes`."""
    if max_bytes <= 0:
        return ""
    redacted = redact_sensitive_text(line)
    combined = f"{existing}\n{redacted}" if existing else redacted
    encoded = combined.encode("utf-8")
    if len(encoded) <= max_bytes:
        return combined

    start = len(encoded) - max_bytes
    while start < len(encoded) and (encoded[start] & 0xC0) == 0x80:
        start += 1
    return encoded[start:].decode("utf-8")


class JobFailure(Exception):
    """Domain failure raised by a job handler with a user-safe message."""

    def __init__(self, user_message: str, technical_detail: str | None = None) -> None:
        super().__init__(user_message)
        self.user_message = user_message
        self.technical_detail = technical_detail


class JobDeletedError(Exception):
    """Raised when a running job row no longer exists (for example after course deletion)."""


class JobStoppedError(JobDeletedError):
    """Raised when a delete stopped the job while it ran (stop_jobs() in
    services/course_data.py)."""


class JobContext:
    """Committed progress and log writer passed to each background job handler."""

    def __init__(
        self,
        *,
        job_id: uuid.UUID,
        job_type: str,
        target_id: uuid.UUID,
        course_id: uuid.UUID | None,
        session_factory: sessionmaker[Session],
    ) -> None:
        self.job_id = job_id
        self.job_type = job_type
        self.target_id = target_id
        self.course_id = course_id
        self._session_factory = session_factory

    def open_session(self) -> Session:
        """Open a new database session for the job handler to manage its own commits."""
        return self._session_factory()

    def hold_course(self, session: Session) -> None:
        """Call in the saving transaction, before the first write of what the job made.

        A delete (of student data, or of a course, assignment or team) can run while a job
        clones or waits for the AI. It locks the course and stops the jobs whose result
        would bring the deleted data back. This waits for such a delete, keeps the next
        one out until the caller commits, and raises JobStoppedError if this job was stopped.
        """
        session.execute(
            select(Course.id).where(Course.id == self.course_id).with_for_update(read=True)
        )
        status = session.scalar(select(Job.status).where(Job.id == self.job_id))
        if status is None:
            raise JobDeletedError(f"Job {self.job_id} no longer exists")
        if status != "running":
            raise JobStoppedError(f"Job {self.job_id} was stopped")

    def set_step(self, step: str, progress: int, log_line: str | None = None) -> None:
        """Advance the job's current step and progress, committing immediately."""
        allowed = JOB_STEPS.get(self.job_type, ())
        if step not in allowed:
            raise ValueError(f"Invalid step {step!r} for job type {self.job_type!r}")
        self._validate_progress(progress)
        self._update_job(current_step=step, progress=progress, log_line=log_line)

    def set_progress(self, progress: int, log_line: str | None = None) -> None:
        """Update the job's progress (0-100) and optional log line, committing immediately."""
        self._validate_progress(progress)
        self._update_job(progress=progress, log_line=log_line)

    def append_log(self, line: str) -> None:
        """Append one redacted log line to the job, committing immediately."""
        self._update_job(log_line=line)

    @staticmethod
    def _validate_progress(progress: int) -> None:
        if not (0 <= progress <= 100):
            raise ValueError(f"Job progress must be between 0 and 100, got {progress}")

    def _update_job(
        self,
        *,
        current_step: str | None = None,
        progress: int | None = None,
        log_line: str | None = None,
    ) -> None:
        with self._session_factory() as session:
            job = session.get(Job, self.job_id)
            if job is None:
                raise JobDeletedError(f"Job {self.job_id} no longer exists")
            if current_step is not None:
                job.current_step = current_step
            if progress is not None:
                job.progress = progress
            if log_line is not None:
                job.log = append_job_log(job.log, log_line)
            try:
                session.commit()
            except StaleDataError as exc:
                session.rollback()
                raise JobDeletedError(f"Job {self.job_id} no longer exists") from exc


JobHandler = Callable[[JobContext], None]

_handlers_lock = threading.Lock()
_HANDLERS: dict[str, JobHandler] = {}


def register_handler(job_type: str, handler: JobHandler) -> None:
    """Register the handler callable for a job type."""
    if job_type not in JOB_STEPS:
        raise ValueError(f"Unknown job type: {job_type!r}")
    with _handlers_lock:
        _HANDLERS[job_type] = handler


def unregister_handler(job_type: str) -> None:
    """Remove any registered handler for `job_type`."""
    with _handlers_lock:
        _HANDLERS.pop(job_type, None)


def get_handler(job_type: str) -> JobHandler | None:
    """Return the registered handler for `job_type`, or None if unregistered."""
    with _handlers_lock:
        return _HANDLERS.get(job_type)
