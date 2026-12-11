from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Any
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
    for index, raw_question in enumerate(batch.questions):
        question_type = QUESTION_TYPE_SLOTS[index]
        difficulty = DIFFICULTY_SLOTS[index]
        validation = _slot_validation(
            validate_question(raw_question, context, try_number=1),
            question_type=question_type,
            difficulty=difficulty,
            hotspots=hotspots,
            try_number=1,
        )
        validation_log: list[dict[str, Any]] = []
        attempts_used = 0
        latest_question = validation.question

        while not validation.valid and attempts_used < MAX_REGENERATIONS:
            validation_log.extend(asdict(check) for check in validation.checks)
            attempts_used += 1
            previous = latest_question.model_dump(mode="json") if latest_question else raw_question
            regeneration_data = {
                "operation": "regenerate",
                "hotspots": hotspots,
                "replacement": {
                    "type": question_type,
                    "difficulty": difficulty,
                    "previous_question": previous,
                    "validation_errors": [
                        check.detail for check in validation.checks if not check.ok
                    ],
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
            final_validation = QuestionValidation(
                question=latest_question,
                checks=validation.checks,
            )
        else:
            final_validation = validation
        results.append(_result(final_validation, validation_log, attempts_used))

    return results
