import json
from contextlib import suppress
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from pydantic import BaseModel, SecretStr
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from vivacode.ai.fake import FakeProvider
from vivacode.ai.openai_compatible import OpenAICompatibleProvider
from vivacode.ai.provider import LLMResult, ProviderError, Transcript
from vivacode.ai.router import VERTEX_ROUTING_TABLE, LLMRouter, get_router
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


class RecordingTranscriptionProvider(FakeProvider):
    name = "groq"

    def __init__(self) -> None:
        super().__init__()
        self.transcription_calls = []

    def transcribe(self, audio, language, *, filename, content_type, model):
        self.transcription_calls.append((audio, language, filename, content_type, model))
        return Transcript(
            text="A short test phrase.",
            segments=({"start": 0.12, "end": 0.84, "text": "A short test phrase."},),
        )


def test_transcription_uses_groq_whisper_and_returns_segments(test_settings) -> None:
    settings = test_settings.model_copy(update={"llm_provider_override": ""})
    provider = RecordingTranscriptionProvider()
    log_session = Mock(spec=Session)
    router = LLMRouter(
        {"groq": provider},
        session=Mock(spec=Session),
        settings=settings,
        log_session_factory=lambda: log_session,
    )
    course_id = uuid4()

    result = router.transcribe(
        b"short recorded clip",
        "en",
        filename="check.wav",
        content_type="audio/wav",
        course_id=course_id,
    )

    assert result.text == "A short test phrase."
    assert result.segments == ({"start": 0.12, "end": 0.84, "text": "A short test phrase."},)
    assert provider.transcription_calls == [
        (b"short recorded clip", "en", "check.wav", "audio/wav", "whisper-large-v3-turbo")
    ]
    log_entry = log_session.add.call_args.args[0]
    assert log_entry.task == "transcription"
    assert log_entry.provider == "groq"
    assert log_entry.model == "whisper-large-v3-turbo"
    assert log_entry.course_id == course_id
    assert log_entry.ok is True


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
    log_sessions = []

    def log_session_factory():
        log_session = Mock(spec=Session)
        log_sessions.append(log_session)
        return log_session

    router = LLMRouter(
        {"groq": primary, "gemini": fallback},
        settings=settings,
        session=session,
        sleep=lambda delay: None,
        log_session_factory=log_session_factory,
    )

    result = router.complete(
        "follow_up_decision",
        [{"role": "user", "content": "Answer"}],
        Answer,
        data_mode="demo",
        prompt_version="v2",
    )

    assert result.parsed == Answer(answer="fallback")
    assert result.prompt_version == "v2"
    assert len(primary.calls) == 2
    assert len(fallback.calls) == 1
    rows = [log_session.add.call_args.args[0] for log_session in log_sessions]
    assert all(isinstance(row, LLMCall) for row in rows)
    assert [row.ok for row in rows] == [False, False, True]
    assert [row.provider for row in rows] == ["groq", "groq", "gemini"]
    assert [row.prompt_version for row in rows] == ["v2", "v2", "v2"]
    if first_error == "{invalid json":
        assert [(row.tokens_in, row.tokens_out) for row in rows[:2]] == [(4, 2), (4, 2)]
    else:
        assert [(row.tokens_in, row.tokens_out) for row in rows[:2]] == [
            (None, None),
            (None, None),
        ]
    assert rows[0].error
    assert "timed out" not in (rows[0].error or "")


def test_all_providers_down_raises_ai_unavailable(test_settings) -> None:
    settings = test_settings.model_copy(update={"llm_provider_override": ""})
    groq = SequenceProvider([TimeoutError("down")] * 4)
    session = Mock(spec=Session)
    log_sessions = []

    def log_session_factory():
        log_session = Mock(spec=Session)
        log_sessions.append(log_session)
        return log_session

    router = LLMRouter(
        {"groq": groq},
        settings=settings,
        session=session,
        sleep=lambda delay: None,
        log_session_factory=log_session_factory,
    )

    with pytest.raises(AppError) as error:
        router.complete("question_generation", [], data_mode="real")

    assert error.value.code == "ai_unavailable"
    assert len(groq.calls) == 4
    assert len(log_sessions) == 4


@pytest.mark.parametrize("task", ["question_generation", "follow_up_decision", "scoring"])
def test_demo_course_without_gemini_falls_back_to_the_second_groq_model(
    test_settings, task
) -> None:
    settings = test_settings.model_copy(update={"llm_provider_override": ""})
    limited = ProviderError("rate limited", status_code=429, retry_after=0)
    groq = SequenceProvider([limited, limited, '{"answer": "fallback"}'])
    router = LLMRouter(
        {"groq": groq},
        settings=settings,
        session=Mock(spec=Session),
        sleep=lambda delay: None,
        log_session_factory=lambda: Mock(spec=Session),
    )

    result = router.complete(task, [], Answer, data_mode="demo")

    assert result.parsed == Answer(answer="fallback")
    main, second = settings.groq_chat_model, settings.groq_fallback_model
    assert groq.calls == [main, main, second]


