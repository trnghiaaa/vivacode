import uuid
from typing import Any

from sqlalchemy.orm import Session

from vivacode.models.ops import AuditLog


def write_audit(
    session: Session,
    *,
    course_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    entity: str,
    entity_id: uuid.UUID,
    action: str,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> AuditLog:
    """Add an AuditLog row in the caller's transaction.

    Never commits: the row is saved or rolled back together with the change it
    describes. It flushes, so a bad row fails here rather than at the caller's commit.
    before and after hold the changed fields only, as IDs and short labels, never
    transcripts or code.
    """
    entry = AuditLog(
        course_id=course_id,
        actor_id=actor_id,
        entity=entity,
        entity_id=entity_id,
        action=action,
        before=before,
        after=after,
    )
    session.add(entry)
    session.flush()
    return entry
