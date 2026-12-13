from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

QuestionType = Literal["explain", "why", "what_if", "trace"]
QuestionDifficulty = Literal["easy", "medium", "hard"]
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
