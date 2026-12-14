import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from vivacode.models.base import Base

DECISION_OUTCOMES: tuple[str, ...] = ("accept", "needs_follow_up", "concern")


class Decision(Base):
    """A reviewer's decision on a viva (M16). Changing it adds a row; the newest
    by `decided_at` is the current one (design section 10, Two staff decide)."""

    __tablename__ = "decision"
    __table_args__ = (
        CheckConstraint("outcome IN ('accept', 'needs_follow_up', 'concern')", name="outcome"),
        Index(None, "session_id", "decided_at"),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("viva_session.id", ondelete="CASCADE"),
        nullable=False,
    )
    reviewer_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    outcome: Mapped[str] = mapped_column(Text, nullable=False)
    # Shown to staff only.
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The decision the reviewer saw when saving; null for the first one.
    based_on_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("decision.id", ondelete="SET NULL"),
        nullable=True,
    )
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("now()"),
    )
