"""add score table

Revision ID: 9f1d3a7c5e62
Revises: c13ec9fa73b2
Create Date: 2026-12-17 09:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "9f1d3a7c5e62"
down_revision: str | Sequence[str] | None = "c13ec9fa73b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "score",
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("question_id", sa.Uuid(), nullable=True),
        sa.Column("criterion", sa.Text(), nullable=False),
        sa.Column("value", sa.SmallInteger(), nullable=False),
        sa.Column("evidence_quote", sa.Text(), nullable=True),
        sa.Column("confidence", sa.Text(), nullable=True),
        sa.Column("source", sa.Text(), server_default=sa.text("'ai'"), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("scored_by", sa.Uuid(), nullable=True),
        sa.Column("prompt_version", sa.Text(), nullable=True),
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
        sa.CheckConstraint("value BETWEEN 0 AND 3", name=op.f("ck_score_value")),
        sa.CheckConstraint(
            "confidence IS NULL OR confidence IN ('low', 'medium', 'high')",
            name=op.f("ck_score_confidence"),
        ),
        sa.CheckConstraint("source IN ('ai', 'human')", name=op.f("ck_score_source")),
        sa.CheckConstraint(
            "source = 'ai' OR note IS NOT NULL", name=op.f("ck_score_human_note_required")
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["viva_session.id"],
            name=op.f("fk_score_session_id_viva_session"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["question_id"],
            ["question.id"],
            name=op.f("fk_score_question_id_question"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["scored_by"],
            ["user.id"],
            name=op.f("fk_score_scored_by_user"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_score")),
    )
    op.create_index(
        op.f("ix_score_session_id_question_id_criterion"),
        "score",
        ["session_id", "question_id", "criterion"],
        unique=False,
    )
    op.create_index(op.f("ix_score_question_id"), "score", ["question_id"], unique=False)
    op.create_index(op.f("ix_score_scored_by"), "score", ["scored_by"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_score_scored_by"), table_name="score")
    op.drop_index(op.f("ix_score_question_id"), table_name="score")
    op.drop_index(op.f("ix_score_session_id_question_id_criterion"), table_name="score")
    op.drop_table("score")
