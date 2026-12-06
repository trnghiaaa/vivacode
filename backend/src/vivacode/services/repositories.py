"""Repository setup, token encryption, lookup, and stub import job (M3, PBI-08)."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from vivacode.config import Settings
from vivacode.errors import AppError
from vivacode.jobs.handlers import JobContext
from vivacode.models import Assignment, Course, Repository, Team, User
from vivacode.schemas.common import Job as JobOut
from vivacode.schemas.repositories import (
    AssessedCommit,
    CommitChoice,
    RepositoryDetail,
    RepositoryInfo,
    SaveRepositoryRequest,
)
from vivacode.services.courses import require_course_access
from vivacode.services.crypto import encrypt_token
from vivacode.services.jobs import enqueue_job, job_to_schema
from vivacode.services.teams import get_team


def _not_found() -> AppError:
    return AppError("not_found", "Not found.")


def repository_to_info(repo: Repository) -> RepositoryInfo:
    """Serialize a Repository row for TeamDetail (never exposes encrypted token)."""
    assessed = (
        AssessedCommit(sha=repo.commit_sha, committed_at=repo.commit_committed_at)
        if repo.commit_sha is not None and repo.commit_committed_at is not None
        else None
    )
    return RepositoryInfo(
        id=repo.id,
        url=repo.url,
        has_token=repo.access_token_encrypted is not None,
        commit=CommitChoice(
            kind=repo.commit_ref_kind,  # type: ignore[arg-type]
            value=repo.commit_ref,
        ),
        assessed=assessed,
        template_commit=repo.template_commit_sha,
        exclude_patterns=list(repo.exclude_patterns),
        vivaignore=list(repo.vivaignore_patterns),
        imported_at=repo.analysed_at,
    )


def repository_to_detail(repo: Repository) -> RepositoryDetail:
    """Serialize a Repository row for GET /repositories/{id}."""
    info = repository_to_info(repo)
    return RepositoryDetail(
        **info.model_dump(),
        team_id=repo.team_id,
        status=repo.status,  # type: ignore[arg-type]
        error=repo.error,
    )


def save_repository_and_queue_import(
    session: Session,
    user: User,
    team_id: uuid.UUID,
    payload: SaveRepositoryRequest,
    settings: Settings,
) -> JobOut:
    """Save or update a team's repository settings and enqueue an import job."""
    team, _, course, _ = get_team(session, user, team_id, "write")
    repo = session.scalar(select(Repository).where(Repository.team_id == team.id).with_for_update())

    if payload.token is None:
        encrypted_token = repo.access_token_encrypted if repo is not None else None
    elif payload.token == "":
        encrypted_token = None
    else:
        encrypted_token = encrypt_token(
            payload.token,
            settings.token_encryption_key.get_secret_value(),
        )

    if repo is None:
        repo = Repository(
            team_id=team.id,
            url=payload.url,
            access_token_encrypted=encrypted_token,
            commit_ref_kind=payload.commit.kind,
            commit_ref=payload.commit.value,
            template_commit_sha=payload.template_commit,
            status="pending",
            error=None,
            exclude_patterns=list(payload.exclude_patterns),
        )
        session.add(repo)
    else:
        repo.url = payload.url
        repo.access_token_encrypted = encrypted_token
        repo.commit_ref_kind = payload.commit.kind
        repo.commit_ref = payload.commit.value
        repo.template_commit_sha = payload.template_commit
        repo.exclude_patterns = list(payload.exclude_patterns)
        repo.status = "pending"
        repo.error = None

    session.flush()
    job = enqueue_job(
        session,
        job_type="import",
        target_id=repo.id,
        course_id=course.id,
    )
    session.commit()
    session.refresh(job)
    return job_to_schema(job)


def get_repository_detail(
    session: Session,
    user: User,
    repository_id: uuid.UUID,
) -> RepositoryDetail:
    """Return a repository's status, commit info, and import error for course staff."""
    repo = session.get(Repository, repository_id)
    if repo is None:
        raise _not_found()
    team = session.get(Team, repo.team_id)
    if team is None:
        raise _not_found()
    assignment = session.get(Assignment, team.assignment_id)
    if assignment is None:
        raise _not_found()
    require_course_access(session, user, session.get(Course, assignment.course_id), "read")
    return repository_to_detail(repo)


def run_import_job_stub(ctx: JobContext) -> None:
    """TEMPORARY stub import handler (PR A only).

    Walks the three import steps and marks the repository analysed without cloning
    or inspecting any code; replaced by the real clone/inspection handler in PR B.
    """
    with ctx.open_session() as session:
        repo = session.get(Repository, ctx.target_id)
        if repo is None:
            return
        repo.status = "importing"
        repo.error = None
        session.commit()

    ctx.set_step("cloning", 30, "Stub import: cloning step.")
    ctx.set_step("mapping", 70, "Stub import: mapping step.")
    ctx.set_step("picking_hot_spots", 95, "Stub import: picking hot spots step.")

    with ctx.open_session() as session:
        repo = session.get(Repository, ctx.target_id)
        if repo is None:
            return
        repo.status = "analysed"
        repo.analysed_at = datetime.now(UTC)
        repo.error = None
        session.commit()
