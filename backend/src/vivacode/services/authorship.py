"""Authorship persistence, Git author mapping, and authorship map queries (M4, PBI-15)."""

from __future__ import annotations

import logging
import uuid
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from datetime import datetime
from decimal import Decimal
from typing import cast

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from vivacode.analysis.blame import (
    OWNERSHIP_THRESHOLD,
    CheckoutAnalysis,
    compute_unit_shares,
    decode_line_emails,
    encode_line_emails,
)
from vivacode.analysis.comments import scan_files_for_instruction_comments
from vivacode.analysis.complexity import UnitKey, UnitMetrics, unit_key
from vivacode.analysis.github_api import (
    GitHubCommitInfo,
    GitHubPullInfo,
    GitHubPushInfo,
    GitHubRepoMetadata,
    GitHubUserBatch,
)
from vivacode.analysis.integrity import (
    CommitCheckSnapshot,
    LocalCommit,
    evaluate_commits,
    flags_from_commit_checks,
)
from vivacode.analysis.noreply import TeamMemberIdentity, resolve_noreply_emails
from vivacode.audit import write_audit
from vivacode.config import Settings
from vivacode.errors import AppError
from vivacode.models import (
    AnalysisFlag,
    Assignment,
    Authorship,
    CommitCheck,
    Course,
    FunctionUnit,
    GitAlias,
    Repository,
    RepositoryFile,
    Team,
    TeamMember,
    User,
)
from vivacode.schemas.authorship import (
    AuthorshipFileSummary,
    AuthorshipMember,
    AuthorshipOverview,
    AuthorshipStudentStats,
    AuthorshipTotals,
    FileAuthorship,
    FileFunctionAuthorship,
    FunctionUnitKind,
    GitAuthor,
    OwnershipPart,
    SaveAuthorsRequest,
    SkippedFileReason,
)
from vivacode.schemas.repositories import AssessedCommit
from vivacode.services.courses import Access, require_course_access
from vivacode.services.hotspots import recompute_repository_hotspots

logger = logging.getLogger(__name__)


def _not_found() -> AppError:
    return AppError("not_found", "Not found.")


def _dir_and_base(path: str) -> tuple[str, str]:
    idx = path.rfind("/")
    if idx == -1:
        return "", path
    return path[: idx + 1], path[idx + 1 :]


def _get_repo_context(
    session: Session,
    user: User,
    repository_id: uuid.UUID,
    access: Access,
    *,
    for_update: bool = False,
) -> tuple[Repository, Team, Assignment, Course]:
    repo = session.get(Repository, repository_id, with_for_update=for_update)
    if repo is None:
        raise _not_found()
    team = session.get(Team, repo.team_id)
    if team is None:
        raise _not_found()
    assignment = session.get(Assignment, team.assignment_id)
    if assignment is None:
        raise _not_found()
    course, _ = require_course_access(
        session,
        user,
        session.get(Course, assignment.course_id),
        access,
    )
    return repo, team, assignment, course


def _alias_to_schema(alias: GitAlias) -> GitAuthor:
    return GitAuthor(
        id=alias.id,
        name=alias.git_name,
        email=alias.git_email,
        commits=alias.commits,
        lines=alias.lines,
        user_id=alias.user_id,
        ignored=alias.ignored,
    )


def _active_email_map(session: Session, team_id: uuid.UUID) -> dict[str, uuid.UUID]:
    rows = session.execute(
        select(GitAlias.git_email, GitAlias.user_id).where(
            GitAlias.team_id == team_id,
            GitAlias.user_id.is_not(None),
            GitAlias.ignored.is_(False),
        )
    ).all()
    return {email: user_id for email, user_id in rows if user_id is not None}


def _sorted_ownership_parts(parts: list[OwnershipPart]) -> list[OwnershipPart]:
    return sorted(parts, key=lambda part: (-part.percent, str(part.user_id)))


