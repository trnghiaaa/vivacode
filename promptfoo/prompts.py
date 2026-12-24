"""The messages the app sends, built with its own prompt loader and prompt files."""

from __future__ import annotations

import json
from typing import Any

from fixtures import student_code
from vivacode.ai.prompts import load_prompt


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


def _messages(data: dict[str, Any]) -> str:
    messages = load_prompt("question_generation").build_messages(
        json.dumps(data, ensure_ascii=False)
    )
    return json.dumps(messages, ensure_ascii=False)
