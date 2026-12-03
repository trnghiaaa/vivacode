import json
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from pydantic import BaseModel
from sqlalchemy.orm import Session

from vivacode.ai.fake import FakeProvider
from vivacode.ai.provider import LLMResult, ProviderError
from vivacode.ai.router import LLMRouter
from vivacode.errors import AppError
from vivacode.models import LLMCall


class Answer(BaseModel):
    answer: str


class SequenceProvider:
    name = "groq"

    def __init__(self, outcomes: list[Exception | str]) -> None:
        self.outcomes = outcomes
        self.calls: list[str | None] = []

    def complete(self, task, messages, schema=None, *, model=None):
        self.calls.append(model)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return LLMResult(content=outcome, model=model or self.name, tokens_in=4, tokens_out=2)

    def transcribe(self, audio, language):
        raise NotImplementedError


@pytest.mark.parametrize(
    "first_error",
    [
        ProviderError("rate limited", status_code=429, retry_after=0),
        TimeoutError("provider timed out"),
        "{invalid json",
    ],
    ids=["rate-limit", "timeout", "invalid-json"],
)
def test_retries_once_then_uses_fallback(
    test_settings,
    first_error: Exception | str,
) -> None:
    settings = test_settings.model_copy(update={"llm_provider_override": ""})
    primary = SequenceProvider([first_error, first_error])
    fallback = SequenceProvider(['{"answer": "fallback"}'])
    session = Mock(spec=Session)
    router = LLMRouter(
        {"groq": primary, "gemini": fallback},
        settings=settings,
        session=session,
        sleep=lambda delay: None,
    )

    result = router.complete(
        "follow_up",
        [{"role": "user", "content": "Answer"}],
        Answer,
        data_mode="demo",
        prompt_version="v2",
    )

    assert result.parsed == Answer(answer="fallback")
    assert result.prompt_version == "v2"
    assert len(primary.calls) == 2
    assert len(fallback.calls) == 1
    rows = [call.args[0] for call in session.add.call_args_list]
    assert all(isinstance(row, LLMCall) for row in rows)
    assert [row.success for row in rows] == [False, False, True]
    assert [row.provider for row in rows] == ["groq", "groq", "gemini"]
    assert [row.prompt_version for row in rows] == ["v2", "v2", "v2"]
    assert rows[0].error
    assert "timed out" not in (rows[0].error or "")


def test_all_providers_down_raises_ai_unavailable(test_settings) -> None:
    settings = test_settings.model_copy(update={"llm_provider_override": ""})
    groq = SequenceProvider([TimeoutError("down")] * 4)
    session = Mock(spec=Session)
    router = LLMRouter(
        {"groq": groq},
        settings=settings,
        session=session,
        sleep=lambda delay: None,
    )

    with pytest.raises(AppError) as error:
        router.complete("question_generation", [], data_mode="real")

    assert error.value.code == "ai_unavailable"
    assert len(groq.calls) == 4
    assert session.add.call_count == 4


def test_real_course_routing_never_uses_free_gemini(test_settings) -> None:
    settings = test_settings.model_copy(update={"llm_provider_override": ""})
    groq = SequenceProvider(['{"answer": "safe"}'])
    gemini = SequenceProvider(['{"answer": "unsafe"}'])
    session = Mock(spec=Session)
    session.get.return_value = SimpleNamespace(data_mode="real")
    router = LLMRouter(
        {"groq": groq, "gemini": gemini},
        session=session,
        settings=settings,
        sleep=lambda delay: None,
    )

    result = router.complete(
        "question_generation",
        [],
        Answer,
        course_id=uuid4(),
        data_mode="demo",
    )

    assert result.parsed == Answer(answer="safe")
    assert len(groq.calls) == 1
    assert gemini.calls == []


def test_fake_provider_has_deterministic_answers() -> None:
    provider = FakeProvider()
    answer = provider.complete("question_generation", [])

    question = json.loads(answer.content)["questions"][0]["text"]
    assert question == "What is the purpose of this change?"
    assert provider.complete("follow_up_decision", []).content == (
        '{"action": "next", "reason": "The answer addresses the question.", "follow_up_text": ""}'
    )


def test_fake_provider_supports_a_supplied_schema() -> None:
    provider = FakeProvider({"custom": '{"answer": "fixed"}'})

    result = provider.complete("custom", [], Answer)

    assert result.parsed == Answer(answer="fixed")