def load_team_identity_snapshot(
    session: Session,
    team_id: uuid.UUID,
) -> tuple[list[TeamMemberIdentity], dict[str, uuid.UUID], set[str]]:
    """Read team member identities, active mapped emails, and locked alias emails."""
    member_rows = session.execute(
        select(User.id, User.email, User.github_login)
        .join(TeamMember, TeamMember.user_id == User.id)
        .where(TeamMember.team_id == team_id)
    ).all()
    team_members = [
        TeamMemberIdentity(
            user_id=user_id,
            email=email.strip().lower(),
            github_login=github_login,
        )
        for user_id, email, github_login in member_rows
    ]
    member_ids = {member.user_id for member in team_members}
    alias_rows = session.execute(
        select(GitAlias.git_email, GitAlias.user_id, GitAlias.ignored).where(
            GitAlias.team_id == team_id
        )
    ).all()
    known_mapped_emails: dict[str, uuid.UUID] = {}
    locked_emails: set[str] = set()
    for git_email, user_id, ignored in alias_rows:
        normalized_email = git_email.strip().lower()
        if user_id is not None or ignored:
            locked_emails.add(normalized_email)
        if user_id is not None and not ignored and user_id in member_ids:
            known_mapped_emails[normalized_email] = user_id
    return team_members, known_mapped_emails, locked_emails


