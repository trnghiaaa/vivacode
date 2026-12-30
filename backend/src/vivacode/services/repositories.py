"""Repository setup, token encryption, lookup, and import job handler (M3, PBI-08)."""

import logging
import uuid
from collections.abc import Callable
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from vivacode.analysis.blame import analyze_checkout, read_template_commits
from vivacode.analysis.clone import ImportAnalysisError, import_and_inspect_repo
from vivacode.analysis.complexity import measure_checkout_metrics
from vivacode.analysis.github_api import GitHubClient, GitHubUserBatch, parse_github_repo
from vivacode.analysis.integrity import expand_push_ranges, read_repo_commits
from vivacode.analysis.noreply import resolve_noreply_emails
from vivacode.analysis.timings import ImportStep, ImportTimings
from vivacode.config import Settings
from vivacode.errors import AppError
from vivacode.jobs.handlers import (
    GENERIC_JOB_ERROR,
    JobContext,
    JobDeletedError,
    JobFailure,
    JobHandler,
)
from vivacode.models import Assignment, Course, Job, Repository, Team, User
from vivacode.schemas.assignments import DEFAULT_EXCLUDE_PATTERNS
from vivacode.schemas.common import Job as JobOut
from vivacode.schemas.repositories import (
    AssessedCommit,
    CommitChoice,
    RepositoryDetail,
    RepositoryInfo,
    SaveRepositoryRequest,
)
from vivacode.services.authorship import (
    load_team_identity_snapshot,
    persist_authorship_analysis,
    persist_integrity_and_comment_flags,
)
from vivacode.services.courses import has_team_started_viva, require_course_access
from vivacode.services.crypto import TokenDecryptionError, decrypt_token, encrypt_token
from vivacode.services.hotspots import recompute_repository_hotspots
from vivacode.services.jobs import enqueue_job, job_to_schema

CloneSourceResolver = Callable[[Repository], Path | None]
GitHubClientFactory = Callable[[str | None], GitHubClient | None]
logger = logging.getLogger(__name__)


def _not_found() -> AppError:
    return AppError("not_found", "Not found.")


def _get_team_for_write(
    session: Session,
    user: User,
    team_id: uuid.UUID,
) -> tuple[Team, Assignment, Course]:
    team = session.get(Team, team_id)
    if team is None:
        raise _not_found()
    assignment = session.get(Assignment, team.assignment_id)
    if assignment is None:
        raise _not_found()
    course, _ = require_course_access(
        session, user, session.get(Course, assignment.course_id), "write"
    )
    return team, assignment, course


def has_active_import_job(session: Session, repository_id: uuid.UUID) -> bool:
    """Return True if an import job for this repository is currently queued or running."""
    return bool(
        session.scalar(
            select(
                exists().where(
                    Job.type == "import",
                    Job.target_id == repository_id,
                    Job.status.in_(("queued", "running")),
                )
            )
        )
    )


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
    team, assignment, course = _get_team_for_write(session, user, team_id)
    locked_team = session.scalar(select(Team).where(Team.id == team.id).with_for_update())
    if locked_team is None:
        raise _not_found()

    if has_team_started_viva(session, assignment.id, team.id):
        raise AppError(
            "conflict",
            "This team cannot be re-imported because a member has already started a viva.",
        )

    repo = session.scalar(select(Repository).where(Repository.team_id == team.id).with_for_update())
    if repo is not None and has_active_import_job(session, repo.id):
        raise AppError("conflict", "An import is already in progress for this repository.")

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
        if repo.url != payload.url:
            repo.commit_sha = None
            repo.commit_committed_at = None
            repo.analysed_at = None
            repo.vivaignore_patterns = []
            repo.template_commit_sha = None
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


def _mark_repo_failed(ctx: JobContext, user_message: str) -> None:
    with ctx.open_session() as session:
        repo = session.get(Repository, ctx.target_id)
        if repo is None:
            return
        repo.status = "failed"
        repo.error = user_message
        session.commit()


