"""The result and appeal (PBI-66, S19): GET /vivas/{id}/result, POST /vivas/{id}/appeal,
POST /appeals/{id}/reply and their two emails. The permission matrix, the audit log, the
privacy deletes and the CSV column are covered in their own files too."""

import uuid
from collections.abc import Callable, Generator
from datetime import UTC, datetime
from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, func, select
from sqlalchemy.orm import Session, sessionmaker
from tests.factories import (
    add_course_member,
    add_team_member,
    create_assignment,
    create_course,
    create_flag,
    create_job,
    create_team,
    create_user,
    create_viva_session,
    csrf_headers,
    run_while_locked,
    sign_in,
)

from vivacode.email import Mailer, MemoryBackend
from vivacode.errors import AppError
from vivacode.models import (
    Appeal,
    AuditLog,
    Course,
    CourseMember,
    Decision,
    EmailLog,
    User,
    VivaSession,
)
from vivacode.schemas.appeals import AppealReplyRequest, AppealRequest
from vivacode.services import appeals as appeal_service

STAFF_NOTE = "Possibly copied from a friend."
TEXT = "I did explain the rounding in question 2."
REPLY = "Thank you. Let us talk about it on Friday."
NO_DECISION = {"code": "conflict", "message": "There is no decision to show for this viva."}


