from __future__ import annotations

from collections.abc import Mapping
from contextlib import suppress
from typing import Any

import httpx
from pydantic import BaseModel, SecretStr

from vivacode.ai.provider import LLMResult, Message, ProviderError, Task, Transcript
from vivacode.config import Settings

GROQ_BASE_URL = "https://api.groq.com/openai/v1/"
GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
TEMPERATURE = 0.2
# A 12-question pool is long JSON, and Groq's gpt-oss counts its reasoning
# tokens against the same limit, so the batch was cut off mid-answer. Raise the
# limit and keep reasoning short for this task only.
GROQ_MAX_COMPLETION_TOKENS: Mapping[str, int] = {"question_generation": 8192}
GROQ_LOW_REASONING_TASKS = frozenset({"question_generation"})
GROQ_REASONING_MODEL_PREFIX = "openai/gpt-oss"
# A student waits for the follow-up decision between two questions. Two tries on each
# of two models have to end within 30 seconds, when the page's own request gives up.
TASK_TIMEOUT_SECONDS: Mapping[str, float] = {"follow_up_decision": 6.0}


class OpenAICompatibleProvider:
    """OpenAI-compatible chat and transcription API client (Groq or Gemini)."""

    def __init__(
        self,
        *,
        name: str,
        base_url: str,
        api_key: str | SecretStr,
        default_model: str,
        transcription_model: str | None = None,
        client: httpx.Client | None = None,
        timeout: float = 30.0,
    ) -> None:
        key = api_key.get_secret_value() if isinstance(api_key, SecretStr) else api_key
        if not key:
            raise ValueError(f"{name} API key is not configured")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self.name = name
        self._api_key = key
        self.default_model = default_model
        self.transcription_model = transcription_model
        self._client = client or httpx.Client(
            base_url=base_url.rstrip("/") + "/",
            timeout=timeout,
        )
        self._owns_client = client is None

    @classmethod
    def groq(
        cls,
        settings: Settings,
        *,
        client: httpx.Client | None = None,
        timeout: float = 30.0,
    ) -> OpenAICompatibleProvider:
        return cls(
            name="groq",
            base_url=GROQ_BASE_URL,
            api_key=settings.groq_api_key,
            default_model=settings.groq_chat_model,
            transcription_model=settings.groq_stt_model,
            client=client,
            timeout=timeout,
        )

    @classmethod
    def gemini(
        cls,
        settings: Settings,
        *,
        client: httpx.Client | None = None,
        timeout: float = 30.0,
    ) -> OpenAICompatibleProvider:
        return cls(
            name="gemini",
            base_url=GEMINI_BASE_URL,
            api_key=settings.gemini_api_key,
            default_model=settings.gemini_model,
            client=client,
            timeout=timeout,
        )

    def complete(
        self,
        task: Task,
        messages: list[Message],
        schema: type[BaseModel] | None = None,
        *,
        model: str | None = None,
    ) -> LLMResult:
        selected_model = model or self.default_model
        if not selected_model:
            raise ValueError(f"{self.name} chat model is not configured")

        payload: dict[str, Any] = {
            "model": selected_model,
            "messages": messages,
            "temperature": TEMPERATURE,
        }
        if schema is not None:
            payload["response_format"] = {"type": "json_object"}
        if self.name == "groq":
            max_tokens = GROQ_MAX_COMPLETION_TOKENS.get(task)
            if max_tokens is not None:
                payload["max_completion_tokens"] = max_tokens
            if task in GROQ_LOW_REASONING_TASKS and selected_model.startswith(
                GROQ_REASONING_MODEL_PREFIX
            ):
                payload["reasoning_effort"] = "low"

        response = self._post(
            "chat/completions",
            json=payload,
            timeout=TASK_TIMEOUT_SECONDS.get(task, httpx.USE_CLIENT_DEFAULT),
        )
        try:
            body = response.json()
            choice = body["choices"][0]
            content = choice["message"]["content"]
            if not isinstance(content, str):
                raise TypeError("completion content was not text")
            usage: Mapping[str, Any] = body.get("usage") or {}
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderError("Provider returned an invalid completion response") from exc

        return LLMResult(
            content=content,
            model=selected_model,
            tokens_in=self._optional_int(usage.get("prompt_tokens")),
            tokens_out=self._optional_int(usage.get("completion_tokens")),
        )

    def transcribe(
        self,
        audio: bytes,
        language: str,
        *,
        filename: str = "audio.wav",
        content_type: str = "audio/wav",
        model: str | None = None,
    ) -> Transcript:
        if self.name != "groq":
            raise ProviderError(f"{self.name} does not provide the configured transcription API")
        selected_model = model or self.transcription_model
        if not selected_model:
            raise ValueError(f"{self.name} transcription model is not configured")
        if not audio:
            raise ValueError("audio must not be empty")

        response = self._post(
            "audio/transcriptions",
            data={
                "model": selected_model,
                "language": language,
                "response_format": "verbose_json",
            },
            files={"file": (filename, audio, content_type)},
        )
        try:
            body = response.json()
            text = body["text"]
            if not isinstance(text, str):
                raise TypeError("transcription text was not a string")
            segments = tuple(
                {
                    "start": float(segment["start"]),
                    "end": float(segment["end"]),
                    "text": str(segment["text"]),
                    # Used to tell real silence from Whisper inventing words on a
                    # silent clip (design section 10, "Silent or empty answer").
                    **(
                        {"no_speech_prob": float(segment["no_speech_prob"])}
                        if "no_speech_prob" in segment
                        else {}
                    ),
                }
                for segment in body.get("segments", [])
            )
        except (ValueError, KeyError, TypeError) as exc:
            raise ProviderError("Provider returned an invalid transcription response") from exc
        return Transcript(text=text, segments=segments)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def _post(self, path: str, **kwargs: Any) -> httpx.Response:
        try:
            response = self._client.post(
                path,
                headers={"Authorization": f"Bearer {self._api_key}"},
                **kwargs,
            )
        except httpx.TimeoutException as exc:
            raise ProviderError("Provider request timed out", retryable=True) from exc
        except httpx.HTTPError as exc:
            raise ProviderError("Provider request failed", retryable=True) from exc

        if response.is_error:
            retry_after: float | None = None
            value = response.headers.get("Retry-After")
            if value is not None:
                with suppress(ValueError):
                    retry_after = float(value)
            raise ProviderError(
                f"{self.name} request failed",
                status_code=response.status_code,
                retryable=response.status_code == 429 or response.status_code >= 500,
                retry_after=retry_after,
            )
        return response

    @staticmethod
    def _optional_int(value: object) -> int | None:
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    def __enter__(self) -> OpenAICompatibleProvider:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
