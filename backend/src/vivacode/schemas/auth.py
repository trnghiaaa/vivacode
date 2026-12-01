import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator

from vivacode.services.passwords import PASSWORD_MAX_LENGTH, is_valid_email, normalize_email

UserRole = Literal["lecturer", "tutor", "student"]


class NotificationPrefs(BaseModel):
    """Per-user email notification preferences (design section 11)."""

    invite_accepted: bool = True
    viva_submitted: bool = True


class NotificationPrefsUpdate(BaseModel):
    """Partial update payload for User.notification_prefs."""

    model_config = ConfigDict(extra="forbid")

    invite_accepted: StrictBool | None = None
    viva_submitted: StrictBool | None = None

    @field_validator("invite_accepted", "viva_submitted", mode="after")
    @classmethod
    def _reject_explicit_null(cls, value: bool | None) -> bool:
        if value is None:
            raise ValueError("Value cannot be null.")
        return value


class UpdateMeRequest(BaseModel):
    """Partial account update payload for PATCH /me."""

    model_config = ConfigDict(extra="forbid")

    display_name: str | None = None
    current_password: str | None = None
    new_password: str | None = None
    notification_prefs: NotificationPrefsUpdate | None = None

    @field_validator(
        "display_name",
        "current_password",
        "new_password",
        "notification_prefs",
        mode="after",
    )
    @classmethod
    def _reject_explicit_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("Value cannot be null.")
        return value


class LoginRequest(BaseModel):
    """Credentials payload for POST /auth/login."""

    email: str
    password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)

    @field_validator("email", mode="before")
    @classmethod
    def _normalize_and_validate_email(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("Enter a valid email address.")
        normalized = normalize_email(value)
        if not is_valid_email(normalized):
            raise ValueError("Enter a valid email address.")
        return normalized


class Me(BaseModel):
    """Signed-in user profile returned by POST /auth/login, GET /me, and PATCH /me."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    display_name: str
    role: UserRole
    notification_prefs: NotificationPrefs = Field(default_factory=NotificationPrefs)

    @field_validator("notification_prefs", mode="before")
    @classmethod
    def _normalize_notification_prefs(cls, value: object) -> object:
        if value is None:
            return NotificationPrefs()
        if isinstance(value, dict):
            invite_accepted = value.get("invite_accepted")
            viva_submitted = value.get("viva_submitted")
            return NotificationPrefs(
                invite_accepted=True if invite_accepted is None else bool(invite_accepted),
                viva_submitted=True if viva_submitted is None else bool(viva_submitted),
            )
        return value


class PasswordResetRequest(BaseModel):
    """Payload for POST /auth/password-reset (P3 step 1)."""

    email: str = Field(max_length=320)

    @field_validator("email", mode="after")
    @classmethod
    def _valid_email(cls, value: str) -> str:
        if not is_valid_email(value):
            raise ValueError("Enter an email address like name@example.edu.")
        return normalize_email(value)


class PasswordResetConfirm(BaseModel):
    """Payload for POST /auth/password-reset/confirm (P3 step 2), with the emailed token."""

    token: str = Field(min_length=1, max_length=200)
    # The length and common-password rules run in the service, with the same
    # messages as every other route that sets a password.
    new_password: str = Field(max_length=PASSWORD_MAX_LENGTH * 4)