def test_one_call_tries_at_most_two_models(test_settings) -> None:
    settings = test_settings.model_copy(update={"llm_provider_override": ""})
    groq = SequenceProvider([TimeoutError("down")] * 4)
    gemini = SequenceProvider([TimeoutError("down")] * 2)
    router = LLMRouter(
        {"groq": groq, "gemini": gemini},
        settings=settings,
        session=Mock(spec=Session),
        sleep=lambda delay: None,
        log_session_factory=lambda: Mock(spec=Session),
    )

    with pytest.raises(AppError):
        router.complete("follow_up_decision", [], Answer, data_mode="demo")

    assert groq.calls == [settings.groq_chat_model] * 2
    assert len(gemini.calls) == 2


def test_log_write_failure_does_not_break_ai_call(test_settings, caplog) -> None:
    settings = test_settings.model_copy(update={"llm_provider_override": ""})
    groq = SequenceProvider(['{"answer": "returned"}'])
    log_session = Mock(spec=Session)
    log_session.commit.side_effect = RuntimeError("database rejected private payload")
    router = LLMRouter(
        {"groq": groq},
        session=Mock(spec=Session),
        settings=settings,
        log_session_factory=lambda: log_session,
    )

    result = router.complete("question_generation", [], Answer, data_mode="demo")

    assert result.parsed == Answer(answer="returned")
    log_session.rollback.assert_called_once()
    log_session.close.assert_called_once()
    assert "task=question_generation provider=groq error=RuntimeError" in caplog.text
    assert "database rejected private payload" not in caplog.text


