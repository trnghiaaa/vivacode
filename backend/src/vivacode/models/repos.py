import uuid

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Integer, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from vivacode.models.base import Base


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
