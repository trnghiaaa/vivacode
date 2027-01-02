"""Privacy routes and the retention tick task (PBI-37, design section 15, Privacy controls).

DELETE /courses/{id}/students/{studentId}/data, DELETE /courses/{id}/data,
POST /courses/{id}/transfer-ownership, and the course_retention tick task.
"""

import threading
import time
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, func, select, text
from sqlalchemy.orm import Session, sessionmaker
from tests.factories import (
    TEST_AUDIO_DIR,
    add_course_member,
    add_team_member,
    cleanup_committed_records,
    create_answer_with_audio,
    create_assignment,
    create_authorship,
    create_course,
    create_function_unit,
    create_git_alias,
    create_job,
    create_question,
    create_repository,
    create_repository_file,
    create_team,
    create_user,
    create_viva_session,
    csrf_headers,
    run_while_locked,
    setup_committed_repo,
    sign_in,
)
from tests.fixtures.build_repos import BuiltRepo

from vivacode.config import Settings
from vivacode.jobs.worker import JobWorker
from vivacode.models import (
    AnalysisFlag,
    Appeal,
    Assignment,
    AuditLog,
    Authorship,
    Course,
    CourseMember,
    Decision,
    Flag,
    FunctionUnit,
    GitAlias,
    HotSpot,
    IntegrityEvent,
    Job,
    LLMCall,
    Question,
    Repository,
    RepositoryFile,
    Score,
    SurveyResponse,
    Team,
    TeamMember,
    Turn,
    User,
    VivaSession,
)
from vivacode.services import privacy
from vivacode.services import questions as questions_service
from vivacode.services import repositories as repositories_service
from vivacode.services.courses import remove_member
from vivacode.services.questions import make_question_generation_job_handler
from vivacode.services.repositories import make_import_job_handler
from vivacode.services.viva_queue import reconcile_queue
from vivacode.storage import LocalAudioStorage, StorageError, answer_audio_key
from vivacode.tasks import tick as tick_module
from vivacode.tasks.tick import run_tick


class RecordingStorage(LocalAudioStorage):
    """The test app's local store, remembering every key it was asked to delete."""

    def __init__(self, fail: bool = False) -> None:
        super().__init__(TEST_AUDIO_DIR)
        self.deleted: list[str] = []
        self.fail = fail

    def delete(self, keys: Iterable[str]) -> None:
        keys = list(keys)
        if self.fail:
            raise StorageError("Deleting audio failed (test).")
        self.deleted.extend(keys)
        super().delete(keys)


@dataclass
class StudentData:
    user: User
    viva: VivaSession
    audio_key: str
    question: Question
    alias: GitAlias


@dataclass
class CourseWorld:
    course: Course
    owner: User
    co_owner: User
    tutor: User
    team: Team
    repo: Repository
    function: FunctionUnit
    students: list[StudentData] = field(default_factory=list)


def _student(
    db_session: Session,
    world_course: Course,
    assignment: Any,
    team: Team,
    function: FunctionUnit,
    repo: Repository,
) -> StudentData:
    member = add_course_member(db_session, course=world_course, role="student")
    user = db_session.get(User, member.user_id)
    assert user is not None
    add_team_member(db_session, team=team, user=user)
    viva = create_viva_session(db_session, assignment=assignment, user=user, state="submitted")
    answer = create_answer_with_audio(db_session, viva_session=viva)
    assert answer.audio_key is not None
    db_session.add(Decision(session_id=viva.id, outcome="accept"))
    # The viva tables from PR #67: each cascades from viva_session.
    db_session.add(
        IntegrityEvent(
            session_id=viva.id,
            turn_id=answer.id,
            type="tab_hidden",
            source="browser",
            at=datetime.now(UTC),
        )
    )
    db_session.add(
        Flag(session_id=viva.id, turn_id=answer.id, type="long_pause", reason="Long pause.")
    )
    db_session.add(Appeal(session_id=viva.id, text="I explained this in question 2."))
    db_session.add(SurveyResponse(session_id=viva.id, answers={"fair": 4}))
    question = create_question(db_session, assignment=assignment, user=user)
    db_session.add(
        Score(
            session_id=viva.id,
            question_id=question.id,
            criterion="understanding",
            value=2,
            evidence_quote="It retries.",
            confidence="high",
            source="ai",
            prompt_version="scoring.v1",
        )
    )
    create_authorship(db_session, function_unit=function, user=user, share="0.5000")
    db_session.add(
        HotSpot(function_id=function.id, user_id=user.id, score=Decimal("0.5"), rank=1, signals={})
    )
    db_session.add(
        AnalysisFlag(
            repository_id=repo.id, user_id=user.id, type="low_contribution", detail="Few lines."
        )
    )
    alias = create_git_alias(db_session, team=team, user=user)
    db_session.commit()
    return StudentData(user, viva, answer.audio_key, question, alias)


def _world(db_session: Session, *, retention_until: date | None = None) -> CourseWorld:
    """A course with an owner, a co-owner, a tutor and two students who each have a
    viva with answer audio, a decision, a question and repository analysis rows."""
    owner = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=owner)
    add_course_member(db_session, course=course, user=owner, role="lecturer")
    co_owner = create_user(db_session, role="lecturer")
    add_course_member(db_session, course=course, user=co_owner, role="lecturer")
    tutor = create_user(db_session, role="tutor")
    add_course_member(db_session, course=course, user=tutor, role="tutor")
    if retention_until is not None:
        course.retention_until = retention_until
        db_session.commit()
    now = datetime.now(UTC)
    assignment = create_assignment(db_session, course=course)
    team = create_team(db_session, assignment=assignment)
    repo = create_repository(
        db_session,
        team=team,
        commit_sha="a" * 40,
        commit_committed_at=now - timedelta(days=1),
        status="analysed",
        analysed_at=now,
        exclude_patterns=["docs/**"],
        vivaignore_patterns=["build/**"],
    )
    create_repository_file(db_session, repository=repo)
    function = create_function_unit(db_session, repository=repo)
    db_session.add(
        AnalysisFlag(repository_id=repo.id, user_id=None, type="late_push", detail="Late push.")
    )
    create_git_alias(db_session, team=team, ignored=True)
    db_session.commit()
    world = CourseWorld(
        course=course,
        owner=owner,
        co_owner=co_owner,
        tutor=tutor,
        team=team,
        repo=repo,
        function=function,
    )
    for _ in range(2):
        world.students.append(_student(db_session, course, assignment, team, function, repo))
    return world


