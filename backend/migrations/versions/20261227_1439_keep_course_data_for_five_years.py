"""keep course data for five years

Only the default changes. Existing courses keep their date, because their students were
shown it when they consented.

Revision ID: 5a1c7e93d2f4
Revises: 590e253fec8a
Create Date: 2026-12-27 14:39:30.475100+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5a1c7e93d2f4"
down_revision: str | Sequence[str] | None = "590e253fec8a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "course",
        "retention_until",
        server_default=sa.text("(CURRENT_DATE + INTERVAL '5 years')"),
    )


def downgrade() -> None:
    op.alter_column(
        "course",
        "retention_until",
        server_default=sa.text("(CURRENT_DATE + INTERVAL '6 months')"),
    )
