import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from vivacode.services.passwords import PASSWORD_MAX_LENGTH, is_valid_email, normalize_email

UserRole = Literal["lecturer", "tutor", "student"]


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
    """Signed-in user profile returned by POST /auth/login and GET /me."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    display_name: str
    role: UserRole
