from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from tests.factories import create_user

from vivacode.config import Settings
from vivacode.models import PasswordResetToken, User
from vivacode.tasks import tick as tick_module
from vivacode.tasks.tick import run_tick, tick_task

TICK = "/api/v1/internal/tick"


def _cron_headers(settings: Settings) -> dict[str, str]:
    return {"X-Cron-Secret": settings.cron_secret.get_secret_value()}


def _reset_token(db_session: Session, user: User, *, expires_at: datetime) -> PasswordResetToken:
    token = PasswordResetToken(
        user_id=user.id, token_hash=f"hash-{expires_at.timestamp()}", expires_at=expires_at
    )
    db_session.add(token)
    db_session.commit()
    return token


@pytest.mark.parametrize("secret", [None, "", "not-the-cron-secret"])
def test_tick_without_the_cron_secret_is_not_found(client: TestClient, secret: str | None) -> None:
    headers = {} if secret is None else {"X-Cron-Secret": secret}

    response = client.post(TICK, headers=headers)

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_tick_with_the_cron_secret_needs_no_csrf_token(
    client: TestClient, test_settings: Settings
) -> None:
    client.cookies.clear()

    response = client.post(TICK, headers=_cron_headers(test_settings))

    assert response.status_code == 200
    tasks = {t["task"]: t for t in response.json()["tasks"]}
    assert tasks["expired_password_reset_tokens"]["ok"] is True


def test_tick_is_left_out_of_the_api_schema(client: TestClient) -> None:
    paths = client.app.openapi()["paths"]  # type: ignore[attr-defined]
    assert not [p for p in paths if "internal" in p]


def test_tick_deletes_expired_reset_links_and_keeps_live_ones(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    user = create_user(db_session)
    now = datetime.now(UTC)
    expired = _reset_token(db_session, user, expires_at=now - timedelta(minutes=1))
    live = _reset_token(db_session, user, expires_at=now + timedelta(minutes=30))
    expired_id, live_id = expired.id, live.id

    first = client.post(TICK, headers=_cron_headers(test_settings)).json()
    second = client.post(TICK, headers=_cron_headers(test_settings)).json()

    remaining = set(db_session.scalars(select(PasswordResetToken.id)).all())
    assert live_id in remaining and expired_id not in remaining

    def changed(body: dict[str, list[dict[str, object]]]) -> object:
        task = "expired_password_reset_tokens"
        return next(t["changed"] for t in body["tasks"] if t["task"] == task)

    # Safe to run twice: the second tick finds nothing left to do.
    assert changed(first) >= 1
    assert changed(second) == 0


def test_a_failing_task_is_rolled_back_and_the_others_still_run(db_session: Session) -> None:
    # Tasks never commit; run_tick commits once at the end.
    def add_user(session: Session, email: str) -> None:
        session.add(User(email=email, role="student", display_name="Tick"))
        session.flush()

    def adds_a_user_then_fails(session: Session, now: datetime) -> int:
        add_user(session, "rolled-back@example.edu")
        raise RuntimeError("boom")

    def adds_a_user(session: Session, now: datetime) -> int:
        add_user(session, "kept@example.edu")
        return 1

    results = run_tick(
        db_session,
        datetime.now(UTC),
        tasks={"fails": adds_a_user_then_fails, "works": adds_a_user},
    )

    assert [(r.task, r.ok, r.changed) for r in results] == [("fails", False, 0), ("works", True, 1)]
    emails = set(db_session.scalars(select(User.email)).all())
    assert "kept@example.edu" in emails
    assert "rolled-back@example.edu" not in emails


def test_task_names_must_be_unique(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tick_module, "_TASKS", {})

    @tick_task("only_once")
    def first(session: Session, now: datetime) -> int:
        return 0

    with pytest.raises(ValueError, match="only_once"):

        @tick_task("only_once")
        def second(session: Session, now: datetime) -> int:
            return 0
