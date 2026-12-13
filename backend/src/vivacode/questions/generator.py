from __future__ import annotations

import json
from collections import Counter
from dataclasses import asdict, dataclass, replace
from typing import Any, cast
from uuid import UUID

from pydantic import BaseModel

from vivacode.ai.prompts import Prompt
from vivacode.ai.router import LLMRouter
from vivacode.errors import AppError
from vivacode.questions.validator import (
    QuestionValidation,
    QuestionValidationContext,
    ValidationCheck,
    validate_question,
)
from vivacode.schemas.questions import (
    GeneratedQuestion,
    GeneratedQuestions,
    QuestionDifficulty,
    QuestionType,
)

MAX_REGENERATIONS = 2
POOL_SIZE = 12
QUESTION_TYPE_SLOTS: tuple[QuestionType, ...] = (
    "explain",
    "explain",
    "explain",
    "why",
    "why",
    "why",
    "why",
    "what_if",
    "what_if",
    "what_if",
    "trace",
    "trace",
)
DIFFICULTY_SLOTS: tuple[QuestionDifficulty, ...] = (
    "easy",
    "medium",
    "hard",
    "easy",
    "medium",
    "hard",
    "easy",
    "medium",
    "hard",
    "easy",
    "medium",
    "hard",
)


@dataclass(frozen=True)
class GeneratedQuestionResult:
    question: GeneratedQuestion | None
    validation_log: list[dict[str, Any]]
    attempts_used: int
    valid: bool


def _slot_validation(
    validation: QuestionValidation,
    *,
    question_type: QuestionType,
    difficulty: QuestionDifficulty,
    hotspots: list[dict[str, Any]],
    try_number: int,
) -> QuestionValidation:
    question = validation.question
    if question is None:
        return validation

    matches_hotspot = any(
        hotspot["file_path"] == question.file_path
        and hotspot["start_line"] <= question.start_line
        and question.end_line <= hotspot["end_line"]
        for hotspot in hotspots
    )
    if question.type == question_type and question.difficulty == difficulty and matches_hotspot:
        return validation

    if question.type != question_type or question.difficulty != difficulty:
        detail = "Question type and difficulty must match the requested pool slot."
    else:
        detail = "Question lines must be inside one of the supplied hotspots."
    checks = list(validation.checks)
    shape_index = next(
        (index for index, check in enumerate(checks) if check.check == "valid_question_shape"),
        None,
    )
    shape_check = ValidationCheck(try_number, "valid_question_shape", False, detail)
    if shape_index is None:
        checks.append(shape_check)
    else:
        checks[shape_index] = shape_check
    return QuestionValidation(question=question, checks=tuple(checks))


def _declared(raw: Any) -> tuple[str | None, str | None]:
    """The type and difficulty a raw question says it has, if they are text."""
    if not isinstance(raw, dict):
        return None, None
    question_type = raw.get("type")
    difficulty = raw.get("difficulty")
    return (
        question_type if isinstance(question_type, str) else None,
        difficulty if isinstance(difficulty, str) else None,
    )


def _plan_pool(
    raw_questions: list[Any],
) -> list[tuple[Any, QuestionType, QuestionDifficulty]]:
    """Pick 12 questions and give each the type and difficulty it should have.

    The model is asked for the mix in order, but it may return the questions in
    another order, or 11 or 13 of them. Questions that fit the 3/4/3/2 mix and
    the 4/4/4 difficulty counts are kept as they are first; the rest fill what
    the mix still needs and get regenerated, extras are left out, and a missing
    question is regenerated from nothing.
    """
    types_left: Counter[str | None] = Counter(QUESTION_TYPE_SLOTS)
    difficulties_left: Counter[str | None] = Counter(DIFFICULTY_SLOTS)
    planned: list[tuple[Any, str | None, str | None]] = []
    leftovers: list[Any] = []

    for raw in raw_questions:
        question_type, difficulty = _declared(raw)
        fits = types_left[question_type] > 0 and difficulties_left[difficulty] > 0
        if fits and len(planned) < POOL_SIZE:
            types_left[question_type] -= 1
            difficulties_left[difficulty] -= 1
            planned.append((raw, question_type, difficulty))
        else:
            leftovers.append(raw)

    for raw in leftovers:
        if len(planned) == POOL_SIZE:
            break
        question_type, difficulty = _declared(raw)
        kept_type = question_type if types_left[question_type] > 0 else None
        kept_difficulty = difficulty if difficulties_left[difficulty] > 0 else None
        if kept_type is not None:
            types_left[kept_type] -= 1
        if kept_difficulty is not None:
            difficulties_left[kept_difficulty] -= 1
        planned.append((raw, kept_type, kept_difficulty))

    while len(planned) < POOL_SIZE:
        planned.append(("{}", None, None))

    spare_types = iter(types_left.elements())
    spare_difficulties = iter(difficulties_left.elements())
    return [
        (
            raw,
            cast(QuestionType, question_type or next(spare_types)),
            cast(QuestionDifficulty, difficulty or next(spare_difficulties)),
        )
        for raw, question_type, difficulty in planned
    ]


def _result(
    validation: QuestionValidation,
    validation_log: list[dict[str, Any]],
    attempts_used: int,
) -> GeneratedQuestionResult:
    return GeneratedQuestionResult(
        question=validation.question,
        validation_log=validation_log,
        attempts_used=attempts_used,
        valid=validation.valid,
    )


