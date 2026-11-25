<%
revises = (
    ", ".join(down_revision)
    if isinstance(down_revision, (tuple, list))
    else (down_revision or "")
)
has_ops = bool(upgrades or downgrades)
%>"""${message}

Revision ID: ${up_revision}
Revises:${f" {revises}" if revises else ""}
Create Date: ${create_date}
"""

from collections.abc import Sequence
% if has_ops:

import sqlalchemy as sa
from alembic import op
% endif
% if imports:
${imports}
% endif

revision: str = ${f'"{up_revision}"'}
down_revision: str | Sequence[str] | None = ${repr(down_revision)}
branch_labels: str | Sequence[str] | None = ${repr(branch_labels)}
depends_on: str | Sequence[str] | None = ${repr(depends_on)}


def upgrade() -> None:
    ${upgrades if upgrades else "pass"}


def downgrade() -> None:
    ${downgrades if downgrades else "pass"}
