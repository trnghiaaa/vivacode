import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from vivacode.models.base import Base

REPOSITORY_COMMIT_KINDS: tuple[str, ...] = ("before_deadline", "branch", "tag", "hash")
REPOSITORY_STATUSES: tuple[str, ...] = ("pending", "importing", "analysed", "failed")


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
