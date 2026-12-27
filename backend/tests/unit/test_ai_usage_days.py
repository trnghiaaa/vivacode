"""Pure parts of the AI usage numbers (S9): provider days, error kinds, texts."""

from datetime import UTC, date, datetime

import pytest

from vivacode.schemas.ai_usage import UsageAmount
from vivacode.services.ai_usage import _amount_text, _error_kind, display_name, provider_day


def _utc(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=UTC)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("provider", "now", "day", "resets_at"),
    [
        ("groq", _utc(2026, 12, 27, 23, 59, 59), date(2026, 12, 27), _utc(2026, 12, 28)),
        ("groq", _utc(2026, 12, 28), date(2026, 12, 28), _utc(2026, 12, 29)),
        # Winter: Pacific midnight is 08:00 UTC. Summer: 07:00 UTC.
        ("gemini", _utc(2026, 12, 28, 7, 59), date(2026, 12, 27), _utc(2026, 12, 28, 8)),
        ("gemini", _utc(2026, 12, 28, 8), date(2026, 12, 28), _utc(2026, 12, 29, 8)),
        ("gemini", _utc(2026, 7, 1, 7), date(2026, 7, 1), _utc(2026, 7, 2, 7)),
        # The days the clocks change are 23 and 25 hours long.
        ("gemini", _utc(2026, 3, 8, 8), date(2026, 3, 8), _utc(2026, 3, 9, 7)),
        ("gemini", _utc(2026, 11, 1, 7), date(2026, 11, 1), _utc(2026, 11, 2, 8)),
        ("vertex", _utc(2026, 12, 28, 7, 59), date(2026, 12, 27), _utc(2026, 12, 28, 8)),
    ],
)
def test_a_providers_day_follows_its_own_reset(
    provider: str, now: datetime, day: date, resets_at: datetime
) -> None:
    today = provider_day(provider, now)
    assert (today.date, today.resets_at) == (day, resets_at)


@pytest.mark.parametrize(
    ("stored", "kind"),
    [
        ("ProviderError:429", "rate_limit"),
        ("HTTPStatusError:429", "rate_limit"),
        ("ProviderError:timeout", "timeout"),
        ("TimeoutError", "timeout"),
        ("ProviderError:504", "timeout"),
        ("ProviderError", "provider_error"),
        ("ProviderError:503", "provider_error"),
        ("ProviderError:401", "request_refused"),
        ("ValidationError", "invalid_answer"),
        ("TypeError", "other"),
        ("something private about a student", "other"),
        ("", "other"),
        (None, "other"),
    ],
)
def test_error_kind_never_repeats_the_stored_text(stored: str | None, kind: str) -> None:
    assert _error_kind(stored) == kind


@pytest.mark.parametrize(
    ("limit", "used", "total", "text"),
    [
        ("audio_seconds", 24_840, 28_800, "6.9 of 8 hours"),
        ("audio_seconds", 28_799, 28_800, "7.9 of 8 hours"),
        ("audio_seconds", 1_500, 1_800, "25 of 30 minutes"),
        ("requests", 820, 1_000, "820 of 1,000 requests"),
        ("tokens", 186_000, 200_000, "186,000 of 200,000 tokens"),
    ],
)
def test_the_email_says_how_much_was_used(limit: str, used: float, total: int, text: str) -> None:
    assert _amount_text(limit, UsageAmount(used=used, limit=total, percent=86)) == text


def test_display_name_drops_the_maker() -> None:
    assert display_name("openai/gpt-oss-120b") == "gpt-oss-120b"
    assert display_name("whisper-large-v3-turbo") == "whisper-large-v3-turbo"
    assert display_name("") == "unknown model"
