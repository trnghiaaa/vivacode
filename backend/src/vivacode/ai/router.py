import logging
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, replace
from uuid import UUID

import httpx
from pydantic import BaseModel
from sqlalchemy.orm import Session

from vivacode.ai.provider import LLMProvider, LLMResult, Message, ProviderError, Task
from vivacode.config import Settings, get_settings
from vivacode.errors import AppError
from vivacode.models import Course, LLMCall

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Route:
    provider: str
    model: str | None


type RouteTable = Mapping[str, Mapping[str, tuple[Route, ...]]]


ROUTING_TABLE: RouteTable = {
    "demo": {
        "question_generation": (Route("gemini", None), Route("groq", "groq_chat_model")),
        "follow_up": (Route("groq", "groq_chat_model"), Route("gemini", None)),
        "follow_up_decision": (Route("groq", "groq_chat_model"), Route("gemini", None)),
        "scoring": (Route("groq", "groq_chat_model"), Route("gemini", None)),
        "rubric_scoring": (Route("groq", "groq_chat_model"), Route("gemini", None)),
    },
    "real": {
        "question_generation": (
            Route("groq", "groq_chat_model"),
            Route("groq", "groq_fallback_model"),
        ),
        "follow_up": (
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
        "rubric_scoring": (
            Route("groq", "groq_chat_model"),
            Route("groq", "groq_fallback_model"),
        ),
    },
}

VERTEX_ROUTING_TABLE: RouteTable = {
    "demo": {
        "question_generation": (Route("vertex", "vertex_model"), Route("groq", "groq_chat_model")),
        "follow_up": (Route("groq", "groq_chat_model"), Route("vertex", "vertex_model")),
        "follow_up_decision": (Route("groq", "groq_chat_model"), Route("vertex", "vertex_model")),
        "scoring": (Route("vertex", "vertex_model"), Route("groq", "groq_chat_model")),
        "rubric_scoring": (Route("vertex", "vertex_model"), Route("groq", "groq_chat_model")),
    },
    "real": {
        "question_generation": (Route("vertex", "vertex_model"), Route("groq", "groq_chat_model")),
        "follow_up": (Route("groq", "groq_chat_model"), Route("vertex", "vertex_model")),
        "follow_up_decision": (Route("groq", "groq_chat_model"), Route("vertex", "vertex_model")),
        "scoring": (Route("vertex", "vertex_model"), Route("groq", "groq_chat_model")),
        "rubric_scoring": (Route("vertex", "vertex_model"), Route("groq", "groq_chat_model")),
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
    ) -> None:
        if backoff_seconds < 0:
            raise ValueError("backoff_seconds must be non-negative")
        self.providers = providers
        self.session = session
        self.settings = settings
        self.backoff_seconds = backoff_seconds
        self.sleep = sleep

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

        for route in routes:
            provider = self.providers.get(route.provider)
            if provider is None:
                continue
            model = self._model_for_route(route, settings)

            for attempt in range(2):
                started = time.monotonic()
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
                        model=model,
                        course_id=course_id,
                        prompt_version=prompt_version,
                        latency_ms=latency_ms,
                        success=False,
                        error=self._safe_error_label(exc),
                    )
                    logger.warning(
                        "AI provider attempt failed: task=%s provider=%s error=%s",
                        task,
                        route.provider,
                        type(exc).__name__,
                    )
                    if attempt == 0:
                        self.sleep(self._retry_delay(exc, self.backoff_seconds))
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
                    success=True,
                )
                return result

        raise AppError("ai_unavailable", "AI services are temporarily unavailable.")

    def _resolve_data_mode(self, course_id: UUID | None, data_mode: str | None) -> str:
        mode = data_mode if data_mode is not None else "demo"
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
        success: bool,
        tokens_in: int | None = None,
        tokens_out: int | None = None,
        error: str | None = None,
    ) -> None:
        self.session.add(
            LLMCall(
                task=task,
                provider=provider,
                model=model or "",
                course_id=course_id,
                prompt_version=prompt_version,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                latency_ms=latency_ms,
                success=success,
                error=error,
            )
        )
        self.session.flush()

    @staticmethod
    def _retry_delay(exc: Exception, default: float) -> float:
        if isinstance(exc, ProviderError) and exc.retry_after is not None:
            return max(0.0, min(exc.retry_after, 30.0))
        if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429:
            retry_after = exc.response.headers.get("Retry-After")
            if retry_after is not None:
                with suppress(ValueError):
                    return max(0.0, min(float(retry_after), 30.0))
        return default

    @staticmethod
    def _safe_error_label(exc: Exception) -> str:
        if isinstance(exc, ProviderError) and exc.status_code is not None:
            return f"{type(exc).__name__}:{exc.status_code}"
        if isinstance(exc, httpx.HTTPStatusError):
            return f"{type(exc).__name__}:{exc.response.status_code}"
        return type(exc).__name__
