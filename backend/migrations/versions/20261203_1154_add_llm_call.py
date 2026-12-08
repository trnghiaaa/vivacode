"""add LLM provider call log

Revision ID: 18c4f087a921
Revises: ecd39c60d989
Create Date: 2026-12-03 11:54:00.000000+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "18c4f087a921"
down_revision: str | Sequence[str] | None = "ecd39c60d989"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "llm_call",
        sa.Column("task", sa.Text(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("course_id", sa.Uuid(), nullable=True),
        sa.Column("session_id", sa.Uuid(), nullable=True),
        sa.Column("audio_seconds", sa.Numeric(precision=6, scale=2), nullable=True),
        sa.Column("prompt_version", sa.Text(), nullable=True),
        sa.Column("tokens_in", sa.Integer(), nullable=True),
        sa.Column("tokens_out", sa.Integer(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("ok", sa.Boolean(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("id", sa.Uuid(), server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "task IN ('question_generation', 'follow_up_decision', 'scoring', 'transcription')",
            name=op.f("ck_llm_call_task"),
        ),
        sa.CheckConstraint(
            "provider IN ('fake', 'groq', 'gemini', 'vertex')",
            name=op.f("ck_llm_call_provider"),
        ),
        sa.CheckConstraint(
            "tokens_in IS NULL OR tokens_in >= 0",
            name=op.f("ck_llm_call_tokens_in"),
        ),
        sa.CheckConstraint(
            "tokens_out IS NULL OR tokens_out >= 0",
            name=op.f("ck_llm_call_tokens_out"),
        ),
        sa.CheckConstraint("latency_ms >= 0", name=op.f("ck_llm_call_latency_ms")),
        sa.CheckConstraint(
            "audio_seconds IS NULL OR audio_seconds >= 0",
            name=op.f("ck_llm_call_audio_seconds"),
        ),
        sa.ForeignKeyConstraint(
            ["course_id"],
            ["course.id"],
            name=op.f("fk_llm_call_course_id_course"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["viva_session.id"],
            name=op.f("fk_llm_call_session_id_viva_session"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_llm_call")),
    )
    op.create_index(
        op.f("ix_llm_call_course_id_created_at"),
        "llm_call",
        ["course_id", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_llm_call_provider_created_at"),
        "llm_call",
        ["provider", "created_at"],
        unique=False,
    )
    op.create_index(op.f("ix_llm_call_session_id"), "llm_call", ["session_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_llm_call_session_id"), table_name="llm_call")
    op.drop_index(op.f("ix_llm_call_provider_created_at"), table_name="llm_call")
    op.drop_index(op.f("ix_llm_call_course_id_created_at"), table_name="llm_call")
    op.drop_table("llm_call")
