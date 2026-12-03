import uuid

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, Index, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column

from vivacode.models.base import Base


class LLMCall(Base):
    """Metadata for one provider attempt; request and response content are never stored."""

    __tablename__ = "llm_call"
    __table_args__ = (
        CheckConstraint("tokens_in IS NULL OR tokens_in >= 0", name="tokens_in"),
        CheckConstraint("tokens_out IS NULL OR tokens_out >= 0", name="tokens_out"),
        CheckConstraint("latency_ms >= 0", name="latency_ms"),
        Index(None, "course_id", "created_at"),
    )

    task: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    prompt_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    course_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("course.id", ondelete="CASCADE"),
        nullable=True,
    )
    tokens_in: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tokens_out: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    success: Mapped[bool] = mapped_column(Boolean, nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
