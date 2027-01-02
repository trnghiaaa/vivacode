"""Report a technical problem (PBI-54, S18): POST /vivas/{id}/technical-problem, its email,
what Viva review shows, and coming back after Continue. The permission matrix and the audit
log's wording are covered in their own files too."""

import threading
import time
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, func, select, text
from sqlalchemy.orm import Session, sessionmaker
from tests.factories import (
    FAKE_WEBM,
    add_course_member,
    add_team_member,
    attach_viva,
    create_assignment,
    create_course,
    create_question,
    create_team,
    create_turn,
    create_user,
    create_viva_session,
    csrf_headers,
    run_while_locked,
    sign_in,
    viva_headers,
)

from vivacode.email import Mailer, MemoryBackend
from vivacode.models import (
    Accommodation,
    Course,
    EmailLog,
    Flag,
    IntegrityEvent,
    Question,
    Turn,
    User,
    VivaSession,
)
from vivacode.models.vivas import VIVA_STATES
from vivacode.services import reviews as review_service
from vivacode.services import technical_problem as problem_service
from vivacode.services import vivas as viva_service
from vivacode.services.viva_expiry import release_interrupted_queue_places
from vivacode.viva.consent import CONSENT_VERSION

RUNNING = ("question_shown", "thinking", "recording", "transcribing", "deciding", "interrupted")
QUESTIONS = 3


class World:
    """A course with an owner, a co-owner and a tutor, and a student at question 2 of a
    viva that started 5 minutes ago, with 60 seconds left to answer."""

    def __init__(self, db: Session) -> None:
        self.db = db
        # Whole seconds, so the seconds left are exact.
        self.now = datetime.now(UTC).replace(microsecond=0)
        self.owner = create_user(db, role="lecturer", display_name="Dr Ha")
        self.course = create_course(db, owner=self.owner)
        add_course_member(db, course=self.course, user=self.owner, role="lecturer")
        self.co_owner = create_user(db, role="lecturer", display_name="Dr Minh")
        add_course_member(db, course=self.course, user=self.co_owner, role="lecturer")
        self.tutor = create_user(db, role="tutor", display_name="Tutor Lan")
        add_course_member(db, course=self.course, user=self.tutor, role="tutor")
        self.assignment = create_assignment(
            db,
            course=self.course,
            title="Assignment 2",
            deadline=self.now - timedelta(days=2),
            viva_opens_at=self.now - timedelta(days=1),
            viva_closes_at=self.now + timedelta(days=1),
        )
        self.team = create_team(db, assignment=self.assignment, name="Team 1")
        self.student, self.viva, self.questions = self.add_student("An Nguyen")
        self.viva.state = "question_shown"
        self.viva.started_at = self.now - timedelta(minutes=5)
        self.viva.current_question = 2
        first = self.ask(1, self.questions[0], shown=300, left=-180)
        answer = create_turn(db, viva_session=self.viva, seq=2, kind="answer", reply_to=first)
        answer.question_id = self.questions[0].id
        self.prompt = self.ask(3, self.questions[1], shown=40, left=60)
        db.commit()

    def add_student(self, name: str) -> tuple[User, VivaSession, list[Question]]:
        student = create_user(self.db, role="student", display_name=name)
        add_course_member(self.db, course=self.course, user=student, role="student")
        add_team_member(self.db, team=self.team, user=student)
        self.db.add(
            Accommodation(
                user_id=student.id,
                assignment_id=self.assignment.id,
                short_viva_questions=QUESTIONS,
            )
        )
        questions = []
        for index in range(1, QUESTIONS + 1):
            question = create_question(
                self.db,
                assignment=self.assignment,
                user=student,
                status="selected",
                text=f"Question {index} for {name}",
            )
            question.approved_at = self.now - timedelta(hours=1)
            questions.append(question)
        viva = create_viva_session(
            self.db, assignment=self.assignment, user=student, state="mic_check"
        )
        viva.consent_at = self.now - timedelta(minutes=10)
        viva.consent_version = CONSENT_VERSION
        viva.mic_check_tries = 1
        viva.mic_check_confirmed_at = self.now - timedelta(minutes=9)
        self.db.commit()
        return student, viva, questions

    def ask(self, seq: int, question: Question, *, shown: int, left: int) -> Turn:
        turn = create_turn(self.db, viva_session=self.viva, seq=seq, question_id=question.id)
        turn.shown_at = self.now - timedelta(seconds=shown)
        turn.answer_deadline = self.now + timedelta(seconds=left)
        return turn

    def attach(self, at: datetime | None = None) -> str:
        return viva_service.attach_tab(
            self.db, self.student, self.viva.id, now=at or self.now
        ).tab_token

    def report(self, tab: str | None, at: datetime | None = None, mailer: Any = None) -> None:
        problem_service.report_technical_problem(
            self.db,
            mailer or Mailer(backend=MemoryBackend(), frontend_url="http://localhost:3000"),
            self.student,
            self.viva.id,
            tab_token=tab,
            now=at or self.now,
        )

    def go_on(self, at: datetime) -> None:
        review_service.continue_viva(self.db, self.tutor, self.viva.id, now=at)

    def events(self, event_type: str = "technical_problem") -> list[IntegrityEvent]:
        return list(
            self.db.scalars(
                select(IntegrityEvent).where(
                    IntegrityEvent.session_id == self.viva.id, IntegrityEvent.type == event_type
                )
            )
        )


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