def persist_authorship_analysis(
    session: Session,
    *,
    repository_id: uuid.UUID,
    team_id: uuid.UUID,
    analysis: CheckoutAnalysis,
    unit_metrics: Mapping[UnitKey, UnitMetrics] | None = None,
    commits: Sequence[LocalCommit] = (),
    github_meta: GitHubRepoMetadata | None = None,
    github_users: GitHubUserBatch | None = None,
) -> None:
    """Replace RepositoryFile, FunctionUnit, and Authorship rows and upsert GitAliases.

    Runs inside the caller's transaction without committing so the import job commits
    atomically only after analysis succeeds.
    """
    existing_aliases = list(
        session.scalars(select(GitAlias).where(GitAlias.team_id == team_id).with_for_update()).all()
    )
    by_email = {alias.git_email: alias for alias in existing_aliases}

    member_rows = session.execute(
        select(User.id, User.email, User.github_login)
        .join(TeamMember, TeamMember.user_id == User.id)
        .where(TeamMember.team_id == team_id)
    ).all()
    team_members = [
        TeamMemberIdentity(
            user_id=user_id,
            email=email.strip().lower(),
            github_login=github_login,
        )
        for user_id, email, github_login in member_rows
    ]
    member_ids = {member.user_id for member in team_members}
    member_by_email = {member.email: member.user_id for member in team_members}

    known_email_to_user = dict(member_by_email)
    for existing in existing_aliases:
        if existing.user_id is not None and not existing.ignored and existing.user_id in member_ids:
            known_email_to_user[existing.git_email] = existing.user_id

    candidate_noreply_emails = [
        discovered.email
        for discovered in analysis.authors
        if (
            (existing := by_email.get(discovered.email)) is None
            or (existing.user_id is None and not existing.ignored)
        )
    ]
    noreply_matches, _ = (
        resolve_noreply_emails(
            candidate_noreply_emails,
            team_members=team_members,
            known_email_to_user=known_email_to_user,
            commits=commits,
            github_meta=github_meta,
            github_users=github_users,
        )
        if candidate_noreply_emails and (github_meta is not None or github_users is not None)
        else ({}, [])
    )

    seen_emails: set[str] = set()
    active_aliases: list[GitAlias] = []
    for discovered in analysis.authors:
        seen_emails.add(discovered.email)
        existing = by_email.get(discovered.email)
        if existing is not None:
            # Preserve existing manual user_id and ignored state across re-imports,
            # while auto-matching aliases that are still unmapped and not ignored.
            existing.git_name = discovered.name
            existing.commits = discovered.commits
            existing.lines = discovered.lines
            if existing.user_id is None and not existing.ignored:
                matched_user_id = member_by_email.get(discovered.email) or noreply_matches.get(
                    discovered.email
                )
                if matched_user_id is not None:
                    existing.user_id = matched_user_id
            active_aliases.append(existing)
        else:
            # Auto-match newly discovered emails that exactly match a team member's email
            # or an unambiguous GitHub noreply account.
            # Auto-matching does not write an AuditLog row (AuditLog records manual edits).
            mapped_user_id = member_by_email.get(discovered.email) or noreply_matches.get(
                discovered.email
            )
            new_alias = GitAlias(
                team_id=team_id,
                user_id=mapped_user_id,
                git_email=discovered.email,
                git_name=discovered.name,
                ignored=False,
                commits=discovered.commits,
                lines=discovered.lines,
            )
            session.add(new_alias)
            active_aliases.append(new_alias)

    for existing in existing_aliases:
        if existing.git_email in seen_emails:
            continue
        if existing.user_id is None and not existing.ignored:
            session.delete(existing)
        else:
            existing.commits = 0
            existing.lines = 0
            active_aliases.append(existing)

    session.flush()
    email_to_user = {
        alias.git_email: alias.user_id
        for alias in active_aliases
        if alias.user_id is not None and not alias.ignored
    }

    session.execute(delete(FunctionUnit).where(FunctionUnit.repository_id == repository_id))
    session.execute(delete(RepositoryFile).where(RepositoryFile.repository_id == repository_id))
    session.flush()

    unit_pairs: list[tuple[FunctionUnit, list[str | None]]] = []
    for analysed in analysis.files:
        session.add(
            RepositoryFile(
                repository_id=repository_id,
                file_path=analysed.path,
                language=analysed.language,
                best_effort=analysed.best_effort,
                skip_reason=None,
                line_count=analysed.line_count,
                content=analysed.content,
                line_emails=encode_line_emails(analysed.line_emails),
            )
        )
        for unit in analysed.units:
            metrics = unit_metrics.get(unit_key(unit)) if unit_metrics is not None else None
            unit_row = FunctionUnit(
                repository_id=repository_id,
                file_path=unit.file_path,
                language=unit.language,
                kind=unit.kind,
                best_effort=unit.best_effort,
                name=unit.name,
                start_line=unit.start_line,
                end_line=unit.end_line,
                complexity=metrics.complexity if metrics is not None else None,
                churn=metrics.churn if metrics is not None else 0,
                late_commit=metrics.late_commit if metrics is not None else False,
            )
            session.add(unit_row)
            unit_pairs.append((unit_row, analysed.line_emails))

    for skipped in analysis.skipped_files:
        session.add(
            RepositoryFile(
                repository_id=repository_id,
                file_path=skipped.path,
                language=None,
                best_effort=False,
                skip_reason=skipped.reason,
                line_count=0,
                content=None,
                line_emails=None,
            )
        )

    session.flush()

    for unit_row, line_emails in unit_pairs:
        for user_id, lines, share in compute_unit_shares(
            unit_row.start_line,
            unit_row.end_line,
            line_emails,
            email_to_user,
        ):
            session.add(
                Authorship(
                    function_id=unit_row.id,
                    user_id=user_id,
                    lines=lines,
                    share=share,
                    claimed=False,
                )
            )


