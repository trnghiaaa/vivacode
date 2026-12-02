"""POST /auth/password-reset and /auth/password-reset/confirm (P3, M1)."""

import re
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from tests.factories import create_user, csrf_headers

from vivacode.email import Mailer, MemoryBackend
from vivacode.models.ops import EmailLog
from vivacode.models.users import PasswordResetToken, User
from vivacode.services.password_reset import hash_token
from vivacode.services.passwords import verify_password

RESET = "/api/v1/auth/password-reset"
CONFIRM = "/api/v1/auth/password-reset/confirm"
OLD_PASSWORD = "Correct-Horse-Battery-99!"
NEW_PASSWORD = "a-much-better-passphrase"
_TOKEN_RE = re.compile(r"/reset-password\?token=([A-Za-z0-9_\-]+)")


@pytest.fixture()
def outbox(client: TestClient) -> MemoryBackend:
    backend = MemoryBackend()
    client.app.state.mailer = Mailer(backend=backend, frontend_url="http://localhost:3000")
    return backend


def _post(client: TestClient, url: str, body: dict[str, str]) -> httpx.Response:
    return client.post(url, json=body, headers=csrf_headers(client))


def _token_from(backend: MemoryBackend) -> str:
    match = _TOKEN_RE.search(backend.outbox[-1].text)
    assert match is not None
    return match.group(1)


def _request_token(client: TestClient, outbox: MemoryBackend, email: str) -> str:
    assert _post(client, RESET, {"email": email}).status_code == 204
    return _token_from(outbox)


def _logs(session: Session) -> list[EmailLog]:
    return list(session.scalars(select(EmailLog)))


# ---- Step 1: ask for a link ----