def test_real_course_routing_never_uses_free_gemini(test_settings) -> None:
    settings = test_settings.model_copy(update={"llm_provider_override": ""})
    groq = SequenceProvider(['{"answer": "safe"}'])
    gemini = SequenceProvider(['{"answer": "unsafe"}'])
    session = Mock(spec=Session)
    session.get.return_value = SimpleNamespace(data_mode="real")

    def log_session_factory():
        return Mock(spec=Session)

    router = LLMRouter(
        {"groq": groq, "gemini": gemini},
        session=session,
        settings=settings,
        sleep=lambda delay: None,
        log_session_factory=log_session_factory,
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


def test_missing_course_and_mode_default_to_real_routing(test_settings) -> None:
    settings = test_settings.model_copy(update={"llm_provider_override": ""})
    groq = SequenceProvider(['{"answer": "safe"}'])
    gemini = SequenceProvider(['{"answer": "unsafe"}'])
    session = Mock(spec=Session)
    router = LLMRouter(
        {"groq": groq, "gemini": gemini},
        session=session,
        settings=settings,
        log_session_factory=lambda: Mock(spec=Session),
    )

    result = router.complete("question_generation", [], Answer)

    assert result.parsed == Answer(answer="safe")
    assert len(groq.calls) == 1
    assert gemini.calls == []
    session.get.assert_not_called()


def test_non_retryable_provider_error_goes_straight_to_fallback(test_settings) -> None:
    settings = test_settings.model_copy(update={"llm_provider_override": ""})
    primary = SequenceProvider([ProviderError("unauthorized", status_code=401)])
    fallback = SequenceProvider(['{"answer": "fallback"}'])
    sleeps = []
    router = LLMRouter(
        {"groq": primary, "gemini": fallback},
        settings=settings,
        session=Mock(spec=Session),
        sleep=sleeps.append,
        log_session_factory=lambda: Mock(spec=Session),
    )

    result = router.complete("follow_up_decision", [], Answer, data_mode="demo")

    assert result.parsed == Answer(answer="fallback")
    assert len(primary.calls) == 1
    assert len(fallback.calls) == 1
    assert sleeps == []


@pytest.mark.parametrize(
    ("task", "expected_delay"),
    [("follow_up_decision", 1.0), ("scoring", 5.0)],
)
def test_retry_after_is_capped_for_live_tasks(test_settings, task, expected_delay) -> None:
    settings = test_settings.model_copy(update={"llm_provider_override": ""})
    groq = SequenceProvider(
        [
            ProviderError("rate limited", status_code=429, retry_after=30),
            ProviderError("rate limited", status_code=429, retry_after=30),
        ]
    )
    gemini = SequenceProvider(['{"answer": "fallback"}'])
    sleeps = []
    router = LLMRouter(
        {"groq": groq, "gemini": gemini},
        settings=settings,
        session=Mock(spec=Session),
        sleep=sleeps.append,
        log_session_factory=lambda: Mock(spec=Session),
    )

    router.complete(task, [], Answer, data_mode="demo")

    assert sleeps == [expected_delay]


@pytest.mark.parametrize(("retry_after", "expected_delay"), [(30, 30.0), (90, 60.0)])
def test_question_generation_waits_out_groq_rate_limits(
    test_settings, retry_after, expected_delay
) -> None:
    settings = test_settings.model_copy(update={"llm_provider_override": ""})
    groq = SequenceProvider(
        [
            ProviderError("rate limited", status_code=429, retry_after=retry_after),
            '{"answer": "after the wait"}',
        ]
    )
    sleeps = []
    router = LLMRouter(
        {"groq": groq},
        settings=settings,
        session=Mock(spec=Session),
        sleep=sleeps.append,
        log_session_factory=lambda: Mock(spec=Session),
    )

    result = router.complete("question_generation", [], Answer, data_mode="real")

    assert result.parsed == Answer(answer="after the wait")
    assert sleeps == [expected_delay]


def test_timeout_uses_configured_backoff(test_settings) -> None:
    settings = test_settings.model_copy(update={"llm_provider_override": ""})
    groq = SequenceProvider([TimeoutError("timed out"), TimeoutError("timed out")])
    gemini = SequenceProvider(['{"answer": "fallback"}'])
    sleeps = []
    router = LLMRouter(
        {"groq": groq, "gemini": gemini},
        settings=settings,
        session=Mock(spec=Session),
        backoff_seconds=0.25,
        sleep=sleeps.append,
        log_session_factory=lambda: Mock(spec=Session),
    )

    router.complete("follow_up_decision", [], Answer, data_mode="demo")

    assert sleeps == [0.25]


def test_vertex_routing_table_has_only_design_tasks() -> None:
    expected_tasks = {"question_generation", "follow_up_decision", "scoring"}

    assert set(VERTEX_ROUTING_TABLE["demo"]) == expected_tasks
    assert set(VERTEX_ROUTING_TABLE["real"]) == expected_tasks
    assert VERTEX_ROUTING_TABLE["demo"]["question_generation"][0].provider == "vertex"
    assert VERTEX_ROUTING_TABLE["demo"]["follow_up_decision"][0].provider == "groq"
    assert VERTEX_ROUTING_TABLE["demo"]["scoring"][0].provider == "vertex"


def test_get_router_fake_override_builds_only_fake_provider(test_settings, monkeypatch) -> None:
    settings = test_settings.model_copy(
        update={
            "llm_provider_override": "fake",
            "groq_api_key": "configured-groq-key",
            "gemini_api_key": "configured-gemini-key",
            "vertex_enabled": True,
        }
    )
    monkeypatch.setattr("vivacode.ai.router.get_settings", lambda: settings)

    router = get_router(Mock(spec=Session))

    assert set(router.providers) == {"fake"}
    assert isinstance(router.providers["fake"], FakeProvider)


@pytest.mark.parametrize(
    ("vertex_enabled", "expected"), [(False, {"groq"}), (True, {"groq", "vertex"})]
)
def test_get_router_respects_vertex_enabled(
    test_settings,
    monkeypatch,
    vertex_enabled: bool,
    expected: set[str],
) -> None:
    settings = test_settings.model_copy(
        update={
            "llm_provider_override": "",
            "groq_api_key": SecretStr("configured-groq-key"),
            "gemini_api_key": SecretStr(""),
            "vertex_enabled": vertex_enabled,
        }
    )
    monkeypatch.setattr("vivacode.ai.router.get_settings", lambda: settings)
    monkeypatch.setattr(
        "vivacode.ai.router.OpenAICompatibleProvider.groq",
        lambda settings: SequenceProvider([]),
    )
    monkeypatch.setattr(
        "vivacode.ai.router.VertexProvider",
        lambda settings: SequenceProvider([]),
    )

    router = get_router(Mock(spec=Session))

    assert set(router.providers) == expected


def test_fake_provider_has_deterministic_answers() -> None:
    provider = FakeProvider()
    answer = provider.complete("question_generation", [])

    question = json.loads(answer.content)["questions"][0]["text"]
    assert question == "What is the purpose of this change?"
    assert provider.complete("follow_up_decision", []).content == (
        '{"action": "next", "reason": "The answer addresses the question.", '
        '"follow_up_text": "", "injection_attempt": false}'
    )


def test_fake_provider_supports_a_supplied_schema() -> None:
    provider = FakeProvider({"custom": '{"answer": "fixed"}'})

    result = provider.complete("custom", [], Answer)

    assert result.parsed == Answer(answer="fixed")


def test_failed_attempt_logs_survive_request_rollback(
    tmp_path,
    test_settings,
) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'llm-call-test.sqlite'}")
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE course (id CHAR(32) PRIMARY KEY)")
        connection.exec_driver_sql("CREATE TABLE viva_session (id CHAR(32) PRIMARY KEY)")
    LLMCall.__table__.create(engine)

    settings = test_settings.model_copy(update={"llm_provider_override": ""})
    provider = SequenceProvider([TimeoutError("down")] * 4)
    prompt_version = f"rollback-test-{uuid4()}"
    try:
        with Session(bind=engine) as request_session:
            request_session.execute(text("SELECT 1"))
            router = LLMRouter(
                {"groq": provider},
                session=request_session,
                settings=settings,
                sleep=lambda delay: None,
            )
            with pytest.raises(AppError):
                router.complete(
                    "question_generation",
                    [],
                    data_mode="demo",
                    prompt_version=prompt_version,
                )
            request_session.rollback()

        with Session(bind=engine) as verification_session:
            rows = list(
                verification_session.scalars(
                    select(LLMCall).where(LLMCall.prompt_version == prompt_version)
                )
            )
            assert len(rows) == 4
            assert all(not row.ok for row in rows)
            for row in rows:
                verification_session.delete(row)
            verification_session.commit()
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("outcomes", "logged"),
    [
        (["ok"], [(True, 12.5)]),
        (["429", "ok"], [(False, None), (True, 12.5)]),
        (["429", "429"], [(False, None), (False, None)]),
    ],
    ids=["first-try", "after-a-retry", "failed"],
)
def test_the_audio_length_is_logged_only_when_the_clip_is_transcribed(
    test_settings, outcomes: list[str], logged: list[tuple[bool, float | None]]
) -> None:
    class Whisper(FakeProvider):
        def transcribe(self, *args, **kwargs):
            if outcomes.pop(0) == "429":
                raise ProviderError("rate limited", status_code=429, retry_after=0)
            return Transcript(text="Said.")

    log_session = Mock(spec=Session)
    router = LLMRouter(
        {"groq": Whisper()},
        session=Mock(spec=Session),
        settings=test_settings.model_copy(update={"llm_provider_override": ""}),
        sleep=lambda delay: None,
        log_session_factory=lambda: log_session,
    )

    with suppress(AppError):
        router.transcribe(b"clip", "en", audio_seconds=12.5)

    rows = [call.args[0] for call in log_session.add.call_args_list]
    assert [(row.ok, row.audio_seconds) for row in rows] == logged