def _owner_id(db_session: Session, course: Course) -> uuid.UUID | None:
    return db_session.scalar(select(Course.owner_id).where(Course.id == course.id))


def _count(db_session: Session, model: Any, *where: Any) -> int:
    return db_session.scalar(select(func.count()).select_from(model).where(*where)) or 0


@pytest.fixture()
def storage(client: TestClient) -> RecordingStorage:
    recording = RecordingStorage()
    client.app.state.audio_storage = recording  # type: ignore[attr-defined]
    return recording


def _delete_student(client: TestClient, course: Course, student_id: uuid.UUID) -> Any:
    return client.delete(
        f"/api/v1/courses/{course.id}/students/{student_id}/data", headers=csrf_headers(client)
    )


def _delete_course(client: TestClient, course: Course) -> Any:
    return client.delete(f"/api/v1/courses/{course.id}/data", headers=csrf_headers(client))


def _transfer(client: TestClient, course: Course, user_id: object) -> Any:
    return client.post(
        f"/api/v1/courses/{course.id}/transfer-ownership",
        json={"user_id": str(user_id)},
        headers=csrf_headers(client),
    )


def _assert_not_found(response: Any) -> None:
    assert response.status_code == 404, response.text
    assert response.json()["error"]["code"] == "not_found"


# Permissions ------------------------------------------------------------------------------


def test_co_owner_cannot_delete_all_course_data(
    client: TestClient, db_session: Session, storage: RecordingStorage
) -> None:
    world = _world(db_session)
    sign_in(client, world.co_owner)

    _assert_not_found(_delete_course(client, world.course))
    db_session.expire_all()
    assert _count(db_session, VivaSession, VivaSession.user_id == world.students[0].user.id) == 1
    assert storage.deleted == []


def test_co_owner_cannot_transfer_ownership(client: TestClient, db_session: Session) -> None:
    world = _world(db_session)
    other_co_owner = add_course_member(db_session, course=world.course, role="lecturer")
    sign_in(client, world.co_owner)

    _assert_not_found(_transfer(client, world.course, other_co_owner.user_id))
    _assert_not_found(_transfer(client, world.course, world.co_owner.id))
    db_session.expire_all()
    assert _owner_id(db_session, world.course) == world.owner.id


@pytest.mark.parametrize("who", ["tutor", "student", "other_owner"])
def test_others_cannot_use_any_privacy_route(
    client: TestClient, db_session: Session, storage: RecordingStorage, who: str
) -> None:
    world = _world(db_session)
    if who == "tutor":
        user = world.tutor
    elif who == "student":
        user = create_user(db_session, role="student")
        add_course_member(db_session, course=world.course, user=user, role="student")
    else:
        user = create_user(db_session, role="lecturer")
        other = create_course(db_session, owner=user)
        add_course_member(db_session, course=other, user=user, role="lecturer")
    sign_in(client, user)

    _assert_not_found(_delete_student(client, world.course, world.students[0].user.id))
    _assert_not_found(_delete_course(client, world.course))
    _assert_not_found(_transfer(client, world.course, world.co_owner.id))
    db_session.expire_all()
    assert _count(db_session, VivaSession, VivaSession.assignment_id.is_not(None)) >= 2
    assert storage.deleted == []


def test_unknown_course_is_not_found(client: TestClient, db_session: Session) -> None:
    owner = create_user(db_session, role="lecturer")
    sign_in(client, owner)
    missing = uuid.uuid4()

    _assert_not_found(
        client.delete(f"/api/v1/courses/{missing}/data", headers=csrf_headers(client))
    )


# Delete one student's data ----------------------------------------------------------------


@pytest.mark.parametrize("who", ["owner", "co_owner"])
def test_student_delete_removes_only_that_students_data(
    client: TestClient, db_session: Session, storage: RecordingStorage, who: str
) -> None:
    world = _world(db_session)
    gone, kept = world.students
    sign_in(client, world.owner if who == "owner" else world.co_owner)

    response = _delete_student(client, world.course, gone.user.id)

    assert response.status_code == 204
    assert response.content == b""
    assert storage.deleted == [gone.audio_key]
    assert not (TEST_AUDIO_DIR / gone.audio_key).exists()
    assert (TEST_AUDIO_DIR / kept.audio_key).exists()

    db_session.expire_all()
    for student, expected in ((gone, 0), (kept, 1)):
        uid = student.user.id
        assert _count(db_session, VivaSession, VivaSession.user_id == uid) == expected
        assert _count(db_session, Turn, Turn.session_id == student.viva.id) == expected * 2
        assert _count(db_session, Decision, Decision.session_id == student.viva.id) == expected
        for model in (Appeal, IntegrityEvent, Flag, Score, SurveyResponse):
            assert _count(db_session, model, model.session_id == student.viva.id) == expected
        assert _count(db_session, Question, Question.user_id == uid) == expected
        assert _count(db_session, Authorship, Authorship.user_id == uid) == expected
        assert _count(db_session, HotSpot, HotSpot.user_id == uid) == expected
        assert _count(db_session, AnalysisFlag, AnalysisFlag.user_id == uid) == expected
        assert _count(db_session, GitAlias, GitAlias.user_id == uid) == expected

    # The student stays in the course and their team; shared repository rows stay.
    assert _count(db_session, CourseMember, CourseMember.user_id == gone.user.id) == 1
    assert _count(db_session, TeamMember, TeamMember.user_id == gone.user.id) == 1
    assert _count(db_session, FunctionUnit, FunctionUnit.repository_id == world.repo.id) == 1
    assert _count(db_session, RepositoryFile, RepositoryFile.repository_id == world.repo.id) == 1
    assert db_session.get(Repository, world.repo.id).status == "analysed"  # type: ignore[union-attr]

    audit = db_session.scalars(
        select(AuditLog).where(
            AuditLog.course_id == world.course.id, AuditLog.action == "delete_data"
        )
    ).one()
    assert audit.entity == "User" and audit.entity_id == gone.user.id
    assert audit.before is None
    assert audit.after == {
        "vivas": 1,
        "questions": 1,
        "audio_files": 1,
        "authorship": 1,
        "hot_spots": 1,
        "analysis_flags": 1,
        "git_aliases": 1,
    }


