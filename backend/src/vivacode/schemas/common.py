import math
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

NUL_MESSAGE = "Text can't contain a NUL character."

# Far deeper than any real value, and far below where encoding the JSON for the
# database fails (Python's recursion limit, which depends on the platform).
MAX_JSON_DEPTH = 100


def no_nul(value: str) -> str:
    """PostgreSQL text can't hold a NUL character."""
    if "\x00" in value:
        raise ValueError(NUL_MESSAGE)
    return value


def jsonb_safe(value: Any) -> Any:
    """Refuse parsed JSON that PostgreSQL jsonb can't hold: a NUL character or half of
    a surrogate pair in any key or string, NaN, infinity, and very deep nesting."""
    # A loop, not recursion, so deep nesting can't hit the recursion limit here.
    pending = [(value, 1)]
    while pending:
        item, depth = pending.pop()
        if isinstance(item, (dict, list)):
            if depth > MAX_JSON_DEPTH:
                raise ValueError(f"Use at most {MAX_JSON_DEPTH} levels of nesting.")
            pending.extend((child, depth + 1) for child in item)
            if isinstance(item, dict):
                pending.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, str):
            no_nul(item)
            if any("\ud800" <= char <= "\udfff" for char in item):
                raise ValueError("Text can't contain an incomplete Unicode character.")
        elif isinstance(item, float) and not math.isfinite(item):
            raise ValueError("Numbers can't be NaN or infinity.")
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
    # How many more times it can be retried if it fails.
    retries_left: int
