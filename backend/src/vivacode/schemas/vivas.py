import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field


class ConsentRequest(BaseModel):
    """POST /vivas/{id}/consent: the consent text version the student read on ST2."""

    model_config = ConfigDict(extra="forbid")

    consent_version: Annotated[str, Field(min_length=1, max_length=50)]


class VivaConsent(BaseModel):
    """The consent text version agreed to, and when; both null until consent is given."""

    version: str | None
    given_at: datetime | None


class VivaConsentOut(BaseModel):
    """POST /vivas/{id}/consent and /decline-consent: where the viva stands now.
    The pages reload the full viva (GET /vivas/{id}) afterwards."""

    id: uuid.UUID
    state: str
    consent: VivaConsent


class TranscriptSegmentOut(BaseModel):
    start: float
    end: float
    text: str


class MicCheckOut(BaseModel):
    id: uuid.UUID
    transcript: str
    segments: list[TranscriptSegmentOut]
    tries_left: int


class MicCheckConfirmOut(BaseModel):
    id: uuid.UUID
    confirmed_at: datetime
