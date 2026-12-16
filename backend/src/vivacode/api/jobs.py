import uuid

from fastapi import APIRouter

from vivacode.api.deps import READ_ERRORS, WRITE_ERRORS, DbSession, StaffUser
from vivacode.schemas.common import Job
from vivacode.services import jobs as job_service

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("/{job_id}", response_model=Job, responses=READ_ERRORS)
def get_job(job_id: uuid.UUID, user: StaffUser, session: DbSession) -> Job:
    """Job status, progress, and current step (polled every 2 seconds)."""
    return job_service.get_job(session, user, job_id)


@router.post("/{job_id}/retry", status_code=202, response_model=Job, responses=WRITE_ERRORS)
def retry_job(job_id: uuid.UUID, user: StaffUser, session: DbSession) -> Job:
    """Retry a failed job (up to 3 times), returning a new queued job."""
    return job_service.retry_job(session, user, job_id)