def test_a_timeout_is_logged_apart_from_other_failures(test_settings) -> None:
    """The providers wrap httpx's errors in ProviderError, so without this the usage page
    (S9) could not tell a timeout from a lost connection."""

    def answer(request: httpx.Request) -> httpx.Response:
        raise errors.pop(0)

    errors = [httpx.ReadTimeout("private detail"), httpx.ConnectError("private detail")]
    settings = test_settings.model_copy(
        update={"llm_provider_override": "", "groq_api_key": SecretStr("test")}
    )
    client = httpx.Client(transport=httpx.MockTransport(answer), base_url="https://groq.test")
    log_session = Mock(spec=Session)
    router = LLMRouter(
        {"groq": OpenAICompatibleProvider.groq(settings, client=client)},
        session=Mock(spec=Session),
        settings=settings,
        sleep=lambda delay: None,
        log_session_factory=lambda: log_session,
    )

    with pytest.raises(AppError):
        router.transcribe(b"clip", "en")

    rows = [call.args[0] for call in log_session.add.call_args_list]
    assert [row.error for row in rows] == ["ProviderError:timeout", "ProviderError"]


def test_a_failed_gemini_call_is_logged_with_its_model(test_settings) -> None:
    settings = test_settings.model_copy(
        update={"llm_provider_override": "", "gemini_model": "gemini-flash-test"}
    )
    log_session = Mock(spec=Session)
    router = LLMRouter(
        {"gemini": SequenceProvider([TimeoutError("down")] * 2)},
        session=Mock(spec=Session),
        settings=settings,
        sleep=lambda delay: None,
        log_session_factory=lambda: log_session,
    )

    with pytest.raises(AppError):
        router.complete("question_generation", [], data_mode="demo")

    rows = [call.args[0] for call in log_session.add.call_args_list]
    assert [row.model for row in rows] == ["gemini-flash-test"] * 2