def _report(client: TestClient, w: World, tab: str | None) -> Any:
    headers = viva_headers(client, tab) if tab is not None else csrf_headers(client)
    return client.post(f"/api/v1/vivas/{w.viva.id}/technical-problem", headers=headers)


def _review(client: TestClient, w: World) -> Any:
    response = client.get(f"/api/v1/vivas/{w.viva.id}/review")
    assert response.status_code == 200, response.text
    return response.json()


# Pausing --------------------------------------------------------------------------------------


def test_a_report_pauses_the_viva_and_emails_the_lecturers(
    client: TestClient, world: World, outbox: MemoryBackend
) -> None:
    sign_in(client, world.student)
    tab = attach_viva(client, world.viva.id)
    before = world.viva.interruptions

    response = _report(client, world, tab)

    assert response.status_code == 204, response.text
    world.db.refresh(world.viva)
    viva = world.viva
    assert (viva.state, viva.paused_reason) == ("paused", "technical_problem")
    assert viva.paused_at is not None
    assert viva.interrupted_at is None
    assert viva.interruptions == before
    [event] = world.events()
    assert (event.turn_id, event.source, event.at) == (world.prompt.id, "server", viva.paused_at)
    assert event.detail["question"] == 2
    # The viva is asked nothing more until staff act.
    sign_in(client, world.student)
    assert client.get(f"/api/v1/vivas/{viva.id}").json()["state"] == "paused"

    # The owner and the co-owner, never the tutor.
    assert {mail.to for mail in outbox.outbox} == {world.owner.email, world.co_owner.email}
    assert all(f"/vivas/{viva.id}/review" in mail.text for mail in outbox.outbox)
    logged = list(world.db.scalars(select(EmailLog).where(EmailLog.related_id == viva.id)))
    assert [(row.template, row.status) for row in logged] == [("technical_problem", "sent")] * 2


@pytest.mark.parametrize("state", VIVA_STATES)
def test_only_a_running_viva_can_be_reported(
    client: TestClient, world: World, outbox: MemoryBackend, state: str
) -> None:
    tab = world.attach()
    world.viva.state = state
    world.viva.paused_reason = "interruptions" if state == "paused" else None
    world.db.commit()
    sign_in(client, world.student)

    response = _report(client, world, tab)

    world.db.refresh(world.viva)
    if state in RUNNING:
        assert response.status_code == 204, response.text
        assert world.viva.state == "paused"
        assert len(outbox.outbox) == 2
    else:
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "conflict"
        assert world.viva.state == state
        assert world.events() == []
        assert outbox.outbox == []


def test_reporting_twice_changes_nothing_and_sends_no_second_email(
    client: TestClient, world: World, outbox: MemoryBackend
) -> None:
    sign_in(client, world.student)
    tab = attach_viva(client, world.viva.id)
    assert _report(client, world, tab).status_code == 204
    world.db.refresh(world.viva)
    paused_at = world.viva.paused_at

    # The same tab, whose token the pause cleared, and a request without one.
    for token in (tab, None):
        assert _report(client, world, token).status_code == 204

    world.db.refresh(world.viva)
    assert world.viva.paused_at == paused_at
    assert len(world.events()) == 1
    assert len(outbox.outbox) == 2


def test_an_older_tab_cannot_report_and_is_logged_as_a_second_tab(
    client: TestClient, world: World, outbox: MemoryBackend
) -> None:
    sign_in(client, world.student)
    older = attach_viva(client, world.viva.id)
    newer = attach_viva(client, world.viva.id)

    for token in (older, None):
        response = _report(client, world, token)
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "conflict"

    world.db.refresh(world.viva)
    assert world.viva.state != "paused"
    assert len(world.events("second_tab")) == 1
    assert outbox.outbox == []
    assert _report(client, world, newer).status_code == 204


