"""add question table

Revision ID: 7a2be89c1d34
Revises: d07a2804067e
Create Date: 2026-12-11 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "7a2be89c1d34"
down_revision: str | Sequence[str] | None = "d07a2804067e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "question",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("assignment_id", sa.Uuid(), nullable=False),
        sa.Column("hotspot_id", sa.Uuid(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("difficulty", sa.Text(), nullable=False),
        sa.Column("file_path", sa.Text(), nullable=False),
        sa.Column("start_line", sa.Integer(), nullable=False),
        sa.Column("end_line", sa.Integer(), nullable=False),
        sa.Column("snippet", sa.Text(), nullable=False),
        sa.Column("expected_points", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("source", sa.Text(), server_default=sa.text("'ai'"), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'pool'"), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_shown_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("show_line", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("target_line", sa.Integer(), nullable=True),
        sa.Column("prompt_version", sa.Text(), nullable=True),
        sa.Column(
            "validation_log",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("attempts_used", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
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
        sa.CheckConstraint("length(text) BETWEEN 10 AND 500", name=op.f("ck_question_text_length")),
        sa.CheckConstraint(
            "type IN ('explain', 'why', 'what_if', 'trace')", name=op.f("ck_question_type")
        ),
        sa.CheckConstraint(
            "difficulty IN ('easy', 'medium', 'hard')", name=op.f("ck_question_difficulty")
        ),
        sa.CheckConstraint("start_line >= 1", name=op.f("ck_question_start_line_positive")),
        sa.CheckConstraint("end_line >= start_line", name=op.f("ck_question_end_line_after_start")),
        sa.CheckConstraint("source IN ('ai', 'manual')", name=op.f("ck_question_source")),
        sa.CheckConstraint(
            "status IN ('pool', 'selected', 'dropped')", name=op.f("ck_question_status")
        ),
        sa.CheckConstraint(
            "jsonb_typeof(expected_points) = 'array' "
            "AND jsonb_array_length(expected_points) BETWEEN 2 AND 4",
            name=op.f("ck_question_expected_points_count"),
        ),
        sa.CheckConstraint(
            "(show_line = false AND target_line IS NULL) OR "
            "(show_line = true AND target_line BETWEEN start_line AND end_line)",
            name=op.f("ck_question_target_line_matches_show_line"),
        ),
        sa.CheckConstraint("attempts_used BETWEEN 0 AND 2", name=op.f("ck_question_attempts_used")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["user.id"], name=op.f("fk_question_user_id_user"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["assignment_id"],
            ["assignment.id"],
            name=op.f("fk_question_assignment_id_assignment"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["hotspot_id"],
            ["hot_spot.id"],
            name=op.f("fk_question_hotspot_id_hot_spot"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_question")),
    )
    op.create_index(
        op.f("ix_question_user_id_assignment_id_status"),
        "question",
        ["user_id", "assignment_id", "status"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_question_user_id_assignment_id_status"), table_name="question")
    op.drop_table("question")