def test_student_delete_twice_is_safe(
    client: TestClient, db_session: Session, storage: RecordingStorage
) -> None:
    world = _world(db_session)
    gone = world.students[0]
    sign_in(client, world.owner)

    assert _delete_student(client, world.course, gone.user.id).status_code == 204
    second = _delete_student(client, world.course, gone.user.id)

    assert second.status_code == 204
    assert storage.deleted == [gone.audio_key]
    db_session.expire_all()
    assert _count(db_session, VivaSession, VivaSession.user_id == world.students[1].user.id) == 1


def test_student_delete_leaves_their_other_courses_alone(
    client: TestClient, db_session: Session, storage: RecordingStorage
) -> None:
    world = _world(db_session)
    gone = world.students[0]
    other_course = create_course(db_session)
    add_course_member(db_session, course=other_course, user=gone.user, role="student")
    other_assignment = create_assignment(db_session, course=other_course)
    other_viva = create_viva_session(db_session, assignment=other_assignment, user=gone.user)
    create_question(db_session, assignment=other_assignment, user=gone.user)
    sign_in(client, world.owner)

    assert _delete_student(client, world.course, gone.user.id).status_code == 204

    db_session.expire_all()
    assert db_session.get(VivaSession, other_viva.id) is not None
    assert _count(db_session, Question, Question.user_id == gone.user.id) == 1


@pytest.mark.parametrize("who", ["tutor", "co_owner", "stranger", "missing"])
def test_student_delete_of_someone_not_a_student_here_is_not_found(
    client: TestClient, db_session: Session, storage: RecordingStorage, who: str
) -> None:
    world = _world(db_session)
    target = {
        "tutor": world.tutor.id,
        "co_owner": world.co_owner.id,
        "stranger": create_user(db_session, role="student").id,
        "missing": uuid.uuid4(),
    }[who]
    sign_in(client, world.owner)

    _assert_not_found(_delete_student(client, world.course, target))
    assert storage.deleted == []


def _remove_student(client: TestClient, course: Course, user: User) -> None:
    path = f"/api/v1/courses/{course.id}/members/{user.id}"
    assert client.delete(path, headers=csrf_headers(client)).status_code == 204


def _removed(client: TestClient, course: Course) -> list[dict[str, str]]:
    response = client.get(f"/api/v1/courses/{course.id}/people")
    assert response.status_code == 200
    removed: list[dict[str, str]] = response.json()["removed_students"]
    return removed


def test_a_removed_students_data_can_still_be_deleted(
    client: TestClient, db_session: Session, storage: RecordingStorage
) -> None:
    world = _world(db_session)
    gone, stays = world.students
    sign_in(client, world.co_owner)
    assert _removed(client, world.course) == []
    _remove_student(client, world.course, gone.user)
    assert _removed(client, world.course) == [
        {"id": str(gone.user.id), "name": gone.user.display_name, "email": gone.user.email}
    ]

    assert _delete_student(client, world.course, gone.user.id).status_code == 204

    db_session.expire_all()
    assert storage.deleted == [gone.audio_key]
    for model in (VivaSession, Question, Authorship, HotSpot, AnalysisFlag, GitAlias):
        assert _count(db_session, model, model.user_id == gone.user.id) == 0
        assert _count(db_session, model, model.user_id == stays.user.id) == 1
    audit = db_session.scalars(select(AuditLog).where(AuditLog.action == "delete_data")).one()
    assert audit.entity_id == gone.user.id
    # Nothing is left to list or to delete.
    assert _removed(client, world.course) == []
    _assert_not_found(_delete_student(client, world.course, gone.user.id))


@pytest.mark.parametrize(
    "kept", [VivaSession, Question, Authorship, HotSpot, AnalysisFlag, GitAlias]
)
def test_a_removed_student_is_listed_while_any_of_their_data_is_left(
    client: TestClient, db_session: Session, storage: RecordingStorage, kept: Any
) -> None:
    world = _world(db_session)
    gone = world.students[0]
    sign_in(client, world.owner)
    _remove_student(client, world.course, gone.user)
    for model in (VivaSession, Question, Authorship, HotSpot, AnalysisFlag, GitAlias):
        if model is not kept:
            db_session.execute(delete(model).where(model.user_id == gone.user.id))
    db_session.commit()

    assert [p["id"] for p in _removed(client, world.course)] == [str(gone.user.id)]
    assert _delete_student(client, world.course, gone.user.id).status_code == 204
    assert _count(db_session, kept, kept.user_id == gone.user.id) == 0


def test_removed_students_are_not_listed_to_a_tutor_or_once_they_are_back(
    client: TestClient, db_session: Session, storage: RecordingStorage
) -> None:
    world = _world(db_session)
    gone = world.students[0]
    other_course = create_course(db_session, owner=world.owner)
    sign_in(client, world.owner)
    _remove_student(client, world.course, gone.user)
    # Another course of the same lecturer knows nothing about it.
    assert _removed(client, other_course) == []
    _assert_not_found(_delete_student(client, other_course, gone.user.id))

    sign_in(client, world.tutor)
    assert _removed(client, world.course) == []
    _assert_not_found(_delete_student(client, world.course, gone.user.id))

    add_course_member(db_session, course=world.course, user=gone.user, role="student")
    sign_in(client, world.owner)
    assert _removed(client, world.course) == []


def test_student_delete_rolls_back_when_audio_cannot_be_deleted(
    client: TestClient, db_session: Session
) -> None:
    world = _world(db_session)
    gone = world.students[0]
    client.app.state.audio_storage = RecordingStorage(fail=True)  # type: ignore[attr-defined]
    sign_in(client, world.owner)

    with pytest.raises(StorageError):
        _delete_student(client, world.course, gone.user.id)

    db_session.rollback()
    db_session.expire_all()
    assert db_session.get(VivaSession, gone.viva.id) is not None
    assert _count(db_session, Question, Question.user_id == gone.user.id) == 1
    assert _count(db_session, AuditLog, AuditLog.course_id == world.course.id) == 0


