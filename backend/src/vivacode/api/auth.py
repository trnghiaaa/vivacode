from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from vivacode.api.deps import clear_session_cookie, get_app_settings, set_session_cookie
from vivacode.config import Settings
from vivacode.db import get_session
from vivacode.errors import ErrorResponse
from vivacode.schemas.auth import LoginRequest, Me
from vivacode.services import auth as auth_service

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