def test_a_report_after_the_grace_period_is_refused(
    client: TestClient, world: World, outbox: MemoryBackend
) -> None:
    tab = world.attach()
    world.assignment.viva_closes_at = world.now - timedelta(hours=5)
    world.db.commit()
    sign_in(client, world.student)

    response = _report(client, world, tab)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "viva_window_closed"
    assert outbox.outbox == []


def test_a_failed_email_does_not_undo_the_pause(
    client: TestClient, world: World, outbox: MemoryBackend
) -> None:
    outbox.fail_with = "mail server down"
    sign_in(client, world.student)
    tab = attach_viva(client, world.viva.id)

    assert _report(client, world, tab).status_code == 204

    world.db.refresh(world.viva)
    assert world.viva.state == "paused"
    assert len(world.events()) == 1
    statuses = world.db.scalars(
        select(EmailLog.status).where(EmailLog.related_id == world.viva.id)
    ).all()
    assert list(statuses) == ["failed", "failed"]


def test_a_report_frees_the_place_for_the_next_student(
    client: TestClient, world: World, outbox: MemoryBackend
) -> None:
    world.assignment.settings = {**world.assignment.settings, "concurrency_cap": 1}
    student, waiting, _ = world.add_student("Binh Tran")
    sign_in(client, student)
    tab = attach_viva(client, waiting.id)
    url = f"/api/v1/vivas/{waiting.id}/start"
    assert client.post(url, headers=viva_headers(client, tab)).json()["state"] == "waiting"

    sign_in(client, world.student)
    assert _report(client, world, attach_viva(client, world.viva.id)).status_code == 204

    world.db.refresh(waiting)
    assert (waiting.state, waiting.queue_position) == ("question_shown", None)


# Coming back ----------------------------------------------------------------------------------


@pytest.mark.parametrize("away", [timedelta(seconds=3), timedelta(minutes=25)])
def test_the_student_comes_back_to_the_same_question_with_the_time_left(
    world: World, away: timedelta
) -> None:
    """However long they were away, and whatever the scheduled task did meanwhile."""
    tab = world.attach()
    world.report(tab, at=world.now + timedelta(seconds=20))  # 40 of the 60 seconds left
    continued = world.now + timedelta(minutes=10)
    world.go_on(continued)
    back = continued + away
    release_interrupted_queue_places(world.db, back)
    world.db.commit()

    tab = world.attach(back)
    nxt = viva_service.get_next_turn(
        world.db, world.student, world.viva.id, tab_token=tab, now=back
    )

    assert nxt.turn is not None and nxt.timing is not None
    assert nxt.turn.id == world.prompt.id
    assert nxt.timing.seconds_left == 40
    # Not a reload, and no flag: it never counts against the student.
    assert world.viva.interruptions == 0
    assert world.events("reload") == []
    assert world.db.scalar(select(func.count()).select_from(Flag)) == 0


def test_the_time_given_back_stops_at_the_grace_deadline(world: World) -> None:
    grace = viva_service.grace_deadline_for_viva(world.db, world.viva, world.assignment, None)
    world.report(world.attach())
    world.go_on(grace - timedelta(minutes=30))

    world.attach(grace - timedelta(seconds=15))

    world.db.refresh(world.prompt)
    assert world.prompt.answer_deadline == grace


def test_a_real_reload_after_coming_back_still_counts_and_gives_no_time(world: World) -> None:
    world.report(world.attach())
    back = world.now + timedelta(minutes=5)
    world.go_on(back)
    world.attach(back)
    world.db.refresh(world.prompt)
    deadline = world.prompt.answer_deadline

    world.attach(back + timedelta(seconds=30))

    world.db.refresh(world.prompt)
    assert world.prompt.answer_deadline == deadline
    assert world.viva.interruptions == 1


def test_a_finished_answer_still_on_its_way_is_taken_after_continue(
    client: TestClient, world: World, outbox: MemoryBackend
) -> None:
    """ST4 keeps an answer that was recorded before the report and sends it again."""
    sign_in(client, world.student)
    tab = attach_viva(client, world.viva.id)
    recorded_at = datetime.now(UTC)
    assert _report(client, world, tab).status_code == 204

    def upload(token: str) -> Any:
        return client.post(
            f"/api/v1/vivas/{world.viva.id}/answers",
            data={
                "turn_id": str(world.prompt.id),
                "saved_before_reload": "true",
                "recorded_at": recorded_at.isoformat(),
                "pauses_ms": "[]",
                "speech_start_ms": "500",
            },
            files={"audio": ("answer.webm", FAKE_WEBM, "audio/webm")},
            headers=viva_headers(client, token),
        )

    assert upload(tab).status_code == 409
    review_service.continue_viva(world.db, world.tutor, world.viva.id)
    response = upload(attach_viva(client, world.viva.id))
    assert response.status_code == 200, response.text


# What staff see -------------------------------------------------------------------------------


