"""add accommodation table, analysis flag source and turn question foreign key

Revision ID: 3c5e8f1a9b20
Revises: 7a2be89c1d34
Create Date: 2026-12-13 10:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "3c5e8f1a9b20"
down_revision: str | Sequence[str] | None = "7a2be89c1d34"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "analysis_flag",
        sa.Column("source", sa.Text(), server_default=sa.text("'analysis'"), nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_analysis_flag_source"),
        "analysis_flag",
        "source IN ('analysis', 'question_generation')",
    )
    # Flags the question-generation job raised before this column existed all
    # start with the same sentence (services/questions.py, _record_low_question_count).
    op.execute(
        "UPDATE analysis_flag SET source = 'question_generation' "
        "WHERE type = 'low_contribution' AND detail LIKE 'Only % valid questions could be built%'"
    )

    # Design section 11: a turn keeps its row if its question is deleted.
    op.create_foreign_key(
        op.f("fk_turn_question_id_question"),
        "turn",
        "question",
        ["question_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.create_table(
        "accommodation",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("assignment_id", sa.Uuid(), nullable=False),
        sa.Column("extra_time_pct", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("extended_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("text_mode", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("short_viva_questions", sa.SmallInteger(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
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
            "extra_time_pct BETWEEN 0 AND 100",
            name=op.f("ck_accommodation_extra_time_pct"),
        ),
        sa.CheckConstraint(
            "short_viva_questions IS NULL OR short_viva_questions BETWEEN 3 AND 7",
            name=op.f("ck_accommodation_short_viva_questions"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["user.id"],
            name=op.f("fk_accommodation_user_id_user"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["assignment_id"],
            ["assignment.id"],
            name=op.f("fk_accommodation_assignment_id_assignment"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accommodation")),
        sa.UniqueConstraint(
            "user_id",
            "assignment_id",
            name=op.f("uq_accommodation_user_id_assignment_id"),
        ),
    )
    op.create_index(op.f("ix_accommodation_user_id"), "accommodation", ["user_id"], unique=False)
    op.create_index(
        op.f("ix_accommodation_assignment_id"), "accommodation", ["assignment_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_accommodation_assignment_id"), table_name="accommodation")
    op.drop_index(op.f("ix_accommodation_user_id"), table_name="accommodation")
    op.drop_table("accommodation")
    op.drop_constraint(op.f("fk_turn_question_id_question"), "turn", type_="foreignkey")
    op.drop_constraint(op.f("ck_analysis_flag_source"), "analysis_flag", type_="check")
    op.drop_column("analysis_flag", "source")
