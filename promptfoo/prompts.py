"""The messages the app sends, built with its own prompt loader and prompt files."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from typing import Any

from fixtures import BACKEND, student_code
from vivacode.ai.prompts import load_prompt
from vivacode.ai.provider import Message
from vivacode.scoring.scorer import ScoringQuestion, score_viva
from vivacode.viva.follow_up import FollowUpContext, decide_follow_up

COURSE = uuid.UUID(int=0)
BACKEND_SEED = BACKEND / "seed"


def question_pool(context: dict[str, Any]) -> str:
    """The first call for a student: 12 questions about their hot spots (M6)."""
    case = context["vars"]
    return _messages(
        {
            "operation": "generate",
            "hotspots": student_code(case["fixture"], case["student"]).hotspots,
            "requested_mix": {"explain": 3, "why": 4, "what_if": 3, "trace": 2},
            "difficulty_counts": {"easy": 4, "medium": 4, "hard": 4},
        }
    )


def replacement_question(context: dict[str, Any]) -> str:
    """The second call, for a question the validator rejected (M7)."""
    case = context["vars"]
    rejected = case["rejected"]
    return _messages(
        {
            "operation": "regenerate",
            "hotspots": student_code(case["fixture"], case["student"]).hotspots,
            "replacement": {
                "type": rejected["type"],
                "difficulty": rejected["difficulty"],
                "previous_question": rejected,
                "validation_errors": [case["error"]],
            },
        }
    )


def follow_up(context: dict[str, Any]) -> str:
    """The call after one spoken answer (M12)."""
    case = context["vars"]
    code = student_code(case["fixture"], case["student"])
    question = case["question"]
    return _sent_by(
        lambda router: decide_follow_up(
            router,
            load_prompt("follow_up_decision"),
            FollowUpContext(
                question_text=question["text"],
                snippet=code.lines(
                    question["file_path"], question["start_line"], question["end_line"]
                ),
                expected_points=question["expected_points"],
                transcript=case["answer"],
            ),
            follow_ups_used_in_session=0,
            follow_ups_used_on_question=0,
            course_id=COURSE,
            author_names=code.author_names,
        )
    )


def scoring(context: dict[str, Any]) -> str:
    """The one call that scores a finished viva (M15)."""
    case = context["vars"]
    return _sent_by(
        lambda router: score_viva(
            router,
            load_prompt("scoring"),
            list(scoring_questions(case).values()),
            course_id=COURSE,
            author_names=student_code(case["fixture"], case["student"]).author_names,
        )
    )


def scoring_questions(case: dict[str, Any]) -> dict[str, ScoringQuestion]:
    """The case's questions by name, as the scoring job reads them from the database."""
    code = student_code(case["fixture"], case["student"])
    return {
        name: ScoringQuestion(
            question_id=uuid.uuid5(COURSE, name),
            text=question["text"],
            snippet=code.lines(
                question["file_path"], question["start_line"], question["end_line"]
            ),
            expected_points=question["expected_points"],
            transcript=question["answer"],
            file_path=question["file_path"],
        )
        for name, question in case["viva"].items()
    }


class _Sent(Exception):
    def __init__(self, messages: list[Message]) -> None:
        self.messages = messages


class _Router:
    """Stands in for the app's router: keeps the messages and calls no model."""

    def complete(self, _task: str, messages: list[Message], *_: Any, **__: Any) -> None:
        raise _Sent(messages)


def _sent_by(call: Callable[[Any], object]) -> str:
    """The messages the app's own code sends, so a case never tests a different prompt."""
    try:
        call(_Router())
    except _Sent as sent:
        return json.dumps(sent.messages, ensure_ascii=False)
    raise RuntimeError("The app made no AI call for this case.")


def _messages(data: dict[str, Any]) -> str:
    messages = load_prompt("question_generation").build_messages(
        json.dumps(data, ensure_ascii=False)
    )
    return json.dumps(messages, ensure_ascii=False)
