import base64
import json
import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi import Response
from pydantic import SecretStr, ValidationError

from vivacode.api.deps import set_session_cookie
from vivacode.config import Settings
from vivacode.errors import AppError
from vivacode.models.users import User
from vivacode.schemas.auth import Me, UpdateMeRequest
from vivacode.services.auth import (
    SESSION_TTL_SECONDS,
    UnknownEmailLoginLimiter,
    create_session_token,
    decode_session_token,
)
from vivacode.services.passwords import (
    PASSWORD_MAX_LENGTH,
    PASSWORD_MIN_LENGTH,
    get_common_passwords,
    hash_password,
    is_valid_email,
    validate_password_error,
    verify_password,
)

_DUMMY_FERNET_KEY = base64.urlsafe_b64encode(b"unit-token-encryption-key-32byte").decode("ascii")


def _dummy_settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url="postgresql+psycopg://unit:unit@localhost:5432/unit",
        session_secret=SecretStr("unit-session-secret-0123456789abcdef"),
        token_encryption_key=SecretStr(_DUMMY_FERNET_KEY),
        cron_secret=SecretStr("unit-cron-secret"),
        frontend_url="http://localhost:3000",
        llm_provider_override="fake",
    )


def _make_user(*, role: str = "lecturer", session_version: int = 0) -> User:
    return User(
        id=uuid.uuid4(),
        email="lecturer@example.edu",
        password_hash=None,
        role=role,
        display_name="Dr Lan",
        session_version=session_version,
    )


def _decode_b64url_json(segment: str) -> dict[str, object]:
    padded = segment + "=" * (-len(segment) % 4)
    return json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))


def test_common_passwords_loads_via_importlib_resources() -> None:
    common = get_common_passwords()
    assert len(common) >= 2000
    assert all(len(entry) >= PASSWORD_MIN_LENGTH for entry in common)
    assert all(entry == entry.lower() for entry in common)


def test_validate_password_error_enforces_length_and_common_list() -> None:
    assert validate_password_error("short1234") is not None
    assert validate_password_error("a" * (PASSWORD_MAX_LENGTH + 1)) is not None
    assert validate_password_error("cOrReCt-HoRsE-99!") is None
    assert validate_password_error("a" * PASSWORD_MAX_LENGTH) is None
    assert validate_password_error("my correct horse battery") is None

    sample_common = next(iter(get_common_passwords()))
    assert validate_password_error(sample_common) is not None
    assert validate_password_error(sample_common.upper()) is not None


def test_argon2_hash_and_verify_round_trip() -> None:
    hashed = hash_password("correct horse battery staple")
    assert hashed.startswith("$argon2")
    assert verify_password("correct horse battery staple", hashed) is True
    assert verify_password("wrong password here", hashed) is False


def test_email_validation_accepts_valid_and_rejects_invalid() -> None:
    assert is_valid_email("  Student.1@Example.EDU  ") is True
    assert is_valid_email("not-an-email") is False
    assert is_valid_email("bad@localhost") is False
    assert is_valid_email("two@@example.edu") is False
    assert is_valid_email("bad space@example.edu") is False


def test_jwt_create_and_decode_contains_standard_claims() -> None:
    settings = _dummy_settings()
    user = _make_user(role="tutor", session_version=3)
    now = datetime.now(UTC)

    token = create_session_token(user, settings, now=now)
    parts = token.split(".")
    assert len(parts) == 3

    header = _decode_b64url_json(parts[0])
    payload = _decode_b64url_json(parts[1])
    assert header["alg"] == "HS256"
    assert payload["sub"] == str(user.id)
    assert payload["role"] == "tutor"
    assert payload["sv"] == 3
    assert payload["exp"] - payload["iat"] == SESSION_TTL_SECONDS

    claims = decode_session_token(token, settings)
    assert claims.user_id == user.id
    assert claims.role == "tutor"
    assert claims.session_version == 3