def _merge_saved_github_metadata(
    existing_checks: Sequence[CommitCheck],
    new_meta: GitHubRepoMetadata | None,
) -> GitHubRepoMetadata | None:
    """Keep previously saved GitHub push/login data when a re-import returns empty values."""
    if not existing_checks:
        return new_meta

    merged = GitHubRepoMetadata(
        commits=dict(new_meta.commits) if new_meta else {},
        pulls_by_merge_sha=dict(new_meta.pulls_by_merge_sha) if new_meta else {},
        pushes_by_sha=dict(new_meta.pushes_by_sha) if new_meta else {},
        push_ranges=list(new_meta.push_ranges) if new_meta else [],
        partial=new_meta.partial if new_meta else False,
    )
    for saved in existing_checks:
        sha = saved.commit_sha
        if saved.github_author_login or saved.verified_github_web:
            existing_commit = merged.commits.get(sha)
            if existing_commit is None:
                merged.commits[sha] = GitHubCommitInfo(
                    sha=sha,
                    author_login=saved.github_author_login,
                    committer_login="web-flow" if saved.verified_github_web else None,
                )
            elif existing_commit.committer_login is None and saved.verified_github_web:
                merged.commits[sha] = GitHubCommitInfo(
                    sha=sha,
                    author_login=existing_commit.author_login or saved.github_author_login,
                    committer_login="web-flow",
                )
        if saved.pr_author_login and sha not in merged.pulls_by_merge_sha:
            merged.pulls_by_merge_sha[sha] = GitHubPullInfo(
                merge_commit_sha=sha,
                author_login=saved.pr_author_login,
                merged_at=saved.pushed_at,
            )
        if saved.pushed_at is not None or saved.pusher_login is not None:
            current = merged.pushes_by_sha.get(sha)
            if current is None:
                merged.pushes_by_sha[sha] = GitHubPushInfo(
                    sha=sha,
                    pusher_login=saved.pusher_login,
                    pushed_at=saved.pushed_at,
                )
            else:
                kept_time = current.pushed_at
                if saved.pushed_at is not None and (
                    kept_time is None or saved.pushed_at < kept_time
                ):
                    kept_time = saved.pushed_at
                merged.pushes_by_sha[sha] = GitHubPushInfo(
                    sha=sha,
                    pusher_login=current.pusher_login or saved.pusher_login,
                    pushed_at=kept_time,
                )

    return merged if merged.has_data() else None


def persist_integrity_and_comment_flags(
    session: Session,
    *,
    repository_id: uuid.UUID,
    team_id: uuid.UUID,
    deadline: datetime,
    analysis: CheckoutAnalysis,
    commits: Sequence[LocalCommit],
    github_meta: GitHubRepoMetadata | None = None,
) -> None:
    """Replace CommitCheck rows and M4 AnalysisFlag rows inside the caller's transaction."""
    email_to_user = _active_email_map(session, team_id)
    analysed_paths = {file_item.path for file_item in analysis.files}

    existing_checks = list(
        session.scalars(select(CommitCheck).where(CommitCheck.repository_id == repository_id)).all()
    )
    merged_github = _merge_saved_github_metadata(existing_checks, github_meta)

    evaluated, integrity_flags = evaluate_commits(
        commits,
        deadline=deadline,
        github=merged_github,
        email_to_user=email_to_user,
        analysed_paths=analysed_paths,
    )
    comment_flags = scan_files_for_instruction_comments(
        analysis.files,
        email_to_user=email_to_user,
    )

    session.execute(delete(CommitCheck).where(CommitCheck.repository_id == repository_id))
    session.execute(
        delete(AnalysisFlag).where(
            AnalysisFlag.repository_id == repository_id,
            AnalysisFlag.type.in_(("commit_mismatch", "late_push", "instruction_comment")),
            AnalysisFlag.source == "analysis",
        )
    )
    session.flush()

    for commit in evaluated:
        session.add(
            CommitCheck(
                repository_id=repository_id,
                commit_sha=commit.sha,
                file_path=commit.file_path,
                author_email=commit.author_email,
                committer_email=commit.committer_email,
                committed_at=commit.committed_at,
                github_author_login=commit.github_author_login,
                pr_author_login=commit.pr_author_login,
                pusher_login=commit.pusher_login,
                pushed_at=commit.pushed_at,
                squash_merge=commit.squash_merge,
                verified_github_web=commit.verified_github_web,
                github_merge=commit.github_merge,
                mismatch=commit.mismatch,
            )
        )

    for flag in integrity_flags:
        session.add(
            AnalysisFlag(
                repository_id=repository_id,
                user_id=flag.user_id,
                type=flag.type,
                file_path=flag.file_path,
                line=None,
                detail=flag.detail,
                source="analysis",
            )
        )

    for cflag in comment_flags:
        session.add(
            AnalysisFlag(
                repository_id=repository_id,
                user_id=cflag.user_id,
                type="instruction_comment",
                file_path=cflag.file_path,
                line=cflag.line,
                detail=cflag.detail,
                source="analysis",
            )
        )


