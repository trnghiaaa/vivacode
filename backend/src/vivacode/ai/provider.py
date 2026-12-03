from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from pydantic import BaseModel

type Task = str
type Message = dict[str, str]


@dataclass(frozen=True)
class LLMResult:
    """Raw provider output and usage metadata for one completion."""

    content: str
    model: str = ""
    tokens_in: int | None = None
    tokens_out: int | None = None
    parsed: BaseModel | None = None
    prompt_version: str | None = None


@dataclass(frozen=True)
class Transcript:
    """Provider transcription result."""

    text: str
    segments: tuple[dict[str, float | str], ...] = ()


class ProviderError(Exception):
    """A provider failure that can be retried or routed to a fallback."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


class LLMProvider(Protocol):
    """Synchronous contract implemented by configured AI providers."""

    name: str

    def complete(
        self,
        task: Task,
        messages: list[Message],
        schema: type[BaseModel] | None = None,
        *,
        model: str | None = None,
    ) -> LLMResult: ...

    def transcribe(
        self,
        audio: bytes,
        language: str,
        *,
        model: str | None = None,
    ) -> Transcript: ...
