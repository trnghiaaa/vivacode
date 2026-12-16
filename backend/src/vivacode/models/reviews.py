import uuid
from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from vivacode.models.base import Base

DECISION_OUTCOMES: tuple[str, ...] = ("accept", "needs_follow_up", "concern")
FLAG_TYPES: tuple[str, ...] = (
    "left_page",
    "slow_start",
    "long_pause",
    "no_answer",
    "delay_pattern",
    "left_fullscreen",
    "second_tab",
    "repeated_reloads",
    "line_miss",
    "short_answer",
    "silent_audio",
    "injection",
    "no_evidence",
    "low_confidence",
    "big_gap",
    "needs_audio_review",
    "second_voice",
    "incomplete",
)
FLAG_SEVERITIES: tuple[str, ...] = ("info", "review")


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


class Flag(Base):
    """Integrity or quality flag shown to staff on the review page (design section 11)."""

    __tablename__ = "flag"
    __table_args__ = (
        CheckConstraint(f"type IN {FLAG_TYPES!r}", name="type"),
        CheckConstraint(f"severity IN {FLAG_SEVERITIES!r}", name="severity"),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("viva_session.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    turn_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("turn.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    type: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="info",
        server_default=text("'info'"),
    )
    marked_not_useful: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
