import uuid
from datetime import UTC, datetime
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
    func,
)
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from vivacode.models.base import Base

VIVA_STATES: tuple[str, ...] = (
    "not_open",
    "ready",
    "consent",
    "mic_check",
    "waiting",
    "question_shown",
    "thinking",
    "recording",
    "transcribing",
    "deciding",
    "interrupted",
    "paused",
    "scoring",
    "submitted",
    "reviewed",
    "reset",
    "expired",
    "declined",
    "cancelled",
)
VIVA_MODES: tuple[str, ...] = ("voice", "text")
PAUSED_REASONS: tuple[str, ...] = ("interruptions", "technical_problem")
RESET_TYPES: tuple[str, ...] = ("technical", "second_chance")
TURN_KINDS: tuple[str, ...] = ("question", "follow_up", "answer")
BROWSER_INTEGRITY_EVENT_TYPES: tuple[str, ...] = (
    "tab_hidden",
    "tab_visible",
    "blur",
    "focus",
    "fullscreen_exit",
    "reload",
)
INTEGRITY_EVENT_TYPES: tuple[str, ...] = (
    *BROWSER_INTEGRITY_EVENT_TYPES,
    "second_tab",
    "slow_start",
    "long_pause",
    "no_answer",
    "line_miss",
    "short_answer",
    "silent_audio",
    "second_voice",
    "injection",
    "sharing_stopped",
    "technical_problem",
)
INTEGRITY_EVENT_SOURCES: tuple[str, ...] = ("browser", "server")
MIC_CHECK_MAX_TRIES = 3


def _false() -> Mapped[bool]:
    return mapped_column(Boolean, nullable=False, default=False, server_default=sql_text("false"))


def _zero() -> Mapped[int]:
    return mapped_column(SmallInteger, nullable=False, default=0, server_default=sql_text("0"))


class VivaSession(Base):
    """One attempt at a viva by one student. State changes go through
    viva/state_machine.py (design section 10)."""

    __tablename__ = "viva_session"
    __table_args__ = (
        CheckConstraint(f"state IN {VIVA_STATES!r}", name="state"),
        CheckConstraint("attempt >= 1", name="attempt"),
        CheckConstraint("mode IN ('voice', 'text')", name="mode"),
        CheckConstraint(
            "paused_reason IN ('interruptions', 'technical_problem')",
            name="paused_reason",
        ),
        CheckConstraint("reset_type IN ('technical', 'second_chance')", name="reset_type"),
        CheckConstraint(
            f"mic_check_tries BETWEEN 0 AND {MIC_CHECK_MAX_TRIES}",
            name="mic_check_tries",
        ),
        UniqueConstraint("user_id", "assignment_id", "attempt"),
        Index(None, "assignment_id", "state"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False,
    )
    # Empty for practice vivas (S1).
    assignment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("assignment.id", ondelete="CASCADE"),
        nullable=True,
    )
    state: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="not_open",
        server_default=sql_text("'not_open'"),
    )
    attempt: Mapped[int] = mapped_column(
        SmallInteger,
        nullable=False,
        default=1,
        server_default=sql_text("1"),
    )
    is_practice: Mapped[bool] = _false()
    mode: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="voice",
        server_default=sql_text("'voice'"),
    )
    current_question: Mapped[int] = _zero()
    follow_ups_used: Mapped[int] = _zero()
    consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    consent_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Mic check (ST3): the clip is transcribed and discarded; only the result is kept.
    mic_check_tries: Mapped[int] = _zero()
    mic_check_transcript: Mapped[str | None] = mapped_column(Text, nullable=True)
    mic_check_confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    seb_used: Mapped[bool] = _false()
    queue_position: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    interruptions: Mapped[int] = _zero()
    interrupted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    active_tab_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    paused_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deadline_override: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    reset_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    reset_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    reset_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("user.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )


class Turn(Base):
    """One spoken line: a question, a follow-up or the answer to one."""

    __tablename__ = "turn"
    __table_args__ = (
        CheckConstraint("kind IN ('question', 'follow_up', 'answer')", name="kind"),
        UniqueConstraint("session_id", "seq"),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("viva_session.id", ondelete="CASCADE"),
        nullable=False,
    )
    question_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("question.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    reply_to_turn_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("turn.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    seq: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    text: Mapped[str | None] = mapped_column(Text, nullable=True)
    audio_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    audio_seconds: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    shown_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    answer_deadline: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    speech_start_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    longest_pause_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pauses_ms: Mapped[list[int] | None] = mapped_column(JSONB, nullable=True)
    silent: Mapped[bool] = _false()
    no_answer: Mapped[bool] = _false()
    needs_audio_review: Mapped[bool] = _false()
    clicked_line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    click_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    speakers: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    transcript_marked_inaccurate: Mapped[bool] = _false()


class IntegrityEvent(Base):
    """Raw browser or server integrity event logged during a viva (design section 11)."""

    __tablename__ = "integrity_event"
    __table_args__ = (
        CheckConstraint(f"type IN {INTEGRITY_EVENT_TYPES!r}", name="type"),
        CheckConstraint(f"source IN {INTEGRITY_EVENT_SOURCES!r}", name="source"),
        Index(None, "session_id", "at"),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("viva_session.id", ondelete="CASCADE"),
        nullable=False,
    )
    turn_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("turn.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    type: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    detail: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=sql_text("'{}'::jsonb"),
    )


class SurveyResponse(Base):
    """Optional pilot fairness survey submitted once after a viva (ST5, design section 11)."""

    __tablename__ = "survey_response"

    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("viva_session.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    answers: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
    )
