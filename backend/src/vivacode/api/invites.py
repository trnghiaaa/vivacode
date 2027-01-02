import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Response

from vivacode.api.deps import (
    WRITE_ERRORS,
    DbSession,
    MailerDep,
    StaffUser,
    get_app_settings,
    set_session_cookie,
)
from vivacode.config import Settings
from vivacode.errors import ErrorResponse
from vivacode.schemas.auth import Me
from vivacode.schemas.invites import (
    AcceptInviteRequest,
    InviteLink,
    InvitePreview,
    SendInvitesResponse,
)
from vivacode.services import invites as invite_service

router = APIRouter(prefix="/invites", tags=["invites"])


@router.get(
    "/{token}",
    response_model=InvitePreview,
    responses={404: {"model": ErrorResponse}},
)
def get_invite_preview(token: str, session: DbSession) -> InvitePreview:
    """Return course, inviter, email, status, and account check for Accept invite (P2)."""
    return invite_service.get_invite_preview(session, token)


@router.post(
    "/{token}/accept",
    response_model=Me,
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
    },
)
def accept_invite(
    token: str,
    payload: AcceptInviteRequest,
    response: Response,
    session: DbSession,
    mailer: MailerDep,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> Me:
    """Accept an invite, set the session cookie, and return the signed-in user (P2)."""
    user = invite_service.accept_invite(session, mailer, token, payload)
    set_session_cookie(response, user, settings)
    return Me.model_validate(user)


@router.post(
    "/{invite_id}/resend",
    response_model=SendInvitesResponse,
    responses={**WRITE_ERRORS, 429: {"model": ErrorResponse}},
)
def resend_invite(
    invite_id: uuid.UUID,
    user: StaffUser,
    session: DbSession,
    mailer: MailerDep,
) -> SendInvitesResponse:
    """Rotate token and expiry on an unused invite and re-send its email (L3)."""
    return invite_service.resend_invite(session, mailer, user, invite_id)


@router.post(
    "/{invite_id}/link",
    response_model=InviteLink,
    responses=WRITE_ERRORS,
)
def create_invite_link(
    invite_id: uuid.UUID,
    user: StaffUser,
    session: DbSession,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> InviteLink:
    """Issue a fresh single-use link to copy, invalidating the earlier link (L3)."""
    return invite_service.create_invite_link(session, settings, user, invite_id)
