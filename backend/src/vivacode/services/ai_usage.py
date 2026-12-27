"""AI use against the daily limits, and the 80% warning (S9, design section 9).

The numbers come from `LLMCall`, which holds one row per attempt. Every lecturer sees
the same ones, so nothing here returns a course, a student or a stored error text.

- Limits are per model (AI_DAILY_BUDGETS), because Groq sets them that way.
- Every logged attempt counts, except one refused with a rate limit (429), which shows
  as an error only.
- A provider's day starts when its daily limits reset, so the same moment can be a
  different day for Groq and for Gemini.
"""

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Text, and_, cast, func, literal, or_, select
from sqlalchemy.orm import Session

from vivacode.ai.router import ROUTING_TABLE, VERTEX_ROUTING_TABLE
from vivacode.config import DailyBudget, Settings
from vivacode.email import Mailer, templates
from vivacode.models import EmailLog, LLMCall, User
from vivacode.schemas.ai_usage import (
    LLMUsageOut,
    ModelUsage,
    ProviderUsage,
    UsageAmount,
    UsageDay,
    UsageError,
    UsageTotals,
    UsageWarning,
)

WARNING_PERCENT = 80
HISTORY_DAYS = 14
RECENT_ERRORS = 10
MAX_EMAIL_TRIES = 3

# Google's daily limits reset at midnight Pacific time, daylight saving included. Groq
# doesn't say when its do, so 00:00 UTC is our assumption (docs/fix-later.md).
_PACIFIC = ZoneInfo("America/Los_Angeles")
_ZONES: dict[str, tzinfo] = {"groq": UTC, "gemini": _PACIFIC, "vertex": _PACIFIC, "fake": UTC}
_ZONE_NAMES = {"groq": "UTC", "fake": "UTC", "gemini": str(_PACIFIC), "vertex": str(_PACIFIC)}

PROVIDER_NAMES = {"groq": "Groq", "gemini": "Gemini", "vertex": "Vertex AI", "fake": "Fake AI"}
_LIMIT_WORDS = {"requests": "request", "tokens": "token", "audio_seconds": "audio"}
_TASK_ORDER = ("question_generation", "follow_up_decision", "scoring", "transcription")

# Makes an EmailLog.related_id from a model and a day: the record a warning is about.
_WARNING_NAMESPACE = uuid.UUID("5b0a7f0e-6f0b-4d6e-9f55-3c1f4c8f2a41")


@dataclass(frozen=True)
class ProviderDay:
    date: date
    resets_at: datetime


def provider_day(provider: str, now: datetime) -> ProviderDay:
    """The provider's day that `now` is in, and when it ends."""
    zone = _ZONES[provider]
    today = now.astimezone(zone).date()
    return ProviderDay(
        date=today,
        resets_at=datetime.combine(today + timedelta(days=1), time(), zone).astimezone(UTC),
    )


def _period_start(provider: str, now: datetime, days: int) -> datetime:
    """When the provider's day `days - 1` days before today started."""
    zone = _ZONES[provider]
    first = now.astimezone(zone).date() - timedelta(days=days - 1)
    return datetime.combine(first, time(), zone).astimezone(UTC)


def display_name(model: str) -> str:
    """ "gpt-oss-120b" for "openai/gpt-oss-120b". Gemini calls that failed before the
    router logged their model have none."""
    return model.rsplit("/", maxsplit=1)[-1] or "unknown model"


@dataclass(frozen=True)
class _Counts:
    requests: int = 0
    tokens: int = 0
    audio_seconds: Decimal = Decimal(0)
    errors: int = 0
    tasks: frozenset[str] = frozenset()


type _Key = tuple[str, str, date]  # provider, model, the provider's day


def _count_calls(session: Session, now: datetime, *, days: int) -> dict[_Key, _Counts]:
    """Use per provider, model and provider day, for the last `days` days with today."""
    refused = func.coalesce(LLMCall.error, "").like("%:429")
    result: dict[_Key, _Counts] = {}
    for provider in _ZONES:
        # Written into the query as text, so GROUP BY sees the same expression.
        zone = literal(_ZONE_NAMES[provider], Text, literal_execute=True)
        day = func.date(func.timezone(zone, LLMCall.created_at))
        rows = session.execute(
            select(
                LLMCall.model,
                day,
                func.count().filter(~refused),
                func.coalesce(func.sum(LLMCall.tokens_in).filter(~refused), 0),
                func.coalesce(func.sum(LLMCall.tokens_out).filter(~refused), 0),
                func.coalesce(func.sum(LLMCall.audio_seconds).filter(~refused), 0),
                func.count().filter(LLMCall.ok.is_(False)),
                func.array_agg(LLMCall.task.distinct()),
            )
            .where(
                LLMCall.provider == provider,
                LLMCall.created_at >= _period_start(provider, now, days),
                LLMCall.created_at < provider_day(provider, now).resets_at,
            )
            .group_by(LLMCall.model, day)
        )
        for model, on, requests, tokens_in, tokens_out, audio, errors, tasks in rows:
            result[(provider, model, on)] = _Counts(
                requests=requests,
                tokens=int(tokens_in) + int(tokens_out),
                audio_seconds=Decimal(audio),
                errors=errors,
                tasks=frozenset(tasks),
            )
    return result


