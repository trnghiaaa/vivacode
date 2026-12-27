"""GET /admin/llm-usage (PBI-46) and the AI usage warning email (PBI-41, S9)."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session
from tests.factories import create_course, create_user, sign_in

from vivacode.config import DailyBudget, DailyBudgets, Settings
from vivacode.email import Mailer, MemoryBackend
from vivacode.models import EmailLog, LLMCall
from vivacode.schemas.ai_usage import LLMUsageOut, ModelUsage
from vivacode.services import ai_usage
from vivacode.tasks.tick import run_tick

USAGE = "/api/v1/admin/llm-usage"
CHAT = "openai/gpt-oss-120b"
WHISPER = "whisper-large-v3-turbo"
GEMINI = "gemini-flash-test"
# 10:00 in Vietnam on 28 December: Groq's 28th, but still Gemini's 27th.
NOW = datetime(2026, 12, 28, 3, tzinfo=UTC)


def _call(
    session: Session,
    *,
    at: datetime = NOW,
    provider: str = "groq",
    model: str = CHAT,
    task: str = "scoring",
    tokens: tuple[int, int] | None = None,
    audio: float | None = None,
    error: str | None = None,
    **values: object,
) -> LLMCall:
    row = LLMCall(
        created_at=at,
        provider=provider,
        model=model,
        task=task,
        tokens_in=tokens[0] if tokens else None,
        tokens_out=tokens[1] if tokens else None,
        audio_seconds=None if audio is None else Decimal(str(audio)),
        latency_ms=100,
        ok=error is None,
        error=error,
        **values,
    )
    session.add(row)
    session.commit()
    return row


def _settings(settings: Settings, budgets: DailyBudgets | None = None) -> Settings:
    return settings.model_copy(
        update={"ai_daily_budgets": budgets or {}, "gemini_model": GEMINI, "vertex_enabled": False}
    )


def _usage(
    session: Session,
    settings: Settings,
    budgets: DailyBudgets | None = None,
    *,
    now: datetime = NOW,
) -> LLMUsageOut:
    return ai_usage.get_llm_usage(session, _settings(settings, budgets), now)


def _model(usage: LLMUsageOut, model: str) -> ModelUsage:
    return next(m for m in usage.models if m.model == model)


# The numbers ------------------------------------------------------------------------


def test_usage_adds_up_today_per_model(db_session: Session, test_settings: Settings) -> None:
    _call(db_session, tokens=(100, 20))
    _call(db_session, tokens=(200, 30), error="ValidationError")
    _call(db_session, error="ProviderError:timeout")
    _call(db_session, model=WHISPER, task="transcription", audio=31.5)
    _call(db_session, model=WHISPER, task="transcription", audio=10.25)

    usage = _usage(db_session, test_settings)

    chat, whisper = _model(usage, CHAT), _model(usage, WHISPER)
    assert (chat.requests.used, chat.tokens.used, chat.errors) == (3, 350, 2)
    assert (whisper.requests.used, whisper.audio_seconds.used) == (2, 41.75)
    assert usage.totals.model_dump() == {
        "requests": 5,
        "tokens": 350,
        "audio_seconds": 41.75,
        "errors": 2,
    }
    assert chat.name == "gpt-oss-120b"


def test_a_rate_limited_call_counts_as_an_error_only(
    db_session: Session, test_settings: Settings
) -> None:
    _call(db_session, tokens=(10, 5))
    _call(db_session, error="ProviderError:429")
    _call(db_session, error="ProviderError:503")

    usage = _usage(db_session, test_settings)

    assert _model(usage, CHAT).requests.used == 2
    assert usage.totals.errors == 2
    groq = next(p for p in usage.providers if p.provider == "groq")
    assert groq.days[-1].requests == 2


def test_each_provider_counts_from_its_own_reset(
    db_session: Session, test_settings: Settings
) -> None:
    groq_reset = datetime(2026, 12, 28, tzinfo=UTC)
    gemini_reset = datetime(2026, 12, 27, 8, tzinfo=UTC)
    second = timedelta(seconds=1)
    for at in (groq_reset - second, groq_reset):
        _call(db_session, at=at)
    for at in (gemini_reset - second, gemini_reset, groq_reset - second):
        _call(db_session, at=at, provider="gemini", model=GEMINI)

    usage = _usage(db_session, test_settings)

    assert _model(usage, CHAT).requests.used == 1
    assert _model(usage, GEMINI).requests.used == 2
    days = {p.provider: p.days for p in usage.providers}
    assert [(d.date, d.requests) for d in days["groq"][-2:]] == [
        (date(2026, 12, 27), 1),
        (date(2026, 12, 28), 1),
    ]
    assert [(d.date, d.requests) for d in days["gemini"][-2:]] == [
        (date(2026, 12, 26), 1),
        (date(2026, 12, 27), 2),
    ]
    assert {p.provider: p.resets_at for p in usage.providers} == {
        "groq": datetime(2026, 12, 29, tzinfo=UTC),
        "gemini": datetime(2026, 12, 28, 8, tzinfo=UTC),
    }


def test_gemini_days_follow_daylight_saving(db_session: Session, test_settings: Settings) -> None:
    # The clocks went back on 1 November 2026: that day started at 07:00 UTC and the
    # next one at 08:00 UTC.
    for at in (
        datetime(2026, 11, 1, 6, 59, tzinfo=UTC),
        datetime(2026, 11, 1, 7, 0, tzinfo=UTC),
        datetime(2026, 11, 2, 7, 59, tzinfo=UTC),
        datetime(2026, 11, 2, 8, 0, tzinfo=UTC),
    ):
        _call(db_session, at=at, provider="gemini", model=GEMINI)

    usage = _usage(db_session, test_settings, now=datetime(2026, 11, 2, 12, tzinfo=UTC))

    days = next(p for p in usage.providers if p.provider == "gemini").days
    assert [(d.date.day, d.requests) for d in days[-3:]] == [(31, 1), (1, 2), (2, 1)]
    assert _model(usage, GEMINI).requests.used == 1


def test_history_is_14_days_with_the_empty_ones(
    db_session: Session, test_settings: Settings
) -> None:
    first = datetime(2026, 12, 15, tzinfo=UTC)
    _call(db_session, at=first)
    _call(db_session, at=first - timedelta(seconds=1))

    days = next(p for p in _usage(db_session, test_settings).providers if p.provider == "groq").days

    assert [d.date for d in days] == [date(2026, 12, 15 + i) for i in range(14)]
    assert [d.requests for d in days] == [1, *[0] * 13]


def test_no_use_still_lists_the_models_in_the_settings(
    db_session: Session, test_settings: Settings
) -> None:
    usage = _usage(db_session, test_settings)

    assert [(m.provider, m.model, m.fallback_only) for m in usage.models] == [
        ("groq", CHAT, False),
        ("groq", WHISPER, False),
        ("gemini", GEMINI, False),
        ("groq", "openai/gpt-oss-20b", True),
    ]
    assert _model(usage, CHAT).tasks == ["question_generation", "follow_up_decision", "scoring"]
    assert _model(usage, WHISPER).tasks == ["transcription"]
    assert usage.totals.requests == 0
    assert usage.warnings == [] and usage.recent_errors == []
    assert all(d.requests == 0 for p in usage.providers for d in p.days)


def test_a_model_no_longer_in_the_settings_still_shows(
    db_session: Session, test_settings: Settings
) -> None:
    _call(db_session, model="old-model", task="follow_up_decision")
    budgets: DailyBudgets = {"groq": {"typo-model": DailyBudget(requests=5)}}

    usage = _usage(db_session, test_settings, budgets)

    assert _model(usage, "old-model").tasks == ["follow_up_decision"]
    assert _model(usage, "typo-model").requests.limit == 5


# The 80% warning --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("used", "percent", "warns"), [(79, 79, False), (80, 80, True), (104, 104, True)]
)
def test_the_warning_starts_at_80_percent(
    db_session: Session, test_settings: Settings, used: int, percent: int, warns: bool
) -> None:
    for _ in range(used):
        _call(db_session)

    usage = _usage(db_session, test_settings, {"groq": {CHAT: DailyBudget(requests=100)}})

    assert _model(usage, CHAT).requests.percent == percent
    assert [w.percent for w in usage.warnings] == ([percent] if warns else [])


def test_just_under_80_percent_does_not_warn_or_read_as_80(
    db_session: Session, test_settings: Settings
) -> None:
    _call(db_session, model=WHISPER, task="transcription", audio=79.99)
    budgets: DailyBudgets = {"groq": {WHISPER: DailyBudget(audio_seconds=100)}}

    usage = _usage(db_session, test_settings, budgets)

    assert _model(usage, WHISPER).audio_seconds.percent == 79
    assert usage.warnings == []


def test_each_model_warns_once_for_its_highest_limit(
    db_session: Session, test_settings: Settings
) -> None:
    for _ in range(9):
        _call(db_session, tokens=(80, 15))
    _call(db_session, model=WHISPER, task="transcription", audio=81)

    usage = _usage(
        db_session,
        test_settings,
        {
            "groq": {
                CHAT: DailyBudget(requests=10, tokens=900),
                WHISPER: DailyBudget(requests=100, audio_seconds=100),
            }
        },
    )

    assert [(w.name, w.limit, w.percent) for w in usage.warnings] == [
        ("gpt-oss-120b", "tokens", 95),
        (WHISPER, "audio_seconds", 81),
    ]
    assert usage.warnings[0].resets_at == datetime(2026, 12, 29, tzinfo=UTC)


def test_a_model_without_a_budget_never_warns(db_session: Session, test_settings: Settings) -> None:
    for _ in range(50):
        _call(db_session, tokens=(100_000, 100_000))

    usage = _usage(db_session, test_settings, {"groq": {WHISPER: DailyBudget(requests=1)}})

    assert usage.warnings == []
    chat = _model(usage, CHAT)
    assert (chat.requests.limit, chat.requests.percent) == (None, None)


# Errors and privacy -----------------------------------------------------------------


def test_recent_errors_are_the_latest_10_of_14_days(
    db_session: Session, test_settings: Settings
) -> None:
    _call(db_session, at=NOW - timedelta(days=20), error="ProviderError:401")
    for minutes in range(12):
        _call(db_session, at=NOW - timedelta(minutes=minutes), error="ProviderError:429")
    _call(db_session)

    errors = _usage(db_session, test_settings).recent_errors

    assert [e.at for e in errors] == [NOW - timedelta(minutes=m) for m in range(10)]
    assert {e.kind for e in errors} == {"rate_limit"}


def test_the_answer_has_no_names_and_no_stored_error_text(
    client: TestClient, db_session: Session
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer, name="Secret Course Name")
    _call(
        db_session,
        at=datetime.now(UTC) - timedelta(seconds=5),
        error="An Nguyen said something private",
        course_id=course.id,
    )
    sign_in(client, lecturer)

    response = client.get(USAGE)

    assert response.status_code == 200
    assert response.json()["recent_errors"][0]["kind"] == "other"
    for private in ("Secret Course Name", "An Nguyen", str(course.id), lecturer.email):
        assert private not in response.text


@pytest.mark.parametrize("role", ["tutor", "student"])
def test_only_lecturers_can_read_it(client: TestClient, db_session: Session, role: str) -> None:
    assert client.get(USAGE).status_code == 401

    sign_in(client, create_user(db_session, role=role))

    response = client.get(USAGE)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


# The email --------------------------------------------------------------------------

BUDGETS: DailyBudgets = {
    "groq": {CHAT: DailyBudget(requests=10), WHISPER: DailyBudget(audio_seconds=100)}
}


@pytest.fixture()
def lecturers(db_session: Session) -> list[str]:
    for role in ("tutor", "student"):
        create_user(db_session, role=role)
    return sorted(create_user(db_session, role="lecturer").email for _ in range(2))


def _tick(
    session: Session,
    settings: Settings,
    backend: MemoryBackend,
    *,
    budgets: DailyBudgets | None = None,
    now: datetime = NOW,
) -> int:
    results = run_tick(
        session,
        now,
        tasks={},
        settings=_settings(settings, BUDGETS if budgets is None else budgets),
        mailer=Mailer(backend=backend, frontend_url="https://vivacode.test"),
    )
    assert [(r.task, r.ok) for r in results] == [("ai_usage_warnings", True)]
    return results[0].changed


def _to_new(backend: MemoryBackend, lecturers: list[str]) -> list[str]:
    """Only the lecturers this test made; other tests may leave some behind."""
    return sorted(e.to for e in backend.outbox if e.to in lecturers)


def test_every_lecturer_gets_one_email_however_often_the_task_runs(
    db_session: Session, test_settings: Settings, lecturers: list[str]
) -> None:
    _call(db_session, model=WHISPER, task="transcription", audio=86.4)
    backend = MemoryBackend()

    _tick(db_session, test_settings, backend)
    again = _tick(db_session, test_settings, backend)
    _call(db_session, model=WHISPER, task="transcription", audio=20)
    later = _tick(db_session, test_settings, backend, now=NOW + timedelta(hours=20))

    assert _to_new(backend, lecturers) == lecturers
    assert (again, later) == (0, 0)
    email = next(e for e in backend.outbox if e.to in lecturers)
    assert email.subject == ("whisper-large-v3-turbo (Groq) has used 86% of today's audio limit")
    assert "1.4 of 1.7 minutes" in email.text
    assert "resets on 29 Dec 2026, 07:00 (Vietnam time)." in email.text
    assert "https://vivacode.test/usage" in email.text


def test_each_model_and_each_day_has_its_own_email(
    db_session: Session, test_settings: Settings, lecturers: list[str]
) -> None:
    tomorrow = NOW + timedelta(days=1)
    for at in (NOW, tomorrow):
        _call(db_session, at=at, model=WHISPER, task="transcription", audio=90)
    for _ in range(8):
        _call(db_session)
    backend = MemoryBackend()

    _tick(db_session, test_settings, backend)
    assert _to_new(backend, lecturers) == sorted(lecturers * 2)

    _tick(db_session, test_settings, backend, now=tomorrow)
    assert _to_new(backend, lecturers) == sorted(lecturers * 3)


def test_a_failed_email_is_tried_3_times_in_all(
    db_session: Session, test_settings: Settings, lecturers: list[str]
) -> None:
    _call(db_session, model=WHISPER, task="transcription", audio=90)
    down = MemoryBackend(fail_with="Resend answered HTTP 500")

    for _ in range(5):
        assert _tick(db_session, test_settings, down) == 0

    rows = db_session.scalars(
        select(EmailLog).where(
            EmailLog.template == "ai_usage_warning", EmailLog.to_email == lecturers[0]
        )
    ).all()
    assert [row.status for row in rows] == ["failed"] * 3
    works = MemoryBackend()
    _tick(db_session, test_settings, works)
    assert _to_new(works, lecturers) == []


def test_an_email_that_fails_once_goes_out_on_the_next_tick(
    db_session: Session, test_settings: Settings, lecturers: list[str]
) -> None:
    _call(db_session, model=WHISPER, task="transcription", audio=90)
    _tick(db_session, test_settings, MemoryBackend(fail_with="down"))
    works = MemoryBackend()

    _tick(db_session, test_settings, works)
    _tick(db_session, test_settings, works)

    assert _to_new(works, lecturers) == lecturers


@pytest.mark.parametrize("budgets", [{}, BUDGETS], ids=["no-budgets", "79-percent"])
def test_no_email_without_a_warning(
    db_session: Session, test_settings: Settings, lecturers: list[str], budgets: DailyBudgets
) -> None:
    _call(db_session, model=WHISPER, task="transcription", audio=79.9)
    backend = MemoryBackend()

    assert _tick(db_session, test_settings, backend, budgets=budgets) == 0
    assert backend.outbox == []


def test_two_ticks_at_once_send_one_email(
    db_session: Session, db_engine: Engine, test_settings: Settings, lecturers: list[str]
) -> None:
    _call(db_session, model=WHISPER, task="transcription", audio=90)
    sent = MemoryBackend()
    _tick(db_session, test_settings, sent)
    related_id = db_session.scalars(
        select(EmailLog.related_id).where(EmailLog.to_email == lecturers[0])
    ).one()

    # Another connection doesn't see that row yet, as when both ticks run together: the
    # first to claim the email holds it, and the second leaves it alone.
    with Session(db_engine) as first, Session(db_engine) as second:
        assert related_id is not None
        assert ai_usage._claim_warning(first, "other@example.edu", related_id) is True
        assert ai_usage._claim_warning(second, "other@example.edu", related_id) is False


def test_a_failure_while_warning_leaves_the_other_tasks_done(
    db_session: Session, test_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fails(*_a: object, **_k: object) -> int:
        raise RuntimeError("boom")

    monkeypatch.setattr(ai_usage, "send_usage_warnings", fails)
    results = run_tick(
        db_session,
        NOW,
        tasks={"other": lambda _session, _now: 3},
        settings=test_settings,
        mailer=Mailer(backend=MemoryBackend()),
    )

    assert [(r.task, r.ok, r.changed) for r in results] == [
        ("other", True, 3),
        ("ai_usage_warnings", False, 0),
    ]
