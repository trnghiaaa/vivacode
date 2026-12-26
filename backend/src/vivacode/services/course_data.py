"""Which rows hold a course's student data, and whose they are.

Used by the privacy deletes (services/privacy.py) and by GET /courses/{id}/people,
which lists the removed students whose data can still be deleted (L4).
"""

import uuid

from sqlalchemy import ColumnElement, Select, exists, func, select, union
from sqlalchemy.orm import Session

from vivacode.models import (
    AnalysisFlag,
    Assignment,
    Authorship,
    CourseMember,
    FunctionUnit,
    GitAlias,
    HotSpot,
    Question,
    Repository,
    Team,
    User,
    VivaSession,
)


def assignment_ids(course_id: uuid.UUID) -> Select[tuple[uuid.UUID]]:
    return select(Assignment.id).where(Assignment.course_id == course_id)


def team_ids(course_id: uuid.UUID) -> Select[tuple[uuid.UUID]]:
    return (
        select(Team.id)
        .join(Assignment, Assignment.id == Team.assignment_id)
        .where(Assignment.course_id == course_id)
    )


def repository_ids(course_id: uuid.UUID) -> Select[tuple[uuid.UUID]]:
    return select(Repository.id).where(Repository.team_id.in_(team_ids(course_id)))


def function_ids(course_id: uuid.UUID) -> Select[tuple[uuid.UUID]]:
    return select(FunctionUnit.id).where(FunctionUnit.repository_id.in_(repository_ids(course_id)))


def _has_data(course_id: uuid.UUID) -> ColumnElement[bool]:
    """The user has a row that deleting one student's data removes: the same tables as
    `_student_data()` in services/privacy.py."""
    return User.id.in_(
        union(
            select(VivaSession.user_id).where(
                VivaSession.assignment_id.in_(assignment_ids(course_id))
            ),
            select(Question.user_id).where(Question.assignment_id.in_(assignment_ids(course_id))),
            select(HotSpot.user_id).where(HotSpot.function_id.in_(function_ids(course_id))),
            select(Authorship.user_id).where(Authorship.function_id.in_(function_ids(course_id))),
            select(AnalysisFlag.user_id).where(
                AnalysisFlag.repository_id.in_(repository_ids(course_id))
            ),
            select(GitAlias.user_id).where(GitAlias.team_id.in_(team_ids(course_id))),
        )
    )


def _is_student(course_id: uuid.UUID) -> ColumnElement[bool]:
    return exists().where(
        CourseMember.course_id == course_id,
        CourseMember.user_id == User.id,
        CourseMember.role == "student",
    )


def removed_students(session: Session, course_id: uuid.UUID) -> list[User]:
    """People who are no longer students of the course but whose data is still in it."""
    return list(
        session.scalars(
            select(User)
            .where(_has_data(course_id), ~_is_student(course_id))
            .order_by(func.lower(User.display_name), User.email)
        )
    )


def is_or_was_student(session: Session, course_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """A student of the course now, or removed from it with data left behind."""
    found = session.scalar(
        select(User.id).where(User.id == user_id, _is_student(course_id) | _has_data(course_id))
    )
    return found is not None
