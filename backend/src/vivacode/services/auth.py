import hashlib
import logging
import math
import threading
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import NoReturn

import jwt
from jwt import InvalidTokenError
from sqlalchemy import select
from sqlalchemy.orm import Session

from vivacode.config import Settings
from vivacode.errors import AppError
from vivacode.models.users import USER_ROLES, User
from vivacode.services.passwords import (
    get_dummy_password_hash,
    hash_password,
    is_valid_email,
    normalize_email,
    validate_password_error,
    verify_and_update_password,
    verify_password,
)

logger = logging.getLogger(__name__)

SESSION_COOKIE_NAME = "vivacode_session"
CSRF_COOKIE_NAME = "csrf_token"
JWT_ALGORITHM = "HS256"
SESSION_TTL_SECONDS = 8 * 60 * 60
MAX_FAILED_LOGINS = 5
LOCKOUT_SECONDS = 60
DISPLAY_NAME_MAX_LENGTH = 100
UNKNOWN_EMAIL_LIMITER_MAX_ENTRIES = 10_000


def _utc_now() -> datetime:
    """Return the current UTC timestamp (monkeypatchable in tests)."""
    return datetime.now(UTC)


@dataclass(slots=True)
class _UnknownLoginState:
    """In-memory failure/lockout tracking for an unknown email hash."""

    failed_logins: int
    locked_until: datetime | None


@dataclass(frozen=True, slots=True)
class _AttemptOutcome:
    """Result of recording an attempt against the unknown-email limiter."""

    already_locked: bool
    newly_locked: bool
    tries_left: int
    retry_after: int | None


class UnknownEmailLoginLimiter:
    """In-memory rate limiter for login attempts on emails with no User row.

    State is kept in process memory (for single-worker Uvicorn) and is lost on
    process restart. Entries are keyed by SHA-256 of the normalized email,
    bounded to ``max_entries`` with oldest-first eviction, and reset only when
    a 60-second lock expires — matching known accounts where five consecutive
    failures trigger a 60 s lock regardless of how long ago they happened.
    """

    def __init__(
        self,
        *,
        max_entries: int = UNKNOWN_EMAIL_LIMITER_MAX_ENTRIES,
    ) -> None:
        self._max_entries = max_entries
        self._lock = threading.Lock()
        self._entries: OrderedDict[bytes, _UnknownLoginState] = OrderedDict()

    @staticmethod
    def _key_for(normalized_email: str) -> bytes:
        return hashlib.sha256(normalized_email.encode("utf-8")).digest()

    def record_attempt(self, normalized_email: str, now: datetime) -> _AttemptOutcome:
        """Record a login attempt for an unknown email and return its lockout outcome."""
        key = self._key_for(normalized_email)
        with self._lock:
            entry = self._entries.get(key)

            if entry is not None and entry.locked_until is not None:
                if entry.locked_until > now:
                    remaining = max(1, math.ceil((entry.locked_until - now).total_seconds()))
                    self._entries.move_to_end(key)
                    return _AttemptOutcome(
                        already_locked=True,
                        newly_locked=False,
                        tries_left=0,
                        retry_after=remaining,
                    )
                entry.failed_logins = 0
                entry.locked_until = None

            if entry is None:
                while len(self._entries) >= self._max_entries:
                    self._entries.popitem(last=False)
                entry = _UnknownLoginState(
                    failed_logins=1,
                    locked_until=None,
                )
                self._entries[key] = entry
            else:
                # Five consecutive failures trigger a 60 s lock regardless of how long ago
                # they happened.
                entry.failed_logins += 1
                self._entries.move_to_end(key)

            if entry.failed_logins >= MAX_FAILED_LOGINS:
                entry.locked_until = now + timedelta(seconds=LOCKOUT_SECONDS)
                return _AttemptOutcome(
                    already_locked=False,
                    newly_locked=True,
                    tries_left=0,
                    retry_after=LOCKOUT_SECONDS,
                )

            return _AttemptOutcome(
                already_locked=False,
                newly_locked=False,
                tries_left=MAX_FAILED_LOGINS - entry.failed_logins,
                retry_after=None,
            )

    def clear(self) -> None:
        """Remove all tracked entries (used for test isolation)."""
        with self._lock:
            self._entries.clear()


_unknown_login_limiter = UnknownEmailLoginLimiter()


