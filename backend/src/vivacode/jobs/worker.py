"""Single-process background job worker polling PostgreSQL with SKIP LOCKED."""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable, Mapping
from datetime import UTC, datetime

import sentry_sdk
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from vivacode.db import get_session_factory
from vivacode.errors import redact_sensitive_text
from vivacode.jobs.handlers import (
    GENERIC_JOB_ERROR,
    MAX_UNEXPECTED_ERROR_DETAIL_CHARS,
    RESTART_RECOVERY_ERROR,
    UNREGISTERED_HANDLER_ERROR,
    JobContext,
    JobDeletedError,
    JobFailure,
    JobHandler,
    append_job_log,
    get_handler,
)
from vivacode.models.ops import Job
from vivacode.models.repos import Repository
from vivacode.services.scoring_room import LONGEST_WAIT, room_for_scoring

logger = logging.getLogger(__name__)

DEFAULT_POLL_INTERVAL_SECONDS = 2.0
DEFAULT_STOP_TIMEOUT_SECONDS = 5.0


class JobWorker:
    """Polls queued Job rows one at a time on a daemon thread."""

    def __init__(
        self,
        *,
        session_factory: Callable[[], sessionmaker[Session]] | sessionmaker[Session] | None = None,
        poll_interval: float = DEFAULT_POLL_INTERVAL_SECONDS,
        handlers: Mapping[str, JobHandler] | None = None,
    ) -> None:
        self._session_factory_arg = session_factory
        self._poll_interval = poll_interval
        self._handlers = dict(handlers) if handlers is not None else None
        self._stop_event = threading.Event()
        self._lifecycle_lock = threading.Lock()
        self._thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        """Return True while the worker thread is alive."""
        return self._thread is not None and self._thread.is_alive()

    def _resolve_session_factory(self) -> sessionmaker[Session]:
        arg = self._session_factory_arg
        if isinstance(arg, sessionmaker):
            return arg
        if callable(arg):
            return arg()
        return get_session_factory()

    def _lookup_handler(self, job_type: str) -> JobHandler | None:
        if self._handlers is not None:
            return self._handlers.get(job_type)
        return get_handler(job_type)

    def recover_running_jobs(self) -> int:
        """Mark stale running jobs as failed after an unexpected server restart."""
        session_factory = self._resolve_session_factory()
        now = datetime.now(UTC)
        with session_factory() as session:
            stale_jobs = session.scalars(select(Job).where(Job.status == "running")).all()
            recovered_import_repo_ids: list[uuid.UUID] = []
            for job in stale_jobs:
                job.status = "failed"
                job.error = RESTART_RECOVERY_ERROR
                job.finished_at = now
                job.log = append_job_log(
                    job.log,
                    "Marked failed on startup after interrupted execution.",
                )
                if job.type == "import":
                    recovered_import_repo_ids.append(job.target_id)
            if recovered_import_repo_ids:
                session.execute(
                    update(Repository)
                    .where(
                        Repository.id.in_(recovered_import_repo_ids),
                        Repository.status.in_(("pending", "importing")),
                    )
                    .values(status="failed", error=RESTART_RECOVERY_ERROR)
                )
            session.commit()
            return len(stale_jobs)

    def claim_next_job(self) -> tuple[uuid.UUID, str, uuid.UUID, uuid.UUID | None] | None:
        """Claim the oldest queued job with FOR UPDATE SKIP LOCKED and mark it running.

        A score job stays queued while live vivas need the AI's tokens (M19); the jobs
        behind it go first.
        """
        session_factory = self._resolve_session_factory()
        with session_factory() as session:
            oldest = (
                select(Job)
                .where(Job.status == "queued")
                .order_by(Job.created_at.asc(), Job.id.asc())
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            job = session.scalar(oldest)
            if job is not None and job.type == "score":
                now = datetime.now(UTC)
                waited_long = job.created_at <= now - LONGEST_WAIT
                if not waited_long and not room_for_scoring(session, now):
                    job = session.scalar(oldest.where(Job.type != "score"))
            if job is None:
                return None

            job.status = "running"
            job.started_at = datetime.now(UTC)
            job.finished_at = None
            job.error = None
            claimed = (job.id, job.type, job.target_id, job.course_id)
            session.commit()
            return claimed

    def _mark_done(self, job_id: uuid.UUID) -> None:
        session_factory = self._resolve_session_factory()
        with session_factory() as session:
            result = session.execute(
                update(Job)
                .where(Job.id == job_id, Job.status == "running")
                .values(status="done", progress=100, finished_at=datetime.now(UTC))
            )
            session.commit()
            if result.rowcount == 0:
                logger.info("Job %s was no longer running when completion was recorded", job_id)

    def _mark_failed(
        self,
        job_id: uuid.UUID,
        *,
        user_message: str,
        technical_detail: str | None = None,
    ) -> None:
        session_factory = self._resolve_session_factory()
        with session_factory() as session:
            values: dict[str, object] = {
                "status": "failed",
                "error": redact_sensitive_text(user_message),
                "finished_at": datetime.now(UTC),
            }
            if technical_detail:
                existing_log = session.scalar(
                    select(Job.log).where(Job.id == job_id, Job.status == "running")
                )
                if existing_log is None:
                    logger.info("Job %s was no longer running when failure was recorded", job_id)
                    return
                values["log"] = append_job_log(existing_log, technical_detail)
            result = session.execute(
                update(Job).where(Job.id == job_id, Job.status == "running").values(**values)
            )
            session.commit()
            if result.rowcount == 0:
                logger.info("Job %s was no longer running when failure was recorded", job_id)

    def run_once(self) -> bool:
        """Claim and execute at most one queued job. Return True if a job was claimed."""
        claimed = self.claim_next_job()
        if claimed is None:
            return False

        job_id, job_type, target_id, course_id = claimed
        handler = self._lookup_handler(job_type)
        if handler is None:
            self._mark_failed(
                job_id,
                user_message=UNREGISTERED_HANDLER_ERROR,
                technical_detail=f"No handler registered for job type {job_type!r}.",
            )
            return True

        ctx = JobContext(
            job_id=job_id,
            job_type=job_type,
            target_id=target_id,
            course_id=course_id,
            session_factory=self._resolve_session_factory(),
        )
        try:
            handler(ctx)
        except JobDeletedError:
            logger.info("Job %s was deleted or stopped while running", job_id)
        except JobFailure as exc:
            self._mark_failed(
                job_id,
                user_message=exc.user_message,
                technical_detail=exc.technical_detail,
            )
        except Exception as exc:
            logger.exception("Job %s (%s) failed with an unexpected error", job_id, job_type)
            sentry_sdk.capture_exception(exc)  # no-op until SENTRY_DSN is set (monitoring.py)
            redacted_msg = redact_sensitive_text(str(exc))[:MAX_UNEXPECTED_ERROR_DETAIL_CHARS]
            detail = f"{type(exc).__name__}: {redacted_msg}" if redacted_msg else type(exc).__name__
            self._mark_failed(
                job_id,
                user_message=GENERIC_JOB_ERROR,
                technical_detail=detail,
            )
        else:
            self._mark_done(job_id)

        return True

    def _run_loop(self) -> None:
        # Startup recovery assumes a single backend instance owns the worker loop.
        recovered_on_startup = False
        while not recovered_on_startup and not self._stop_event.is_set():
            try:
                recovered = self.recover_running_jobs()
                if recovered:
                    logger.warning("Recovered %d interrupted running job(s) on startup", recovered)
                recovered_on_startup = True
            except Exception as exc:
                logger.error(
                    "Job worker startup recovery failed (%s); retrying",
                    type(exc).__name__,
                )
                self._stop_event.wait(self._poll_interval)

        while not self._stop_event.is_set():
            ran = False
            try:
                ran = self.run_once()
            except Exception:
                logger.exception("Job worker poll iteration failed")
            if not ran:
                self._stop_event.wait(self._poll_interval)

    def start(self) -> None:
        """Start the background worker thread if it is not already running."""
        with self._lifecycle_lock:
            if self.is_running:
                return
            self._stop_event.clear()
            thread = threading.Thread(
                target=self._run_loop,
                name="vivacode-job-worker",
                daemon=True,
            )
            self._thread = thread
            thread.start()

    def stop(self, timeout: float = DEFAULT_STOP_TIMEOUT_SECONDS) -> None:
        """Signal the worker thread to stop and wait up to `timeout` seconds."""
        with self._lifecycle_lock:
            thread = self._thread
            self._stop_event.set()
        if thread is not None:
            thread.join(timeout=timeout)
            with self._lifecycle_lock:
                if not thread.is_alive():
                    self._thread = None
