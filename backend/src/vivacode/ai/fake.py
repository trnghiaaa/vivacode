import json
import math
import re
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from functools import lru_cache

from pydantic import BaseModel

from vivacode.ai.provider import LLMResult, Message, ProviderError, Task, Transcript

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
    "follow_up_decision": json.dumps(
        {
            "action": "next",
            "reason": "The answer addresses the question.",
            "follow_up_text": "",
            "injection_attempt": False,
        }
    ),
    "scoring": json.dumps(
        {
            "questions": [
                {
                    "question_id": "unknown",
                    "scores": {
                        "understanding": {"value": 0, "evidence": ""},
                        "reasoning": {"value": 0, "evidence": ""},
                        "ownership": {"value": 0, "evidence": ""},
                    },
                    "confidence": "low",
                }
            ],
            "overall_note": "",
        }
    ),
}


# Audio that carries this marker is "heard" as the text after it, so an end-to-end
# test can choose what the student says (frontend/tests/e2e/support/speech.ts).
TRANSCRIPT_MARKER = b"FAKE-TRANSCRIPT:"
_INJECTION_RE = re.compile(
    r"\bignore (?:all )?(?:your|the|previous) (?:rules|instructions)\b", re.I
)


class TokenLimit:
    """A tokens-per-minute limit like a real provider's, for the load test (M19).

    Counts what was used in the last 60 seconds. A call that doesn't fit fails with 429
    and the seconds until it would, and uses nothing.
    """

    def __init__(
        self, tokens_per_minute: int, *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.tokens_per_minute = tokens_per_minute
        self._clock = clock
        self._lock = threading.Lock()
        self._used: deque[tuple[float, int]] = deque()

    def take(self, tokens: int) -> None:
        with self._lock:
            now = self._clock()
            while self._used and self._used[0][0] <= now - 60:
                self._used.popleft()
            over = sum(used for _, used in self._used) + tokens - self.tokens_per_minute
            if over <= 0:
                self._used.append((now, tokens))
                return
            retry_after = 60.0
            for at, used in self._used:
                over -= used
                if over <= 0:
                    retry_after = at + 60 - now
                    break
        raise ProviderError(
            "The fake provider's tokens-per-minute limit is reached.",
            status_code=429,
            retry_after=retry_after,
        )


@lru_cache
def shared_token_limit(tokens_per_minute: int) -> TokenLimit | None:
    """One limit for the whole process, as every request builds a provider of its own."""
    return TokenLimit(tokens_per_minute) if tokens_per_minute > 0 else None


def _estimated_tokens(text: str) -> int:
    """About 4 characters a token, the usual rule of thumb for English and code."""
    return math.ceil(len(text) / 4)


def _hotspot_code(hotspot: Mapping[str, object]) -> str:
    """A hot spot's code: its numbered `lines` joined, or a plain `snippet`."""
    lines = hotspot.get("lines")
    if isinstance(lines, Mapping):
        return "\n".join(str(line) for line in lines.values())
    return str(hotspot.get("snippet", ""))


class FakeProvider:
    """Offline deterministic provider used by tests and local development."""

    name = "fake"

    def __init__(
        self,
        answers: Mapping[str, str] | None = None,
        *,
        model: str = "fake",
        transcript: str = "Fake transcript.",
        token_limit: TokenLimit | None = None,
    ) -> None:
        self.answers = {**FIXED_ANSWERS, **(answers or {})}
        self._custom_answers = set(answers or {})
        self.model = model
        self.transcript = transcript
        self.token_limit = token_limit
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
        if task == "question_generation" and task not in self._custom_answers:
            content = self._fake_question_generation(messages, schema)
        if task == "scoring" and task not in self._custom_answers:
            content = self._fake_scoring(messages)
        if task == "follow_up_decision" and task not in self._custom_answers:
            content = self._fake_follow_up_decision(messages)
        parsed = schema.model_validate_json(content) if schema is not None else None
        if self.token_limit is None:
            return LLMResult(content=content, model=selected_model, parsed=parsed)
        tokens_in = sum(_estimated_tokens(message["content"]) for message in messages)
        tokens_out = _estimated_tokens(content)
        self.token_limit.take(tokens_in + tokens_out)
        return LLMResult(
            content=content,
            model=selected_model,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            parsed=parsed,
        )

    @staticmethod
    def _fake_question_generation(
        messages: list[Message],
        schema: type[BaseModel] | None,
    ) -> str:
        user_content = next(
            (message["content"] for message in reversed(messages) if message["role"] == "user"),
            "",
        )
        match = re.search(r"<STUDENT_DATA>\s*(.*?)\s*</STUDENT_DATA>", user_content, re.DOTALL)
        if match is None:
            return FIXED_ANSWERS["question_generation"]
        try:
            payload = json.loads(match.group(1))
        except json.JSONDecodeError:
            return FIXED_ANSWERS["question_generation"]
        hotspots = payload.get("hotspots") or []
        if not hotspots:
            return FIXED_ANSWERS["question_generation"]

        if payload.get("operation") == "regenerate" and schema is not None:
            replacement = payload.get("replacement") or {}
            hotspot = hotspots[0]
            return json.dumps(
                {
                    "text": "Why is this operation needed in this code path?",
                    "type": replacement.get("type", "why"),
                    "difficulty": replacement.get("difficulty", "medium"),
                    "file_path": hotspot["file_path"],
                    "start_line": hotspot["start_line"],
                    "end_line": hotspot["end_line"],
                    "snippet": _hotspot_code(hotspot),
                    "expected_points": [
                        "It supports the behavior shown in this source.",
                        "Its effect follows from the values and control flow in the snippet.",
                    ],
                }
            )

        question_types = ["explain"] * 3 + ["why"] * 4 + ["what_if"] * 3 + ["trace"] * 2
        difficulties = ["easy", "medium", "hard"] * 4
        questions = []
        for index, (question_type, difficulty) in enumerate(
            zip(question_types, difficulties, strict=True)
        ):
            hotspot = hotspots[index % len(hotspots)]
            questions.append(
                {
                    "text": "What does this code do with the values it receives?",
                    "type": question_type,
                    "difficulty": difficulty,
                    "file_path": hotspot["file_path"],
                    "start_line": hotspot["start_line"],
                    "end_line": hotspot["end_line"],
                    "snippet": _hotspot_code(hotspot),
                    "expected_points": [
                        "It supports the behavior shown in this source.",
                        "Its effect follows from the values and control flow in the snippet.",
                    ],
                }
            )
        return json.dumps({"questions": questions})

    @staticmethod
    def _fake_follow_up_decision(messages: list[Message]) -> str:
        """Always move on, and report an injection when the student's own words tell
        the AI to ignore its rules."""
        decision = json.loads(FIXED_ANSWERS["follow_up_decision"])
        user_content = next(
            (message["content"] for message in reversed(messages) if message["role"] == "user"),
            "",
        )
        match = re.search(r"<STUDENT_DATA>\s*(.*?)\s*</STUDENT_DATA>", user_content, re.DOTALL)
        try:
            payload = json.loads(match.group(1)) if match else {}
        except json.JSONDecodeError:
            payload = {}
        if _INJECTION_RE.search(str(payload.get("transcript") or "")):
            decision["injection_attempt"] = True
        return json.dumps(decision)

    @staticmethod
    def _fake_scoring(messages: list[Message]) -> str:
        """Score each question 2/3 on every criterion, quoting its own transcript verbatim
        (so the "quote must appear in the transcript" check always passes), or 0 with
        "low" confidence when a question has no transcript at all."""
        user_content = next(
            (message["content"] for message in reversed(messages) if message["role"] == "user"),
            "",
        )
        match = re.search(r"<STUDENT_DATA>\s*(.*?)\s*</STUDENT_DATA>", user_content, re.DOTALL)
        if match is None:
            return FIXED_ANSWERS["scoring"]
        try:
            payload = json.loads(match.group(1))
        except json.JSONDecodeError:
            return FIXED_ANSWERS["scoring"]
        questions = payload.get("questions") or []
        if not questions:
            return FIXED_ANSWERS["scoring"]

        scored = []
        for question in questions:
            transcript = str(question.get("transcript") or "").strip()
            value = 2 if transcript else 0
            confidence = "high" if transcript else "low"
            criterion_score = {"value": value, "evidence": transcript}
            scored.append(
                {
                    "question_id": question.get("question_id", ""),
                    "scores": {
                        "understanding": criterion_score,
                        "reasoning": criterion_score,
                        "ownership": criterion_score,
                    },
                    "confidence": confidence,
                }
            )
        return json.dumps({"questions": scored, "overall_note": "Fake scoring run."})

    def transcribe(
        self,
        audio: bytes,
        language: str,
        *,
        filename: str = "audio.wav",
        content_type: str = "audio/wav",
        model: str | None = None,
    ) -> Transcript:
        _, marker, said = audio.partition(TRANSCRIPT_MARKER)
        return Transcript(text=said.decode("utf-8") if marker else self.transcript)