class World:
    """A course with an owner, a co-owner and a tutor, and a student whose viva is submitted."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.owner = create_user(db, role="lecturer", display_name="Dr Ha")
        self.course = create_course(db, owner=self.owner)
        add_course_member(db, course=self.course, user=self.owner, role="lecturer")
        self.co_owner = create_user(db, role="lecturer", display_name="Dr Minh")
        add_course_member(db, course=self.course, user=self.co_owner, role="lecturer")
        self.tutor = create_user(db, role="tutor", display_name="Tutor Lan")
        add_course_member(db, course=self.course, user=self.tutor, role="tutor")
        self.assignment = create_assignment(db, course=self.course, title="Assignment 2")
        self.team = create_team(db, assignment=self.assignment, name="Team 1")
        self.student = create_user(db, role="student", display_name="An Nguyen")
        add_course_member(db, course=self.course, user=self.student, role="student")
        add_team_member(db, team=self.team, user=self.student)
        self.viva = create_viva_session(
            db, assignment=self.assignment, user=self.student, state="submitted"
        )

    def decided(self, outcome: str = "concern") -> "World":
        self.viva.state = "reviewed"
        self.db.add(
            Decision(
                session_id=self.viva.id,
                reviewer_id=self.tutor.id,
                outcome=outcome,
                note=STAFF_NOTE,
                decided_at=datetime.now(UTC),
            )
        )
        self.db.commit()
        return self

    def appealed(self) -> Appeal:
        self.decided()
        appeal = Appeal(session_id=self.viva.id, text=TEXT)
        self.db.add(appeal)
        self.db.commit()
        return appeal


@pytest.fixture()
def world(db_session: Session) -> World:
    return World(db_session)


@pytest.fixture()
def outbox(client: TestClient) -> MemoryBackend:
    backend = MemoryBackend()
    cast(FastAPI, client.app).state.mailer = Mailer(
        backend=backend, frontend_url="http://localhost:3000"
    )
    return backend


def _post(client: TestClient, path: str, body: Any) -> Any:
    return client.post(f"/api/v1{path}", json=body, headers=csrf_headers(client))


def _result(client: TestClient, w: World) -> Any:
    return client.get(f"/api/v1/vivas/{w.viva.id}/result")


def _appeal(client: TestClient, w: World, text: Any = TEXT) -> Any:
    return _post(client, f"/vivas/{w.viva.id}/appeal", {"text": text})


def _reply(client: TestClient, appeal: Appeal, reply: Any = REPLY) -> Any:
    return _post(client, f"/appeals/{appeal.id}/reply", {"reply": reply})


def _decide(client: TestClient, w: World, outcome: str, version: int, note: str = "") -> None:
    body = {"decision": outcome, "note": note, "version": version}
    response = _post(client, f"/vivas/{w.viva.id}/decision", body)
    assert response.status_code == 200, response.text


def _reset(client: TestClient, w: World) -> uuid.UUID:
    body = {"type": "second_chance", "note": "The appeal was right."}
    response = _post(client, f"/vivas/{w.viva.id}/reset", body)
    assert response.status_code == 200, response.text
    return uuid.UUID(response.json()["id"])


def _review(client: TestClient, w: World) -> Any:
    response = client.get(f"/api/v1/vivas/{w.viva.id}/review")
    assert response.status_code == 200, response.text
    return response.json()


def _appeals(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(Appeal)) or 0


def _audit(db: Session) -> list[AuditLog]:
    return list(db.scalars(select(AuditLog).where(AuditLog.entity == "Appeal")))


# The result -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "state", ["ready", "recording", "paused", "scoring", "submitted", "expired", "cancelled"]
)
def test_every_viva_without_a_decision_gets_the_same_answer(
    client: TestClient, world: World, state: str
) -> None:
    """Nothing tells the student that scoring is running, finished or flagged something."""
    world.viva.state = state
    world.db.commit()
    create_flag(world.db, viva_session=world.viva, severity="review", type="injection")
    if state == "scoring":
        create_job(world.db, course=world.course, job_type="score", target_id=world.viva.id)
    sign_in(client, world.student)

    for response in (_result(client, world), _appeal(client, world)):
        assert response.status_code == 409
        assert response.json() == {"error": NO_DECISION}
    assert _appeals(world.db) == 0


def test_the_student_gets_the_decision_and_nothing_else(client: TestClient, world: World) -> None:
    world.decided("needs_follow_up")
    create_flag(world.db, viva_session=world.viva, severity="review", type="injection")
    sign_in(client, world.student)

    response = _result(client, world)

    assert response.status_code == 200
    body = response.json()
    # Exactly these fields. Anything more could show the student staff-only data.
    assert set(body) == {"decision", "decided_at", "appeal"}
    assert (body["decision"], body["appeal"]) == ("needs_follow_up", None)
    for private in (STAFF_NOTE, "Tutor Lan", str(world.tutor.id), "injection"):
        assert private not in response.text


def test_the_students_appeal_has_no_staff_name(client: TestClient, world: World) -> None:
    appeal = world.appealed()
    sign_in(client, world.tutor)
    assert _reply(client, appeal).status_code == 200
    sign_in(client, world.student)

    response = _result(client, world)

    shown = response.json()["appeal"]
    assert set(shown) == {"text", "sent_at", "reply", "replied_at"}
    assert (shown["text"], shown["reply"]) == (TEXT, REPLY)
    for private in (STAFF_NOTE, "Tutor Lan", str(world.tutor.id)):
        assert private not in response.text


def test_a_changed_decision_shows_the_newest_and_keeps_the_appeal(
    client: TestClient, world: World
) -> None:
    world.decided("concern")
    sign_in(client, world.student)
    assert _appeal(client, world).status_code == 200
    sign_in(client, world.owner)
    _decide(client, world, "accept", version=1)
    sign_in(client, world.student)

    body = _result(client, world).json()

    assert body["decision"] == "accept"
    assert body["appeal"]["text"] == TEXT
    # A new decision doesn't allow a second appeal.
    assert _appeal(client, world).status_code == 409


# The appeal -----------------------------------------------------------------------------------


def test_the_student_sends_one_appeal(
    client: TestClient, world: World, outbox: MemoryBackend, caplog: pytest.LogCaptureFixture
) -> None:
    world.decided()
    sign_in(client, world.student)

    with caplog.at_level("INFO"):
        sent = _appeal(client, world, f"  {TEXT}\n")

    assert sent.status_code == 200, sent.text
    assert sent.json() == _result(client, world).json()
    assert sent.json()["appeal"]["text"] == TEXT
    assert sent.json()["appeal"]["reply"] is None

    again = _appeal(client, world, "A second note about it.")
    assert again.status_code == 409
    assert again.json()["error"]["message"] == "You have already sent an appeal for this viva."
    assert _appeals(world.db) == 1

    [row] = _audit(world.db)
    assert (row.action, row.actor_id, row.course_id) == ("send", world.student.id, world.course.id)
    assert (row.before, row.after) == (None, {"session_id": str(world.viva.id)})

    # The owner and the co-owner, not the tutor, though the tutor made the decision.
    assert sorted(email.to for email in outbox.outbox) == sorted(
        [world.owner.email, world.co_owner.email]
    )
    for email in outbox.outbox:
        assert f"http://localhost:3000/vivas/{world.viva.id}/review" in email.text
        assert "rounding" not in email.subject + email.text + email.html
    assert "rounding" not in caplog.text


@pytest.mark.parametrize("length", [10, 1000])
def test_an_appeal_at_the_limits_is_accepted(client: TestClient, world: World, length: int) -> None:
    world.decided()
    sign_in(client, world.student)
    assert _appeal(client, world, "ạ" * length).status_code == 200


@pytest.mark.parametrize(
    "text",
    ["", "x" * 9, f"   {'x' * 9}   ", " " * 20, "x" * 1001, "0123456789\x00", None, 1234567890],
)
def test_a_bad_appeal_is_refused(client: TestClient, world: World, text: Any) -> None:
    world.decided()
    sign_in(client, world.student)

    response = _appeal(client, world, text)

    assert response.status_code == 422
    assert list(response.json()["error"]["fields"]) == ["text"]
    assert _appeals(world.db) == 0


def test_unknown_fields_are_refused(client: TestClient, world: World) -> None:
    appeal = world.appealed()
    sign_in(client, world.owner)
    body = {"reply": REPLY, "replied_by": str(world.tutor.id)}
    assert _post(client, f"/appeals/{appeal.id}/reply", body).status_code == 422


# The reply ------------------------------------------------------------------------------------


@pytest.mark.parametrize("who", ["owner", "co_owner", "tutor"])
def test_any_of_the_courses_staff_replies_once(
    client: TestClient, world: World, outbox: MemoryBackend, who: str
) -> None:
    appeal = world.appealed()
    user: User = getattr(world, who)
    sign_in(client, user)
    before = _review(client, world)["appeal"]
    assert before | {"sent_at": None} == {
        "id": str(appeal.id),
        "text": TEXT,
        "sent_at": None,
        "reply": None,
    }

    response = _reply(client, appeal, f" {REPLY} ")

    assert response.status_code == 200, response.text
    shown = _review(client, world)["appeal"]
    assert response.json() == shown
    assert (shown["reply"]["text"], shown["reply"]["by"]) == (REPLY, user.display_name)

    sign_in(client, world.owner)
    again = _reply(client, appeal, "Another reply.")
    assert again.status_code == 409
    assert again.json()["error"]["message"] == "This appeal already has a reply."
    world.db.refresh(appeal)
    assert (appeal.reply, appeal.replied_by) == (REPLY, user.id)
    [row] = _audit(world.db)
    assert (row.action, row.actor_id) == ("reply", user.id)
    assert (row.before, row.after) == (None, {"session_id": str(world.viva.id)})
    assert outbox.outbox == []  # the design has no email for a reply


@pytest.mark.parametrize("reply", ["", "   ", "x" * 1001, "Hello\x00", None])
def test_a_bad_reply_is_refused(client: TestClient, world: World, reply: Any) -> None:
    appeal = world.appealed()
    sign_in(client, world.tutor)

    response = _reply(client, appeal, reply)

    assert response.status_code == 422
    assert list(response.json()["error"]["fields"]) == ["reply"]


def test_the_reply_stays_when_its_author_is_deleted(client: TestClient, world: World) -> None:
    appeal = world.appealed()
    appeal.reply, appeal.replied_at, appeal.replied_by = REPLY, datetime.now(UTC), None
    world.db.commit()
    sign_in(client, world.owner)
    assert _review(client, world)["appeal"]["reply"]["by"] == "A former staff member"


def test_the_vivas_list_marks_an_unanswered_appeal(client: TestClient, world: World) -> None:
    def waiting() -> bool:
        response = client.get(f"/api/v1/assignments/{world.assignment.id}/vivas")
        [row] = response.json()["items"]
        return bool(row["appeal_waiting"])

    world.decided()
    sign_in(client, world.tutor)
    assert waiting() is False
    appeal = Appeal(session_id=world.viva.id, text=TEXT)
    world.db.add(appeal)
    world.db.commit()
    assert waiting() is True
    assert _reply(client, appeal).status_code == 200
    assert waiting() is False


# Who may use them -----------------------------------------------------------------------------


def test_only_the_student_of_the_viva_while_in_the_course(client: TestClient, world: World) -> None:
    world.decided()
    classmate = create_user(world.db, role="student")
    add_course_member(world.db, course=world.course, user=classmate, role="student")
    outsider = create_user(world.db, role="student")
    add_course_member(world.db, course=create_course(world.db), user=outsider, role="student")
    for user in (classmate, outsider, world.owner, world.tutor):
        sign_in(client, user)
        assert _result(client, world).status_code == 404, user.role
        assert _appeal(client, world).status_code == 404, user.role

    world.db.execute(delete(CourseMember).where(CourseMember.user_id == world.student.id))
    world.db.commit()
    sign_in(client, world.student)
    assert _result(client, world).status_code == 404
    assert _appeal(client, world).status_code == 404
    assert _appeals(world.db) == 0


def test_only_the_courses_staff_reply(client: TestClient, world: World) -> None:
    appeal = world.appealed()
    other_lecturer = create_user(world.db, role="lecturer")
    create_course(world.db, owner=other_lecturer)
    other_tutor = create_user(world.db, role="tutor")
    add_course_member(world.db, course=create_course(world.db), user=other_tutor, role="tutor")
    for user in (other_lecturer, other_tutor, world.student):
        sign_in(client, user)
        assert _reply(client, appeal).status_code == 404, user.role
    sign_in(client, world.owner)
    missing = _post(client, f"/appeals/{uuid.uuid4()}/reply", {"reply": REPLY})
    assert missing.status_code == 404
    world.db.refresh(appeal)
    assert appeal.reply is None


@pytest.mark.parametrize("route", ["appeal", "reply"])
@pytest.mark.parametrize("missing", ["X-CSRF-Token", "Origin"])
def test_writing_needs_the_csrf_checks(
    client: TestClient, world: World, route: str, missing: str
) -> None:
    if route == "appeal":
        world.decided()
        user, path, body = world.student, f"/vivas/{world.viva.id}/appeal", {"text": TEXT}
    else:
        user, path, body = world.tutor, f"/appeals/{world.appealed().id}/reply", {"reply": REPLY}
    sign_in(client, user)
    headers = {k: v for k, v in csrf_headers(client).items() if k != missing}

    response = client.post(f"/api/v1{path}", json=body, headers=headers)

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_failed"
    assert _audit(world.db) == []


# A reset --------------------------------------------------------------------------------------


def test_a_reset_withdraws_the_result_but_staff_still_see_the_appeal(
    client: TestClient, world: World
) -> None:
    appeal = world.appealed()
    sign_in(client, world.tutor)
    new_viva = _reset(client, world)

    assert _review(client, world)["appeal"]["text"] == TEXT
    refused = _reply(client, appeal)
    assert refused.status_code == 409
    assert refused.json()["error"]["message"] == "This attempt was reset, so it can't be changed."
    # The new attempt has no appeal of its own, so L10 marks nothing.
    listed = client.get(f"/api/v1/assignments/{world.assignment.id}/vivas").json()["items"]
    assert [(row["id"], row["appeal_waiting"]) for row in listed] == [(str(new_viva), False)]

    sign_in(client, world.student)
    for viva_id in (world.viva.id, new_viva):
        response = client.get(f"/api/v1/vivas/{viva_id}/result")
        # The same words for both, so the reset and its reason stay with staff.
        assert (response.status_code, response.json()) == (409, {"error": NO_DECISION})
    assert _appeal(client, world).status_code == 409


def test_the_new_attempt_can_be_appealed_too(client: TestClient, world: World) -> None:
    world.appealed()
    sign_in(client, world.tutor)
    new_viva = world.db.get(VivaSession, _reset(client, world))
    assert new_viva is not None
    world.viva = new_viva
    world.decided("accept")
    sign_in(client, world.student)

    assert _result(client, world).json()["appeal"] is None
    assert _appeal(client, world).status_code == 200
    assert _appeals(world.db) == 2


# "Decision ready" -----------------------------------------------------------------------------


def test_decision_ready_is_sent_for_a_new_outcome_only(
    client: TestClient, world: World, outbox: MemoryBackend
) -> None:
    sign_in(client, world.tutor)

    _decide(client, world, "concern", version=0, note=STAFF_NOTE)
    [first] = outbox.outbox
    assert first.to == world.student.email
    assert first.subject == "The decision on your viva for Assignment 2 is ready"
    assert "http://localhost:3000/home" in first.text

    _decide(client, world, "concern", version=1, note="Only the staff note changed.")
    assert len(outbox.outbox) == 1

    _decide(client, world, "accept", version=2)
    assert len(outbox.outbox) == 2
    assert outbox.outbox[1].subject == "The decision on your viva for Assignment 2 has changed"

    for email in outbox.outbox:
        content = (email.subject + email.text + email.html).lower()
        for private in (STAFF_NOTE, "Tutor Lan", "concern", "accept"):
            assert private.lower() not in content
    rows = world.db.scalars(select(EmailLog).where(EmailLog.template == "decision_ready")).all()
    assert [(row.status, row.related_id) for row in rows] == [("sent", world.viva.id)] * 2


def test_a_refused_decision_sends_nothing(
    client: TestClient, world: World, outbox: MemoryBackend
) -> None:
    world.decided()
    sign_in(client, world.owner)
    body = {"decision": "accept", "note": "", "version": 0}
    assert _post(client, f"/vivas/{world.viva.id}/decision", body).status_code == 409
    assert outbox.outbox == []


def test_a_student_who_left_the_course_gets_no_email(
    client: TestClient, world: World, outbox: MemoryBackend
) -> None:
    world.db.execute(delete(CourseMember).where(CourseMember.user_id == world.student.id))
    world.db.commit()
    sign_in(client, world.owner)
    _decide(client, world, "accept", version=0)
    assert outbox.outbox == []


def test_a_failed_email_keeps_the_decision_and_the_appeal(
    client: TestClient, world: World, outbox: MemoryBackend
) -> None:
    outbox.fail_with = "down"
    sign_in(client, world.tutor)
    _decide(client, world, "concern", version=0)
    sign_in(client, world.student)
    assert _appeal(client, world).status_code == 200

    world.db.expire_all()
    assert _result(client, world).json()["appeal"]["text"] == TEXT
    logged = world.db.execute(select(EmailLog.template, EmailLog.status)).all()
    assert sorted(tuple(row) for row in logged) == [
        ("appeal_sent", "failed"),
        ("appeal_sent", "failed"),
        ("decision_ready", "failed"),
    ]


# Two at once ----------------------------------------------------------------------------------


@pytest.fixture()
def committed(db_engine: Engine) -> Generator[tuple[sessionmaker[Session], World], None, None]:
    """A world saved for real, so two connections can see it; deleted afterwards."""
    factory = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    with factory() as session:
        w = World(session)
        try:
            yield factory, w
        finally:
            session.rollback()
            people = [w.owner.id, w.co_owner.id, w.tutor.id, w.student.id]
            session.execute(delete(EmailLog).where(EmailLog.course_id == w.course.id))
            session.execute(delete(Course).where(Course.id == w.course.id))
            session.execute(delete(User).where(User.id.in_(people)))
            session.commit()


def test_two_appeals_at_once_save_one(
    committed: tuple[sessionmaker[Session], World],
) -> None:
    factory, w = committed
    w.decided()
    outbox = MemoryBackend()
    mailer = Mailer(backend=outbox, frontend_url="http://localhost:3000")

    def first(session: Session) -> None:
        """An appeal under way: it holds the viva and has not committed yet."""
        session.scalar(select(VivaSession).where(VivaSession.id == w.viva.id).with_for_update())
        session.add(Appeal(session_id=w.viva.id, text=TEXT))

    def second(session: Session) -> None:
        user = session.get(User, w.student.id)
        assert user is not None
        payload = AppealRequest(text="The same button, pressed twice.")
        appeal_service.send_appeal(session, mailer, user, w.viva.id, payload)

    error = run_while_locked(factory, first, second)

    assert isinstance(error, AppError)
    assert (error.code, error.message) == (
        "conflict",
        "You have already sent an appeal for this viva.",
    )
    with factory() as session:
        saved = session.scalars(select(Appeal.text).where(Appeal.session_id == w.viva.id)).all()
        assert saved == [TEXT]
    assert outbox.outbox == []


def _replying(user_id: uuid.UUID, appeal_id: uuid.UUID, text: str) -> Callable[[Session], None]:
    def call(session: Session) -> None:
        user = session.get(User, user_id)
        assert user is not None
        appeal_service.reply_to_appeal(session, user, appeal_id, AppealReplyRequest(reply=text))

    return call


def test_two_replies_at_once_keep_the_first(
    committed: tuple[sessionmaker[Session], World],
) -> None:
    factory, w = committed
    appeal_id = w.appealed().id

    def first(session: Session) -> None:
        session.scalar(select(VivaSession).where(VivaSession.id == w.viva.id).with_for_update())
        appeal = session.get(Appeal, appeal_id)
        assert appeal is not None
        appeal.reply, appeal.replied_by, appeal.replied_at = REPLY, w.tutor.id, datetime.now(UTC)

    error = run_while_locked(factory, first, _replying(w.owner.id, appeal_id, "Another reply."))

    assert isinstance(error, AppError)
    assert (error.code, error.message) == ("conflict", "This appeal already has a reply.")
    with factory() as session:
        saved = session.get(Appeal, appeal_id)
        assert saved is not None
        assert (saved.reply, saved.replied_by) == (REPLY, w.tutor.id)


def test_a_reply_that_waited_for_a_reset_is_refused(
    committed: tuple[sessionmaker[Session], World],
) -> None:
    factory, w = committed
    appeal_id = w.appealed().id

    def first(session: Session) -> None:
        viva = session.get(VivaSession, w.viva.id, with_for_update=True)
        assert viva is not None
        viva.state = "reset"

    error = run_while_locked(factory, first, _replying(w.owner.id, appeal_id, REPLY))

    assert isinstance(error, AppError) and error.code == "conflict"
    with factory() as session:
        saved = session.get(Appeal, appeal_id)
        assert saved is not None and saved.reply is None
