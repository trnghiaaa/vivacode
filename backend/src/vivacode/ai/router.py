import logging
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, replace
from uuid import UUID

import httpx
from pydantic import BaseModel, ValidationError
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

from vivacode.ai.fake import FakeProvider, shared_token_limit
from vivacode.ai.openai_compatible import OpenAICompatibleProvider
from vivacode.ai.provider import LLMProvider, LLMResult, Message, ProviderError, Task, Transcript
from vivacode.ai.vertex import VertexProvider
from vivacode.config import Settings, get_settings
from vivacode.errors import AppError
from vivacode.models import Course, LLMCall

logger = logging.getLogger(__name__)

RETRY_AFTER_CAP_SECONDS = 5.0
FOLLOW_UP_RETRY_AFTER_CAP_SECONDS = 1.0
# Question generation and scoring run in background jobs, and Groq's free tier allows
# 8,000 tokens a minute, which one pool and its regenerations use up quickly.
# Waiting out Groq's Retry-After costs nothing there; failing drops questions, or
# leaves a viva without scores.
BACKGROUND_RETRY_AFTER_CAP_SECONDS = 60.0


@dataclass(frozen=True)
class Route:
    provider: str
    model: str | None


type RouteTable = Mapping[str, Mapping[str, tuple[Route, ...]]]

# A call tries the first two routes whose provider has a key. A third model would not fit
# in the 30 seconds a follow-up decision has (TASK_TIMEOUT_SECONDS).
MAX_ROUTES_PER_CALL = 2

ROUTING_TABLE: RouteTable = {
    "demo": {
        # Without a Gemini key, demo courses use the same two Groq models as real ones.
        "question_generation": (
            Route("gemini", "gemini_model"),
            Route("groq", "groq_chat_model"),
            Route("groq", "groq_fallback_model"),
        ),
        "follow_up_decision": (
            Route("groq", "groq_chat_model"),
            Route("gemini", "gemini_model"),
            Route("groq", "groq_fallback_model"),
        ),
        "scoring": (
            Route("groq", "groq_chat_model"),
            Route("gemini", "gemini_model"),
            Route("groq", "groq_fallback_model"),
        ),
    },
    "real": {
        "question_generation": (
            Route("groq", "groq_chat_model"),
            Route("groq", "groq_fallback_model"),
        ),
        "follow_up_decision": (
            Route("groq", "groq_chat_model"),
            Route("groq", "groq_fallback_model"),
        ),
        "scoring": (
            Route("groq", "groq_chat_model"),
            Route("groq", "groq_fallback_model"),
        ),
    },
}

VERTEX_ROUTING_TABLE: RouteTable = {
    "demo": {
        "question_generation": (Route("vertex", "vertex_model"), Route("groq", "groq_chat_model")),
        "follow_up_decision": (Route("groq", "groq_chat_model"), Route("vertex", "vertex_model")),
        "scoring": (Route("vertex", "vertex_model"), Route("groq", "groq_chat_model")),
    },
    "real": {
        "question_generation": (Route("vertex", "vertex_model"), Route("groq", "groq_chat_model")),
        "follow_up_decision": (Route("groq", "groq_chat_model"), Route("vertex", "vertex_model")),
        "scoring": (Route("vertex", "vertex_model"), Route("groq", "groq_chat_model")),
    },
}


