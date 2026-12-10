"""add viva session state check

Revision ID: d07a2804067e
Revises: 60a6d10d1031
Create Date: 2026-12-10 10:55:35.849185+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "d07a2804067e"
down_revision: str | Sequence[str] | None = "60a6d10d1031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_VIVA_STATE_CHECK = (
    "state IN ("
    "'not_open', 'ready', 'consent', 'mic_check', 'waiting', "
    "'question_shown', 'thinking', 'recording', 'transcribing', 'deciding', "
    "'interrupted', 'paused', 'scoring', 'submitted', 'reviewed', "
    "'reset', 'expired', 'declined', 'cancelled'"
    ")"
)


def upgrade() -> None:
    op.create_check_constraint(
        op.f("ck_viva_session_state"),
        "viva_session",
        _VIVA_STATE_CHECK,
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_viva_session_state"),
        "viva_session",
        type_="check",
    )
