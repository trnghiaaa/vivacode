import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    Text,
)
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from vivacode.models.base import Base


class Question(Base):
    """A student's generated or lecturer-written question pool item (M6/M8)."""

    __tablename__ = "question"
    __table_args__ = (
        CheckConstraint("length(text) BETWEEN 10 AND 500", name="text_length"),
        CheckConstraint(
            "type IN ('explain', 'why', 'what_if', 'trace')",
            name="type",
        ),
        CheckConstraint("difficulty IN ('easy', 'medium', 'hard')", name="difficulty"),
        CheckConstraint("start_line >= 1", name="start_line_positive"),
        CheckConstraint("end_line >= start_line", name="end_line_after_start"),
        CheckConstraint("source IN ('ai', 'manual')", name="source"),
        CheckConstraint("status IN ('pool', 'selected', 'dropped')", name="status"),
        CheckConstraint(
            "jsonb_typeof(expected_points) = 'array' "
            "AND jsonb_array_length(expected_points) BETWEEN 2 AND 4",
            name="expected_points_count",
        ),
        CheckConstraint(
            "(show_line = false AND target_line IS NULL) OR "
            "(show_line = true AND target_line BETWEEN start_line AND end_line)",
            name="target_line_matches_show_line",
        ),
        CheckConstraint("attempts_used BETWEEN 0 AND 2", name="attempts_used"),
        Index(None, "user_id", "assignment_id", "status"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False,
    )
    assignment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("assignment.id", ondelete="CASCADE"),
        nullable=False,
    )
    hotspot_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("hot_spot.id", ondelete="SET NULL"),
        nullable=True,
    )
    text: Mapped[str] = mapped_column(Text, nullable=False)
    type: Mapped[str] = mapped_column(Text, nullable=False)
    difficulty: Mapped[str] = mapped_column(Text, nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    start_line: Mapped[int] = mapped_column(Integer, nullable=False)
    end_line: Mapped[int] = mapped_column(Integer, nullable=False)
    snippet: Mapped[str] = mapped_column(Text, nullable=False)
    expected_points: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False, server_default=sql_text("'ai'"))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=sql_text("'pool'"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    first_shown_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    show_line: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=sql_text("false"),
    )
    target_line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    validation_log: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=False,
        default=list,
        server_default=sql_text("'[]'::jsonb"),
    )
    attempts_used: Mapped[int] = mapped_column(
        SmallInteger,
        nullable=False,
        default=0,
        server_default=sql_text("0"),
    )
