"""Which rows belong to a course. Used by the privacy deletes (services/privacy.py)."""

import uuid

from sqlalchemy import Select, select

from vivacode.models import Assignment, FunctionUnit, Repository, Team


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