def generate_question_pool(
    router: LLMRouter,
    prompt: Prompt,
    context: QuestionValidationContext,
    hotspots: list[dict[str, Any]],
    *,
    course_id: UUID,
) -> list[GeneratedQuestionResult]:
    """Generate and validate one 12-question pool, regenerating failed slots twice."""
    if not hotspots:
        raise AppError("ai_unavailable", "No assessed code hot spots are available.")

    prompt_version = f"{prompt.task}.v{prompt.version}"
    batch_data = {
        "operation": "generate",
        "hotspots": hotspots,
        "requested_mix": {"explain": 3, "why": 4, "what_if": 3, "trace": 2},
        "difficulty_counts": {"easy": 4, "medium": 4, "hard": 4},
    }
    batch_result = router.complete(
        "question_generation",
        prompt.build_messages(json.dumps(batch_data, ensure_ascii=False)),
        GeneratedQuestions,
        course_id=course_id,
        prompt_version=prompt_version,
    )
    batch = batch_result.parsed
    if not isinstance(batch, GeneratedQuestions):
        raise AppError("ai_unavailable", "Question generation returned an invalid question pool.")

    results: list[GeneratedQuestionResult] = []
    for raw_question, question_type, difficulty in _plan_pool(batch.questions):
        validation = _slot_validation(
            validate_question(raw_question, context, try_number=1),
            question_type=question_type,
            difficulty=difficulty,
            hotspots=hotspots,
            try_number=1,
        )
        results.append(
            _regenerate_until_valid(
                router,
                prompt,
                context,
                hotspots,
                validation=validation,
                previous=raw_question,
                question_type=question_type,
                difficulty=difficulty,
                course_id=course_id,
                max_regenerations=MAX_REGENERATIONS,
            )
        )

    return results


def regenerate_question(
    router: LLMRouter,
    prompt: Prompt,
    context: QuestionValidationContext,
    hotspots: list[dict[str, Any]],
    *,
    previous: GeneratedQuestion,
    reason: str,
    course_id: UUID,
) -> GeneratedQuestionResult:
    """Replace one question with a new one of the same type and difficulty (M8).

    Uses the prompt's `regenerate` operation with `reason` as the error to
    avoid, then validates the replacement like any generated question,
    regenerating it up to twice more when it fails (M7).
    """
    if not hotspots:
        raise AppError("ai_unavailable", "No assessed code hot spots are available.")
    rejected = QuestionValidation(
        question=previous,
        checks=(ValidationCheck(0, "replaced", False, reason),),
    )
    result = _regenerate_until_valid(
        router,
        prompt,
        context,
        hotspots,
        validation=rejected,
        previous=previous.model_dump(mode="json"),
        question_type=previous.type,
        difficulty=previous.difficulty,
        course_id=course_id,
        max_regenerations=MAX_REGENERATIONS + 1,
        log_first=False,
    )
    # The first call is the replacement that was asked for; only the tries
    # after it count as M7 regenerations (Question.attempts_used, 0-2).
    return replace(result, attempts_used=max(0, result.attempts_used - 1))


def _regenerate_until_valid(
    router: LLMRouter,
    prompt: Prompt,
    context: QuestionValidationContext,
    hotspots: list[dict[str, Any]],
    *,
    validation: QuestionValidation,
    previous: Any,
    question_type: QuestionType,
    difficulty: QuestionDifficulty,
    course_id: UUID,
    max_regenerations: int,
    log_first: bool = True,
) -> GeneratedQuestionResult:
    """Regenerate a failed question with its errors until it passes or the
    tries run out; the result keeps the whole validation log."""
    prompt_version = f"{prompt.task}.v{prompt.version}"
    validation_log: list[dict[str, Any]] = []
    attempts_used = 0
    latest_question = validation.question
    first = True

    while not validation.valid and attempts_used < max_regenerations:
        if log_first or not first:
            validation_log.extend(asdict(check) for check in validation.checks)
        first = False
        attempts_used += 1
        if latest_question is not None:
            previous = latest_question.model_dump(mode="json")
        regeneration_data = {
            "operation": "regenerate",
            "hotspots": hotspots,
            "replacement": {
                "type": question_type,
                "difficulty": difficulty,
                "previous_question": previous,
                "validation_errors": [check.detail for check in validation.checks if not check.ok],
            },
        }
        try:
            replacement_result = router.complete(
                "question_generation",
                prompt.build_messages(json.dumps(regeneration_data, ensure_ascii=False)),
                GeneratedQuestion,
                course_id=course_id,
                prompt_version=prompt_version,
            )
            replacement = replacement_result.parsed
            raw_replacement: str | dict[str, Any] | BaseModel = (
                replacement if isinstance(replacement, GeneratedQuestion) else "{}"
            )
        except AppError:
            raw_replacement = "{}"

        validation = _slot_validation(
            validate_question(raw_replacement, context, try_number=attempts_used + 1),
            question_type=question_type,
            difficulty=difficulty,
            hotspots=hotspots,
            try_number=attempts_used + 1,
        )
        if validation.question is not None:
            latest_question = validation.question

    validation_log.extend(asdict(check) for check in validation.checks)
    if not validation.valid:
        validation_log.append(
            {
                "try_number": attempts_used + 1,
                "check": "dropped",
                "ok": False,
                "detail": "Question was dropped after two regeneration attempts.",
            }
        )
        final_validation = QuestionValidation(question=latest_question, checks=validation.checks)
    else:
        final_validation = validation
    return _result(final_validation, validation_log, attempts_used)
