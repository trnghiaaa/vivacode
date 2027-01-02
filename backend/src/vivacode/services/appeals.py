"""The result and appeal (S19): the student sees the decision on their viva, may send
one note about it, and staff of the course answer it once.

The student only ever gets the outcome and their own appeal: never the staff note,
scores, flags, a reset reason or a staff name. An appeal's text is personal data: it
stays out of the logs, the audit log and the emails, and never goes to an AI provider.

Both writes lock the viva's row, so a second appeal or reply sent at the same moment
waits, sees the first one and gets conflict.
"""

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from vivacode.audit import write_audit
from vivacode.email import Mailer, templates
from vivacode.errors import AppError
from vivacode.models import Appeal, User, VivaSession
from vivacode.schemas.appeals import (
    AppealReplyRequest,
    AppealRequest,
    ResultAppeal,
    VivaResult,
)
from vivacode.schemas.reviews import ReviewAppeal
from vivacode.services.reviews import (
    _appeal_out,
    _latest_decisions,
    _require_not_reset,
    _viva_scope,
)
from vivacode.services.vivas import _course_lecturers, _own_viva, _own_viva_unlocked

logger = logging.getLogger(__name__)


def _result(session: Session, viva: VivaSession) -> VivaResult:
    """The current decision and the appeal. Every viva without a decision to show gets
    the same answer, so it says nothing about scoring or a reset."""
    current = (
        _latest_decisions(session, [viva.id]).get(viva.id) if viva.state == "reviewed" else None
    )
    if current is None:
        raise AppError("conflict", "There is no decision to show for this viva.")
    decision, _ = current
    appeal = session.scalar(select(Appeal).where(Appeal.session_id == viva.id))
    return VivaResult(
        decision=decision.outcome,  # type: ignore[arg-type]
        decided_at=decision.decided_at,
        appeal=ResultAppeal(
            text=appeal.text,
            sent_at=appeal.sent_at,
            reply=appeal.reply,
            replied_at=appeal.replied_at,
        )
        if appeal is not None
        else None,
    )


def get_result(session: Session, user: User, viva_id: uuid.UUID) -> VivaResult:
    """GET /vivas/{id}/result: the student's own result, once there is a decision (ST1)."""
    viva, _, _ = _own_viva_unlocked(session, user, viva_id)
    return _result(session, viva)


def send_appeal(
    session: Session, mailer: Mailer, user: User, viva_id: uuid.UUID, payload: AppealRequest
) -> VivaResult:
    """POST /vivas/{id}/appeal: save the student's one note about the decision, then tell
    the owner and co-owners. A later decision keeps the appeal."""
    viva, assignment, course = _own_viva(session, user, viva_id)
    if _result(session, viva).appeal is not None:
        raise AppError("conflict", "You have already sent an appeal for this viva.")

    appeal = Appeal(session_id=viva.id, text=payload.text, sent_at=datetime.now(UTC))
    session.add(appeal)
    session.flush()
    write_audit(
        session,
        course_id=course.id,
        actor_id=user.id,
        entity="Appeal",
        entity_id=appeal.id,
        action="send",
        after={"session_id": str(viva.id)},
    )
    result = _result(session, viva)
    session.commit()

    # Sent after commit: a failed email never undoes the appeal.
    for lecturer in _course_lecturers(session, course):
        mailer.send(
            session,
            to=lecturer.email,
            email=templates.appeal_sent(
                frontend_url=mailer.frontend_url,
                recipient_name=lecturer.display_name,
                student_name=user.display_name,
                assignment_title=assignment.title,
                course_name=course.name,
                viva_id=str(viva.id),
            ),
            related_id=viva.id,
            course_id=course.id,
        )
    session.commit()
    logger.info("Appeal sent viva_id=%s", viva.id)
    return result


def reply_to_appeal(
    session: Session, user: User, appeal_id: uuid.UUID, payload: AppealReplyRequest
) -> ReviewAppeal:
    """POST /appeals/{id}/reply: the one reply, from any lecturer or tutor of the course."""
    viva_id = session.scalar(select(Appeal.session_id).where(Appeal.id == appeal_id))
    if viva_id is None:
        raise AppError("not_found", "Not found.")
    viva, _, course = _viva_scope(session, user, viva_id, for_update=True)
    # Read once the viva is locked, so a colleague's reply is seen.
    appeal = session.get(Appeal, appeal_id)
    if appeal is None:
        raise AppError("not_found", "Not found.")
    _require_not_reset(viva)
    if appeal.replied_at is not None:
        raise AppError("conflict", "This appeal already has a reply.")

    appeal.reply = payload.reply
    appeal.replied_by = user.id
    appeal.replied_at = datetime.now(UTC)
    write_audit(
        session,
        course_id=course.id,
        actor_id=user.id,
        entity="Appeal",
        entity_id=appeal.id,
        action="reply",
        after={"session_id": str(viva.id)},
    )
    saved = _appeal_out(session, appeal)
    session.commit()
    return saved