def recompute_repository_integrity_flags(
    session: Session,
    *,
    repository_id: uuid.UUID,
    team_id: uuid.UUID,
    deadline: datetime,
) -> None:
    """Recompute M4 commit_mismatch, late_push, and instruction_comment user links from DB.

    Called when Git author mappings change on L7 or a student is removed/moved, without
    re-cloning the repository. Does not touch low_contribution or question_generation flags.
    """
    email_to_user = _active_email_map(session, team_id)

    checks = list(
        session.scalars(select(CommitCheck).where(CommitCheck.repository_id == repository_id)).all()
    )
    existing_commit_flags = list(
        session.scalars(
            select(AnalysisFlag).where(
                AnalysisFlag.repository_id == repository_id,
                AnalysisFlag.type.in_(("commit_mismatch", "late_push")),
                AnalysisFlag.source == "analysis",
            )
        ).all()
    )
    file_paths_by_short_sha: dict[str, str | None] = {}
    for flag in existing_commit_flags:
        # Detail starts with "Commit <7-char sha> ..."
        parts = flag.detail.split()
        if len(parts) >= 2 and parts[0] == "Commit":
            file_paths_by_short_sha[parts[1].lower()] = flag.file_path

    if checks:
        snapshots = [
            CommitCheckSnapshot(
                commit_sha=c.commit_sha,
                file_path=c.file_path,
                author_email=c.author_email,
                committer_email=c.committer_email,
                committed_at=c.committed_at,
                github_author_login=c.github_author_login,
                pr_author_login=c.pr_author_login,
                pusher_login=c.pusher_login,
                pushed_at=c.pushed_at,
                squash_merge=c.squash_merge,
                verified_github_web=c.verified_github_web,
                github_merge=c.github_merge,
            )
            for c in checks
        ]
        mismatches, integrity_flags = flags_from_commit_checks(
            snapshots,
            deadline=deadline,
            email_to_user=email_to_user,
            existing_file_paths=file_paths_by_short_sha,
        )
        for check in checks:
            check.mismatch = mismatches[check.commit_sha]
            # Rows imported before file_path existed: keep the flag's file before it is deleted.
            if check.file_path is None:
                check.file_path = file_paths_by_short_sha.get(check.commit_sha[:7])

        session.execute(
            delete(AnalysisFlag).where(
                AnalysisFlag.repository_id == repository_id,
                AnalysisFlag.type.in_(("commit_mismatch", "late_push")),
                AnalysisFlag.source == "analysis",
            )
        )
        for flag in integrity_flags:
            session.add(
                AnalysisFlag(
                    repository_id=repository_id,
                    user_id=flag.user_id,
                    type=flag.type,
                    file_path=flag.file_path,
                    line=None,
                    detail=flag.detail,
                    source="analysis",
                )
            )

    comment_flags = list(
        session.scalars(
            select(AnalysisFlag).where(
                AnalysisFlag.repository_id == repository_id,
                AnalysisFlag.type == "instruction_comment",
                AnalysisFlag.source == "analysis",
            )
        ).all()
    )
    if comment_flags:
        paths = {f.file_path for f in comment_flags if f.file_path is not None}
        repo_files = (
            session.scalars(
                select(RepositoryFile).where(
                    RepositoryFile.repository_id == repository_id,
                    RepositoryFile.file_path.in_(paths),
                )
            ).all()
            if paths
            else []
        )
        emails_by_path = {rf.file_path: decode_line_emails(rf.line_emails) for rf in repo_files}
        for cflag in comment_flags:
            if cflag.file_path is None or cflag.line is None:
                continue
            line_emails = emails_by_path.get(cflag.file_path, [])
            idx = cflag.line - 1
            email = line_emails[idx] if 0 <= idx < len(line_emails) else None
            cflag.user_id = email_to_user.get(email) if email else None