def test_jwt_decode_rejects_expired_tampered_and_invalid_claims() -> None:
    settings = _dummy_settings()
    user = _make_user()
    expired = create_session_token(
        user,
        settings,
        now=datetime.now(UTC) - timedelta(hours=9),
    )
    with pytest.raises(AppError) as exc_info:
        decode_session_token(expired, settings)
    assert exc_info.value.code == "unauthenticated"

    valid = create_session_token(user, settings)
    parts = valid.split(".")
    tampered = f"{parts[0]}.{parts[1]}.{'A' * len(parts[2])}"
    with pytest.raises(AppError) as exc_info:
        decode_session_token(tampered, settings)
    assert exc_info.value.code == "unauthenticated"

    now_ts = int(datetime.now(UTC).timestamp())
    missing_sv = jwt.encode(
        {"sub": str(user.id), "role": "lecturer", "iat": now_ts, "exp": now_ts + 60},
        settings.session_secret.get_secret_value(),
        algorithm="HS256",
    )
    with pytest.raises(AppError) as exc_info:
        decode_session_token(missing_sv, settings)
    assert exc_info.value.code == "unauthenticated"

    bool_sv = jwt.encode(
        {"sub": str(user.id), "role": "lecturer", "sv": True, "iat": now_ts, "exp": now_ts + 60},
        settings.session_secret.get_secret_value(),
        algorithm="HS256",
    )
    with pytest.raises(AppError) as exc_info:
        decode_session_token(bool_sv, settings)
    assert exc_info.value.code == "unauthenticated"


def test_settings_cookie_secure_defaults_true_and_accepts_false(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("COOKIE_SECURE", raising=False)
    default_settings = _dummy_settings()
    assert default_settings.cookie_secure is True

    insecure_settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://unit:unit@localhost:5432/unit",
        session_secret=SecretStr("unit-session-secret"),
        token_encryption_key=SecretStr(_DUMMY_FERNET_KEY),
        cron_secret=SecretStr("unit-cron-secret"),
        frontend_url="http://localhost:3000",
        cookie_secure=False,
    )
    assert insecure_settings.cookie_secure is False


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("http://localhost:3000/", "http://localhost:3000"),
        ("http://localhost:3000///", "http://localhost:3000"),
        ("  http://localhost:3000/  ", "http://localhost:3000"),
        ("HTTP://LOCALHOST:3000/", "http://localhost:3000"),
        ("HTTPS://App.Example.COM", "https://app.example.com"),
        ("https://app.example.com:8443/", "https://app.example.com:8443"),
        ("http://[::1]:3000/", "http://[::1]:3000"),
    ],
)
def test_settings_frontend_url_normalizes_valid_origins(raw: str, expected: str) -> None:
    cfg = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://unit:unit@localhost:5432/unit",
        session_secret=SecretStr("unit-session-secret"),
        token_encryption_key=SecretStr(_DUMMY_FERNET_KEY),
        cron_secret=SecretStr("unit-cron-secret"),
        frontend_url=raw,
    )
    assert cfg.frontend_url == expected


