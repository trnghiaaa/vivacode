from sqlalchemy import func, select
from sqlalchemy.orm import Session
from tests.factories import create_course, create_team

from vivacode.audit import write_audit
from vivacode.models import AuditLog, Course


def _audit_rows(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(AuditLog)) or 0


def _write(session: Session, course: Course) -> AuditLog:
    team = create_team(session)
    return write_audit(
        session,
        course_id=course.id,
        actor_id=course.owner_id,
        entity="Team",
        entity_id=team.id,
        action="rename",
        before={"name": "Team 1"},
        after={"name": "Team Alpha"},
    )


def test_write_audit_caller_commits_row_saved(db_session: Session) -> None:
    course = create_course(db_session)

    entry = _write(db_session, course)
    db_session.commit()

    saved = db_session.get(AuditLog, entry.id)
    assert saved is not None
    assert saved.course_id == course.id
    assert saved.actor_id == course.owner_id
    assert saved.action == "rename"
    assert saved.before == {"name": "Team 1"}
    assert saved.after == {"name": "Team Alpha"}
    assert saved.at is not None


def test_write_audit_caller_rolls_back_no_row(db_session: Session) -> None:
    course = create_course(db_session)

    _write(db_session, course)
    assert _audit_rows(db_session) == 1
    db_session.rollback()

    assert _audit_rows(db_session) == 0