# Delete all course data -------------------------------------------------------------------


def _assert_course_data_gone(db_session: Session, world: CourseWorld) -> None:
    db_session.expire_all()
    viva_ids = [s.viva.id for s in world.students]
    user_ids = [s.user.id for s in world.students]
    assert _count(db_session, VivaSession, VivaSession.id.in_(viva_ids)) == 0
    assert _count(db_session, Turn, Turn.session_id.in_(viva_ids)) == 0
    assert _count(db_session, Decision, Decision.session_id.in_(viva_ids)) == 0
    for model in (Appeal, IntegrityEvent, Flag, Score, SurveyResponse):
        assert _count(db_session, model, model.session_id.in_(viva_ids)) == 0
    assert _count(db_session, Question, Question.user_id.in_(user_ids)) == 0
    assert _count(db_session, RepositoryFile, RepositoryFile.repository_id == world.repo.id) == 0
    assert _count(db_session, FunctionUnit, FunctionUnit.repository_id == world.repo.id) == 0
    assert _count(db_session, Authorship, Authorship.user_id.in_(user_ids)) == 0
    assert _count(db_session, HotSpot, HotSpot.user_id.in_(user_ids)) == 0
    assert _count(db_session, AnalysisFlag, AnalysisFlag.repository_id == world.repo.id) == 0
    assert _count(db_session, GitAlias, GitAlias.team_id == world.team.id) == 0
    for student in world.students:
        assert not (TEST_AUDIO_DIR / student.audio_key).exists()

    # What stays: the course, its people, teams and the repository's settings.
    course = db_session.get(Course, world.course.id)
    assert course is not None and course.owner_id == world.owner.id
    assert _count(db_session, CourseMember, CourseMember.course_id == world.course.id) == 5
    assert _count(db_session, TeamMember, TeamMember.team_id == world.team.id) == 2
    repo = db_session.get(Repository, world.repo.id)
    assert repo is not None
    assert repo.url and repo.exclude_patterns == ["docs/**"]
    assert repo.status == "pending"
    assert repo.commit_sha is None and repo.analysed_at is None
    assert repo.vivaignore_patterns == []


def test_owner_deletes_all_course_data(
    client: TestClient, db_session: Session, storage: RecordingStorage
) -> None:
    world = _world(db_session)
    other = _world(db_session)
    sign_in(client, world.owner)

    response = _delete_course(client, world.course)

    assert response.status_code == 204
    assert response.content == b""
    assert sorted(storage.deleted) == sorted(s.audio_key for s in world.students)
    _assert_course_data_gone(db_session, world)

    # Another course is untouched.
    assert (
        _count(db_session, VivaSession, VivaSession.id.in_([s.viva.id for s in other.students]))
        == 2
    )
    assert _count(db_session, RepositoryFile, RepositoryFile.repository_id == other.repo.id) == 1
    assert all((TEST_AUDIO_DIR / s.audio_key).exists() for s in other.students)

    audit = db_session.scalars(select(AuditLog).where(AuditLog.course_id == world.course.id)).one()
    assert (audit.entity, audit.entity_id, audit.action) == (
        "Course",
        world.course.id,
        "delete_data",
    )
    assert audit.actor_id == world.owner.id
    assert audit.after == {
        "vivas": 2,
        "questions": 2,
        "audio_files": 2,
        "repository_files": 1,
        "function_units": 1,
        "analysis_flags": 3,
        "git_aliases": 3,
        "repositories_reset": 1,
    }


def test_course_delete_twice_is_safe(
    client: TestClient, db_session: Session, storage: RecordingStorage
) -> None:
    world = _world(db_session)
    sign_in(client, world.owner)

    assert _delete_course(client, world.course).status_code == 204
    second = _delete_course(client, world.course)

    assert second.status_code == 204
    assert len(storage.deleted) == 2
    _assert_course_data_gone(db_session, world)


def test_course_delete_rolls_back_when_audio_cannot_be_deleted(
    client: TestClient, db_session: Session
) -> None:
    world = _world(db_session)
    client.app.state.audio_storage = RecordingStorage(fail=True)  # type: ignore[attr-defined]
    sign_in(client, world.owner)

    with pytest.raises(StorageError):
        _delete_course(client, world.course)

    db_session.rollback()
    db_session.expire_all()
    assert (
        _count(db_session, VivaSession, VivaSession.id.in_([s.viva.id for s in world.students]))
        == 2
    )
    assert _count(db_session, RepositoryFile, RepositoryFile.repository_id == world.repo.id) == 1


# Transfer ownership -----------------------------------------------------------------------


def test_transfer_makes_the_co_owner_owner_and_the_owner_a_co_owner(
    client: TestClient, db_session: Session
) -> None:
    world = _world(db_session)
    sign_in(client, world.owner)

    response = _transfer(client, world.course, world.co_owner.id)

    assert response.status_code == 204
    assert response.content == b""
    db_session.expire_all()
    course = db_session.get(Course, world.course.id)
    assert course is not None and course.owner_id == world.co_owner.id
    old_owner_role = db_session.scalar(
        select(CourseMember.role).where(
            CourseMember.course_id == course.id, CourseMember.user_id == world.owner.id
        )
    )
    assert old_owner_role == "lecturer"

    audit = db_session.scalars(select(AuditLog).where(AuditLog.course_id == course.id)).one()
    assert audit.action == "transfer_ownership"
    assert audit.before == {"owner_id": str(world.owner.id)}
    assert audit.after == {"owner_id": str(world.co_owner.id)}

    # The course page now shows the swap, and the old owner lost the owner-only routes.
    detail = client.get(f"/api/v1/courses/{course.id}").json()
    assert detail["my_role"] == "co_owner"
    _assert_not_found(_transfer(client, world.course, world.owner.id))
    _assert_not_found(_delete_course(client, world.course))

    sign_in(client, world.co_owner)
    assert client.get(f"/api/v1/courses/{course.id}").json()["my_role"] == "owner"


