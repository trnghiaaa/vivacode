import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationInfo,
    field_validator,
    model_validator,
)

from vivacode.schemas.assignments import QuestionMix
from vivacode.schemas.common import Job, no_nul

QuestionType = Literal["explain", "why", "what_if", "trace"]
QuestionDifficulty = Literal["easy", "medium", "hard"]
QuestionSource = Literal["ai", "manual"]
MAX_EXPECTED_POINTS = 4


class GeneratedQuestion(BaseModel):
    """Strict question-generation output before repository validation (M6/M7)."""

    model_config = ConfigDict(extra="forbid")

    text: Annotated[str, Field(min_length=10, max_length=500)]
    type: QuestionType
    difficulty: QuestionDifficulty
    file_path: Annotated[str, Field(min_length=1, max_length=1000)]
    start_line: Annotated[int, Field(ge=1)]
    end_line: Annotated[int, Field(ge=1)]
    snippet: Annotated[str, Field(min_length=1)]
    expected_points: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=500)]],
        Field(min_length=2, max_length=MAX_EXPECTED_POINTS),
    ]

    @field_validator("expected_points", mode="before")
    @classmethod
    def _keep_four_expected_points(cls, value: Any) -> Any:
        # Models often add a fifth point; keeping the first four is better than
        # throwing the whole question away and paying for another call.
        if isinstance(value, list) and len(value) > MAX_EXPECTED_POINTS:
            return value[:MAX_EXPECTED_POINTS]
        return value

    @model_validator(mode="after")
    def _line_range_is_ordered(self) -> "GeneratedQuestion":
        if self.end_line < self.start_line:
            raise ValueError("end_line must be greater than or equal to start_line")
        return self


class GeneratedQuestions(BaseModel):
    """Raw question batch; each item is then validated independently.

    The prompt asks for 12, but models sometimes return 11 or 13. Rejecting the
    whole batch would throw away the good questions, so the generator keeps 12
    that fit the mix and regenerates any that are missing.
    """

    model_config = ConfigDict(extra="forbid")

    questions: Annotated[list[Any], Field(min_length=1, max_length=24)]


# Question review (L9, M8) ---------------------------------------------------------------

QuestionStatus = Literal["waiting", "generating", "needs_approval", "approved"]
QuestionText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=10, max_length=500),
    AfterValidator(no_nul),
]
ExpectedPoint = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=500),
    AfterValidator(no_nul),
]


class QuestionCode(BaseModel):
    """The cited lines with a few lines around them, for the code beside the question."""

    path: str
    # The file line number of the first line in `text`.
    first_line: int
    text: str


class ValidatorResult(BaseModel):
    """The line-reference validator's latest result (M7). A failed question
    cannot be selected; `message` says which check failed."""

    passed: bool
    message: str | None


class PoolQuestion(BaseModel):
    """One question in a student's pool (L9). Dropped questions are not listed."""

    id: uuid.UUID
    type: QuestionType
    difficulty: QuestionDifficulty
    text: str
    file_path: str
    start_line: int
    end_line: int
    code: QuestionCode
    # 2 to 4 points a good answer covers; never shown to students.
    expected_points: list[str]
    # `manual` for a question staff wrote by hand (S8). It can't be regenerated.
    source: QuestionSource
    validator: ValidatorResult
    selected: bool
    # A student has seen it in a viva: it can no longer be edited, dropped or replaced (M8).
    locked: bool


class PoolStudent(BaseModel):
    id: uuid.UUID
    name: str
    team: str | None


class LowContribution(BaseModel):
    """The low-contribution flag (M5), from the hot-spot picker or from
    question generation (fewer than 8 valid questions)."""

    flagged: bool
    detail: str | None


class QuestionPool(BaseModel):
    """GET /students/{id}/questions?assignment=: one student's pool (L9)."""

    student: PoolStudent
    status: QuestionStatus
    # The assignment's question mix (adds up to 8).
    mix: QuestionMix
    questions: list[PoolQuestion]
    # When the selection was approved; a change to it after that needs approving again.
    approved_at: datetime | None
    low_contribution: LowContribution
    # The shorter viva a lecturer approved (3 to 7 questions), or null.
    short_viva_questions: int | None
    # The student's own pool regeneration, while it is queued or running, or if it failed.
    regenerate_job: Job | None


class QuestionChange(BaseModel):
    """PATCH /questions/{id}: exactly one of select or unselect, a new text
    (validated again) or drop."""

    model_config = ConfigDict(extra="forbid")

    selected: bool | None = None
    text: QuestionText | None = None
    dropped: Literal[True] | None = None

    @model_validator(mode="after")
    def _exactly_one_change(self) -> "QuestionChange":
        given = [
            name for name in ("selected", "text", "dropped") if getattr(self, name) is not None
        ]
        if len(given) != 1:
            raise ValueError("Send exactly one of selected, text or dropped.")
        return self


class NewQuestion(BaseModel):
    """POST /students/{id}/questions: a question written by hand (S8). The server takes
    the snippet from the stored file, so the request names only its lines."""

    model_config = ConfigDict(extra="forbid")

    text: QuestionText
    type: QuestionType
    difficulty: QuestionDifficulty
    file_path: Annotated[str, Field(min_length=1, max_length=1000)]
    start_line: Annotated[int, Field(ge=1)]
    end_line: Annotated[int, Field(ge=1)]
    expected_points: Annotated[
        list[ExpectedPoint], Field(min_length=2, max_length=MAX_EXPECTED_POINTS)
    ]

    @field_validator("end_line")
    @classmethod
    def _not_before_start_line(cls, value: int, info: ValidationInfo) -> int:
        # On the field, not the model, so the form can show the error beside it.
        if value < info.data.get("start_line", value):
            raise ValueError("The last line can't be before the first.")
        return value


class SelectionRequest(BaseModel):
    """POST /students/{id}/questions/selection: `auto` selects the questions
    that best fit the mix; `approve` approves the current selection."""

    model_config = ConfigDict(extra="forbid")

    action: Literal["auto", "approve"]


class AccommodationRequest(BaseModel):
    """PUT /students/{id}/accommodation?assignment=. Only the shorter viva for
    low contribution (M5) for now; S5 (extra time, a later deadline, text mode)
    adds its fields here. `null` withdraws the shorter viva."""

    model_config = ConfigDict(extra="forbid")

    short_viva_questions: Annotated[int, Field(ge=3, le=7)] | None
    note: (
        Annotated[
            str, StringConstraints(strip_whitespace=True, max_length=1000), AfterValidator(no_nul)
        ]
        | None
    ) = None


class AccommodationOut(BaseModel):
    student_id: uuid.UUID
    assignment_id: uuid.UUID
    short_viva_questions: int | None
    extra_time_pct: int
    extended_until: datetime | None
    text_mode: bool
    # Visible to staff only.
    note: str | None


class OpenVivasRequest(BaseModel):
    """POST /assignments/{id}/vivas/open: the students whose vivas open now."""

    model_config = ConfigDict(extra="forbid")

    student_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=1000)]


class OpenVivasResponse(BaseModel):
    # Vivas opened by this request; students whose viva was already open are not counted.
    opened: int