def recompute_repository_authorship(
    session: Session,
    *,
    repository_id: uuid.UUID,
    team_id: uuid.UUID,
) -> None:
    """Recompute all Authorship rows for `repository_id` from stored file blame & GitAliases."""
    email_to_user = _active_email_map(session, team_id)

    repo_files = session.scalars(
        select(RepositoryFile).where(
            RepositoryFile.repository_id == repository_id,
            RepositoryFile.skip_reason.is_(None),
        )
    ).all()
    line_emails_by_path = {rf.file_path: decode_line_emails(rf.line_emails) for rf in repo_files}

    units = list(
        session.scalars(
            select(FunctionUnit).where(FunctionUnit.repository_id == repository_id)
        ).all()
    )
    if not units:
        return

    unit_ids = [unit.id for unit in units]
    session.execute(delete(Authorship).where(Authorship.function_id.in_(unit_ids)))
    session.flush()

    for unit in units:
        line_emails = line_emails_by_path.get(unit.file_path, [])
        for user_id, lines, share in compute_unit_shares(
            unit.start_line,
            unit.end_line,
            line_emails,
            email_to_user,
        ):
            session.add(
                Authorship(
                    function_id=unit.id,
                    user_id=user_id,
                    lines=lines,
                    share=share,
                    claimed=False,
                )
            )


def _ordered_team_aliases(session: Session, team_id: uuid.UUID) -> list[GitAuthor]:
    aliases = session.scalars(
        select(GitAlias)
        .where(GitAlias.team_id == team_id)
        .order_by(GitAlias.lines.desc(), GitAlias.commits.desc(), GitAlias.git_email.asc())
    ).all()
    return [_alias_to_schema(alias) for alias in aliases]


def list_repository_authors(
    session: Session,
    user: User,
    repository_id: uuid.UUID,
) -> list[GitAuthor]:
    """GET /repositories/{id}/authors: every Git identity discovered for the team's repo."""
    _, team, _, _ = _get_repo_context(session, user, repository_id, "read")
    return _ordered_team_aliases(session, team.id)


def save_repository_authors(
    session: Session,
    user: User,
    repository_id: uuid.UUID,
    payload: SaveAuthorsRequest,
    settings: Settings,
) -> list[GitAuthor]:
    """PUT /repositories/{id}/authors: save mappings, audit, and recompute shares/hotspots."""
    from vivacode.services.repositories import has_active_import_job

    repo, team, assignment, course = _get_repo_context(
        session,
        user,
        repository_id,
        "write",
        for_update=True,
    )
    if has_active_import_job(session, repo.id):
        raise AppError(
            "conflict",
            "Cannot update author mappings while an import is in progress.",
        )

    aliases = list(
        session.scalars(select(GitAlias).where(GitAlias.team_id == team.id).with_for_update()).all()
    )
    aliases_by_id = {alias.id: alias for alias in aliases}

    member_ids = set(
        session.scalars(select(TeamMember.user_id).where(TeamMember.team_id == team.id)).all()
    )

    for item in payload.authors:
        if item.id not in aliases_by_id:
            raise _not_found()
        if item.user_id is not None and item.user_id not in member_ids:
            raise AppError(
                "validation_error",
                "Invalid request.",
                fields={"authors": "Selected student is not a member of this team."},
            )

    changed = False
    for item in payload.authors:
        alias = aliases_by_id[item.id]
        if alias.user_id == item.user_id and alias.ignored == item.ignored:
            continue
        before = {
            "user_id": str(alias.user_id) if alias.user_id is not None else None,
            "ignored": alias.ignored,
        }
        after = {
            "user_id": str(item.user_id) if item.user_id is not None else None,
            "ignored": item.ignored,
        }
        alias.user_id = item.user_id
        alias.ignored = item.ignored
        write_audit(
            session,
            course_id=course.id,
            actor_id=user.id,
            entity="GitAlias",
            entity_id=alias.id,
            action="map_author",
            before=before,
            after=after,
        )
        changed = True

    if changed:
        recompute_repository_authorship(session, repository_id=repo.id, team_id=team.id)
        if repo.analysed_at is not None:
            recompute_repository_integrity_flags(
                session,
                repository_id=repo.id,
                team_id=team.id,
                deadline=assignment.deadline,
            )
            recompute_repository_hotspots(
                session,
                repository_id=repo.id,
                team_id=team.id,
                settings=settings,
            )

    session.commit()
    logger.info("Saved author mappings repository_id=%s changed=%s", repo.id, changed)
    return _ordered_team_aliases(session, team.id)


