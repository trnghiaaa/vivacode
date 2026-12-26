"""The audit log on Course settings (L4, M18)."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from vivacode.schemas.common import Page

# What kind of change an entry is. services/audit_log.py says which (entity, action)
# pair is which; "other" is a pair it doesn't know yet.
AuditType = Literal[
    "question_edit",
    "score_override",
    "decision",
    "author_mapping",
    "viva_reset",
    "viva_change",
    "people_change",
    "review_mark",
    "course_data",
    "other",
]


class AuditPerson(BaseModel):
    id: uuid.UUID
    display_name: str


class AuditEntry(BaseModel):
    """One change. `summary` names what changed, from what to what. It never holds
    transcripts, code, question text or staff notes."""

    id: uuid.UUID
    at: datetime
    # Null for a scheduled task, or when the person's account is gone.
    actor: AuditPerson | None
    # True when a scheduled task made the change, not a person.
    automatic: bool
    type: AuditType
    summary: str


class AuditLogPage(Page[AuditEntry]):
    """GET /courses/{id}/audit-log: a page of entries, newest first."""

    # Everyone with an entry in this course's log, whatever the filters, for the
    # person filter: also staff who left and students who declined consent.
    people: list[AuditPerson]
