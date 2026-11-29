from typing import Annotated

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from vivacode.api.deps import CurrentUser, get_app_settings, set_session_cookie
from vivacode.config import Settings
from vivacode.db import get_session
from vivacode.errors import ErrorResponse
from vivacode.schemas.auth import Me, UpdateMeRequest
from vivacode.services import auth as auth_service

router = APIRouter(tags=["me"])


@router.get(
    "/me",
    response_model=Me,
    responses={401: {"model": ErrorResponse}},
)
def read_me(current_user: CurrentUser) -> Me:
    """Return the signed-in user's profile and renew the sliding session cookie."""
    return Me.model_validate(current_user)


@router.patch(
    "/me",
    response_model=Me,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
    },
)
def update_me(
    payload: UpdateMeRequest,
    response: Response,
    current_user: CurrentUser,
    session: Annotated[Session, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> Me:
    """Update display name, notification preferences, or password for the signed-in user."""
    updated_user, password_changed = auth_service.update_me(session, current_user.id, payload)
    if password_changed:
        set_session_cookie(response, updated_user, settings)
    return Me.model_validate(updated_user)
