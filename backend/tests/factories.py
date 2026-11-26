from datetime import datetime
from itertools import count

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from vivacode.models.users import User
from vivacode.services.auth import CSRF_COOKIE_NAME
from vivacode.services.passwords import hash_password, normalize_email

_user_seq = count(1)


def create_user(
    session: Session,
    *,
    email: str | None = None,
    password: str | None = "Correct-Horse-Battery-99!",
    role: str = "lecturer",
    display_name: str = "Test User",
    failed_logins: int = 0,
    locked_until: datetime | None = None,
    session_version: int = 0,
) -> User:
    """Create and persist a User row for tests."""
    seq = next(_user_seq)
    resolved_email = normalize_email(email or f"user{seq}@example.edu")
    user = User(
        email=resolved_email,
        password_hash=hash_password(password) if password is not None else None,
        role=role,
        display_name=display_name,
        failed_logins=failed_logins,
        locked_until=locked_until,
        session_version=session_version,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def csrf_headers(
    client: TestClient,
    *,
    origin: str = "http://localhost:3000",
) -> dict[str, str]:
    """Ensure csrf_token cookie is present on client and return Origin + X-CSRF-Token headers."""
    token = client.cookies.get(CSRF_COOKIE_NAME)
    if not token:
        client.get("/api/v1/health")
        token = client.cookies.get(CSRF_COOKIE_NAME)
    assert token, "csrf_token cookie was not set by middleware"
    return {"Origin": origin, "X-CSRF-Token": token}