def test_the_review_keeps_every_report_after_continue(client: TestClient, world: World) -> None:
    first = world.now + timedelta(seconds=20)
    world.report(world.attach(), at=first)
    sign_in(client, world.tutor)

    review = _review(client, world)
    assert review["paused"] == {"reason": "technical_problem", "question": 2}
    report = {"question": 2, "at_seconds": 320.0, "seconds_left": 40, "paused_seconds": None}
    assert review["technical_problems"] == [report]

    world.go_on(first + timedelta(minutes=20))
    back = first + timedelta(minutes=25)
    tab = world.attach(back)
    review = _review(client, world)
    assert review["paused"] is None
    assert review["technical_problems"] == [{**report, "paused_seconds": 1500}]
    # Information, not a flag: nothing is counted here or on the Vivas list.
    assert review["flags"] == []
    rows = client.get(f"/api/v1/assignments/{world.assignment.id}/vivas").json()["items"]
    assert rows[0]["flags"] == {"review": 0, "info": 0}

    # Between two questions no clock runs, so there is no time left to show.
    answer = create_turn(
        world.db, viva_session=world.viva, seq=4, kind="answer", reply_to=world.prompt
    )
    answer.question_id = world.prompt.question_id
    world.viva.state = "deciding"
    world.db.commit()
    world.report(tab, at=back + timedelta(seconds=10))
    reports = _review(client, world)["technical_problems"]
    assert [r["seconds_left"] for r in reports] == [40, None]
    assert world.viva.state == "paused"


def test_a_viva_without_reports_shows_none(client: TestClient, world: World) -> None:
    sign_in(client, world.owner)
    assert _review(client, world)["technical_problems"] == []


# Two requests at once -------------------------------------------------------------------------


@pytest.fixture()
def committed(db_engine: Engine) -> Generator[tuple[sessionmaker[Session], World]]:
    factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with factory() as session:
        world = World(session)
        yield factory, world
        session.rollback()
        users = [u.id for u in (world.owner, world.co_owner, world.tutor, world.student)]
        session.execute(delete(EmailLog).where(EmailLog.course_id == world.course.id))
        session.execute(delete(Course).where(Course.id == world.course.id))
        session.execute(delete(User).where(User.id.in_(users)))
        session.commit()


def test_a_double_click_reports_once(
    committed: tuple[sessionmaker[Session], World],
) -> None:
    factory, world = committed
    tab = world.attach()
    world.db.commit()
    backend = MemoryBackend()
    mailer = Mailer(backend=backend, frontend_url="http://localhost:3000")

    def first(session: Session) -> None:
        """The first click's pause, not committed yet."""
        viva = session.get(VivaSession, world.viva.id, with_for_update=True)
        assert viva is not None
        viva.state, viva.paused_reason = "paused", "technical_problem"
        viva.active_tab_token = None

    def second(session: Session) -> None:
        student = session.get(User, world.student.id)
        assert student is not None
        problem_service.report_technical_problem(
            session, mailer, student, world.viva.id, tab_token=tab
        )

    assert run_while_locked(factory, first, second) is None
    assert backend.outbox == []
    world.db.expire_all()
    assert world.events() == []


def test_waiting_for_an_answer_to_be_saved_does_not_block_other_students(
    committed: tuple[sessionmaker[Session], World],
) -> None:
    """While the viva's row is held by an upload, the assignment stays free to lock."""
    factory, world = committed
    tab = world.attach()
    world.db.commit()

    def report() -> None:
        with factory() as session:
            student = session.get(User, world.student.id)
            assert student is not None
            mailer = Mailer(backend=MemoryBackend(), frontend_url="http://localhost:3000")
            problem_service.report_technical_problem(
                session, mailer, student, world.viva.id, tab_token=tab
            )

    with factory() as upload, factory() as other:
        upload.get(VivaSession, world.viva.id, with_for_update=True)
        pid = upload.scalar(text("SELECT pg_backend_pid()"))
        thread = threading.Thread(target=report, daemon=True)
        thread.start()
        give_up = time.monotonic() + 10
        query = text(
            "SELECT count(*) FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid))"
        )
        while not other.scalar(query, {"pid": pid}):
            assert time.monotonic() < give_up, "the report never waited for the upload"
            other.rollback()
            time.sleep(0.05)
        locked = other.execute(
            text("SELECT id FROM assignment WHERE id = :id FOR NO KEY UPDATE SKIP LOCKED"),
            {"id": world.assignment.id},
        ).first()
        other.rollback()
        upload.rollback()
        thread.join(timeout=10)
        assert not thread.is_alive()

    assert locked is not None, "the report held the assignment while it waited"
    world.db.expire_all()
    assert len(world.events()) == 1
