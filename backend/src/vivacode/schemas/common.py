import uuid
from typing import Annotated, Any, ClassVar, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    StringConstraints,
    ValidationInfo,
    field_validator,
)

MAX_PAGE_SIZE = 100
DEFAULT_PAGE_SIZE = 25

# The signed-in person's place in a course: a lecturer member is the owner or
# a co-owner (M1); a tutor reviews within the course.
CourseRole = Literal["owner", "co_owner", "tutor"]


def no_nul(value: str) -> str:
    """PostgreSQL text can't hold a NUL character."""
    if "\x00" in value:
        raise ValueError("Text can't contain a NUL character.")
    return value


def _contains_nul(value: Any) -> bool:
    if isinstance(value, str):
        return "\x00" in value
    if isinstance(value, dict):
        return any(_contains_nul(k) or _contains_nul(v) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return any(_contains_nul(item) for item in value)
    return False


def no_nul_in_json(value: Any) -> Any:
    """PostgreSQL jsonb can't hold a NUL character in any key or string value."""
    if _contains_nul(value):
        raise ValueError("Text can't contain a NUL character.")
    return value


# Text fields have surrounding spaces removed before their length is checked.
# Lengths follow design section 11 (length limits live here, not in the database).
NoNulStr = Annotated[str, AfterValidator(no_nul)]
Name100 = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=100),
    AfterValidator(no_nul),
]
Name200 = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
    AfterValidator(no_nul),
]
ShortText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=50),
    AfterValidator(no_nul),
]


class PatchModel(BaseModel):
    """A PATCH body: every field is optional and only the fields sent change.

    Unknown fields are refused, and so is an explicit null, except for the
    fields named in `nullable`.
    """

    model_config = ConfigDict(extra="forbid")
    nullable: ClassVar[frozenset[str]] = frozenset()

    @field_validator("*", mode="after")
    @classmethod
    def _reject_explicit_null(cls, value: Any, info: ValidationInfo) -> Any:
        if value is None and info.field_name not in cls.nullable:
            raise ValueError("Value cannot be null.")
        return value


class Page[T](BaseModel):
    """Every list endpoint answers in this shape (engineering guide 6.2)."""

    items: list[T]
    total: int
    page: int
    page_size: int


class ProgressCount(BaseModel):
    """How many of how many are done."""

    done: int
    total: int


class Job(BaseModel):
    """A background job as GET /jobs/{id} returns it (engineering guide 6.3)."""

    id: uuid.UUID
    type: Literal["import", "generate", "top_up", "score", "export"]
    target_id: uuid.UUID
    status: Literal["queued", "running", "done", "failed"]
    progress: int
    current_step: str | None
    steps: list[str]
    error: str | None