def test_reset_request_known_email_sends_link_and_logs(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    user = create_user(db_session, email="lan@example.edu", display_name="Lan")

    response = _post(client, RESET, {"email": "lan@example.edu"})

    assert response.status_code == 204
    assert response.content == b""
    [sent] = outbox.outbox
    assert sent.to == "lan@example.edu"
    assert sent.subject == "Reset your VivaCode password"
    assert sent.text.startswith("Hello Lan,")
    assert "http://localhost:3000/privacy" in sent.text

    token = _token_from(outbox)
    stored = db_session.scalars(select(PasswordResetToken)).one()
    assert stored.user_id == user.id
    assert stored.token_hash == hash_token(token)
    assert timedelta(minutes=59) < stored.expires_at - datetime.now(UTC) <= timedelta(hours=1)

    [log] = _logs(db_session)
    assert (log.to_email, log.template, log.status, log.related_id) == (
        "lan@example.edu",
        "password_reset",
        "sent",
        user.id,
    )


def test_reset_request_matches_email_ignoring_case_and_spaces(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    create_user(db_session, email="minh@example.edu")

    response = _post(client, RESET, {"email": "  Minh@Example.EDU "})

    assert response.status_code == 204
    assert [m.to for m in outbox.outbox] == ["minh@example.edu"]


def test_reset_request_unknown_email_answers_ok_and_sends_nothing(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    response = _post(client, RESET, {"email": "nobody@example.edu"})

    assert response.status_code == 204
    assert outbox.outbox == []
    assert _logs(db_session) == []
    assert db_session.scalars(select(PasswordResetToken)).all() == []


@pytest.mark.parametrize("exists", [True, False])
def test_reset_request_fourth_in_an_hour_is_rate_limited(
    client: TestClient, db_session: Session, outbox: MemoryBackend, exists: bool
) -> None:
    # Same answer whether or not the account exists, so the limit leaks nothing.
    if exists:
        create_user(db_session, email="busy@example.edu")

    for _ in range(3):
        assert _post(client, RESET, {"email": "busy@example.edu"}).status_code == 204
    response = _post(client, RESET, {"email": "BUSY@example.edu"})

    assert response.status_code == 429
    assert response.json()["error"]["code"] == "rate_limited"
    assert 0 < int(response.headers["Retry-After"]) <= 3600
    assert len(outbox.outbox) == (3 if exists else 0)


def test_reset_request_limit_is_per_email(client: TestClient, outbox: MemoryBackend) -> None:
    for _ in range(3):
        _post(client, RESET, {"email": "a@example.edu"})

    assert _post(client, RESET, {"email": "b@example.edu"}).status_code == 204


def test_reset_request_send_failure_still_answers_ok_and_logs_failed(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    create_user(db_session, email="fail@example.edu")
    outbox.fail_with = "SMTP send failed for fail@example.edu"

    response = _post(client, RESET, {"email": "fail@example.edu"})

    assert response.status_code == 204
    [log] = _logs(db_session)
    assert log.status == "failed"
    assert log.error is not None
    assert "fail@example.edu" not in log.error


@pytest.mark.parametrize("email", ["", "not-an-email", "a@b", "@example.edu"])
def test_reset_request_invalid_email_is_validation_error(
    client: TestClient, outbox: MemoryBackend, email: str
) -> None:
    response = _post(client, RESET, {"email": email})

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert "email" in error["fields"]


def test_reset_request_without_csrf_is_rejected(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    create_user(db_session, email="csrf@example.edu")

    response = client.post(RESET, json={"email": "csrf@example.edu"})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_failed"
    assert outbox.outbox == []


# ---- Step 2: choose a new password ----


def test_reset_confirm_sets_password_uses_up_links_and_ends_sessions(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    user = create_user(db_session, email="an@example.edu", password=OLD_PASSWORD)
    signed_in = client.post(
        "/api/v1/auth/login",
        json={"email": "an@example.edu", "password": OLD_PASSWORD},
        headers=csrf_headers(client),
    )
    assert signed_in.status_code == 200
    assert client.get("/api/v1/me").status_code == 200
    first = _request_token(client, outbox, "an@example.edu")
    second = _request_token(client, outbox, "an@example.edu")

    response = _post(client, CONFIRM, {"token": second, "new_password": NEW_PASSWORD})

    assert response.status_code == 204
    db_session.expire_all()
    refreshed = db_session.get(User, user.id)
    assert refreshed is not None and refreshed.password_hash is not None
    assert verify_password(NEW_PASSWORD, refreshed.password_hash)
    assert all(t.used_at is not None for t in db_session.scalars(select(PasswordResetToken)))
    # The session from before the reset no longer works.
    assert client.get("/api/v1/me").status_code == 401

    for token in (first, second):
        again = _post(client, CONFIRM, {"token": token, "new_password": NEW_PASSWORD})
        assert again.status_code == 404
        assert again.json()["error"]["code"] == "not_found"


def test_reset_confirm_clears_sign_in_lockout(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    user = create_user(
        db_session,
        email="locked@example.edu",
        failed_logins=5,
        locked_until=datetime.now(UTC) + timedelta(seconds=60),
    )
    token = _request_token(client, outbox, "locked@example.edu")

    _post(client, CONFIRM, {"token": token, "new_password": NEW_PASSWORD})

    db_session.expire_all()
    refreshed = db_session.get(User, user.id)
    assert refreshed is not None
    assert refreshed.failed_logins == 0
    assert refreshed.locked_until is None


def test_reset_confirm_expired_link_is_not_found(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    user = create_user(db_session, email="late@example.edu", password=OLD_PASSWORD)
    token = _request_token(client, outbox, "late@example.edu")
    row = db_session.scalars(select(PasswordResetToken)).one()
    row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db_session.commit()

    response = _post(client, CONFIRM, {"token": token, "new_password": NEW_PASSWORD})

    assert response.status_code == 404
    assert response.json()["error"]["message"] == (
        "This reset link has expired or was already used."
    )
    db_session.expire_all()
    refreshed = db_session.get(User, user.id)
    assert refreshed is not None and refreshed.password_hash is not None
    assert verify_password(OLD_PASSWORD, refreshed.password_hash)


def test_reset_confirm_unknown_token_is_not_found(client: TestClient) -> None:
    response = _post(client, CONFIRM, {"token": "made-up", "new_password": NEW_PASSWORD})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


@pytest.mark.parametrize(
    ("password", "fragment"),
    [("short1234", "at least 10"), ("Password123", "too common"), ("1234567890", "too common")],
)
def test_reset_confirm_weak_password_is_validation_error_and_keeps_link(
    client: TestClient,
    db_session: Session,
    outbox: MemoryBackend,
    password: str,
    fragment: str,
) -> None:
    create_user(db_session, email="weak@example.edu")
    token = _request_token(client, outbox, "weak@example.edu")

    response = _post(client, CONFIRM, {"token": token, "new_password": password})

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert fragment in error["fields"]["new_password"]
    # The link still works, so the user can try a better password.
    assert _post(client, CONFIRM, {"token": token, "new_password": NEW_PASSWORD}).status_code == 204


def test_request_password_reset_unaccepted_account_without_password_returns_204_and_sends_nothing(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    user = create_user(db_session, email="stub@example.edu", password=None, role="student")

    response = _post(client, RESET, {"email": user.email})

    assert response.status_code == 204
    assert outbox.outbox == []
    assert (
        db_session.scalar(select(PasswordResetToken).where(PasswordResetToken.user_id == user.id))
        is None
    )
    assert db_session.scalar(select(EmailLog).where(EmailLog.to_email == user.email)) is None