def _log_import_timings(ctx: JobContext, timings: ImportTimings, outcome: str) -> None:
    """Log one line with the time of each import step; `-` means the import never got that far.

    `other_s` is everything outside the steps, mostly deleting the temporary clone. Never add the
    repo URL, file names or emails here (engineering guide 11).
    """

    def seconds(step: ImportStep) -> str:
        return f"{timings.seconds[step]:.2f}" if step in timings.seconds else "-"

    def known(value: int | bool | None) -> str:
        return "-" if value is None else str(value)

    total_s = timings.total_seconds()
    files = known(timings.file_count)
    lines = known(timings.total_lines)
    if timings.history_skipped:
        logger.warning(
            "Import change history skipped job_id=%s files=%s lines=%s history_s=%s",
            ctx.job_id,
            files,
            lines,
            seconds("history"),
        )
    elif timings.late_commits_skipped:
        logger.warning(
            "Import late commit check skipped job_id=%s files=%s lines=%s history_s=%s",
            ctx.job_id,
            files,
            lines,
            seconds("history"),
        )
    logger.info(
        "Import timings job_id=%s outcome=%s failed_step=%s files=%s lines=%s total_s=%.2f "
        "clone_inspect_s=%s blame_s=%s extract_s=%s complexity_s=%s history_s=%s save_s=%s "
        "other_s=%.2f history_skipped=%s late_commits_skipped=%s",
        ctx.job_id,
        outcome,
        timings.failed_step or "-",
        files,
        lines,
        total_s,
        seconds("clone_inspect"),
        seconds("blame"),
        seconds("extract"),
        seconds("complexity"),
        seconds("history"),
        seconds("save"),
        max(0.0, total_s - sum(timings.seconds.values())),
        known(timings.history_skipped),
        known(timings.late_commits_skipped),
    )