class LLMRouter:
    """Choose an allowed provider, retry once, fail over, and log every attempt."""

    def __init__(
        self,
        providers: Mapping[str, LLMProvider],
        *,
        session: Session,
        settings: Settings | None = None,
        backoff_seconds: float = 0.1,
        sleep: Callable[[float], None] = time.sleep,
        log_session_factory: Callable[[], Session] | None = None,
    ) -> None:
        if backoff_seconds < 0:
            raise ValueError("backoff_seconds must be non-negative")
        self.providers = providers
        self.session = session
        self.settings = settings
        self.backoff_seconds = backoff_seconds
        self.sleep = sleep
        self.log_session_factory = log_session_factory or self._new_log_session

    def complete(
        self,
        task: Task,
        messages: list[Message],
        schema: type[BaseModel] | None = None,
        *,
        course_id: UUID | None = None,
        data_mode: str | None = None,
        prompt_version: str | None = None,
    ) -> LLMResult:
        mode = self._resolve_data_mode(course_id, data_mode)
        settings = self.settings or get_settings()

        if settings.llm_provider_override == "fake":
            routes = (Route("fake", None),)
        else:
            table = VERTEX_ROUTING_TABLE if settings.vertex_enabled else ROUTING_TABLE
            try:
                routes = table[mode][task]
            except KeyError as exc:
                raise ValueError(f"Unsupported AI task or data mode: {task!r}/{mode!r}") from exc

        available = [route for route in routes if self.providers.get(route.provider) is not None]
        for route in available[:MAX_ROUTES_PER_CALL]:
            provider = self.providers[route.provider]
            model = self._model_for_route(route, settings)

            for attempt in range(2):
                started = time.monotonic()
                result: LLMResult | None = None
                try:
                    result = provider.complete(task, messages, schema, model=model)
                    if not isinstance(result, LLMResult):
                        raise TypeError("provider.complete must return LLMResult")
                    parsed = schema.model_validate_json(result.content) if schema else None
                    result = replace(
                        result,
                        model=result.model or model or "",
                        parsed=parsed,
                        prompt_version=result.prompt_version or prompt_version,
                    )
                except (
                    ProviderError,
                    httpx.HTTPError,
                    TimeoutError,
                    ValueError,
                    TypeError,
                ) as exc:
                    latency_ms = max(0, round((time.monotonic() - started) * 1000))
                    self._log_call(
                        task=task,
                        provider=route.provider,
                        model=result.model if result is not None else model,
                        course_id=course_id,
                        prompt_version=(result.prompt_version if result is not None else None)
                        or prompt_version,
                        latency_ms=latency_ms,
                        ok=False,
                        tokens_in=result.tokens_in if result is not None else None,
                        tokens_out=result.tokens_out if result is not None else None,
                        error=self._safe_error_label(exc),
                    )
                    logger.warning(
                        "AI provider attempt failed: task=%s provider=%s error=%s",
                        task,
                        route.provider,
                        type(exc).__name__,
                    )
                    if attempt == 0 and self._should_retry(exc):
                        self.sleep(self._retry_delay(exc, self.backoff_seconds, task))
                        continue
                    break

                latency_ms = max(0, round((time.monotonic() - started) * 1000))
                self._log_call(
                    task=task,
                    provider=route.provider,
                    model=result.model,
                    course_id=course_id,
                    prompt_version=result.prompt_version,
                    tokens_in=result.tokens_in,
                    tokens_out=result.tokens_out,
                    latency_ms=latency_ms,
                    ok=True,
                )
                return result

        raise AppError("ai_unavailable", "AI services are temporarily unavailable.")

    def transcribe(
        self,
        audio: bytes,
        language: str,
        *,
        filename: str = "audio.webm",
        content_type: str = "audio/webm",
        course_id: UUID | None = None,
        audio_seconds: float | None = None,
    ) -> Transcript:
        """Transcribe audio through the configured Whisper route and log each attempt.

        `audio_seconds` is the clip's length, logged when it is transcribed. A failed
        attempt has none: the provider may not have counted that audio (S9).
        """
        settings = self.settings or get_settings()
        route = (
            Route("fake", None)
            if settings.llm_provider_override == "fake"
            else Route("groq", "groq_stt_model")
        )
        provider = self.providers.get(route.provider)
        if provider is None:
            raise AppError("ai_unavailable", "AI services are temporarily unavailable.")
        model = self._model_for_route(route, settings)

        for attempt in range(2):
            started = time.monotonic()
            try:
                result = provider.transcribe(
                    audio,
                    language,
                    filename=filename,
                    content_type=content_type,
                    model=model,
                )
                if not isinstance(result, Transcript):
                    raise TypeError("provider.transcribe must return Transcript")
            except (ProviderError, httpx.HTTPError, TimeoutError, ValueError, TypeError) as exc:
                self._log_call(
                    task="transcription",
                    provider=route.provider,
                    model=model,
                    course_id=course_id,
                    prompt_version=None,
                    latency_ms=max(0, round((time.monotonic() - started) * 1000)),
                    ok=False,
                    error=self._safe_error_label(exc),
                )
                logger.warning(
                    "AI provider attempt failed: task=transcription provider=%s error=%s",
                    route.provider,
                    type(exc).__name__,
                )
                if attempt == 0 and self._should_retry(exc):
                    self.sleep(self._retry_delay(exc, self.backoff_seconds, "transcription"))
                    continue
                break

            self._log_call(
                task="transcription",
                provider=route.provider,
                model=model,
                course_id=course_id,
                prompt_version=None,
                latency_ms=max(0, round((time.monotonic() - started) * 1000)),
                ok=True,
                audio_seconds=audio_seconds,
            )
            return result

        raise AppError("ai_unavailable", "AI services are temporarily unavailable.")

    def _resolve_data_mode(self, course_id: UUID | None, data_mode: str | None) -> str:
        mode = data_mode if data_mode is not None else "real"
        if course_id is not None and self.session is not None:
            course = self.session.get(Course, course_id)
            mode = course.data_mode if course is not None else "real"
        if mode not in {"demo", "real"}:
            raise ValueError(f"Unsupported course data mode: {mode!r}")
        return mode

    @staticmethod
    def _model_for_route(route: Route, settings: Settings) -> str | None:
        if route.model is None:
            return None
        return getattr(settings, route.model)

    def _log_call(
        self,
        *,
        task: str,
        provider: str,
        model: str | None,
        course_id: UUID | None,
        prompt_version: str | None,
        latency_ms: int,
        ok: bool,
        tokens_in: int | None = None,
        tokens_out: int | None = None,
        audio_seconds: float | None = None,
        error: str | None = None,
    ) -> None:
        log_session: Session | None = None
        try:
            log_session = self.log_session_factory()
            log_session.add(
                LLMCall(
                    task=task,
                    provider=provider,
                    model=model or "",
                    course_id=course_id,
                    prompt_version=prompt_version,
                    tokens_in=tokens_in,
                    tokens_out=tokens_out,
                    audio_seconds=audio_seconds,
                    latency_ms=latency_ms,
                    ok=ok,
                    error=error,
                )
            )
            log_session.commit()
        except Exception as exc:
            if log_session is not None:
                with suppress(Exception):
                    log_session.rollback()
            logger.warning(
                "LLM call log write failed: task=%s provider=%s error=%s",
                task,
                provider,
                type(exc).__name__,
            )
        finally:
            if log_session is not None:
                with suppress(Exception):
                    log_session.close()

    @staticmethod
    def _should_retry(exc: Exception) -> bool:
        if isinstance(exc, ProviderError):
            return exc.retryable or exc.status_code == 429
        if isinstance(exc, (httpx.TimeoutException, TimeoutError, ValidationError)):
            return True
        if isinstance(exc, httpx.HTTPStatusError):
            return exc.response.status_code == 429
        return False

    @staticmethod
    def _retry_delay(exc: Exception, default: float, task: Task) -> float:
        cap = {
            "follow_up_decision": FOLLOW_UP_RETRY_AFTER_CAP_SECONDS,
            "question_generation": BACKGROUND_RETRY_AFTER_CAP_SECONDS,
            "scoring": BACKGROUND_RETRY_AFTER_CAP_SECONDS,
        }.get(task, RETRY_AFTER_CAP_SECONDS)
        if isinstance(exc, ProviderError) and exc.retry_after is not None:
            return max(0.0, min(exc.retry_after, cap))
        if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429:
            retry_after = exc.response.headers.get("Retry-After")
            if retry_after is not None:
                with suppress(ValueError):
                    return max(0.0, min(float(retry_after), cap))
        return default

    def _new_log_session(self) -> Session:
        bind = self.session.get_bind()
        if isinstance(bind, Connection):
            bind = bind.engine
        return Session(bind=bind, autoflush=False, expire_on_commit=False)

    @staticmethod
    def _safe_error_label(exc: Exception) -> str:
        """The error as stored in `LLMCall.error`; services/ai_usage.py reads it (S9)."""
        if isinstance(exc, ProviderError) and exc.status_code is not None:
            return f"{type(exc).__name__}:{exc.status_code}"
        if isinstance(exc, ProviderError) and isinstance(
            exc.__cause__, (httpx.TimeoutException, TimeoutError)
        ):
            return f"{type(exc).__name__}:timeout"
        if isinstance(exc, httpx.HTTPStatusError):
            return f"{type(exc).__name__}:{exc.response.status_code}"
        return type(exc).__name__


def get_router(session: Session, settings: Settings | None = None) -> LLMRouter:
    """Build the configured provider set and router for a database session."""
    settings = settings or get_settings()
    if settings.llm_provider_override == "fake":
        return LLMRouter(
            {"fake": FakeProvider(token_limit=shared_token_limit(settings.fake_tokens_per_minute))},
            session=session,
            settings=settings,
        )

    providers: dict[str, LLMProvider] = {}
    if settings.groq_api_key.get_secret_value():
        providers["groq"] = OpenAICompatibleProvider.groq(settings)
    if settings.gemini_api_key.get_secret_value():
        providers["gemini"] = OpenAICompatibleProvider.gemini(settings)
    if settings.vertex_enabled:
        providers["vertex"] = VertexProvider(settings)
    return LLMRouter(providers, session=session, settings=settings)
