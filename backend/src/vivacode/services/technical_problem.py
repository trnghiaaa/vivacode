"""Report a technical problem (S18, design section 10): the student's microphone or browser
broke, so the viva pauses until staff continue it with the time left or reset it (M20).

A report is never a flag and never counts as an interruption. Viva review (L11) shows it
with the time that was left and how long the pause lasted.
"""

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from vivacode.email import Mailer, templates
from vivacode.errors import AppError
from vivacode.models import IntegrityEvent, User, VivaSession
from vivacode.services.viva_queue import reconcile_queue
from vivacode.services.vivas import (
    _ACTIVE_TURN_STATES,
    _accommodation_for,
    _course_lecturers,
    _own_viva,
    _own_viva_with_assignment_lock,
    _require_tab_token,
    grace_deadline_for_viva,
    open_prompt_turn,
)
from vivacode.viva import deadlines, state_machine

logger = logging.getLogger(__name__)


def _already_reported(viva: VivaSession) -> bool:
    return viva.state == "paused" and viva.paused_reason == "technical_problem"


def report_technical_problem(
    session: Session,
    mailer: Mailer,
    user: User,
    viva_id: uuid.UUID,
    *,
    tab_token: str | None = None,
    now: datetime | None = None,
) -> None:
    """POST /vivas/{id}/technical-problem: pause the viva, then email the owner and co-owners.

    A second report while the viva is still paused by the first (a double click, a lost
    answer) changes nothing and sends nothing. It is recognised before the tab check,
    because pausing clears the tab token: coming back after Continue is then not counted
    as a reload.
    """
    # Lock only the viva first: while one of its answers is being transcribed this waits
    # for it, and holding the assignment meanwhile would stop other students from starting.
    viva, _, _ = _own_viva(session, user, viva_id)
    if _already_reported(viva):
        session.rollback()
        return
    _require_tab_token(session, viva, tab_token, now=now or datetime.now(UTC))
    session.rollback()

    viva, assignment, course = _own_viva_with_assignment_lock(session, user, viva_id)
    # Read after the wait above, or the pause would start before it did.
    current_time = now or datetime.now(UTC)
    if _already_reported(viva):
        session.rollback()
        return
    _require_tab_token(session, viva, tab_token, now=current_time, log_second_tab=False)
    if viva.state not in _ACTIVE_TURN_STATES:
        session.rollback()
        raise AppError(
            "conflict", "A technical problem can only be reported while the viva is running."
        )
    grace_deadline = grace_deadline_for_viva(
        session, viva, assignment, _accommodation_for(session, user.id, assignment.id)
    )
    if current_time >= grace_deadline:
        session.rollback()
        raise AppError("viva_window_closed", "This viva's grace period has ended.")

    open_prompt = open_prompt_turn(session, viva.id)
    deadline = open_prompt.answer_deadline if open_prompt is not None else None
    question = max(1, viva.current_question)
    state_machine.transition(viva, "paused")
    viva.paused_reason = "technical_problem"
    viva.paused_at = current_time
    viva.interrupted_at = None
    viva.active_tab_token = None
    session.add(
        IntegrityEvent(
            session_id=viva.id,
            turn_id=open_prompt.id if open_prompt is not None else None,
            type="technical_problem",
            source="server",
            at=current_time,
            # Kept here because Continue moves the deadline. `back_at` is added when the
            # student is back (services/vivas.py, _back_after_continue).
            detail={
                "question": question,
                "seconds_left": deadlines.remaining_seconds(current_time, deadline)
                if deadline is not None
                else None,
            },
        )
    )
    reconcile_queue(session, assignment, now=current_time)
    session.commit()

    # Sent after commit: a failed email never undoes the pause.
    for lecturer in _course_lecturers(session, course):
        mailer.send(
            session,
            to=lecturer.email,
            email=templates.technical_problem(
                frontend_url=mailer.frontend_url,
                recipient_name=lecturer.display_name,
                student_name=user.display_name,
                assignment_title=assignment.title,
                course_name=course.name,
                viva_id=str(viva.id),
                question=question,
                act_before=grace_deadline,
            ),
            related_id=viva.id,
            course_id=course.id,
        )
    session.commit()
    logger.info("Technical problem reported viva_id=%s", viva.id)
