from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.orm import Session

from vivacode.api.deps import (
    clear_session_cookie,
    get_app_settings,
    get_mailer,
    set_session_cookie,
)
from vivacode.config import Settings
from vivacode.db import get_session
from vivacode.email import Mailer
from vivacode.errors import ErrorResponse
from vivacode.schemas.auth import (
    LoginRequest,
    Me,
    PasswordResetConfirm,
    PasswordResetRequest,
)
from vivacode.services import auth as auth_service
from vivacode.services import password_reset
from vivacode.services.rate_limit import SlidingWindowLimiter

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/login",
    response_model=Me,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
    },
)
def login(
    payload: LoginRequest,
    response: Response,
    session: Annotated[Session, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> Me:
    """Sign in with email and password and set the session cookie."""
    user = auth_service.authenticate_login(session, payload.email, payload.password)
    set_session_cookie(response, user, settings)
    return Me.model_validate(user)


@router.post(
    "/logout",
    status_code=204,
    responses={403: {"model": ErrorResponse}},
)
def logout(
    request: Request,
    response: Response,
    session: Annotated[Session, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> None:
    """Revoke the current session on the server and clear the session cookie."""
    token = request.cookies.get(auth_service.SESSION_COOKIE_NAME)
    auth_service.revoke_session(session, token, settings)
    clear_session_cookie(response, settings)


def get_password_reset_limiter(request: Request) -> SlidingWindowLimiter:
    limiter = getattr(request.app.state, "password_reset_limiter", None)
    if limiter is None:
        limiter = request.app.state.password_reset_limiter = password_reset.new_reset_limiter()
    return limiter


@router.post(
    "/password-reset",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        403: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
    },
)
def request_password_reset(
    payload: PasswordResetRequest,
    session: Annotated[Session, Depends(get_session)],
    mailer: Annotated[Mailer, Depends(get_mailer)],
    limiter: Annotated[SlidingWindowLimiter, Depends(get_password_reset_limiter)],
) -> None:
    """Email a single-use reset link (valid 1 hour) if the account exists.

    Always answers 204, so emails cannot be probed. At most 3 requests per email
    per hour, whether or not the account exists (rate_limited).
    """
    password_reset.request_password_reset(session, mailer, limiter, payload.email)


@router.post(
    "/password-reset/confirm",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
    },
)
def confirm_password_reset(
    payload: PasswordResetConfirm,
    session: Annotated[Session, Depends(get_session)],
) -> None:
    """Set a new password from a reset link and end every session of that account.

    not_found when the link is unknown, expired or already used; validation_error
    on new_password when it breaks the password rules (the link stays usable).
    """
    password_reset.confirm_password_reset(session, payload.token, payload.new_password)
