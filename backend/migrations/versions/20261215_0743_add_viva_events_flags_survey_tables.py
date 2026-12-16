"""add viva events flags survey tables

Revision ID: c13ec9fa73b2
Revises: 9d41c7e2b6a8
Create Date: 2026-12-15 07:43:49.262415+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c13ec9fa73b2"
down_revision: str | Sequence[str] | None = "9d41c7e2b6a8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "survey_response",
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("answers", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column(
            "submitted_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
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
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["viva_session.id"],
            name=op.f("fk_survey_response_session_id_viva_session"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_survey_response")),
        sa.UniqueConstraint("session_id", name=op.f("uq_survey_response_session_id")),
    )
    op.create_table(
        "flag",
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("turn_id", sa.Uuid(), nullable=True),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("severity", sa.Text(), server_default=sa.text("'info'"), nullable=False),
        sa.Column(
            "marked_not_useful", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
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
        sa.CheckConstraint("severity IN ('info', 'review')", name=op.f("ck_flag_severity")),
        sa.CheckConstraint(
            "type IN ('left_page', 'slow_start', 'long_pause', 'no_answer', 'delay_pattern', "
            "'left_fullscreen', 'second_tab', 'repeated_reloads', 'line_miss', 'short_answer', "
            "'silent_audio', 'injection', 'no_evidence', 'low_confidence', 'big_gap', "
            "'needs_audio_review', 'second_voice', 'incomplete')",
            name=op.f("ck_flag_type"),
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["viva_session.id"],
            name=op.f("fk_flag_session_id_viva_session"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["turn_id"], ["turn.id"], name=op.f("fk_flag_turn_id_turn"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_flag")),
    )
    op.create_index(op.f("ix_flag_session_id"), "flag", ["session_id"], unique=False)
    op.create_index(op.f("ix_flag_turn_id"), "flag", ["turn_id"], unique=False)
    op.create_table(
        "integrity_event",
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("turn_id", sa.Uuid(), nullable=True),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "detail",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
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
            "source IN ('browser', 'server')", name=op.f("ck_integrity_event_source")
        ),
        sa.CheckConstraint(
            "type IN ('tab_hidden', 'tab_visible', 'blur', 'focus', 'fullscreen_exit', "
            "'reload', 'second_tab', 'slow_start', 'long_pause', 'no_answer', 'line_miss', "
            "'short_answer', 'silent_audio', 'second_voice', 'injection', 'sharing_stopped', "
            "'technical_problem')",
            name=op.f("ck_integrity_event_type"),
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["viva_session.id"],
            name=op.f("fk_integrity_event_session_id_viva_session"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["turn_id"],
            ["turn.id"],
            name=op.f("fk_integrity_event_turn_id_turn"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_integrity_event")),
    )
    op.create_index(
        op.f("ix_integrity_event_session_id_at"),
        "integrity_event",
        ["session_id", "at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_integrity_event_turn_id"), "integrity_event", ["turn_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_integrity_event_turn_id"), table_name="integrity_event")
    op.drop_index(op.f("ix_integrity_event_session_id_at"), table_name="integrity_event")
    op.drop_table("integrity_event")
    op.drop_index(op.f("ix_flag_turn_id"), table_name="flag")
    op.drop_index(op.f("ix_flag_session_id"), table_name="flag")
    op.drop_table("flag")
    op.drop_table("survey_response")
