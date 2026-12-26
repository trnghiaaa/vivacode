from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel

from vivacode.ai.openai_compatible import TEMPERATURE
from vivacode.ai.provider import LLMResult, Message, ProviderError, Task, Transcript
from vivacode.config import Settings

# As TASK_TIMEOUT_SECONDS for the other providers, but longer: a timeout here isn't retried,
# so with Groq's two tries before it the decision still ends within 30 seconds.
FOLLOW_UP_TIMEOUT_MS = 10_000


class VertexProvider:
    """Gemini provider using Google Vertex AI and ADC credentials."""

    name = "vertex"

    def __init__(self, settings: Settings, *, client: Any | None = None) -> None:
        if not settings.vertex_enabled:
            raise ValueError("Vertex AI is disabled; set VERTEX_ENABLED=true to enable it")
        if not settings.google_cloud_project or not settings.google_cloud_location:
            raise ValueError("Vertex AI project and location must be configured")
        if not settings.vertex_model:
            raise ValueError("Vertex AI model must be configured")
        self.default_model = settings.vertex_model
        if client is not None:
            self._client = client
            return

        try:
            from google import genai
            from google.auth import load_credentials_from_file
        except ImportError as exc:
            raise RuntimeError("Vertex AI requires the google-genai dependency") from exc

        credentials_path = settings.google_application_credentials
        if credentials_path:
            if not Path(credentials_path).is_file():
                raise ValueError("Vertex AI service-account credentials file was not found")
            credentials, _ = load_credentials_from_file(
                credentials_path,
                scopes=["https://www.googleapis.com/auth/cloud-platform"],
            )
        else:
            credentials = None

        self._client = genai.Client(
            vertex=True,
            project=settings.google_cloud_project,
            location=settings.google_cloud_location,
            credentials=credentials,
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

        system_parts: list[str] = []
        contents: list[dict[str, Any]] = []
        for message in messages:
            role = message.get("role")
            content = message.get("content")
            if not isinstance(content, str):
                raise ValueError("AI message content must be text")
            if role == "system":
                system_parts.append(content)
            elif role in {"user", "assistant", "model"}:
                contents.append(
                    {
                        "role": "model" if role in {"assistant", "model"} else "user",
                        "parts": [{"text": content}],
                    }
                )
            else:
                raise ValueError(f"Unsupported AI message role: {role!r}")

        from google.genai import types

        config: dict[str, Any] = {
            "system_instruction": "\n\n".join(system_parts) or None,
            "temperature": TEMPERATURE,
        }
        if schema is not None:
            config["response_mime_type"] = "application/json"
        if task == "follow_up_decision":
            config["http_options"] = types.HttpOptions(timeout=FOLLOW_UP_TIMEOUT_MS)

        try:
            response = self._client.models.generate_content(
                model=selected_model,
                contents=contents,
                config=types.GenerateContentConfig(**config),
            )
        except Exception as exc:
            raise self._provider_error(exc) from exc

        text = response.text
        if not isinstance(text, str):
            raise ProviderError("Vertex AI returned an empty completion")
        usage = getattr(response, "usage_metadata", None)
        return LLMResult(
            content=text,
            model=selected_model,
            tokens_in=self._optional_int(getattr(usage, "prompt_token_count", None)),
            tokens_out=self._optional_int(getattr(usage, "candidates_token_count", None)),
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
        selected_model = model or self.default_model
        if not audio:
            raise ValueError("audio must not be empty")

        from google.genai import types

        try:
            response = self._client.models.generate_content(
                model=selected_model,
                contents=[
                    f"Transcribe this audio in {language}. Return only the spoken words.",
                    types.Part.from_bytes(data=audio, mime_type=content_type),
                ],
                config=types.GenerateContentConfig(temperature=0.0),
            )
        except Exception as exc:
            raise self._provider_error(exc) from exc

        if not isinstance(response.text, str):
            raise ProviderError("Vertex AI returned an empty transcription")
        return Transcript(text=response.text)

    @staticmethod
    def _provider_error(exc: Exception) -> ProviderError:
        status_code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
        if callable(status_code):
            status_code = status_code()
        if not isinstance(status_code, int):
            status_code = None
        return ProviderError(
            "Vertex AI request failed",
            status_code=status_code,
        )

    @staticmethod
    def _optional_int(value: object) -> int | None:
        return value if isinstance(value, int) and not isinstance(value, bool) else None