@pytest.mark.parametrize(
    "bad_url",
    [
        "*",
        "https://*.example.com",
        "http://localhost:3000/app",
        "http://localhost:3000/app/",
        "",
        "   ",
        "ftp://localhost:3000",
        "http://localhost:3000?a=1",
        "http://localhost:3000#frag",
        "http://",
        "http://user:pass@localhost:3000",
    ],
)
def test_settings_frontend_url_rejects_invalid_values(
    bad_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sentinel = "recognisable-frontend-url-test-sentinel"
    monkeypatch.setenv("SESSION_SECRET", sentinel)

    with pytest.raises(ValidationError) as exc_info:
        Settings(
            _env_file=None,
            database_url="postgresql+psycopg://unit:unit@localhost:5432/unit",
            token_encryption_key=SecretStr(_DUMMY_FERNET_KEY),
            cron_secret=SecretStr("unit-cron-secret"),
            frontend_url=bad_url,
        )

    assert "FRONTEND_URL" in str(exc_info.value)
    assert sentinel not in str(exc_info.value)


def test_unknown_email_limiter_countdown_expiry_and_oldest_eviction() -> None:
    limiter = UnknownEmailLoginLimiter(max_entries=3)
    t0 = datetime(2026, 11, 26, 9, 0, tzinfo=UTC)

    # Countdown 4 -> 3 -> 2 -> 1 -> newly locked -> already locked
    outcomes = [
        limiter.record_attempt("missing@example.edu", t0 + timedelta(seconds=i)) for i in range(6)
    ]
    assert [o.tries_left for o in outcomes[:4]] == [4, 3, 2, 1]
    assert all(not o.already_locked and not o.newly_locked for o in outcomes[:4])
    assert outcomes[4].newly_locked is True and outcomes[4].retry_after == 60
    assert outcomes[5].already_locked is True and outcomes[5].retry_after == 59

    # Keyed by 32-byte sha256 digest, never plaintext
    assert all(isinstance(k, bytes) and len(k) == 32 for k in limiter._entries)
    assert b"missing@example.edu" not in b"".join(limiter._entries.keys())

    # After 60s lockout expires, counter resets
    after_lock = limiter.record_attempt("missing@example.edu", t0 + timedelta(seconds=66))
    assert after_lock.tries_left == 4
    assert not after_lock.already_locked and not after_lock.newly_locked

    # 16 minutes after last attempt (unlocked), counter does NOT reset
    after_16m = limiter.record_attempt("missing@example.edu", t0 + timedelta(minutes=16, seconds=7))
    assert after_16m.tries_left == 3

    # Oldest-first eviction at capacity=3
    limiter.clear()
    limiter.record_attempt("a@example.edu", t0)
    limiter.record_attempt("b@example.edu", t0 + timedelta(seconds=1))
    limiter.record_attempt("c@example.edu", t0 + timedelta(seconds=2))
    # Touch a@example.edu so b@example.edu becomes the oldest
    assert limiter.record_attempt("a@example.edu", t0 + timedelta(seconds=3)).tries_left == 3
    # Adding d@example.edu evicts b@example.edu
    limiter.record_attempt("d@example.edu", t0 + timedelta(seconds=4))
    assert len(limiter._entries) == 3
    assert limiter.record_attempt("b@example.edu", t0 + timedelta(seconds=5)).tries_left == 4
    assert limiter.record_attempt("a@example.edu", t0 + timedelta(seconds=6)).tries_left == 2


def test_me_schema_normalizes_missing_notification_prefs_to_true() -> None:
    user_empty = User(
        id=uuid.uuid4(),
        email="lecturer@example.edu",
        password_hash=None,
        role="lecturer",
        display_name="Dr Lan",
        notification_prefs={},
    )
    me_empty = Me.model_validate(user_empty)
    assert me_empty.notification_prefs.invite_accepted is True
    assert me_empty.notification_prefs.viva_submitted is True

    user_partial = User(
        id=uuid.uuid4(),
        email="tutor@example.edu",
        password_hash=None,
        role="tutor",
        display_name="Tutor An",
        notification_prefs={"viva_submitted": False},
    )
    me_partial = Me.model_validate(user_partial)
    assert me_partial.notification_prefs.invite_accepted is True
    assert me_partial.notification_prefs.viva_submitted is False


def test_update_me_request_forbids_extra_fields_and_explicit_nulls() -> None:
    empty = UpdateMeRequest.model_validate({})
    assert empty.model_fields_set == set()

    with pytest.raises(ValidationError):
        UpdateMeRequest.model_validate({"role": "lecturer"})

    with pytest.raises(ValidationError):
        UpdateMeRequest.model_validate({"notification_prefs": {"extra_flag": True}})

    with pytest.raises(ValidationError):
        UpdateMeRequest.model_validate({"display_name": None})

    with pytest.raises(ValidationError):
        UpdateMeRequest.model_validate({"notification_prefs": {"invite_accepted": None}})

    with pytest.raises(ValidationError):
        UpdateMeRequest.model_validate({"notification_prefs": {"invite_accepted": "true"}})


def test_set_session_cookie_replaces_prior_session_without_dropping_other_cookies() -> None:
    cfg = _dummy_settings()
    response = Response()
    response.headers["X-Custom"] = "keep-me"
    response.set_cookie("csrf_token", "csrf-123", path="/", samesite="lax")
    user_v0 = _make_user(session_version=0)
    user_v1 = _make_user(session_version=1)

    set_session_cookie(response, user_v0, cfg)
    set_session_cookie(response, user_v1, cfg)

    set_cookies = response.headers.getlist("set-cookie")
    assert len(set_cookies) == 2
    assert set_cookies[0].startswith("csrf_token=csrf-123;")
    assert set_cookies[1].startswith("vivacode_session=")
    assert response.headers["X-Custom"] == "keep-me"