def _compute_file_shares(
    line_emails: list[str | None],
    email_to_user: dict[str, uuid.UUID],
    student_line_totals: Counter[uuid.UUID],
) -> list[OwnershipPart]:
    countable = sum(1 for email in line_emails if email is not None)
    if countable == 0:
        return []
    counts: Counter[uuid.UUID] = Counter()
    for email in line_emails:
        if email is None:
            continue
        uid = email_to_user.get(email)
        if uid is not None:
            counts[uid] += 1
            student_line_totals[uid] += 1

    parts = [
        OwnershipPart(user_id=uid, percent=round(count * 100.0 / countable, 2))
        for uid, count in counts.items()
        if count > 0
    ]
    return _sorted_ownership_parts(parts)


def get_repository_authorship(
    session: Session,
    user: User,
    repository_id: uuid.UUID,
    *,
    file_path: str | None = None,
) -> AuthorshipOverview | FileAuthorship:
    """GET /repositories/{id}/authorship (overview or single-file view with ?file=)."""
    repo, team, _, _ = _get_repo_context(session, user, repository_id, "read")
    if repo.analysed_at is None or repo.commit_sha is None or repo.commit_committed_at is None:
        raise AppError("conflict", "Repository has not been analysed yet.")

    email_to_user = _active_email_map(session, team.id)

    if file_path is not None:
        return _build_file_authorship(session, repo.id, file_path, email_to_user)

    return _build_authorship_overview(session, repo, team.id, email_to_user)


def _build_authorship_overview(
    session: Session,
    repo: Repository,
    team_id: uuid.UUID,
    email_to_user: dict[str, uuid.UUID],
) -> AuthorshipOverview:
    assert repo.commit_sha is not None and repo.commit_committed_at is not None

    member_rows = session.execute(
        select(User.id, User.display_name)
        .join(TeamMember, TeamMember.user_id == User.id)
        .where(TeamMember.team_id == team_id)
        .order_by(func.lower(User.display_name), User.email)
    ).all()
    members = [AuthorshipMember(id=uid, name=name) for uid, name in member_rows]
    roster_ids = [m.id for m in members]

    repo_files = list(
        session.scalars(select(RepositoryFile).where(RepositoryFile.repository_id == repo.id)).all()
    )
    repo_files.sort(key=lambda rf: _dir_and_base(rf.file_path))

    student_lines: Counter[uuid.UUID] = Counter()
    file_summaries: list[AuthorshipFileSummary] = []
    analysed_file_count = 0
    analysed_line_total = 0

    for rf in repo_files:
        if rf.skip_reason is not None:
            file_summaries.append(
                AuthorshipFileSummary(
                    path=rf.file_path,
                    lines=0,
                    shares=[],
                    language=None,
                    best_effort=False,
                    skip_reason=cast(SkippedFileReason, rf.skip_reason),
                )
            )
            continue

        analysed_file_count += 1
        analysed_line_total += rf.line_count
        line_emails = decode_line_emails(rf.line_emails)
        shares = _compute_file_shares(line_emails, email_to_user, student_lines)
        file_summaries.append(
            AuthorshipFileSummary(
                path=rf.file_path,
                lines=rf.line_count,
                shares=shares,
                language=rf.language,
                best_effort=rf.best_effort,
                skip_reason=None,
            )
        )

    authorship_rows = session.execute(
        select(Authorship.function_id, Authorship.user_id, Authorship.lines, Authorship.share)
        .join(FunctionUnit, FunctionUnit.id == Authorship.function_id)
        .where(FunctionUnit.repository_id == repo.id)
    ).all()

    by_function: dict[uuid.UUID, list[tuple[uuid.UUID, int, Decimal]]] = defaultdict(list)
    for fn_id, uid, lines, share in authorship_rows:
        by_function[fn_id].append((uid, lines, share))

    owned_counts: Counter[uuid.UUID] = Counter()
    shared_counts: Counter[uuid.UUID] = Counter()
    for entries in by_function.values():
        owners = [uid for uid, _, share in entries if share >= OWNERSHIP_THRESHOLD]
        if owners:
            owned_counts[owners[0]] += 1
        else:
            for uid, lines, _ in entries:
                if lines > 0:
                    shared_counts[uid] += 1

    ordered_student_ids = list(roster_ids)
    seen_ids = set(ordered_student_ids)
    extra_ids = (set(student_lines) | set(owned_counts) | set(shared_counts)) - seen_ids
    ordered_student_ids.extend(sorted(extra_ids, key=str))

    students = [
        AuthorshipStudentStats(
            user_id=uid,
            lines=student_lines.get(uid, 0),
            owned=owned_counts.get(uid, 0),
            shared=shared_counts.get(uid, 0),
        )
        for uid in ordered_student_ids
    ]

    return AuthorshipOverview(
        commit=AssessedCommit(sha=repo.commit_sha, committed_at=repo.commit_committed_at),
        totals=AuthorshipTotals(files=analysed_file_count, lines=analysed_line_total),
        members=members,
        files=file_summaries,
        students=students,
    )


