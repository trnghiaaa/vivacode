"""Password reset (P3, design sections 5 M1, 11 PasswordResetToken, 12 Auth).

Step 1, `request_password_reset`: always succeeds from the caller's point of
view, so nobody can find out which emails have accounts. The limit of 3
requests per email per hour applies whether or not the account exists, for the
same reason.

Step 2, `confirm_password_reset`: the link works once, for 1 hour. Saving a new
password uses up every open link of that account, clears a sign-in lockout and
ends every session (like a password change on L13), so a stolen session does not
outlive the reset.
"""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from vivacode.email import Mailer, templates
from vivacode.errors import AppError
from vivacode.models.users import PasswordResetToken, User
from vivacode.services.passwords import hash_password, normalize_email, validate_password_error
from vivacode.services.rate_limit import SlidingWindowLimiter

RESET_TOKEN_TTL = timedelta(hours=1)
RESETS_PER_EMAIL_PER_HOUR = 3

LINK_INVALID_MESSAGE = "This reset link has expired or was already used."
RATE_LIMITED_MESSAGE = (
    "Too many reset links asked for this email. Try again in an hour, or use the last link we sent."
)


def new_reset_limiter() -> SlidingWindowLimiter:
    return SlidingWindowLimiter(limit=RESETS_PER_EMAIL_PER_HOUR, window_seconds=3600)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def request_password_reset(
    session: Session,
    mailer: Mailer,
    limiter: SlidingWindowLimiter,
    email: str,
) -> None:
    """Email a reset link if an account exists for `email`."""
    normalized = normalize_email(email)
    retry_after = limiter.hit(normalized)
    if retry_after is not None:
        raise AppError(
            "rate_limited",
            RATE_LIMITED_MESSAGE,
            headers={"Retry-After": str(retry_after)},
        )

    user = session.scalar(select(User).where(User.email == normalized))
    if user is None or user.password_hash is None:
        return

    token = secrets.token_urlsafe(32)
    session.add(
        PasswordResetToken(
            user_id=user.id,
            token_hash=hash_token(token),
            expires_at=datetime.now(UTC) + RESET_TOKEN_TTL,
        )
    )
    session.flush()
    mailer.send(
        session,
        to=user.email,
        email=templates.password_reset(
            frontend_url=mailer.frontend_url,
            display_name=user.display_name,
            token=token,
        ),
        related_id=user.id,
    )
    session.commit()


def confirm_password_reset(session: Session, token: str, new_password: str) -> None:
    """Set a new password from a reset link, or raise `not_found` for a bad link."""
    now = datetime.now(UTC)
    row = session.scalar(
        select(PasswordResetToken)
        .where(PasswordResetToken.token_hash == hash_token(token))
        .with_for_update()
    )
    if row is None or row.used_at is not None or row.expires_at <= now:
        raise AppError("not_found", LINK_INVALID_MESSAGE)

    problem = validate_password_error(new_password)
    if problem is not None:
        raise AppError("validation_error", "Invalid request.", fields={"new_password": problem})

    user = session.get(User, row.user_id, with_for_update=True)
    if user is None:  # deleted between the two steps; the FK cascade normally prevents this
        raise AppError("not_found", LINK_INVALID_MESSAGE)

    user.password_hash = hash_password(new_password)
    user.failed_logins = 0
    user.locked_until = None
    user.session_version += 1
    session.execute(
        update(PasswordResetToken)
        .where(PasswordResetToken.user_id == user.id, PasswordResetToken.used_at.is_(None))
        .values(used_at=now)
    )
    session.commit()