def make_import_job_handler(
    settings: Settings,
    *,
    _clone_source_resolver: CloneSourceResolver | None = None,
    _github_client_factory: GitHubClientFactory | None = None,
) -> JobHandler:
    """Create the background import job handler bound to app settings.

    `_clone_source_resolver` points the clone at a repo on disk. Only the tests and the
    demo seed (`seed_repos.py`) use it; the server always passes None, so
    `GIT_ALLOW_PROTOCOL=https` and GitHub HTTPS URL validation are enforced.
    """

    def run_import_job(ctx: JobContext) -> None:
        with ctx.open_session() as session:
            repo = session.get(Repository, ctx.target_id)
            if repo is None:
                return
            team = session.get(Team, repo.team_id)
            if team is None:
                return
            assignment = session.get(Assignment, team.assignment_id)
            if assignment is None:
                return

            url = repo.url
            team_id = team.id
            commit_ref_kind = repo.commit_ref_kind
            commit_ref = repo.commit_ref
            deadline = assignment.deadline
            template_commit = repo.template_commit_sha
            team_excludes = list(repo.exclude_patterns)
            raw_excludes = assignment.settings.get("exclude_patterns", DEFAULT_EXCLUDE_PATTERNS)
            assignment_excludes = (
                [str(item) for item in raw_excludes]
                if isinstance(raw_excludes, list)
                else list(DEFAULT_EXCLUDE_PATTERNS)
            )
            encrypted_token = repo.access_token_encrypted
            clone_source = (
                _clone_source_resolver(repo) if _clone_source_resolver is not None else None
            )

            repo.status = "importing"
            repo.error = None
            session.commit()

        try:
            access_token = (
                decrypt_token(encrypted_token, settings.token_encryption_key.get_secret_value())
                if encrypted_token
                else None
            )
        except TokenDecryptionError as exc:
            message = (
                "The saved access token could not be read. Enter the token again and re-import."
            )
            _mark_repo_failed(ctx, message)
            raise JobFailure(message, "token_decrypt_failed") from exc

        timings = ImportTimings()
        try:
            ctx.set_step("cloning", 10, "Cloning repository and checking commit.")
            # The stack deletes the clone when the block ends, so entering it can be timed alone.
            with ExitStack() as clone_stack:
                with timings.measure("clone_inspect"):
                    checkout = clone_stack.enter_context(
                        import_and_inspect_repo(
                            url=url,
                            commit_ref_kind=commit_ref_kind,
                            commit_ref=commit_ref,
                            deadline=deadline,
                            template_commit=template_commit,
                            assignment_exclude_patterns=assignment_excludes,
                            team_exclude_patterns=team_excludes,
                            access_token=access_token,
                            clone_source=clone_source,
                        )
                    )
                commit_sha = checkout.commit_sha
                committed_at = checkout.committed_at
                template_commit_sha = checkout.template_commit_sha
                vivaignore_patterns = list(checkout.vivaignore_patterns)
                timings.file_count = len(checkout.source_files)
                timings.total_lines = checkout.total_lines

                ctx.set_progress(
                    50,
                    f"Inspected {timings.file_count} source files ({timings.total_lines} lines).",
                )

                ctx.set_step("mapping", 60, "Mapping authorship.")
                analysis = analyze_checkout(checkout, timings=timings)

                total_units = sum(len(file_item.units) for file_item in analysis.files)
                ctx.set_progress(
                    85,
                    f"Mapped {len(analysis.authors)} Git authors and {total_units} code units.",
                )

                ctx.set_step("picking_hot_spots", 90, "Picking hot spots.")
                template_commits = read_template_commits(checkout.path, template_commit_sha)
                local_commits = read_repo_commits(
                    checkout.path,
                    commit_sha,
                    template_commits=template_commits,
                )
                unit_metrics = measure_checkout_metrics(
                    checkout,
                    analysis,
                    deadline=deadline,
                    template_commits=template_commits,
                    timings=timings,
                )

                github_meta = None
                github_users: GitHubUserBatch | None = None
                gh_repo = parse_github_repo(url)
                effective_token = (
                    access_token or settings.github_api_token.get_secret_value() or None
                )
                if gh_repo is not None:
                    gh_client: GitHubClient | None = None
                    if _github_client_factory is not None:
                        gh_client = _github_client_factory(effective_token)
                    elif clone_source is None:
                        gh_client = GitHubClient(token=effective_token)
                    if gh_client is not None:
                        github_meta = gh_client.fetch_repo_metadata(
                            gh_repo[0], gh_repo[1], commit_sha
                        )
                        expand_push_ranges(local_commits, github_meta)
                        if github_meta.partial:
                            ctx.append_log(
                                "GitHub commit and push check was incomplete; "
                                "some push-timing or account checks may be missing."
                            )

                        # Read team identities outside the save lock before any HTTP lookups.
                        with ctx.open_session() as read_session:
                            team_members, known_mapped_emails, locked_emails = (
                                load_team_identity_snapshot(read_session, team_id)
                            )
                        candidate_emails = [
                            author.email
                            for author in analysis.authors
                            if author.email.strip().lower() not in locked_emails
                        ]
                        _, unresolved_lookups = resolve_noreply_emails(
                            candidate_emails,
                            team_members=team_members,
                            known_email_to_user=known_mapped_emails,
                            commits=local_commits,
                            github_meta=github_meta,
                        )
                        if unresolved_lookups:
                            github_users = gh_client.fetch_users(unresolved_lookups)
                            if github_users.partial:
                                ctx.append_log(
                                    "GitHub noreply profile lookup was incomplete; "
                                    "remaining noreply emails can be mapped manually."
                                )

            with timings.measure("save"), ctx.open_session() as session:
                ctx.hold_course(session)
                repo = session.get(Repository, ctx.target_id)
                if repo is None:
                    return
                persist_authorship_analysis(
                    session,
                    repository_id=repo.id,
                    team_id=repo.team_id,
                    analysis=analysis,
                    unit_metrics=unit_metrics,
                    commits=local_commits,
                    github_meta=github_meta,
                    github_users=github_users,
                )
                persist_integrity_and_comment_flags(
                    session,
                    repository_id=repo.id,
                    team_id=repo.team_id,
                    deadline=deadline,
                    analysis=analysis,
                    commits=local_commits,
                    github_meta=github_meta,
                )
                recompute_repository_hotspots(
                    session,
                    repository_id=repo.id,
                    team_id=repo.team_id,
                    settings=settings,
                )
                repo.commit_sha = commit_sha
                repo.commit_committed_at = committed_at
                repo.template_commit_sha = template_commit_sha
                repo.vivaignore_patterns = vivaignore_patterns
                repo.status = "analysed"
                repo.analysed_at = datetime.now(UTC)
                repo.error = None
                session.commit()
        except ImportAnalysisError as exc:
            _log_import_timings(ctx, timings, "failed")
            _mark_repo_failed(ctx, exc.user_message)
            raise JobFailure(exc.user_message, exc.technical_detail) from exc
        except JobDeletedError:
            raise
        except Exception:
            _log_import_timings(ctx, timings, "failed")
            _mark_repo_failed(ctx, GENERIC_JOB_ERROR)
            raise
        else:
            _log_import_timings(ctx, timings, "done")

    return run_import_job
