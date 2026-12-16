import secrets
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Depends, Request, Response
from sqlalchemy.orm import Session

from vivacode.config import Settings, get_settings
from vivacode.db import get_session
from vivacode.email import Mailer, build_mailer
from vivacode.errors import AppError, ErrorResponse
from vivacode.models.users import User
from vivacode.schemas.auth import UserRole
from vivacode.services import auth as auth_service
from vivacode.storage import AudioStorage, build_audio_storage

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def get_app_settings(request: Request) -> Settings:
    """Return Settings bound to app.state, falling back to get_settings()."""
    settings = getattr(request.app.state, "settings", None)
    if isinstance(settings, Settings):
        return settings
    return get_settings()


def get_mailer(request: Request) -> Mailer:
    """The app's email sender: Resend in production, Mailpit locally (design section 18)."""
    mailer = getattr(request.app.state, "mailer", None)
    if isinstance(mailer, Mailer):
        return mailer
    return build_mailer(get_app_settings(request))


def get_audio_storage(request: Request) -> AudioStorage:
    """Where answer audio lives: local disk in development, the bucket in production."""
    storage = getattr(request.app.state, "audio_storage", None)
    if storage is not None:
        return storage
    return build_audio_storage(get_app_settings(request))


def verify_csrf(
    request: Request,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> None:
    """Enforce Origin and double-submit CSRF checks on state-changing requests."""
    if request.method.upper() in SAFE_METHODS:
        return

    expected_origin = settings.frontend_url.rstrip("/")
    origin = request.headers.get("origin")
    if (
        not expected_origin
        or not origin
        or not secrets.compare_digest(origin.encode("utf-8"), expected_origin.encode("utf-8"))
    ):
        raise AppError(
            "csrf_failed",
            "Session security check failed. Reload the page and try again.",
        )

    cookie_token = request.cookies.get(auth_service.CSRF_COOKIE_NAME)
    header_token = request.headers.get("x-csrf-token")
    if (
        not cookie_token
        or not header_token
        or not secrets.compare_digest(
            cookie_token.encode("utf-8"),
            header_token.encode("utf-8"),
        )
    ):
        raise AppError(
            "csrf_failed",
            "Session security check failed. Reload the page and try again.",
        )


def set_session_cookie(response: Response, user: User, settings: Settings) -> None:
    """Set or renew the vivacode_session HTTP-only JWT cookie without duplicate headers."""
    session_prefix = f"{auth_service.SESSION_COOKIE_NAME}="
    existing_cookies = response.headers.getlist("set-cookie")
    if any(header.startswith(session_prefix) for header in existing_cookies):
        del response.headers["set-cookie"]
        for header in existing_cookies:
            if not header.startswith(session_prefix):
                response.headers.append("set-cookie", header)
    token = auth_service.create_session_token(user, settings)
    response.set_cookie(
        key=auth_service.SESSION_COOKIE_NAME,
        value=token,
        max_age=auth_service.SESSION_TTL_SECONDS,
        path="/",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )


def clear_session_cookie(response: Response, settings: Settings) -> None:
    """Clear the vivacode_session cookie using matching cookie attributes."""
    response.delete_cookie(
        key=auth_service.SESSION_COOKIE_NAME,
        path="/",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="lax",
    )


def get_current_user(
    request: Request,
    response: Response,
    session: Annotated[Session, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> User:
    """Authenticate the current user from vivacode_session and renew the sliding cookie."""
    token = request.cookies.get(auth_service.SESSION_COOKIE_NAME)
    if not token:
        raise AppError("unauthenticated", "Authentication required.")

    user = auth_service.authenticate_session_token(session, token, settings)
    set_session_cookie(response, user, settings)
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_roles(*allowed_roles: UserRole) -> Callable[..., User]:
    """Require an authenticated user whose role is in allowed_roles, else 404.

    This checks the account's role only. Course-scoped routes also check the
    user's role in that course, in the service, with
    `services.courses.require_course_access`, which raises not_found when the
    user is not staff of the course or is a tutor asking to change something.
    """

    def _check_role(current_user: CurrentUser) -> User:
        if current_user.role not in allowed_roles:
            raise AppError("not_found", "Not found.")
        return current_user

    return _check_role


require_lecturer = require_roles("lecturer")
require_staff = require_roles("lecturer", "tutor")
require_student = require_roles("student")

StaffUser = Annotated[User, Depends(require_staff)]
LecturerUser = Annotated[User, Depends(require_lecturer)]
StudentUser = Annotated[User, Depends(require_student)]
DbSession = Annotated[Session, Depends(get_session)]
MailerDep = Annotated[Mailer, Depends(get_mailer)]
AudioStorageDep = Annotated[AudioStorage, Depends(get_audio_storage)]

# The error responses documented in OpenAPI for routes that read or change data.
READ_ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorResponse},
    404: {"model": ErrorResponse},
}
WRITE_ERRORS: dict[int | str, dict[str, Any]] = {
    **READ_ERRORS,
    403: {"model": ErrorResponse},
    409: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
}
