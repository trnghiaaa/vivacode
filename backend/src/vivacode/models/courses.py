import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from vivacode.models.base import Base
from vivacode.schemas.assignments import default_assignment_settings

COURSE_DATA_MODES: tuple[str, ...] = ("demo", "real")
COURSE_MEMBER_ROLES: tuple[str, ...] = ("lecturer", "tutor", "student")


class Course(Base):
    """A course run by its owner; everything else hangs off it and is deleted with it."""

    __tablename__ = "course"
    __table_args__ = (CheckConstraint("data_mode IN ('demo', 'real')", name="data_mode"),)

    name: Mapped[str] = mapped_column(Text, nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    term: Mapped[str] = mapped_column(Text, nullable=False)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    data_mode: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="demo",
        server_default=text("'demo'"),
    )
    # Audio, transcripts and clones are deleted on this date (6 months by default).
    retention_until: Mapped[date] = mapped_column(
        Date,
        nullable=False,
        server_default=text("(CURRENT_DATE + INTERVAL '6 months')"),
    )


class CourseMember(Base):
    """A user's role in one course. A lecturer member is a co-owner."""

    __tablename__ = "course_member"
    __table_args__ = (
        CheckConstraint("role IN ('lecturer', 'tutor', 'student')", name="role"),
        UniqueConstraint("course_id", "user_id"),
    )

    course_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("course.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role: Mapped[str] = mapped_column(Text, nullable=False)
    student_number: Mapped[str | None] = mapped_column(Text, nullable=True)


class Assignment(Base):
    """An assignment with its viva window and settings (shape in schemas/assignments.py)."""

    __tablename__ = "assignment"
    __table_args__ = (CheckConstraint("viva_opens_at < viva_closes_at", name="viva_window"),)

    course_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("course.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    viva_opens_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    viva_closes_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    vivas_opened_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    settings: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=default_assignment_settings,
    )
    settings_locked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )


class Team(Base):
    """A team of students within one assignment."""

    __tablename__ = "team"
    __table_args__ = (UniqueConstraint("assignment_id", "name"),)

    assignment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("assignment.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)


class TeamMember(Base):
    """A student in a team. assignment_id is copied from the team so a student
    can be in only one team per assignment."""

    __tablename__ = "team_member"
    __table_args__ = (UniqueConstraint("assignment_id", "user_id"),)

    team_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("team.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    assignment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("assignment.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
