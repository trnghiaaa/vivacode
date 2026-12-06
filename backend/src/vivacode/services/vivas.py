"""The student's own viva (design section 12, Viva student).

Week 6 has consent and declining consent (M9, ST2). Every state change goes
through viva/state_machine.py.
"""

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from vivacode.audit import write_audit
from vivacode.email import Mailer, templates
from vivacode.errors import AppError
from vivacode.models import Assignment, Course, CourseMember, User, VivaSession
from vivacode.schemas.vivas import ConsentRequest, VivaConsent, VivaConsentOut
from vivacode.viva import state_machine
from vivacode.viva.consent import CONSENT_VERSION

logger = logging.getLogger(__name__)


def _not_found() -> AppError:
    return AppError("not_found", "Not found.")


def _own_viva(
    session: Session, user: User, viva_id: uuid.UUID
) -> tuple[VivaSession, Assignment, Course]:
    """The student's own viva for an assignment, locked for this transaction.

    Someone else's viva answers not_found, like a missing one. Practice vivas
    (S1) have no assignment and their own notice, so they never take consent here.
    """
    viva = session.scalar(select(VivaSession).where(VivaSession.id == viva_id).with_for_update())
    if viva is None or viva.user_id != user.id:
        raise _not_found()
    if viva.assignment_id is None:
        raise AppError("conflict", "A practice viva doesn't need consent here.")
    assignment = session.get(Assignment, viva.assignment_id)
    course = session.get(Course, assignment.course_id) if assignment is not None else None
    if assignment is None or course is None:
        raise _not_found()
    return viva, assignment, course


def _check_window(viva: VivaSession, assignment: Assignment, now: datetime) -> None:
    """Consent and declining are only taken while this attempt's window is open:
    from viva_opens_at until its deadline_override (after a reset) or viva_closes_at."""
    closes_at = viva.deadline_override or assignment.viva_closes_at
    if now < assignment.viva_opens_at:
        raise AppError("viva_window_closed", "This viva's window hasn't opened yet.")
    if now >= closes_at:
        raise AppError("viva_window_closed", "This viva's window has closed.")


def _out(viva: VivaSession) -> VivaConsentOut:
    return VivaConsentOut(
        id=viva.id,
        state=viva.state,
        consent=VivaConsent(version=viva.consent_version, given_at=viva.consent_at),
    )


def give_consent(
    session: Session,
    user: User,
    viva_id: uuid.UUID,
    payload: ConsentRequest,
    *,
    now: datetime | None = None,
) -> VivaConsentOut:
    """Record consent to the text version shown and move the viva to the mic check
    (M9). Repeating it once given changes nothing and answers the same."""
    current_time = now or datetime.now(UTC)
    viva, assignment, course = _own_viva(session, user, viva_id)
    if state_machine.consent_given(viva):
        result = _out(viva)
        session.rollback()  # nothing changed; release the row lock
        return result
    _check_window(viva, assignment, current_time)
    if payload.consent_version != CONSENT_VERSION:
        raise AppError(
            "conflict",
            "The consent text has changed. Reload the page and read it again.",
        )
    previous = viva.state
    state_machine.give_consent(viva, version=CONSENT_VERSION, now=current_time)
    write_audit(
        session,
        course_id=course.id,
        actor_id=user.id,
        entity="VivaSession",
        entity_id=viva.id,
        action="consent",
        before={"state": previous},
        after={"state": viva.state, "consent_version": CONSENT_VERSION},
    )
    session.commit()
    return _out(viva)


def _course_lecturers(session: Session, course: Course) -> list[User]:
    """The owner and co-owners: everyone who can arrange an in-person viva."""
    return list(
        session.scalars(
            select(User)
            .join(CourseMember, CourseMember.user_id == User.id)
            .where(CourseMember.course_id == course.id, CourseMember.role == "lecturer")
            .order_by(User.email)
        ).all()
    )


def decline_consent(
    session: Session,
    mailer: Mailer,
    user: User,
    viva_id: uuid.UUID,
    *,
    now: datetime | None = None,
) -> VivaConsentOut:
    """The student does not consent (ST2): the viva becomes declined and every
    lecturer of the course is emailed once. Repeating it changes nothing and
    sends no second email. The student can still consent while the window is open."""
    current_time = now or datetime.now(UTC)
    viva, assignment, course = _own_viva(session, user, viva_id)
    if state_machine.consent_declined(viva):
        result = _out(viva)
        session.rollback()  # nothing changed; release the row lock
        return result
    _check_window(viva, assignment, current_time)
    previous = viva.state
    state_machine.decline_consent(viva)
    write_audit(
        session,
        course_id=course.id,
        actor_id=user.id,
        entity="VivaSession",
        entity_id=viva.id,
        action="decline_consent",
        before={"state": previous},
        after={"state": viva.state},
    )
    result = _out(viva)
    session.commit()

    # Sent after the commit, so the row lock isn't held while the email goes out.
    # A failed send is kept as a failed EmailLog row and never fails the request.
    for lecturer in _course_lecturers(session, course):
        mailer.send(
            session,
            to=lecturer.email,
            email=templates.consent_declined(
                frontend_url=mailer.frontend_url,
                recipient_name=lecturer.display_name,
                student_name=user.display_name,
                assignment_title=assignment.title,
                assignment_id=str(assignment.id),
                course_name=course.name,
            ),
            related_id=viva.id,
            course_id=course.id,
        )
    session.commit()
    logger.info("Consent declined viva_id=%s", viva.id)
    return result