def test_after_a_course_delete_no_import_shows_as_running(
    client: TestClient, db_session: Session, storage: RecordingStorage
) -> None:
    """L5 checks again every 2 seconds while a repository is being analysed."""
    world = _world(db_session)
    create_job(
        db_session, course=world.course, job_type="import", target_id=world.repo.id, status="done"
    )
    sign_in(client, world.owner)
    path = f"/api/v1/assignments/{world.team.assignment_id}"
    assert client.get(path).json()["teams"][0]["steps"]["analysed"] == "done"

    assert _delete_course(client, world.course).status_code == 204

    db_session.expire_all()
    steps = client.get(path).json()["teams"][0]["steps"]
    assert (steps["repo_added"], steps["analysed"]) == ("done", "not_started")


def test_transfer_adds_the_member_row_when_the_owner_had_none(
    client: TestClient, db_session: Session
) -> None:
    owner = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=owner)
    co_owner = add_course_member(db_session, course=course, role="lecturer")
    sign_in(client, owner)

    assert _transfer(client, course, co_owner.user_id).status_code == 204

    db_session.expire_all()
    role = db_session.scalar(
        select(CourseMember.role).where(
            CourseMember.course_id == course.id, CourseMember.user_id == owner.id
        )
    )
    assert role == "lecturer"


@pytest.mark.parametrize("who", ["tutor", "student", "stranger", "missing"])
def test_transfer_to_someone_not_a_co_owner_is_a_validation_error(
    client: TestClient, db_session: Session, who: str
) -> None:
    world = _world(db_session)
    target = {
        "tutor": world.tutor.id,
        "student": world.students[0].user.id,
        "stranger": create_user(db_session, role="lecturer").id,
        "missing": uuid.uuid4(),
    }[who]
    sign_in(client, world.owner)

    response = _transfer(client, world.course, target)

    assert response.status_code == 422
    body = response.json()["error"]
    assert body["code"] == "validation_error"
    assert "user_id" in body["fields"]
    db_session.expire_all()
    assert _owner_id(db_session, world.course) == world.owner.id


def test_transfer_to_the_current_owner_is_a_conflict(
    client: TestClient, db_session: Session
) -> None:
    world = _world(db_session)
    sign_in(client, world.owner)

    response = _transfer(client, world.course, world.owner.id)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict"


def test_transfer_rejects_unknown_fields(client: TestClient, db_session: Session) -> None:
    world = _world(db_session)
    sign_in(client, world.owner)

    response = client.post(
        f"/api/v1/courses/{world.course.id}/transfer-ownership",
        json={"user_id": str(world.co_owner.id), "keep_owner": True},
        headers=csrf_headers(client),
    )

    assert response.status_code == 422


# Retention tick task ----------------------------------------------------------------------

NOW = datetime(2027, 6, 1, 9, 0, tzinfo=UTC)


def test_retention_task_is_registered() -> None:
    assert "course_retention" in tick_module.registered_tasks()


def test_retention_deletes_only_courses_whose_date_has_come(db_session: Session) -> None:
    past = _world(db_session, retention_until=NOW.date() - timedelta(days=1))
    today = _world(db_session, retention_until=NOW.date())
    future = _world(db_session, retention_until=NOW.date() + timedelta(days=1))
    storage = RecordingStorage()
    task = {"course_retention": tick_module.delete_courses_past_retention}

    first = run_tick(db_session, NOW, task, storage=storage)
    second = run_tick(db_session, NOW, task, storage=storage)

    assert first[0].ok and first[0].changed > 0
    assert second[0].ok and second[0].changed == 0
    _assert_course_data_gone(db_session, past)
    _assert_course_data_gone(db_session, today)
    assert sorted(storage.deleted) == sorted(
        s.audio_key for world in (past, today) for s in world.students
    )

    future_vivas = [s.viva.id for s in future.students]
    assert _count(db_session, VivaSession, VivaSession.id.in_(future_vivas)) == 2
    assert _count(db_session, RepositoryFile, RepositoryFile.repository_id == future.repo.id) == 1
    assert all((TEST_AUDIO_DIR / s.audio_key).exists() for s in future.students)

    # One system audit row per course, and none from the second run.
    rows = db_session.scalars(select(AuditLog).where(AuditLog.action == "retention_delete")).all()
    assert sorted(r.course_id for r in rows) == sorted([past.course.id, today.course.id])
    assert all(r.actor_id is None for r in rows)


def test_retention_keeps_a_course_whole_when_its_audio_cannot_be_deleted(
    db_session: Session,
) -> None:
    world = _world(db_session, retention_until=NOW.date() - timedelta(days=1))

    changed = privacy.delete_expired_course_data(db_session, NOW, RecordingStorage(fail=True))
    db_session.commit()

    assert changed == 0
    db_session.expire_all()
    assert (
        _count(db_session, VivaSession, VivaSession.id.in_([s.viva.id for s in world.students]))
        == 2
    )
    assert _count(db_session, RepositoryFile, RepositoryFile.repository_id == world.repo.id) == 1
    assert _count(db_session, AuditLog, AuditLog.action == "retention_delete") == 0

    # The next tick, with storage back, finishes the job.
    storage = RecordingStorage()
    assert privacy.delete_expired_course_data(db_session, NOW, storage) > 0
    db_session.commit()
    _assert_course_data_gone(db_session, world)


def test_retention_leaves_a_course_whose_date_is_being_moved_later(db_engine: Engine) -> None:
    """The course was due when the task listed it, but its lecturer saves a later date
    before the task gets the lock."""
    factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with cleanup_committed_records(db_engine) as tracker:
        with factory() as session:
            world = _committed_world(session, tracker)
            world.course.retention_until = NOW.date()
            session.commit()
        course_id = world.course.id

        def move_it_later(session: Session) -> None:
            course = session.get(Course, course_id)
            assert course is not None
            course.retention_until = NOW.date() + timedelta(days=30)

        def tick(session: Session) -> None:
            # An earlier task of the same tick can have loaded the course and still hold it.
            loaded = session.get(Course, course_id)
            assert loaded is not None and loaded.retention_until == NOW.date()
            privacy.delete_expired_course_data(session, NOW, LocalAudioStorage(TEST_AUDIO_DIR))
            session.commit()
            assert loaded.retention_until > NOW.date()

        assert run_while_locked(factory, move_it_later, tick) is None

        with factory() as check:
            viva_ids = [student.viva.id for student in world.students]
            assert _count(check, VivaSession, VivaSession.id.in_(viva_ids)) == len(viva_ids)
            assert _count(check, AuditLog, AuditLog.course_id == course_id) == 0


