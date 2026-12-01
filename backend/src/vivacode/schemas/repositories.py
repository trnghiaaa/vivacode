import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class CommitChoice(BaseModel):
    """Which commit to assess (M3): the last one before the deadline (value null),
    or a named branch, tag or hash."""

    kind: Literal["before_deadline", "branch", "tag", "hash"]
    value: str | None


class AssessedCommit(BaseModel):
    sha: str
    committed_at: datetime


class RepositoryInfo(BaseModel):
    """A team's repository (L7). The token itself never comes back, only whether
    one is saved."""

    id: uuid.UUID
    url: str
    has_token: bool
    commit: CommitChoice
    # The commit the last import assessed, once one has run.
    assessed: AssessedCommit | None
    # Starter code: its lines are left out of authorship and never asked about (M3).
    template_commit: str | None
    # Extra paths to skip for this team, on top of the assignment's.
    exclude_patterns: list[str]
    # Paths the repo's own .vivaignore adds, read at import.
    vivaignore: list[str]
    imported_at: datetime | None
