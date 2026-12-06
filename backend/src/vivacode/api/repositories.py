import uuid

from fastapi import APIRouter

from vivacode.api.deps import READ_ERRORS, DbSession, StaffUser
from vivacode.schemas.repositories import RepositoryDetail
from vivacode.services import repositories as repository_service

router = APIRouter(prefix="/repositories", tags=["repositories"])


@router.get("/{repository_id}", response_model=RepositoryDetail, responses=READ_ERRORS)
def get_repository(
    repository_id: uuid.UUID,
    user: StaffUser,
    session: DbSession,
) -> RepositoryDetail:
    """Repository import status, assessed commit, and error details."""
    return repository_service.get_repository_detail(session, user, repository_id)
