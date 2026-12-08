"""add invite table

Revision ID: ecd39c60d989
Revises: 970dda05b322
Create Date: 2026-12-02 08:15:16.015394+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "ecd39c60d989"
down_revision: str | Sequence[str] | None = "970dda05b322"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "invite",
        sa.Column("course_id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column("invited_by", sa.Uuid(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_user_id", sa.Uuid(), nullable=True),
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
        sa.CheckConstraint("role IN ('student', 'tutor', 'lecturer')", name=op.f("ck_invite_role")),
        sa.CheckConstraint("email = lower(email)", name=op.f("ck_invite_email_lowercase")),
        sa.ForeignKeyConstraint(
            ["accepted_user_id"],
            ["user.id"],
            name=op.f("fk_invite_accepted_user_id_user"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["course_id"],
            ["course.id"],
            name=op.f("fk_invite_course_id_course"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["invited_by"],
            ["user.id"],
            name=op.f("fk_invite_invited_by_user"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invite")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_invite_token_hash")),
    )
    op.create_index(
        op.f("ix_invite_accepted_user_id"),
        "invite",
        ["accepted_user_id"],
        unique=False,
    )
    op.create_index(op.f("ix_invite_course_id"), "invite", ["course_id"], unique=False)
    op.create_index(
        op.f("ix_invite_course_id_email"),
        "invite",
        ["course_id", "email"],
        unique=False,
    )
    op.create_index(op.f("ix_invite_invited_by"), "invite", ["invited_by"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_invite_invited_by"), table_name="invite")
    op.drop_index(op.f("ix_invite_course_id_email"), table_name="invite")
    op.drop_index(op.f("ix_invite_course_id"), table_name="invite")
    op.drop_index(op.f("ix_invite_accepted_user_id"), table_name="invite")
    op.drop_table("invite")
