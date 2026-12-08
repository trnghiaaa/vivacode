import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

QuestionType = Literal["explain", "why", "what_if", "trace"]
QuestionDifficulty = Literal["easy", "medium", "hard"]

_CAMEL_OR_SNAKE_IDENTIFIER = re.compile(
    r"(?<![A-Za-z0-9_$])(?:[a-z][A-Za-z0-9_$]*[A-Z][A-Za-z0-9_$]*|"
    r"[A-Za-z_$][A-Za-z0-9_$]*_[A-Za-z0-9_$]+)(?![A-Za-z0-9_$])"
)
_BACKTICKED = re.compile(r"`([^`]+)`")
_IDENTIFIER = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")


class GeneratedQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    text: str = Field(min_length=1)
    type: QuestionType
    difficulty: QuestionDifficulty
    file_path: str = Field(min_length=1)
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    snippet: str = Field(min_length=1)
    expected_points: list[str] = Field(min_length=2, max_length=4)


@dataclass(frozen=True)
class ValidationCheck:
    check: str
    ok: bool
    detail: str


@dataclass(frozen=True)
class QuestionValidation:
    question: GeneratedQuestion | None
    checks: tuple[ValidationCheck, ...]

    @property
    def passed(self) -> bool:
        return all(check.ok for check in self.checks)


def _parse_question(raw: str | Mapping[str, object]) -> GeneratedQuestion:
    if isinstance(raw, str):
        return GeneratedQuestion.model_validate_json(raw)
    if isinstance(raw, Mapping):
        return GeneratedQuestion.model_validate(raw)
    raise TypeError("Question must be JSON text or a mapping")


def _identifier_references(question: str) -> set[str]:
    candidates = set(_CAMEL_OR_SNAKE_IDENTIFIER.findall(question))
    for match in _BACKTICKED.findall(question):
        candidates.update(_IDENTIFIER.findall(match))
    return candidates


def validate_question(
    raw: str | Mapping[str, object],
    *,
    files: Mapping[str, str],
    line_authors: Mapping[str, Sequence[str | None]],
    student: str,
    ownership_threshold: float = 0.6,
) -> QuestionValidation:
    """Check question shape, source grounding and student ownership (M7)."""
    try:
        question = _parse_question(raw)
    except (ValidationError, TypeError, ValueError):
        checks = (
            ValidationCheck("file_exists", False, "Question JSON is incomplete or invalid"),
            ValidationCheck("snippet_matches", False, "Question JSON is incomplete or invalid"),
            ValidationCheck(
                "lines_owned_by_student",
                False,
                "Question JSON is incomplete or invalid",
            ),
            ValidationCheck("identifiers_exist", False, "Question JSON is incomplete or invalid"),
            ValidationCheck("json_complete", False, "Question JSON is incomplete or invalid"),
        )
        return QuestionValidation(None, checks)

    content = files.get(question.file_path)
    file_exists = content is not None
    lines = content.splitlines() if content is not None else []
    selected_lines = (
        lines[question.start_line - 1 : question.end_line]
        if question.start_line <= question.end_line <= len(lines)
        else []
    )
    snippet_matches = (
        bool(selected_lines) and "\n".join(selected_lines).strip() == question.snippet.strip()
    )

    authors = line_authors.get(question.file_path, ())
    selected_authors = authors[question.start_line - 1 : question.end_line]
    countable = [author for author in selected_authors if author is not None]
    ownership = (
        sum(author == student for author in countable) / len(countable) if countable else 0.0
    )
    owns_lines = ownership >= ownership_threshold

    source = "\n".join(selected_lines) if selected_lines else ""
    if content is not None:
        source = f"{source}\n{content}"
    available_identifiers = set(_IDENTIFIER.findall(source))
    invented = _identifier_references(question.text) - available_identifiers
    identifiers_exist = not invented

    checks = (
        ValidationCheck(
            "file_exists",
            file_exists,
            "Source file exists" if file_exists else f"File {question.file_path!r} does not exist",
        ),
        ValidationCheck(
            "snippet_matches",
            snippet_matches,
            "Snippet matches the referenced lines"
            if snippet_matches
            else "Snippet does not match the referenced lines",
        ),
        ValidationCheck(
            "lines_owned_by_student",
            owns_lines,
            f"Student owns {ownership:.0%} of the referenced non-template lines",
        ),
        ValidationCheck(
            "identifiers_exist",
            identifiers_exist,
            "Question identifiers exist in the source"
            if identifiers_exist
            else f"Identifiers not found in source: {', '.join(sorted(invented))}",
        ),
        ValidationCheck("json_complete", True, "Question JSON is complete and valid"),
    )
    return QuestionValidation(question, checks)
