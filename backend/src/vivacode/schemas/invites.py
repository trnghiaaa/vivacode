import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from vivacode.schemas.auth import UserRole
from vivacode.services.passwords import PASSWORD_MAX_LENGTH, is_valid_email, normalize_email

StaffInviteRole = Literal["lecturer", "tutor"]
InvitePreviewStatus = Literal["open", "expired", "used"]


class SendInvitesRequest(BaseModel):
    """POST /courses/{id}/invites: email invites to these students."""

    model_config = ConfigDict(extra="forbid")

    student_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


class SendInvitesResponse(BaseModel):
    """How many invite emails went out: POST /courses/{id}/invites,
    POST /courses/{id}/staff-invites and POST /invites/{id}/resend. 0 when the email
    failed; the invite is saved either way."""

    sent: int


class StaffInviteRequest(BaseModel):
    """POST /courses/{id}/staff-invites: invite a co-owner lecturer or a tutor."""

    model_config = ConfigDict(extra="forbid")

    email: str
    role: StaffInviteRole

    @field_validator("email", mode="before")
    @classmethod
    def _normalize_and_validate_email(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("Enter a valid email address.")
        normalized = normalize_email(value)
        if not is_valid_email(normalized):
            raise ValueError("Enter a valid email address.")
        return normalized


class InviteLink(BaseModel):
    """POST /invites/{id}/link: a fresh single-use link to copy."""

    url: str
    expires_at: datetime


class InviteCourseSummary(BaseModel):
    """Course summary included on GET /invites/{token} (P2)."""

    id: uuid.UUID
    code: str
    name: str


class InvitePreview(BaseModel):
    """GET /invites/{token}: public invite details for Accept invite (P2)."""

    email: str
    role: UserRole
    status: InvitePreviewStatus
    has_account: bool
    course: InviteCourseSummary
    inviter_name: str | None


class AcceptInviteRequest(BaseModel):
    """POST /invites/{token}/accept: create an account or sign in and join."""

    model_config = ConfigDict(extra="forbid")

    password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)
    display_name: str | None = None