def _build_file_authorship(
    session: Session,
    repository_id: uuid.UUID,
    file_path: str,
    email_to_user: dict[str, uuid.UUID],
) -> FileAuthorship:
    repo_file = session.scalar(
        select(RepositoryFile).where(
            RepositoryFile.repository_id == repository_id,
            RepositoryFile.file_path == file_path,
        )
    )
    if repo_file is None:
        raise _not_found()

    if repo_file.skip_reason is not None:
        return FileAuthorship(
            path=repo_file.file_path,
            language=None,
            best_effort=False,
            skip_reason=cast(SkippedFileReason, repo_file.skip_reason),
            code="",
            line_authors=[],
            functions=[],
        )

    line_emails = decode_line_emails(repo_file.line_emails)
    line_authors = [
        email_to_user.get(email) if email is not None else None for email in line_emails
    ]

    units = list(
        session.scalars(
            select(FunctionUnit)
            .where(
                FunctionUnit.repository_id == repository_id,
                FunctionUnit.file_path == file_path,
            )
            .order_by(FunctionUnit.start_line.asc(), FunctionUnit.end_line.asc(), FunctionUnit.name)
        ).all()
    )

    authorship_by_unit: dict[uuid.UUID, list[Authorship]] = defaultdict(list)
    if units:
        rows = session.scalars(
            select(Authorship).where(Authorship.function_id.in_([u.id for u in units]))
        ).all()
        for row in rows:
            authorship_by_unit[row.function_id].append(row)

    functions_out: list[FileFunctionAuthorship] = []
    for unit in units:
        rows = authorship_by_unit.get(unit.id, [])
        owner: uuid.UUID | None = None
        parts: list[OwnershipPart] = []
        for row in rows:
            if row.share >= OWNERSHIP_THRESHOLD:
                owner = row.user_id
            if row.lines > 0:
                parts.append(
                    OwnershipPart(
                        user_id=row.user_id,
                        percent=round(float(row.share) * 100.0, 2),
                    )
                )
        functions_out.append(
            FileFunctionAuthorship(
                id=unit.id,
                name=unit.name,
                kind=cast(FunctionUnitKind, unit.kind),
                best_effort=unit.best_effort,
                start_line=unit.start_line,
                end_line=unit.end_line,
                owner=owner,
                shares=_sorted_ownership_parts(parts),
            )
        )

    return FileAuthorship(
        path=repo_file.file_path,
        language=repo_file.language,
        best_effort=repo_file.best_effort,
        skip_reason=None,
        code=repo_file.content or "",
        line_authors=line_authors,
        functions=functions_out,
    )
