import json
from collections.abc import Mapping

from pydantic import BaseModel

from vivacode.ai.provider import LLMResult, Message, Task, Transcript

FIXED_ANSWERS: dict[str, str] = {
    "question_generation": json.dumps(
        {
            "questions": [
                {
                    "text": "What is the purpose of this change?",
                    "type": "why",
                    "difficulty": "medium",
                    "file_path": "src/example.py",
                    "start_line": 1,
                    "end_line": 1,
                    "snippet": "example()",
                    "expected_points": ["It implements the requested behavior."],
                }
            ]
        }
    ),
    "follow_up": json.dumps(
        {"action": "next", "reason": "The answer addresses the question.", "follow_up_text": ""}
    ),
    "follow_up_decision": json.dumps(
        {"action": "next", "reason": "The answer addresses the question.", "follow_up_text": ""}
    ),
    "scoring": json.dumps({"scores": []}),
    "rubric_scoring": json.dumps({"scores": []}),
}


class FakeProvider:
    """Offline deterministic provider used by tests and local development."""

    name = "fake"

    def __init__(
        self,
        answers: Mapping[str, str] | None = None,
        *,
        model: str = "fake",
        transcript: str = "Fake transcript.",
    ) -> None:
        self.answers = {**FIXED_ANSWERS, **(answers or {})}
        self.model = model
        self.transcript = transcript
        self.calls: list[tuple[Task, list[Message], str]] = []

    def complete(
        self,
        task: Task,
        messages: list[Message],
        schema: type[BaseModel] | None = None,
        *,
        model: str | None = None,
    ) -> LLMResult:
        selected_model = model or self.model
        self.calls.append((task, messages, selected_model))
        content = self.answers.get(task, '{"ok": true}')
        parsed = schema.model_validate_json(content) if schema is not None else None
        return LLMResult(content=content, model=selected_model, parsed=parsed)

    def transcribe(
        self,
        audio: bytes,
        language: str,
        *,
        model: str | None = None,
    ) -> Transcript:
        return Transcript(text=self.transcript)
