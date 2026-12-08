import uuid

from fastapi import APIRouter, Query

from vivacode.api.deps import (
    READ_ERRORS,
    WRITE_ERRORS,
    DbSession,
    LecturerUser,
    StaffUser,
)
from vivacode.errors import ErrorResponse
from vivacode.schemas.authorship import (
    AuthorshipOverview,
    FileAuthorship,
    GitAuthor,
    SaveAuthorsRequest,
)
from vivacode.schemas.repositories import RepositoryDetail
from vivacode.services import authorship as authorship_service
from vivacode.services import repositories as repository_service

router = APIRouter(prefix="/repositories", tags=["repositories"])

_AUTHORSHIP_ERRORS = {
    **READ_ERRORS,
    409: {"model": ErrorResponse, "description": "Repository has not been analysed yet"},
}


@router.get("/{repository_id}", response_model=RepositoryDetail, responses=READ_ERRORS)
def get_repository(
    repository_id: uuid.UUID,
    user: StaffUser,
    session: DbSession,
) -> RepositoryDetail:
    """Repository import status, assessed commit, and error details."""
    return repository_service.get_repository_detail(session, user, repository_id)


@router.get(
    "/{repository_id}/authors",
    response_model=list[GitAuthor],
    responses=READ_ERRORS,
)
def get_repository_authors(
    repository_id: uuid.UUID,
    user: StaffUser,
    session: DbSession,
) -> list[GitAuthor]:
    """Git author identities discovered in the repository, mapped or unmapped."""
    return authorship_service.list_repository_authors(session, user, repository_id)


@router.put(
    "/{repository_id}/authors",
    response_model=list[GitAuthor],
    responses=WRITE_ERRORS,
)
def put_repository_authors(
    repository_id: uuid.UUID,
    payload: SaveAuthorsRequest,
    user: LecturerUser,
    session: DbSession,
) -> list[GitAuthor]:
    """Save manual Git author-to-student mappings and recompute authorship shares."""
    return authorship_service.save_repository_authors(session, user, repository_id, payload)


@router.get(
    "/{repository_id}/authorship",
    response_model=AuthorshipOverview | FileAuthorship,
    responses=_AUTHORSHIP_ERRORS,
)
def get_repository_authorship(
    repository_id: uuid.UUID,
    user: StaffUser,
    session: DbSession,
    file: str | None = Query(default=None),
) -> AuthorshipOverview | FileAuthorship:
    """Authorship overview for L8, or a single file's code, line authors, and functions."""
    return authorship_service.get_repository_authorship(
        session,
        user,
        repository_id,
        file_path=file,
    )
