"""AI usage (L12, S9). Every lecturer sees the same numbers, so nothing here names a
course or a student, and an error is only its kind, never the stored text."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel

AIProvider = Literal["groq", "gemini", "vertex", "fake"]
AITask = Literal["question_generation", "follow_up_decision", "scoring", "transcription"]
UsageLimit = Literal["requests", "tokens", "audio_seconds"]
UsageErrorKind = Literal[
    "rate_limit", "timeout", "provider_error", "request_refused", "invalid_answer", "other"
]


class UsageTotals(BaseModel):
    """Every model together, each since its own provider's last reset. Requests the
    provider refused with a rate limit count as errors only."""

    requests: int
    tokens: int
    audio_seconds: float
    errors: int


class UsageAmount(BaseModel):
    used: float
    # The daily limit from AI_DAILY_BUDGETS; null when none is set.
    limit: int | None
    # Rounded down, so 79.9% never reads as 80%. Above 100 when the limit is passed.
    percent: int | None


class ModelUsage(BaseModel):
    provider: AIProvider
    model: str
    # The model without its maker: "gpt-oss-120b" for "openai/gpt-oss-120b".
    name: str
    # What the app uses it for first, or what it was used for today when it isn't in
    # the settings any more.
    tasks: list[AITask]
    # Used only when another model fails.
    fallback_only: bool
    requests: UsageAmount
    tokens: UsageAmount
    audio_seconds: UsageAmount
    errors: int
    resets_at: datetime


class UsageWarning(BaseModel):
    """A model at 80% or more of a daily limit: its highest one."""

    provider: AIProvider
    model: str
    name: str
    limit: UsageLimit
    percent: int
    resets_at: datetime


class UsageDay(BaseModel):
    date: date
    requests: int


class ProviderUsage(BaseModel):
    provider: AIProvider
    resets_at: datetime
    # The last 14 days, oldest first, ending today. A day starts when the provider's
    # daily limits reset.
    days: list[UsageDay]


class UsageError(BaseModel):
    at: datetime
    provider: AIProvider
    model: str
    name: str
    task: AITask
    kind: UsageErrorKind


class LLMUsageOut(BaseModel):
    generated_at: datetime
    totals: UsageTotals
    models: list[ModelUsage]
    warnings: list[UsageWarning]
    providers: list[ProviderUsage]
    # The latest 10 failed calls of the last 14 days, newest first.
    recent_errors: list[UsageError]
