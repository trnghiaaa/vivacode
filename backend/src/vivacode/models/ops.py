import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Text, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from vivacode.models.base import Base


class AuditLog(Base):
    """Insert-only record of a staff action. Write rows with vivacode.audit.write_audit();
    the code never updates or deletes them. Keeps IDs and short labels only, never
    transcripts or code."""

    __tablename__ = "audit_log"
    __table_args__ = (Index(None, "course_id", "at"),)

    course_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("course.id", ondelete="CASCADE"),
        nullable=False,
    )
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    entity: Mapped[str] = mapped_column(Text, nullable=False)
    entity_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    before: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    after: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
    )


# Every email in design section 5, "Emails the system sends". Adding one means a
# migration that updates the check constraint (engineering guide 8.1).
EMAIL_TEMPLATES: tuple[str, ...] = (
    "student_invite",
    "staff_invite",
    "password_reset",
    "vivas_open",
    "viva_reopened",
    "viva_submitted",
    "reminder",
    "slot_confirmation",
    "ai_usage_warning",
    "invite_accepted",
    "consent_declined",
    "slot_cancelled",
    "technical_problem",
    "decision_ready",
    "appeal_sent",
    "slot_reminder",
    "confirm_email",
)
EMAIL_STATUSES: tuple[str, ...] = ("sent", "failed")


class EmailLog(Base):
    """One row for every email the app tries to send, sent or failed (design section 5)."""

    __tablename__ = "email_log"
    __table_args__ = (
        CheckConstraint(f"template IN {EMAIL_TEMPLATES!r}", name="template"),
        CheckConstraint(f"status IN {EMAIL_STATUSES!r}", name="status"),
    )

    to_email: Mapped[str] = mapped_column(Text, nullable=False)
    template: Mapped[str] = mapped_column(Text, nullable=False)
    # The record the email is about (invite, viva, user...); not a foreign key.
    related_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    course_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("course.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    status: Mapped[str] = mapped_column(Text, nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    sent_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
    )