# Work under way during a delete ------------------------------------------------------------

DELETES = ["student", "course", "retention"]


def _run_delete(
    session: Session, kind: str, course_id: uuid.UUID, owner_id: uuid.UUID, student_id: uuid.UUID
) -> None:
    """One of the three deletes, called the way its route or the tick calls it."""
    storage = LocalAudioStorage(TEST_AUDIO_DIR)
    if kind == "retention":
        course = session.get(Course, course_id)
        assert course is not None
        course.retention_until = NOW.date()
        session.commit()
        privacy.delete_expired_course_data(session, NOW, storage)
        session.commit()
        return
    owner = session.get(User, owner_id)
    assert owner is not None
    if kind == "student":
        privacy.delete_student_data(session, storage, owner, course_id, student_id)
    else:
        privacy.delete_course_data(session, storage, owner, course_id)


def _delete_during(
    factory: sessionmaker[Session],
    kind: str,
    world: CourseWorld,
    under_way: Callable[[Session], None],
    then: Callable[[Session], None] | None = None,
) -> None:
    """Start the delete while `under_way` holds its rows and hasn't committed, then log an
    AI call on a third connection, as the AI router does, do what is left of the work
    (`then`), and commit."""
    errors: list[BaseException] = []

    def delete_now() -> None:
        try:
            with factory() as session:
                _run_delete(
                    session, kind, world.course.id, world.owner.id, world.students[0].user.id
                )
        except BaseException as exc:  # shown by the assertion below
            errors.append(exc)

    with factory() as working, factory() as log:
        pid = working.scalar(text("SELECT pg_backend_pid()"))
        under_way(working)
        thread = threading.Thread(target=delete_now, daemon=True)
        thread.start()
        waiting = text(
            "SELECT count(*) FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid))"
        )
        give_up = time.monotonic() + 10
        while not log.scalar(waiting, {"pid": pid}):
            assert time.monotonic() < give_up, "the delete never waited for the work under way"
            log.rollback()
            time.sleep(0.05)
        # Fails here instead of hanging for ever when the delete keeps this insert out.
        log.execute(text("SET LOCAL lock_timeout = '3s'"))
        log.add(
            LLMCall(
                task="transcription",
                provider="fake",
                model="x",
                course_id=world.course.id,
                latency_ms=1,
                ok=True,
            )
        )
        log.commit()
        if then is not None:
            then(working)
        working.commit()
    thread.join(timeout=10)
    assert not thread.is_alive()
    assert errors == []


@pytest.mark.parametrize("kind", DELETES)
def test_delete_waits_for_an_answer_being_uploaded_and_takes_its_audio(
    db_engine: Engine, kind: str
) -> None:
    factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with cleanup_committed_records(db_engine) as tracker:
        with factory() as session:
            world = _committed_world(session, tracker)
        viva = world.students[0].viva
        late_key = answer_audio_key(viva.id, uuid.uuid4(), "audio/webm")

        def upload(session: Session) -> None:
            # submit_answer(): the viva stays locked while the audio is saved and transcribed.
            session.scalars(
                select(VivaSession).where(VivaSession.id == viva.id).with_for_update()
            ).one()
            LocalAudioStorage(TEST_AUDIO_DIR).save(late_key, b"late answer")
            session.add(Turn(session_id=viva.id, seq=9, kind="answer", audio_key=late_key))
            session.flush()

        _delete_during(factory, kind, world, upload)

        with factory() as check:
            assert _count(check, VivaSession, VivaSession.id == viva.id) == 0
            assert _count(check, Turn, Turn.session_id == viva.id) == 0
        assert not (TEST_AUDIO_DIR / late_key).exists()


@pytest.mark.parametrize("kind", DELETES)
def test_delete_takes_the_replacement_of_a_question_being_regenerated(
    db_engine: Engine, kind: str
) -> None:
    factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with cleanup_committed_records(db_engine) as tracker:
        with factory() as session:
            world = _committed_world(session, tracker)
        old = world.students[0].question

        def replace(session: Session) -> None:
            # regenerate_question(): the old question stays locked during the AI call.
            locked = session.scalars(
                select(Question).where(Question.id == old.id).with_for_update()
            ).one()
            locked.status = "dropped"
            values = {
                column.key: getattr(locked, column.key)
                for column in Question.__table__.columns
                if column.key not in ("id", "created_at", "updated_at")
            }
            session.add(Question(**{**values, "status": "pool"}))
            session.flush()

        _delete_during(factory, kind, world, replace)

        with factory() as check:
            assert _count(check, Question, Question.user_id == old.user_id) == 0


@pytest.mark.parametrize("kind", ["course", "retention"])
def test_a_course_delete_does_not_deadlock_with_a_viva_giving_up_its_place(
    db_engine: Engine, kind: str
) -> None:
    factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with cleanup_committed_records(db_engine) as tracker:
        with factory() as session:
            world = _committed_world(session, tracker)
            leaving, waiting = (session.get(VivaSession, s.viva.id) for s in world.students)
            assert leaving is not None and waiting is not None
            waiting.state, waiting.queue_position = "waiting", 1
            session.commit()
            # Saved last, as a running viva is, so the delete comes to the waiting one first.
            leaving.state = "deciding"
            session.commit()
        assignment_id = world.team.assignment_id

        def finish(session: Session) -> None:
            # finish_viva() and the 4th reload lock the assignment, then the student's viva.
            session.get(Assignment, assignment_id, with_for_update={"key_share": True})
            session.get(VivaSession, leaving.id, with_for_update=True)

        def let_the_next_student_in(session: Session) -> None:
            assignment = session.get(Assignment, assignment_id)
            assert assignment is not None
            reconcile_queue(session, assignment, now=datetime.now(UTC))

        _delete_during(factory, kind, world, finish, let_the_next_student_in)

        with factory() as check:
            assert _count(check, VivaSession, VivaSession.assignment_id == assignment_id) == 0