def reset_unknown_login_limiter() -> None:
    """Clear the module-level unknown-email login limiter."""
    _unknown_login_limiter.clear()


def _raise_already_locked(retry_after: int) -> NoReturn:
    raise AppError(
        "rate_limited",
        "Too many tries. Please wait before trying again.",
        headers={"Retry-After": str(retry_after)},
    )


def _raise_newly_locked() -> NoReturn:
    raise AppError(
        "rate_limited",
        f"Too many tries. Please wait {LOCKOUT_SECONDS} seconds before trying again.",
        headers={"Retry-After": str(LOCKOUT_SECONDS)},
    )


def _raise_failed_attempt(tries_left: int) -> NoReturn:
    tries_word = "try" if tries_left == 1 else "tries"
    raise AppError(
        "unauthenticated",
        f"That email and password do not match. {tries_left} {tries_word} left "
        f"before a {LOCKOUT_SECONDS}-second wait.",
    )


@dataclass(frozen=True, slots=True)
class SessionClaims:
    """Validated claims extracted from a session JWT."""

    user_id: uuid.UUID
    role: str
    session_version: int
    iat: int
    exp: int


def create_session_token(
    user: User,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> str:
    """Issue a signed HS256 JWT for the given user."""
    issued_at = now if now is not None else _utc_now()
    iat = int(issued_at.timestamp())
    exp = iat + SESSION_TTL_SECONDS
    payload = {
        "sub": str(user.id),
        "role": user.role,
        "sv": user.session_version,
        "iat": iat,
        "exp": exp,
    }
    return jwt.encode(
        payload,
        settings.session_secret.get_secret_value(),
        algorithm=JWT_ALGORITHM,
    )


def decode_session_token(token: str, settings: Settings) -> SessionClaims:
    """Verify signature, expiry, and required claims of a session JWT."""
    try:
        payload = jwt.decode(
            token,
            settings.session_secret.get_secret_value(),
            algorithms=[JWT_ALGORITHM],
            options={"require": ["sub", "role", "sv", "iat", "exp"]},
        )
    except InvalidTokenError as exc:
        raise AppError("unauthenticated", "Authentication required.") from exc

    sub = payload.get("sub")
    role = payload.get("role")
    sv = payload.get("sv")
    iat = payload.get("iat")
    exp = payload.get("exp")

    if not isinstance(sub, str) or role not in USER_ROLES:
        raise AppError("unauthenticated", "Authentication required.")
    if type(sv) is not int or type(iat) is not int or type(exp) is not int:
        raise AppError("unauthenticated", "Authentication required.")

    try:
        user_id = uuid.UUID(sub)
    except ValueError as exc:
        raise AppError("unauthenticated", "Authentication required.") from exc

    return SessionClaims(
        user_id=user_id,
        role=role,
        session_version=sv,
        iat=iat,
        exp=exp,
    )


def authenticate_session_token(session: Session, token: str, settings: Settings) -> User:
    """Validate a session JWT against the database user and session_version."""
    claims = decode_session_token(token, settings)
    user = session.get(User, claims.user_id)
    if user is None or user.session_version != claims.session_version or user.role != claims.role:
        raise AppError("unauthenticated", "Authentication required.")
    return user


def authenticate_login(
    session: Session,
    email: str,
    password: str,
    *,
    now: datetime | None = None,
) -> User:
    """Authenticate credentials using reserve-then-verify without holding DB locks across Argon2."""
    normalized_email = normalize_email(email)

    # Phase 1: Reserve an attempt slot in a short transaction, then release the
    # row lock and pooled DB connection before running Argon2.
    user = session.execute(
        select(User).where(User.email == normalized_email).with_for_update()
    ).scalar_one_or_none()
    current_time = now if now is not None else _utc_now()

    if user is None:
        # Unknown-email path skips the Phase 1 commit, so a small timing difference
        # remains (acceptable). Release the DB connection before Argon2 runs.
        session.rollback()
        outcome = _unknown_login_limiter.record_attempt(normalized_email, current_time)
        verify_password(password, get_dummy_password_hash())
        if outcome.already_locked:
            logger.warning("Login blocked by lockout: unknown account")
            _raise_already_locked(outcome.retry_after or 1)
        if outcome.newly_locked:
            logger.warning("Unknown account rate-limited after failed logins")
            _raise_newly_locked()
        logger.info("Failed login attempt: unknown account")
        _raise_failed_attempt(outcome.tries_left)

    if user.locked_until is not None and user.locked_until > current_time:
        user_id = user.id
        remaining = max(1, math.ceil((user.locked_until - current_time).total_seconds()))
        session.rollback()
        verify_password(password, get_dummy_password_hash())
        logger.warning("Login blocked by lockout user_id=%s", user_id)
        _raise_already_locked(remaining)

    if user.locked_until is not None:
        user.failed_logins = 0
        user.locked_until = None

    # Five consecutive failures trigger a 60 s lock regardless of how long ago they happened;
    # counters reset only on successful login or after a lock expires
    # (matching UnknownEmailLoginLimiter).
    user.failed_logins += 1
    reserved_count = user.failed_logins
    if reserved_count >= MAX_FAILED_LOGINS:
        user.locked_until = current_time + timedelta(seconds=LOCKOUT_SECONDS)

    user_id = user.id
    stored_hash = user.password_hash
    session.commit()

    # Phase 2: Verify password with no DB connection, row lock, or memory lock held.
    if stored_hash is None:
        verify_password(password, get_dummy_password_hash())
        valid, updated_hash = False, None
    else:
        valid, updated_hash = verify_and_update_password(password, stored_hash)

    # Phase 3: Finalize. Failed attempts already committed their counter/lockout in Phase 1.
    if not valid:
        if reserved_count >= MAX_FAILED_LOGINS:
            logger.warning("Account locked after failed logins user_id=%s", user_id)
            _raise_newly_locked()
        tries_left = MAX_FAILED_LOGINS - reserved_count
        logger.info("Failed login user_id=%s failed_logins=%d", user_id, reserved_count)
        _raise_failed_attempt(tries_left)

    # Reload under lock with populate_existing=True so we see any concurrent updates
    # despite expire_on_commit=False. Reject if the account was deleted or its
    # password_hash changed while Argon2 ran.
    user = session.execute(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if user is None or user.password_hash != stored_hash:
        session.rollback()
        if user is not None:
            logger.info(
                "Login rejected: credentials changed during verification user_id=%s",
                user_id,
            )
        raise AppError("unauthenticated", "That email and password do not match.")

    if updated_hash is not None:
        user.password_hash = updated_hash
    user.failed_logins = 0
    user.locked_until = None
    user.last_login_at = now if now is not None else _utc_now()
    session.commit()
    logger.info("User signed in user_id=%s", user.id)
    return user


def revoke_session(session: Session, token: str | None, settings: Settings) -> None:
    """Increment the user's session_version to revoke active session tokens."""
    if not token:
        return

    try:
        claims = decode_session_token(token, settings)
    except AppError:
        return

    user = session.execute(
        select(User).where(User.id == claims.user_id).with_for_update()
    ).scalar_one_or_none()
    if user is not None and user.session_version == claims.session_version:
        user.session_version += 1
        session.commit()
        logger.info("User signed out user_id=%s", user.id)


def create_user(
    session: Session,
    *,
    email: str,
    display_name: str,
    role: str,
    password: str,
) -> User:
    """Validate inputs, hash password with Argon2, and persist a new User."""
    fields: dict[str, str] = {}
    normalized_email = normalize_email(email)
    if not is_valid_email(normalized_email):
        fields["email"] = "Enter a valid email address."

    clean_name = display_name.strip()
    if not (1 <= len(clean_name) <= DISPLAY_NAME_MAX_LENGTH):
        fields["display_name"] = f"Display name must be 1 to {DISPLAY_NAME_MAX_LENGTH} characters."

    if role not in USER_ROLES:
        fields["role"] = "Role must be lecturer, tutor, or student."

    password_err = validate_password_error(password)
    if password_err is not None:
        fields["password"] = password_err

    if fields:
        raise AppError("validation_error", "Invalid user details.", fields=fields)

    existing = session.execute(
        select(User.id).where(User.email == normalized_email)
    ).scalar_one_or_none()
    if existing is not None:
        raise AppError("conflict", "An account with this email already exists.")

    user = User(
        email=normalized_email,
        password_hash=hash_password(password),
        role=role,
        display_name=clean_name,
        email_verified_at=datetime.now(UTC),
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    logger.info("Created user user_id=%s role=%s", user.id, user.role)
    return user
