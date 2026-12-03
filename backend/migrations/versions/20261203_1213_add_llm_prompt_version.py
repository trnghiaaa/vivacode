"""add prompt version to LLM call logs

Revision ID: d6a94f1c38be
Revises: 18c4f087a921
Create Date: 2026-12-03 12:13:00.000000+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d6a94f1c38be"
down_revision: str | Sequence[str] | None = "18c4f087a921"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("llm_call", sa.Column("prompt_version", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("llm_call", "prompt_version")
