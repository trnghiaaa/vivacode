"""initial empty

Revision ID: 249e53db402e
Revises:
Create Date: 2026-11-23 05:10:08.250494+00:00
"""

from collections.abc import Sequence

revision: str = "249e53db402e"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
