"""The student's result and their one appeal (S19): ST1, and the reply from L11."""

from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints

from vivacode.schemas.common import no_nul
from vivacode.schemas.reviews import DecisionOutcome

APPEAL_MIN = 10
APPEAL_MAX = 1000
REPLY_MAX = 1000

AppealText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=APPEAL_MIN, max_length=APPEAL_MAX),
    AfterValidator(no_nul),
]
ReplyText = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=REPLY_MAX),
    AfterValidator(no_nul),
]


class ResultAppeal(BaseModel):
    """The student's own appeal. It doesn't name who replied."""

    text: str
    sent_at: datetime
    reply: str | None
    replied_at: datetime | None


class VivaResult(BaseModel):
    """GET /vivas/{id}/result: all a student ever sees of the review. Never add scores,
    flags, the staff note or staff names here."""

    decision: DecisionOutcome
    decided_at: datetime
    appeal: ResultAppeal | None


class AppealRequest(BaseModel):
    """POST /vivas/{id}/appeal"""

    model_config = ConfigDict(extra="forbid")

    text: AppealText


class AppealReplyRequest(BaseModel):
    """POST /appeals/{id}/reply"""

    model_config = ConfigDict(extra="forbid")

    reply: ReplyText