def _committed_world(session: Session, tracker: dict[str, list[uuid.UUID]]) -> CourseWorld:
    world = _world(session)
    tracker["courses"].append(world.course.id)
    people = [world.owner, world.co_owner, world.tutor, *(s.user for s in world.students)]
    tracker["users"].extend(person.id for person in people)
    session.commit()
    return world


@pytest.mark.parametrize("queued", [False, True])
@pytest.mark.parametrize("kind", DELETES)
def test_an_import_does_not_bring_deleted_data_back(
    db_engine: Engine,
    test_settings: Settings,
    fixture_repos: dict[str, BuiltRepo],
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    queued: bool,
) -> None:
    """The student's Git email is their account email, so an import maps it by itself."""
    factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with cleanup_committed_records(db_engine) as tracker:
        setup = setup_committed_repo(
            db_engine,
            tracker,
            students=[("Binh Tran", "binh.tran@example.test"), ("Chi Le", "chi.le@example.test")],
        )
        binh_id = setup.student_ids["binh.tran@example.test"]
        with factory() as session:  # left by an earlier import, so the tick has work to do
            session.add(
                GitAlias(
                    team_id=setup.team_id,
                    git_email="old@example.test",
                    git_name="Old",
                    user_id=binh_id,
                )
            )
            session.commit()

        def delete_now() -> None:
            with factory() as session:
                _run_delete(session, kind, setup.course_id, setup.lecturer_id, binh_id)

        if queued:
            delete_now()
        else:
            analyze = repositories_service.analyze_checkout

            def delete_then_analyze(*args: Any, **kwargs: Any) -> Any:
                delete_now()
                return analyze(*args, **kwargs)

            monkeypatch.setattr(repositories_service, "analyze_checkout", delete_then_analyze)
        handler = make_import_job_handler(
            test_settings, _clone_source_resolver=lambda _repo: fixture_repos["even_split"].path
        )
        JobWorker(session_factory=factory, handlers={"import": handler}).run_once()

        with factory() as check:
            assert _count(check, GitAlias, GitAlias.team_id == setup.team_id) == 0
            assert _count(check, Authorship, Authorship.user_id == binh_id) == 0
            assert _count(check, RepositoryFile, RepositoryFile.repository_id == setup.repo_id) == 0
            job = check.get(Job, setup.import_job_id)
            assert job is not None
            assert (job.status, job.error) == ("failed", privacy.JOB_STOPPED_ERROR)
            assert job.finished_at is not None
            repo = check.get(Repository, setup.repo_id)
            assert repo is not None
            # After a student delete L7 offers Retry; after a course delete it starts over.
            assert repo.status == ("failed" if kind == "student" else "pending")


def test_a_student_delete_leaves_other_teams_jobs_running(
    client: TestClient, db_session: Session, storage: RecordingStorage
) -> None:
    world = _world(db_session)
    assignment = db_session.get(Assignment, world.team.assignment_id)
    assert assignment is not None
    other_team = create_team(db_session, assignment=assignment)
    other_repo = create_repository(db_session, team=other_team)
    members = {
        m.user_id: m.id
        for m in db_session.scalars(select(TeamMember).where(TeamMember.team_id == world.team.id))
    }
    gone, kept = (s.user.id for s in world.students)
    jobs = {
        "their team's import": ("import", world.repo.id, "failed"),
        "their own pool": ("generate", members[gone], "failed"),
        "another team's import": ("import", other_repo.id, "running"),
        "a teammate's pool": ("generate", members[kept], "running"),
        "the assignment's pools": ("generate", assignment.id, "running"),
    }
    ids = {
        name: create_job(
            db_session, course=world.course, job_type=job_type, target_id=target, status="running"
        ).id
        for name, (job_type, target, _) in jobs.items()
    }
    sign_in(client, world.owner)

    assert _delete_student(client, world.course, gone).status_code == 204

    db_session.expire_all()
    assert {name: db_session.get(Job, job_id).status for name, job_id in ids.items()} == {  # type: ignore[union-attr]
        name: expected for name, (_, _, expected) in jobs.items()
    }


@pytest.mark.parametrize("kind", DELETES)
def test_question_generation_does_not_bring_deleted_data_back(
    db_engine: Engine,
    test_settings: Settings,
    fixture_repos: dict[str, BuiltRepo],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    kind: str,
) -> None:
    factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with cleanup_committed_records(db_engine) as tracker:
        setup = setup_committed_repo(
            db_engine,
            tracker,
            students=[("Binh Tran", "binh.tran@example.test"), ("Chi Le", "chi.le@example.test")],
        )
        handlers = {
            "import": make_import_job_handler(
                test_settings, _clone_source_resolver=lambda _repo: fixture_repos["even_split"].path
            ),
            "generate": make_question_generation_job_handler(test_settings),
        }
        worker = JobWorker(session_factory=factory, handlers=handlers)
        assert worker.run_once()
        with factory() as session:
            course = session.get(Course, setup.course_id)
            job_id = create_job(
                session, course=course, job_type="generate", target_id=setup.assignment_id
            ).id
        # The job takes the students in id order: delete while the first one's are written.
        gone, kept = sorted(setup.student_ids.values())
        generate = questions_service.generate_question_pool
        calls = 0

        def generate_then_delete(*args: Any, **kwargs: Any) -> Any:
            nonlocal calls
            calls += 1
            result = generate(*args, **kwargs)
            if calls == 1:
                with factory() as session:
                    _run_delete(session, kind, setup.course_id, setup.lecturer_id, gone)
            return result

        monkeypatch.setattr(questions_service, "generate_question_pool", generate_then_delete)
        assert worker.run_once()

        with factory() as check:
            assert _count(check, Question, Question.user_id == gone) == 0
            assert _count(check, AnalysisFlag, AnalysisFlag.user_id == gone) == 0
            job = check.get(Job, job_id)
            if kind == "student":
                # The teammate still gets their questions.
                assert job is not None
                assert (job.status, job.error) == ("done", None)
                assert _count(check, Question, Question.user_id == kept) == 12
            else:
                # A fresh start: the job goes too. The worker gives up quietly at the first
                # student, without asking the AI about the next one.
                assert job is None
                assert _count(check, Question, Question.user_id == kept) == 0
                assert calls == 1
                assert not [r for r in caplog.records if r.levelname == "ERROR"]


