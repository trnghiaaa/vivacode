import json
from collections import Counter
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from vivacode.ai.fake import FakeProvider
from vivacode.ai.prompts import load_prompt
from vivacode.questions.generator import (
    DIFFICULTY_SLOTS,
    QUESTION_TYPE_SLOTS,
    generate_question_pool,
)
from vivacode.questions.validator import QuestionValidationContext, SourceFile
from vivacode.schemas.questions import GeneratedQuestion, GeneratedQuestions

SOURCE = "def process_order(order):\n    return order\n"
SNIPPET = "def process_order(order):\n    return order"
HOTSPOT = {
    "file_path": "src/orders.py",
    "start_line": 1,
    "end_line": 2,
    "snippet": SNIPPET,
}


def _candidate(index: int, *, snippet: str = SNIPPET) -> dict[str, Any]:
    return {
        "text": "What does this code do with the values it receives?",
        "type": QUESTION_TYPE_SLOTS[index],
        "difficulty": DIFFICULTY_SLOTS[index],
        "file_path": "src/orders.py",
        "start_line": 1,
        "end_line": 2,
        "snippet": snippet,
        "expected_points": [
            "It returns the supplied order.",
            "The result follows from the function body.",
        ],
    }


def _context() -> QuestionValidationContext:
    return QuestionValidationContext(
        files={"src/orders.py": SourceFile(SOURCE, ("student@example.edu",) * 2)},
        student_emails=frozenset({"student@example.edu"}),
        claimed_ranges={},
    )


class StubRouter:
    def __init__(self, batch: list[dict[str, Any]], replacements: list[dict[str, Any]]) -> None:
        self.batch = batch
        self.replacements = replacements
        self.schemas: list[type[Any] | None] = []

    def complete(self, task, messages, schema=None, **kwargs):
        self.schemas.append(schema)
        if schema is GeneratedQuestions:
            parsed = GeneratedQuestions(questions=self.batch)
        else:
            parsed = GeneratedQuestion.model_validate(self.replacements.pop(0))
        return SimpleNamespace(parsed=parsed)


def test_generation_uses_exact_mix_and_even_difficulty_distribution() -> None:
    data = {
        "operation": "generate",
        "hotspots": [HOTSPOT],
    }
    messages = load_prompt("question_generation").build_messages(json.dumps(data))
    provider = FakeProvider()

    result = provider.complete("question_generation", messages, GeneratedQuestions)
    pool = GeneratedQuestions.model_validate_json(result.content).questions

    assert len(pool) == 12
    assert Counter(item["type"] for item in pool) == {
        "explain": 3,
        "why": 4,
        "what_if": 3,
        "trace": 2,
    }
    assert Counter(item["difficulty"] for item in pool) == {
        "easy": 4,
        "medium": 4,
        "hard": 4,
    }


def test_invalid_question_is_retried_with_a_corrected_replacement() -> None:
    batch = [_candidate(index) for index in range(12)]
    batch[0] = _candidate(0, snippet="wrong source")
    router = StubRouter(batch, [_candidate(0)])

    results = generate_question_pool(
        router,
        load_prompt("question_generation"),
        _context(),
        [HOTSPOT],
        course_id=uuid4(),
    )

    assert len(results) == 12
    assert all(result.valid for result in results)
    assert results[0].attempts_used == 1
    assert any(not item["ok"] for item in results[0].validation_log)
    assert router.schemas == [GeneratedQuestions, *([GeneratedQuestion] * 1)]


def test_questions_in_another_order_are_not_regenerated() -> None:
    batch = [_candidate(index) for index in reversed(range(12))]
    router = StubRouter(batch, [])

    results = generate_question_pool(
        router,
        load_prompt("question_generation"),
        _context(),
        [HOTSPOT],
        course_id=uuid4(),
    )

    assert all(result.valid for result in results)
    assert all(result.attempts_used == 0 for result in results)
    assert router.schemas == [GeneratedQuestions]


def test_only_questions_outside_the_mix_are_regenerated() -> None:
    batch = [_candidate(index) for index in range(12)]
    # A fourth explain/easy question where the mix wants trace/hard.
    batch[11] = _candidate(0)
    router = StubRouter(batch, [_candidate(11)])

    results = generate_question_pool(
        router,
        load_prompt("question_generation"),
        _context(),
        [HOTSPOT],
        course_id=uuid4(),
    )

    assert all(result.valid for result in results)
    assert [result.attempts_used for result in results] == [0] * 11 + [1]
    assert results[11].question is not None
    assert (results[11].question.type, results[11].question.difficulty) == ("trace", "hard")
    assert Counter(r.question.type for r in results if r.question) == {
        "explain": 3,
        "why": 4,
        "what_if": 3,
        "trace": 2,
    }


def test_an_extra_question_is_left_out() -> None:
    batch = [_candidate(index) for index in range(12)]
    batch.insert(5, _candidate(0))  # a fourth explain/easy question
    router = StubRouter(batch, [])

    results = generate_question_pool(
        router,
        load_prompt("question_generation"),
        _context(),
        [HOTSPOT],
        course_id=uuid4(),
    )

    assert len(results) == 12
    assert all(result.valid and result.attempts_used == 0 for result in results)
    assert router.schemas == [GeneratedQuestions]


def test_a_missing_question_is_generated_for_the_gap() -> None:
    batch = [_candidate(index) for index in range(11)]
    router = StubRouter(batch, [_candidate(11)])

    results = generate_question_pool(
        router,
        load_prompt("question_generation"),
        _context(),
        [HOTSPOT],
        course_id=uuid4(),
    )

    assert len(results) == 12
    assert all(result.valid for result in results)
    assert results[11].attempts_used == 1
    assert results[11].question is not None
    assert (results[11].question.type, results[11].question.difficulty) == ("trace", "hard")


def test_failed_question_is_dropped_after_two_regenerations() -> None:
    batch = [_candidate(index) for index in range(12)]
    batch[0] = _candidate(0, snippet="wrong source")
    router = StubRouter(
        batch,
        [_candidate(0, snippet="still wrong"), _candidate(0, snippet="wrong again")],
    )

    results = generate_question_pool(
        router,
        load_prompt("question_generation"),
        _context(),
        [HOTSPOT],
        course_id=uuid4(),
    )

    assert not results[0].valid
    assert results[0].attempts_used == 2
    assert sum(entry["check"] == "dropped" for entry in results[0].validation_log) == 1
    assert router.schemas == [GeneratedQuestions, GeneratedQuestion, GeneratedQuestion]
