import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from vivacode.models.base import Base

REPOSITORY_COMMIT_KINDS: tuple[str, ...] = ("before_deadline", "branch", "tag", "hash")
REPOSITORY_STATUSES: tuple[str, ...] = ("pending", "importing", "analysed", "failed")
FUNCTION_UNIT_KINDS: tuple[str, ...] = ("function", "block", "notebook_cell")
SKIPPED_FILE_REASONS: tuple[str, ...] = ("lfs", "submodule", "binary", "too_large")
ANALYSIS_FLAG_TYPES: tuple[str, ...] = (
    "commit_mismatch",
    "late_push",
    "instruction_comment",
    "low_contribution",
)
# Who raised an analysis flag: the repository analysis (authorship, hot-spot
# picker) or the question-generation job (fewer than 8 valid questions, M5).
ANALYSIS_FLAG_SOURCES: tuple[str, ...] = ("analysis", "question_generation")


class Repository(Base):
    """A team's GitHub repository, its chosen commit, and import status (M3, L7)."""

    __tablename__ = "repository"
    __table_args__ = (
        CheckConstraint("url LIKE 'https://github.com/%'", name="url_github_https"),
        CheckConstraint(
            "commit_ref_kind IN ('before_deadline', 'branch', 'tag', 'hash')",
            name="commit_ref_kind",
        ),
        CheckConstraint(
            "(commit_ref_kind = 'before_deadline' AND commit_ref IS NULL) OR "
            "(commit_ref_kind <> 'before_deadline' "
            "AND commit_ref IS NOT NULL AND length(trim(commit_ref)) > 0)",
            name="commit_ref_matches_kind",
        ),
        CheckConstraint(
            "status IN ('pending', 'importing', 'analysed', 'failed')",
            name="status",
        ),
    )

    team_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("team.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    url: Mapped[str] = mapped_column(Text, nullable=False)
    access_token_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    commit_ref_kind: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="before_deadline",
        server_default=text("'before_deadline'"),
    )
    commit_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    commit_sha: Mapped[str | None] = mapped_column(Text, nullable=True)
    commit_committed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    template_commit_sha: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="pending",
        server_default=text("'pending'"),
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    analysed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    exclude_patterns: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )
    vivaignore_patterns: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=text("'[]'::jsonb"),
    )


class GitAlias(Base):
    """A Git author identity seen in a team's repo, mapped to a student or ignored."""

    __tablename__ = "git_alias"
    __table_args__ = (
        CheckConstraint("NOT (ignored AND user_id IS NOT NULL)", name="ignored_unmapped"),
        CheckConstraint("git_email = lower(git_email)", name="git_email_lowercase"),
        UniqueConstraint("team_id", "git_email"),
    )

    team_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("team.id", ondelete="CASCADE"),
        nullable=False,
    )
    # Empty while unmapped or when ignored.
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    git_email: Mapped[str] = mapped_column(Text, nullable=False)
    git_name: Mapped[str] = mapped_column(Text, nullable=False)
    ignored: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    commits: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    lines: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )


class RepositoryFile(Base):
    """Analysed source file snapshot, per-line blame emails, or skipped-file entry (M4)."""

    __tablename__ = "repository_file"
    __table_args__ = (
        CheckConstraint(
            "skip_reason IS NULL OR skip_reason IN ('lfs', 'submodule', 'binary', 'too_large')",
            name="skip_reason",
        ),
        CheckConstraint("line_count >= 0", name="line_count_non_negative"),
        UniqueConstraint("repository_id", "file_path"),
    )

    repository_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("repository.id", ondelete="CASCADE"),
        nullable=False,
    )
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str | None] = mapped_column(Text, nullable=True)
    best_effort: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    skip_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    line_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    content: Mapped[str | None] = mapped_column(Text, nullable=True)
    line_emails: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)


class FunctionUnit(Base):
    """A parsed function, notebook cell, or 30-line fallback block in a repository (M4)."""

    __tablename__ = "function_unit"
    __table_args__ = (
        CheckConstraint("kind IN ('function', 'block', 'notebook_cell')", name="kind"),
        CheckConstraint("start_line >= 1", name="start_line_positive"),
        CheckConstraint("end_line >= start_line", name="end_line_after_start"),
        CheckConstraint("churn >= 0", name="churn_non_negative"),
        Index(None, "repository_id", "file_path"),
    )

    repository_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("repository.id", ondelete="CASCADE"),
        nullable=False,
    )
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    best_effort: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    start_line: Mapped[int] = mapped_column(Integer, nullable=False)
    end_line: Mapped[int] = mapped_column(Integer, nullable=False)
    complexity: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    churn: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    late_commit: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )


class Authorship(Base):
    """A student's line count and ownership share in one FunctionUnit (M4)."""

    __tablename__ = "authorship"
    __table_args__ = (
        CheckConstraint("lines >= 0", name="lines_non_negative"),
        CheckConstraint("share >= 0 AND share <= 1", name="share_range"),
        UniqueConstraint("function_id", "user_id"),
    )

    function_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("function_unit.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    lines: Mapped[int] = mapped_column(Integer, nullable=False)
    share: Mapped[Decimal] = mapped_column(Numeric(5, 4), nullable=False)
    claimed: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )


class HotSpot(Base):
    """A code unit picked as a viva hot spot for one student (M5)."""

    __tablename__ = "hot_spot"
    __table_args__ = (
        CheckConstraint("score >= 0 AND score <= 1", name="score_range"),
        CheckConstraint("rank >= 1", name="rank_positive"),
        UniqueConstraint("function_id", "user_id"),
    )

    function_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("function_unit.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    score: Mapped[Decimal] = mapped_column(Numeric(6, 3), nullable=False)
    rank: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    signals: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    late_commit: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )


class AnalysisFlag(Base):
    """A pre-viva flag raised on a repository or student during analysis (M4, M5)."""

    __tablename__ = "analysis_flag"
    __table_args__ = (
        CheckConstraint(
            "type IN ('commit_mismatch', 'late_push', 'instruction_comment', 'low_contribution')",
            name="type",
        ),
        CheckConstraint("line IS NULL OR line >= 1", name="line_positive"),
        CheckConstraint("source IN ('analysis', 'question_generation')", name="source"),
    )

    repository_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("repository.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    type: Mapped[str] = mapped_column(Text, nullable=False)
    file_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    detail: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="analysis",
        server_default=text("'analysis'"),
    )


class CommitCheck(Base):
    """Per-commit authorship integrity and push-timing record (M4, PBI-30)."""

    __tablename__ = "commit_check"
    __table_args__ = (UniqueConstraint("repository_id", "commit_sha"),)

    repository_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("repository.id", ondelete="CASCADE"),
        nullable=False,
    )
    commit_sha: Mapped[str] = mapped_column(Text, nullable=False)
    file_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    author_email: Mapped[str] = mapped_column(Text, nullable=False)
    committer_email: Mapped[str] = mapped_column(Text, nullable=False)
    committed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    github_author_login: Mapped[str | None] = mapped_column(Text, nullable=True)
    pr_author_login: Mapped[str | None] = mapped_column(Text, nullable=True)
    pusher_login: Mapped[str | None] = mapped_column(Text, nullable=True)
    pushed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    squash_merge: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    verified_github_web: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    github_merge: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    mismatch: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