@pytest.mark.parametrize("kind", ["course", "retention"])
def test_questions_can_be_generated_again_after_a_course_delete(
    db_engine: Engine,
    test_settings: Settings,
    fixture_repos: dict[str, BuiltRepo],
    kind: str,
) -> None:
    """Import, generate, open and start vivas, delete all course data, and do it again."""
    factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with cleanup_committed_records(db_engine) as tracker:
        setup = setup_committed_repo(
            db_engine,
            tracker,
            students=[("Binh Tran", "binh.tran@example.test"), ("Chi Le", "chi.le@example.test")],
        )
        handlers = {
            "import": make_import_job_handler(
                test_settings, _clone_source_resolver=lambda _repo: fixture_repos["even_split"].path
            ),
            "generate": make_question_generation_job_handler(test_settings),
        }
        worker = JobWorker(session_factory=factory, handlers=handlers)
        assert worker.run_once()

        def generate() -> uuid.UUID:
            with factory() as session:
                job = questions_service.enqueue_question_generation(
                    session, session.get(User, setup.lecturer_id), setup.assignment_id
                )
            assert job.status == "queued"
            assert worker.run_once()
            with factory() as session:
                finished = session.get(Job, job.id)
                assert finished is not None and finished.status == "done"
                ours = Question.assignment_id == setup.assignment_id
                assert _count(session, Question, ours) == 24
            return job.id

        first_job_id = generate()
        started_at = datetime(2026, 12, 1, 2, 0, tzinfo=UTC)
        student_id = setup.student_ids["binh.tran@example.test"]
        with factory() as session:
            assignment = session.get(Assignment, setup.assignment_id)
            member_id = session.scalar(
                select(TeamMember.id).where(TeamMember.user_id == student_id)
            )
            assert assignment is not None and member_id is not None
            assignment.vivas_opened_at = assignment.settings_locked_at = started_at
            create_viva_session(
                session,
                assignment=assignment,
                user=session.get(User, student_id),
                state="submitted",
                started_at=started_at,
            )
            # One student's pool built again on L9 is a generate job as well.
            own_pool_id = create_job(
                session,
                course=session.get(Course, setup.course_id),
                job_type="generate",
                target_id=member_id,
                status="done",
            ).id

        with factory() as session:
            _run_delete(session, kind, setup.course_id, setup.lecturer_id, student_id)

        with factory() as session:
            assignment = session.get(Assignment, setup.assignment_id)
            assert assignment is not None
            assert assignment.vivas_opened_at is None
            assert assignment.settings_locked_at == started_at  # the delete rules rely on it (M2)
            assert session.get(Job, first_job_id) is None
            assert session.get(Job, own_pool_id) is None
            assert session.get(Job, setup.import_job_id) is not None
            audit = session.scalars(
                select(AuditLog).where(AuditLog.course_id == setup.course_id)
            ).one()
            assert audit.after is not None
            assert (audit.after["generate_jobs"], audit.after["assignments_reset"]) == (2, 1)
            create_job(
                session,
                course=session.get(Course, setup.course_id),
                job_type="import",
                target_id=setup.repo_id,
            )
        assert worker.run_once()
        assert generate() != first_job_id


def test_a_course_delete_keeps_another_courses_generation(
    client: TestClient, db_session: Session, storage: RecordingStorage
) -> None:
    world, other = _world(db_session), _world(db_session)
    opened_at = datetime.now(UTC)
    for each in (world, other):
        assignment = db_session.get(Assignment, each.team.assignment_id)
        assert assignment is not None
        assignment.vivas_opened_at = opened_at
        create_job(
            db_session,
            course=each.course,
            job_type="generate",
            target_id=assignment.id,
            status="done",
        )
    sign_in(client, world.owner)

    assert _delete_course(client, world.course).status_code == 204

    db_session.expire_all()
    assert _count(db_session, Job, Job.course_id == world.course.id) == 0
    assert _count(db_session, Job, Job.course_id == other.course.id) == 1
    kept = db_session.get(Assignment, other.team.assignment_id)
    assert kept is not None and kept.vivas_opened_at == opened_at


def test_a_pool_being_built_does_not_bring_a_removed_students_data_back(
    db_engine: Engine,
    test_settings: Settings,
    fixture_repos: dict[str, BuiltRepo],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regenerate pool (L9) targets the TeamMember row, which removing the student deletes."""
    factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with cleanup_committed_records(db_engine) as tracker:
        setup = setup_committed_repo(
            db_engine,
            tracker,
            students=[("Binh Tran", "binh.tran@example.test"), ("Chi Le", "chi.le@example.test")],
        )
        binh_id = setup.student_ids["binh.tran@example.test"]
        handlers = {
            "import": make_import_job_handler(
                test_settings, _clone_source_resolver=lambda _repo: fixture_repos["even_split"].path
            ),
            "generate": make_question_generation_job_handler(test_settings),
        }
        worker = JobWorker(session_factory=factory, handlers=handlers)
        assert worker.run_once()
        with factory() as session:
            member_id = session.scalar(select(TeamMember.id).where(TeamMember.user_id == binh_id))
            assert member_id is not None
            job_id = create_job(
                session,
                course=session.get(Course, setup.course_id),
                job_type="generate",
                target_id=member_id,
            ).id
        generate = questions_service.generate_question_pool

        def generate_then_remove_and_delete(*args: Any, **kwargs: Any) -> Any:
            result = generate(*args, **kwargs)
            with factory() as session:
                owner = session.get(User, setup.lecturer_id)
                assert owner is not None
                remove_member(session, owner, setup.course_id, binh_id)
                _run_delete(session, "student", setup.course_id, setup.lecturer_id, binh_id)
            return result

        monkeypatch.setattr(
            questions_service, "generate_question_pool", generate_then_remove_and_delete
        )
        assert worker.run_once()

        with factory() as check:
            assert _count(check, Question, Question.user_id == binh_id) == 0
            job = check.get(Job, job_id)
            assert job is not None
            assert job.status == "failed"
            assert job.error is not None and "were deleted" in job.error
