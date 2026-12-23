from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from vivacode.schemas.questions import GeneratedQuestion

_IDENTIFIER_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")
_CAMEL_CASE_RE = re.compile(r"[a-z][A-Z]")
_PASCAL_CASE_RE = re.compile(r"^[A-Z][a-z]+[A-Z]")
_CALL_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\(")
_BACKTICK_RE = re.compile(r"`([^`]+)`")


@dataclass(frozen=True)
class SourceFile:
    content: str
    line_emails: tuple[str | None, ...]


@dataclass(frozen=True)
class QuestionValidationContext:
    files: dict[str, SourceFile]
    student_emails: frozenset[str]
    claimed_ranges: dict[str, tuple[tuple[int, int], ...]]
    shared_ranges: dict[str, tuple[tuple[int, int], ...]] = field(default_factory=dict)
    low_contribution: bool = False


@dataclass(frozen=True)
class ValidationCheck:
    try_number: int
    check: str
    ok: bool
    detail: str


@dataclass(frozen=True)
class QuestionValidation:
    question: GeneratedQuestion | None
    checks: tuple[ValidationCheck, ...]

    @property
    def valid(self) -> bool:
        return self.question is not None and all(check.ok for check in self.checks)


def _check(try_number: int, name: str, ok: bool, detail: str) -> ValidationCheck:
    return ValidationCheck(try_number=try_number, check=name, ok=ok, detail=detail)


def _question_identifiers(text: str) -> set[str]:
    # A backticked span without spaces is code (`parse()`, `order.getId()`);
    # a backticked phrase (`the loop`) gets the same rules as plain text below.
    identifiers = {
        identifier
        for backticked_text in _BACKTICK_RE.findall(text)
        if not any(character.isspace() for character in backticked_text)
        for identifier in _IDENTIFIER_RE.findall(backticked_text)
    }
    for match in _IDENTIFIER_RE.finditer(text):
        token = match.group()
        if (
            "_" in token
            or _CAMEL_CASE_RE.search(token)
            or _PASCAL_CASE_RE.search(token)
            or _CALL_RE.match(text[match.start() :])
        ):
            identifiers.add(token)
    return identifiers


def _code_lines(snippet: str) -> list[str]:
    """The snippet's lines without their leading and trailing whitespace (M7 check 2).

    Models often re-indent code or swap tabs for spaces when they quote it, so
    each line must match exactly apart from its indentation and line endings.
    """
    return [line.strip() for line in snippet.strip().splitlines()]


def _source_identifiers(text: str) -> set[str]:
    return set(_IDENTIFIER_RE.findall(text))


def _shape_failure(try_number: int) -> QuestionValidation:
    return QuestionValidation(
        question=None,
        checks=(
            _check(
                try_number,
                "valid_question_shape",
                False,
                "Question output is invalid JSON or does not match the required schema.",
            ),
        ),
    )


def validate_question(
    raw_question: str | dict[str, Any] | GeneratedQuestion,
    context: QuestionValidationContext,
    *,
    try_number: int = 1,
) -> QuestionValidation:
    """Run M7's five checks without exposing student code in validation details."""
    try:
        if isinstance(raw_question, GeneratedQuestion):
            question = raw_question
        elif isinstance(raw_question, str):
            question = GeneratedQuestion.model_validate_json(raw_question)
        else:
            question = GeneratedQuestion.model_validate(raw_question)
    except (ValidationError, ValueError, TypeError):
        return _shape_failure(try_number)

    source = context.files.get(question.file_path)
    file_exists = source is not None and source.content is not None
    checks: list[ValidationCheck] = [
        _check(
            try_number,
            "file_exists",
            file_exists,
            "The cited source file exists at the assessed commit."
            if file_exists
            else "The cited source file is not present at the assessed commit.",
        )
    ]

    source_lines = source.content.splitlines() if source is not None else []
    start = question.start_line - 1
    end = question.end_line
    range_is_valid = 0 <= start < end <= len(source_lines)
    actual_snippet = "\n".join(source_lines[start:end]) if range_is_valid else ""
    snippet_matches = range_is_valid and _code_lines(actual_snippet) == _code_lines(
        question.snippet
    )
    checks.append(
        _check(
            try_number,
            "snippet_matches_lines",
            snippet_matches,
            "The quoted snippet matches the cited lines."
            if snippet_matches
            else "The quoted snippet does not match the cited lines.",
        )
    )

    emails = source.line_emails if source is not None else ()
    student_emails = {email.casefold() for email in context.student_emails}
    claimed_ranges = context.claimed_ranges.get(question.file_path, ())
    owned_lines = 0
    cited_line_count = max(0, end - start)
    if range_is_valid and len(emails) >= end:
        for line_number in range(question.start_line, question.end_line + 1):
            email = emails[line_number - 1]
            claimed = any(first <= line_number <= last for first, last in claimed_ranges)
            if (email is not None and email.casefold() in student_emails) or claimed:
                owned_lines += 1
    shared_ranges = context.shared_ranges.get(question.file_path, ())
    in_shared_range = range_is_valid and any(
        first <= question.start_line and question.end_line <= last for first, last in shared_ranges
    )
    ownership_ratio = owned_lines / cited_line_count if cited_line_count else 0.0
    ownership_threshold = 0.30 if (context.low_contribution or in_shared_range) else 0.60
    ownership_ok = ownership_ratio >= ownership_threshold
    checks.append(
        _check(
            try_number,
            "lines_owned_by_student",
            ownership_ok,
            f"{owned_lines}/{cited_line_count} cited lines are owned or claimed; "
            f"{ownership_threshold:.0%} required.",
        )
    )

    referenced_identifiers = _question_identifiers(question.text)
    available_identifiers = _source_identifiers(
        f"{question.snippet}\n{source.content if source is not None else ''}"
    )
    invented_identifiers = sorted(referenced_identifiers - available_identifiers)
    identifiers_ok = not invented_identifiers
    checks.append(
        _check(
            try_number,
            "identifiers_exist",
            identifiers_ok,
            "All code identifiers in the question occur in the snippet or file."
            if identifiers_ok
            else "Question contains identifiers absent from the cited snippet and source file.",
        )
    )
    checks.append(
        _check(
            try_number,
            "valid_question_shape",
            True,
            "Question JSON matches the required schema.",
        )
    )
    return QuestionValidation(question=question, checks=tuple(checks))
