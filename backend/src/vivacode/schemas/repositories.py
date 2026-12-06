import re
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator

GITHUB_REPO_URL_RE = re.compile(
    r"^https://github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?/?$",
    re.IGNORECASE,
)
COMMIT_HASH_RE = re.compile(r"^[0-9a-f]{7,40}$", re.IGNORECASE)

RepositoryStatus = Literal["pending", "importing", "analysed", "failed"]


class CommitChoice(BaseModel):
    """Which commit to assess (M3): the last one before the deadline (value null),
    or a named branch, tag or hash."""

    kind: Literal["before_deadline", "branch", "tag", "hash"]
    value: str | None

    @field_validator("value", mode="after")
    @classmethod
    def _validate_value_for_kind(cls, value: str | None, info: ValidationInfo) -> str | None:
        kind = info.data.get("kind")
        if kind is None:
            return value
        if kind == "before_deadline":
            if value is not None:
                raise ValueError("Must be empty when using the last commit before the deadline.")
            return None
        if value is None:
            raise ValueError("Enter a branch, tag, or commit hash.")
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Enter a branch, tag, or commit hash.")
        if (
            len(cleaned) > 255
            or cleaned.startswith("-")
            or any(ch.isspace() or ord(ch) < 32 for ch in cleaned)
        ):
            raise ValueError("Invalid commit reference.")
        if kind == "hash":
            if not COMMIT_HASH_RE.match(cleaned):
                raise ValueError("Enter a 7 to 40 character hexadecimal commit hash.")
            return cleaned.lower()
        return cleaned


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


class RepositoryDetail(RepositoryInfo):
    """GET /repositories/{id}: repository status, assessed commit, and import error."""

    team_id: uuid.UUID
    status: RepositoryStatus
    error: str | None


class SaveRepositoryRequest(BaseModel):
    """POST /teams/{id}/repository: save repository details and start an import job.

    Omit `token` (None) to keep any saved token, send `""` to clear it, or pass a
    non-empty read-only GitHub token to encrypt and store it.
    """

    model_config = ConfigDict(extra="forbid")

    url: str
    token: str | None = None
    commit: CommitChoice
    template_commit: str | None = None
    exclude_patterns: list[str] = Field(default_factory=list)

    @field_validator("url", mode="after")
    @classmethod
    def _validate_github_url(cls, value: str) -> str:
        cleaned = value.strip()
        match = GITHUB_REPO_URL_RE.match(cleaned)
        if not match:
            raise ValueError("Enter a valid https://github.com/owner/repo URL.")
        owner, repo = match.group(1), match.group(2)
        if owner in {".", ".."} or repo in {".", ".."}:
            raise ValueError("Enter a valid https://github.com/owner/repo URL.")
        # Normalize scheme/host to lowercase https://github.com/ and drop trailing slash.
        path_part = cleaned.split("://", 1)[1].split("/", 1)[1].rstrip("/")
        return f"https://github.com/{path_part}"

    @field_validator("token", mode="after")
    @classmethod
    def _validate_token(cls, value: str | None) -> str | None:
        if value is None or value == "":
            return value
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Token must not be blank.")
        if len(cleaned) > 512 or any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
            raise ValueError("Invalid token format.")
        return cleaned

    @field_validator("template_commit", mode="after")
    @classmethod
    def _validate_template_commit(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            return None
        if not COMMIT_HASH_RE.match(cleaned):
            raise ValueError("Enter a 7 to 40 character hexadecimal commit hash.")
        return cleaned.lower()

    @field_validator("exclude_patterns", mode="after")
    @classmethod
    def _validate_exclude_patterns(cls, patterns: list[str]) -> list[str]:
        if len(patterns) > 200:
            raise ValueError("Use at most 200 exclude patterns.")
        cleaned_list: list[str] = []
        seen: set[str] = set()
        for raw in patterns:
            item = raw.strip()
            if not item:
                continue
            if len(item) > 255 or any(ord(ch) < 32 for ch in item):
                raise ValueError("Each exclude pattern must be a single line up to 255 characters.")
            if item not in seen:
                seen.add(item)
                cleaned_list.append(item)
        return cleaned_list