def _configured_models(settings: Settings) -> dict[tuple[str, str], tuple[set[str], bool]]:
    """The models the settings name, in the order L12 lists them, each with the tasks it
    is the first choice for and whether it is only a fallback."""
    table = VERTEX_ROUTING_TABLE if settings.vertex_enabled else ROUTING_TABLE
    first: dict[tuple[str, str], set[str]] = {
        ("groq", settings.groq_chat_model): set(),
        ("groq", settings.groq_stt_model): {"transcription"},
    }
    fallbacks: dict[tuple[str, str], set[str]] = {}
    for routes in table.values():
        for task, choices in routes.items():
            for place, route in enumerate(choices):
                model = getattr(settings, route.model) if route.model else ""
                if model:
                    target = first if place == 0 else fallbacks
                    target.setdefault((route.provider, model), set()).add(task)
    result = {key: (tasks, not tasks) for key, tasks in first.items() if key[1]}
    for key in fallbacks:
        result.setdefault(key, (set(), True))
    return result


def _amount(used: int | Decimal, limit: int | None) -> UsageAmount:
    percent = int(used * 100 // limit) if limit else None
    return UsageAmount(used=float(used), limit=limit, percent=percent)


def _models_today(
    settings: Settings, counts: dict[_Key, _Counts], now: datetime
) -> list[ModelUsage]:
    """Every model in the settings, with a limit, or used today."""
    configured = _configured_models(settings)
    today = {provider: provider_day(provider, now) for provider in _ZONES}
    used = {(p, m): c for (p, m, on), c in counts.items() if on == today[p].date}
    limited = [(p, m) for p, models in settings.ai_daily_budgets.items() for m in models]

    result: list[ModelUsage] = []
    for provider, model in dict.fromkeys([*configured, *limited, *sorted(used)]):
        count = used.get((provider, model), _Counts())
        budget = settings.ai_daily_budgets.get(provider, {}).get(model, DailyBudget())
        tasks, fallback_only = configured.get((provider, model), (count.tasks, False))
        result.append(
            ModelUsage(
                provider=provider,  # type: ignore[arg-type]
                model=model,
                name=display_name(model),
                tasks=[task for task in _TASK_ORDER if task in tasks],  # type: ignore[misc]
                fallback_only=fallback_only,
                requests=_amount(count.requests, budget.requests),
                tokens=_amount(count.tokens, budget.tokens),
                audio_seconds=_amount(count.audio_seconds, budget.audio_seconds),
                errors=count.errors,
                resets_at=today[provider].resets_at,
            )
        )
    return result


def _warnings(models: Iterable[ModelUsage]) -> list[UsageWarning]:
    """One warning for each model at 80% or more of a limit, for its highest limit."""
    result: list[UsageWarning] = []
    for model in models:
        percent, limit = max(
            ((getattr(model, name).percent or 0, name) for name in _LIMIT_WORDS),
            key=lambda pair: pair[0],
        )
        if percent >= WARNING_PERCENT:
            result.append(
                UsageWarning(
                    provider=model.provider,
                    model=model.model,
                    name=model.name,
                    limit=limit,  # type: ignore[arg-type]
                    percent=percent,
                    resets_at=model.resets_at,
                )
            )
    return sorted(result, key=lambda warning: -warning.percent)


def _error_kind(error: str | None) -> str:
    """The kind of a stored error label (LLMRouter._safe_error_label), never its text."""
    name, _, detail = (error or "").partition(":")
    if detail == "429":
        return "rate_limit"
    if detail in {"timeout", "408", "504"} or "Timeout" in name:
        return "timeout"
    if detail.isdigit() and 400 <= int(detail) < 500:
        return "request_refused"
    if name == "ValidationError":
        return "invalid_answer"
    if name == "ProviderError" or detail.isdigit():
        return "provider_error"
    return "other"


def _recent_errors(session: Session, now: datetime) -> list[UsageError]:
    in_period = or_(
        *(
            and_(
                LLMCall.provider == provider,
                LLMCall.created_at >= _period_start(provider, now, HISTORY_DAYS),
            )
            for provider in _ZONES
        )
    )
    rows: Iterable[Any] = session.execute(
        select(LLMCall.created_at, LLMCall.provider, LLMCall.model, LLMCall.task, LLMCall.error)
        .where(LLMCall.ok.is_(False), LLMCall.created_at <= now, in_period)
        .order_by(LLMCall.created_at.desc(), LLMCall.id)
        .limit(RECENT_ERRORS)
    )
    return [
        UsageError(
            at=at,
            provider=provider,
            model=model,
            name=display_name(model),
            task=task,
            kind=_error_kind(error),  # type: ignore[arg-type]
        )
        for at, provider, model, task, error in rows
    ]


def _provider_history(
    counts: dict[_Key, _Counts], providers: Iterable[str], now: datetime
) -> list[ProviderUsage]:
    result: list[ProviderUsage] = []
    for provider in providers:
        today = provider_day(provider, now)
        per_day: dict[date, int] = {}
        for (name, _model, on), count in counts.items():
            if name == provider:
                per_day[on] = per_day.get(on, 0) + count.requests
        days = [today.date - timedelta(days=back) for back in reversed(range(HISTORY_DAYS))]
        result.append(
            ProviderUsage(
                provider=provider,  # type: ignore[arg-type]
                resets_at=today.resets_at,
                days=[UsageDay(date=on, requests=per_day.get(on, 0)) for on in days],
            )
        )
    return result


def get_llm_usage(session: Session, settings: Settings, now: datetime) -> LLMUsageOut:
    """GET /admin/llm-usage (L12, and the banner on every lecturer page)."""
    counts = _count_calls(session, now, days=HISTORY_DAYS)
    models = _models_today(settings, counts, now)
    shown = {model.provider for model in models} | {provider for provider, _, _ in counts}
    return LLMUsageOut(
        generated_at=now,
        totals=UsageTotals(
            requests=int(sum(model.requests.used for model in models)),
            tokens=int(sum(model.tokens.used for model in models)),
            audio_seconds=round(sum(model.audio_seconds.used for model in models), 2),
            errors=sum(model.errors for model in models),
        ),
        models=models,
        warnings=_warnings(models),
        providers=_provider_history(counts, [p for p in _ZONES if p in shown], now),
        recent_errors=_recent_errors(session, now),
    )


# The warning email -------------------------------------------------------------------


def _amount_text(limit: str, amount: UsageAmount) -> str:
    """ "6.9 of 8 hours", "820 of 1,000 requests"."""
    total = amount.limit or 0
    if limit != "audio_seconds":
        return f"{int(amount.used):,} of {total:,} {limit}"
    size, unit = (3600, "hours") if total >= 3600 else (60, "minutes")
    # Cut, not rounded: 7.96 hours never reads as "8 of 8 hours" before the limit.
    used = int(amount.used * 10 // size) / 10
    return f"{used:g} of {round(total / size, 1):g} {unit}"


def send_usage_warnings(session: Session, settings: Settings, mailer: Mailer, now: datetime) -> int:
    """Email every lecturer about each model at 80% of a daily limit (design section 5).

    At most one email per lecturer, model and day. One that fails is tried again on the
    next ticks, 3 times in all. Commits after each email, so a crash can't lose the
    record of one that went out; call it with nothing else pending. Returns how many
    were sent.
    """
    models = _models_today(settings, _count_calls(session, now, days=1), now)
    warnings = _warnings(models)
    if not warnings:
        session.rollback()
        return 0
    by_key = {(model.provider, model.model): model for model in models}
    lecturers = session.execute(
        select(User.email, User.display_name).where(User.role == "lecturer").order_by(User.email)
    ).all()
    session.rollback()  # only reads so far: hold nothing open while sending

    sent = 0
    for warning in warnings:
        provider = PROVIDER_NAMES[warning.provider]
        day = provider_day(warning.provider, now).date
        related_id = uuid.uuid5(_WARNING_NAMESPACE, f"{warning.provider}/{warning.model}/{day}")
        usage = getattr(by_key[(warning.provider, warning.model)], warning.limit)
        for email, name in lecturers:
            if not _claim_warning(session, email, related_id):
                session.rollback()
                continue
            row = mailer.send(
                session,
                to=email,
                email=templates.ai_usage_warning(
                    frontend_url=mailer.frontend_url,
                    recipient_name=name,
                    model=warning.name,
                    provider=provider,
                    percent=warning.percent,
                    limit=_LIMIT_WORDS[warning.limit],
                    amount=_amount_text(warning.limit, usage),
                    resets_at=warning.resets_at,
                ),
                related_id=related_id,
            )
            sent += row.status == "sent"
            session.commit()
    return sent


def _claim_warning(session: Session, email: str, related_id: uuid.UUID) -> bool:
    """Whether this warning still has to go to this address. Holds a lock until the
    commit, so two ticks at once can't both send it."""
    key = func.hashtextextended(cast(f"ai_usage_warning:{related_id}:{email}", Text), 0)
    if not session.scalar(select(func.pg_try_advisory_xact_lock(key))):
        return False
    statuses = session.scalars(
        select(EmailLog.status).where(
            EmailLog.template == "ai_usage_warning",
            EmailLog.related_id == related_id,
            EmailLog.to_email == email,
        )
    ).all()
    return "sent" not in statuses and len(statuses) < MAX_EMAIL_TRIES
