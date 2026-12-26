"""Integration tests for concurrency cap, FIFO waiting room, GET /queue, and
10-minute interrupted slot release (M19, PBI-34)."""

import io
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker
from tests.factories import (
    FAKE_WEBM,
    add_course_member,
    attach_viva,
    create_assignment,
    create_course,
    create_question,
    create_user,
    create_viva_session,
    csrf_headers,
    sign_in,
    viva_headers,
)

from vivacode.ai.fake import FakeProvider
from vivacode.ai.provider import Transcript
from vivacode.config import Settings
from vivacode.errors import AppError
from vivacode.models import (
    Accommodation,
    Assignment,
    Course,
    IntegrityEvent,
    Question,
    Turn,
    User,
    VivaSession,
)
from vivacode.schemas.assignments import default_assignment_settings
from vivacode.services import courses as course_service
from vivacode.services import reviews as review_service
from vivacode.services import viva_expiry
from vivacode.services import vivas as viva_service
from vivacode.storage import LocalAudioStorage
from vivacode.tasks import tick as tick_module
from vivacode.tasks.tick import run_tick
from vivacode.viva.consent import CONSENT_VERSION
from vivacode.viva.queue import estimate_wait_seconds
from vivacode.viva.timing import Timings

_DEFAULT_MIX = ("explain", "explain", "why", "why", "why", "what_if", "what_if", "trace")


def _approve_questions(
    db_session: Session,
    assignment: Assignment,
    student: User,
    now: datetime,
) -> list:
    questions = []
    for idx, q_type in enumerate(_DEFAULT_MIX, start=1):
        questions.append(
            create_question(
                db_session,
                assignment=assignment,
                user=student,
                type=q_type,
                text=f"Question {idx}: explain line {idx} in process_order?",
                status="selected",
                approved_at=now,
                passed=True,
            )
        )
    return questions


def _setup_assignment_and_students(
    db_session: Session,
    *,
    cap: int,
    num_students: int,
    now: datetime | None = None,
) -> tuple[User, Course, Assignment, list[tuple[User, VivaSession]]]:
    current = now or datetime.now(UTC)
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    assignment = create_assignment(
        db_session,
        course=course,
        deadline=current - timedelta(days=2),
        viva_opens_at=current - timedelta(days=1),
        viva_closes_at=current + timedelta(days=5),
        settings={**default_assignment_settings(), "concurrency_cap": cap},
    )
    pairs: list[tuple[User, VivaSession]] = []
    for _ in range(num_students):
        student = create_user(db_session, role="student")
        add_course_member(db_session, course=course, user=student, role="student")
        viva = create_viva_session(
            db_session,
            assignment=assignment,
            user=student,
            state="mic_check",
        )
        viva.consent_at = current - timedelta(minutes=5)
        viva.consent_version = CONSENT_VERSION
        viva.mic_check_tries = 1
        viva.mic_check_transcript = "I am ready."
        viva.mic_check_confirmed_at = current - timedelta(minutes=4)
        db_session.commit()
        _approve_questions(db_session, assignment, student, current)
        pairs.append((student, viva))
    return lecturer, course, assignment, pairs


def _attach_and_start(client: TestClient, student: User, viva: VivaSession) -> tuple[str, dict]:
    sign_in(client, student)
    tab = attach_viva(client, viva.id)
    resp = client.post(f"/api/v1/vivas/{viva.id}/start", headers=viva_headers(client, tab))
    assert resp.status_code == 200, resp.text
    return tab, resp.json()


def test_concurrency_cap_queues_excess_students_in_fifo_and_updates_l10_counts(
    client: TestClient, db_session: Session
) -> None:
    lecturer, _, assignment, pairs = _setup_assignment_and_students(
        db_session, cap=2, num_students=4
    )
    timings = Timings.from_settings(assignment.settings)

    tab1, body1 = _attach_and_start(client, *pairs[0])
    tab2, body2 = _attach_and_start(client, *pairs[1])
    tab3, body3 = _attach_and_start(client, *pairs[2])
    tab4, body4 = _attach_and_start(client, *pairs[3])

    assert body1["state"] == "question_shown"
    assert body2["state"] == "question_shown"
    assert body3["state"] == "waiting"
    assert body4["state"] == "waiting"

    # Student 3 sees position 1; student 4 sees position 2 via GET /queue.
    sign_in(client, pairs[2][0])
    q3 = client.get(f"/api/v1/vivas/{pairs[2][1].id}/queue", headers=viva_headers(client, tab3))
    assert q3.status_code == 200, q3.text
    assert q3.json() == {
        "position": 1,
        "estimated_wait_seconds": estimate_wait_seconds(1, cap=2, timings=timings),
    }

    sign_in(client, pairs[3][0])
    q4 = client.get(f"/api/v1/vivas/{pairs[3][1].id}/queue", headers=viva_headers(client, tab4))
    assert q4.status_code == 200, q4.text
    assert q4.json() == {
        "position": 2,
        "estimated_wait_seconds": estimate_wait_seconds(2, cap=2, timings=timings),
    }

    # Already-started student calling GET /queue sees position 0 (promoted/started).
    sign_in(client, pairs[0][0])
    q1 = client.get(f"/api/v1/vivas/{pairs[0][1].id}/queue", headers=viva_headers(client, tab1))
    assert q1.status_code == 200
    assert q1.json() == {"position": 0, "estimated_wait_seconds": 0}
    assert tab2  # used above

    # L10 live counter reflects 2 running and 2 waiting.
    sign_in(client, lecturer)
    vivas_list = client.get(f"/api/v1/assignments/{assignment.id}/vivas")
    assert vivas_list.status_code == 200
    assert vivas_list.json()["live"] == {"in_progress": 2, "waiting": 2, "paused": 0}


def test_pressing_start_again_while_waiting_keeps_same_position(
    client: TestClient, db_session: Session
) -> None:
    _, _, _, pairs = _setup_assignment_and_students(db_session, cap=1, num_students=3)
    _attach_and_start(client, *pairs[0])
    tab2, body2 = _attach_and_start(client, *pairs[1])
    tab3, body3 = _attach_and_start(client, *pairs[2])

    assert body2["state"] == "waiting"
    assert body3["state"] == "waiting"

    # Student 2 presses Start again while waiting: stays at position 1 (never moves behind 3).
    sign_in(client, pairs[1][0])
    repeat = client.post(
        f"/api/v1/vivas/{pairs[1][1].id}/start",
        headers=viva_headers(client, tab2),
    )
    assert repeat.status_code == 200, repeat.text
    assert repeat.json()["state"] == "waiting"

    q2 = client.get(f"/api/v1/vivas/{pairs[1][1].id}/queue", headers=viva_headers(client, tab2))
    assert q2.status_code == 200
    assert q2.json()["position"] == 1

    sign_in(client, pairs[2][0])
    q3 = client.get(f"/api/v1/vivas/{pairs[2][1].id}/queue", headers=viva_headers(client, tab3))
    assert q3.status_code == 200
    assert q3.json()["position"] == 2


def test_queue_and_next_polling_while_waiting_do_not_lock_assignment(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, _, assignment, pairs = _setup_assignment_and_students(db_session, cap=1, num_students=2)
    _attach_and_start(client, *pairs[0])
    tab2, _ = _attach_and_start(client, *pairs[1])

    lock_calls = 0
    original_lock = viva_service._own_viva_with_assignment_lock

    def _spy_lock(*args, **kwargs):
        nonlocal lock_calls
        lock_calls += 1
        return original_lock(*args, **kwargs)

    monkeypatch.setattr(viva_service, "_own_viva_with_assignment_lock", _spy_lock)

    sign_in(client, pairs[1][0])
    q_resp = client.get(f"/api/v1/vivas/{pairs[1][1].id}/queue", headers=viva_headers(client, tab2))
    assert q_resp.status_code == 200
    assert q_resp.json()["position"] == 1
    assert q_resp.json()["estimated_wait_seconds"] > 0

    next_resp = client.get(
        f"/api/v1/vivas/{pairs[1][1].id}/next", headers=viva_headers(client, tab2)
    )
    assert next_resp.status_code == 200
    assert next_resp.json()["state"] == "waiting"
    assert next_resp.json()["queue"]["position"] == 1
    assert next_resp.json()["queue"]["estimated_wait_seconds"] > 0
    assert lock_calls == 0

    # Reload while waiting keeps queue_position and does not increment interruptions.
    new_tab = attach_viva(client, pairs[1][1].id)
    db_session.refresh(pairs[1][1])
    assert pairs[1][1].state == "waiting"
    assert pairs[1][1].queue_position == 1
    assert pairs[1][1].interruptions == 0

    # Stale tab on GET /queue gets 409 and logs second_tab.
    stale = client.get(f"/api/v1/vivas/{pairs[1][1].id}/queue", headers=viva_headers(client, tab2))
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "conflict"
    second_tab_events = list(
        db_session.scalars(
            select(IntegrityEvent).where(
                IntegrityEvent.session_id == pairs[1][1].id,
                IntegrityEvent.type == "second_tab",
            )
        ).all()
    )
    assert len(second_tab_events) == 1

    # Fresh tab still works.
    ok = client.get(f"/api/v1/vivas/{pairs[1][1].id}/queue", headers=viva_headers(client, new_tab))
    assert ok.status_code == 200
    assert ok.json()["position"] == 1
    assert assignment.id is not None


def test_queue_endpoint_auth_state_and_grace_errors(
    client: TestClient, db_session: Session
) -> None:
    lecturer, _, assignment, pairs = _setup_assignment_and_students(
        db_session, cap=1, num_students=2
    )
    student1, viva1 = pairs[0]
    student2, viva2 = pairs[1]

    # Wrong role and other student get 404.
    sign_in(client, lecturer)
    assert client.get(f"/api/v1/vivas/{viva1.id}/queue").status_code == 404
    sign_in(client, student2)
    assert client.get(f"/api/v1/vivas/{viva1.id}/queue").status_code == 404
    assert client.get(f"/api/v1/vivas/{uuid.uuid4()}/queue").status_code == 404

    # Missing X-Viva-Tab gets 409.
    sign_in(client, student1)
    tab1 = attach_viva(client, viva1.id)
    missing = client.get(f"/api/v1/vivas/{viva1.id}/queue")
    assert missing.status_code == 409
    assert missing.json()["error"]["code"] == "conflict"

    # Calling GET /queue in mic_check gets 409.
    mic = client.get(f"/api/v1/vivas/{viva1.id}/queue", headers=viva_headers(client, tab1))
    assert mic.status_code == 409

    # Start student1 and queue student2, then expire student2's grace period.
    client.post(f"/api/v1/vivas/{viva1.id}/start", headers=viva_headers(client, tab1))
    tab2, _ = _attach_and_start(client, student2, viva2)
    assignment.viva_closes_at = datetime.now(UTC) - timedelta(hours=3)
    db_session.commit()

    sign_in(client, student2)
    closed = client.get(f"/api/v1/vivas/{viva2.id}/queue", headers=viva_headers(client, tab2))
    assert closed.status_code == 409
    assert closed.json()["error"]["code"] == "viva_window_closed"


def test_finish_promotes_waiting_student_compacts_queue_and_updates_started_at(
    client: TestClient, db_session: Session
) -> None:
    _, _, assignment, pairs = _setup_assignment_and_students(db_session, cap=1, num_students=3)
    student1, viva1 = pairs[0]
    student2, viva2 = pairs[1]
    student3, viva3 = pairs[2]

    tab1, _ = _attach_and_start(client, student1, viva1)
    tab2, _ = _attach_and_start(client, student2, viva2)
    tab3, _ = _attach_and_start(client, student3, viva3)

    # Backdate student2's initial queue click time to prove started_at updates on promotion.
    earlier = datetime.now(UTC) - timedelta(minutes=12)
    viva2.started_at = earlier
    db_session.commit()

    # Complete all 8 questions for student1 so finish_viva succeeds.
    approved1 = list(
        db_session.scalars(
            select(Question)
            .where(Question.assignment_id == assignment.id, Question.user_id == student1.id)
            .order_by(Question.created_at.asc())
        ).all()
    )
    seq = 1
    for q in approved1:
        prompt = Turn(
            session_id=viva1.id,
            question_id=q.id,
            seq=seq,
            kind="question",
            text=q.text,
        )
        db_session.add(prompt)
        db_session.flush()
        seq += 1
        db_session.add(
            Turn(
                session_id=viva1.id,
                question_id=q.id,
                reply_to_turn_id=prompt.id,
                seq=seq,
                kind="answer",
                text="My answer.",
            )
        )
        seq += 1
    viva1.state = "deciding"
    db_session.commit()

    sign_in(client, student1)
    fin = client.post(f"/api/v1/vivas/{viva1.id}/finish", headers=viva_headers(client, tab1))
    assert fin.status_code == 204, fin.text

    db_session.refresh(viva2)
    db_session.refresh(viva3)
    assert viva2.state == "question_shown"
    assert viva2.queue_position is None
    assert viva2.started_at is not None and viva2.started_at > earlier
    assert viva3.state == "waiting"
    assert viva3.queue_position == 1

    # Student 2 polling GET /queue sees position 0 and can fetch Question 1 via GET /next.
    sign_in(client, student2)
    q2 = client.get(f"/api/v1/vivas/{viva2.id}/queue", headers=viva_headers(client, tab2))
    assert q2.status_code == 200
    assert q2.json() == {"position": 0, "estimated_wait_seconds": 0}
    next2 = client.get(f"/api/v1/vivas/{viva2.id}/next", headers=viva_headers(client, tab2))
    assert next2.status_code == 200
    assert next2.json()["turn"] is not None
    assert next2.json()["turn"]["index"] == 1
    assert tab3


def test_fourth_interruption_pause_promotes_waiting_student_immediately(
    client: TestClient, db_session: Session
) -> None:
    _, _, _, pairs = _setup_assignment_and_students(db_session, cap=1, num_students=2)
    student1, viva1 = pairs[0]
    student2, viva2 = pairs[1]

    tab1, _ = _attach_and_start(client, student1, viva1)
    # Question 1 is on screen: before it, a reload interrupts nothing.
    nxt = client.get(
        f"/api/v1/vivas/{viva1.id}/next", headers=viva_headers(client, tab1, write=False)
    )
    assert nxt.status_code == 200
    _attach_and_start(client, student2, viva2)
    assert viva2.state == "waiting"

    # 3 reloads (spaced past the 5s retry dedup window) keep student1 in interrupted;
    # 4th pauses and promotes student2 immediately.
    sign_in(client, student1)
    for expected_interruptions in (1, 2, 3):
        for ev in db_session.scalars(
            select(IntegrityEvent).where(
                IntegrityEvent.session_id == viva1.id,
                IntegrityEvent.type == "reload",
            )
        ).all():
            ev.at = ev.at - timedelta(seconds=10)
        db_session.commit()
        resp = client.post(f"/api/v1/vivas/{viva1.id}/attach", headers=csrf_headers(client))
        assert resp.status_code == 200
        db_session.refresh(viva1)
        assert viva1.state == "interrupted"
        assert viva1.interruptions == expected_interruptions
        assert viva1.interrupted_at is not None

    for ev in db_session.scalars(
        select(IntegrityEvent).where(
            IntegrityEvent.session_id == viva1.id,
            IntegrityEvent.type == "reload",
        )
    ).all():
        ev.at = ev.at - timedelta(seconds=10)
    db_session.commit()
    fourth = client.post(f"/api/v1/vivas/{viva1.id}/attach", headers=csrf_headers(client))
    assert fourth.status_code == 409
    db_session.refresh(viva1)
    db_session.refresh(viva2)
    assert viva1.state == "paused"
    assert viva1.interrupted_at is None
    assert viva2.state == "question_shown"
    assert viva2.queue_position is None


def test_raising_cap_promotes_waiting_and_lowering_cap_keeps_running_students(
    client: TestClient, db_session: Session
) -> None:
    lecturer, _, assignment, pairs = _setup_assignment_and_students(
        db_session, cap=1, num_students=4
    )
    _attach_and_start(client, *pairs[0])
    _attach_and_start(client, *pairs[1])
    _attach_and_start(client, *pairs[2])

    db_session.refresh(pairs[1][1])
    db_session.refresh(pairs[2][1])
    assert pairs[1][1].state == "waiting" and pairs[1][1].queue_position == 1
    assert pairs[2][1].state == "waiting" and pairs[2][1].queue_position == 2

    # Raising cap from 1 -> 2 promotes student 2 and shifts student 3 to position 1.
    sign_in(client, lecturer)
    raise_resp = client.patch(
        f"/api/v1/assignments/{assignment.id}",
        json={"settings": {"concurrency_cap": 2}},
        headers=csrf_headers(client),
    )
    assert raise_resp.status_code == 200, raise_resp.text

    db_session.refresh(pairs[0][1])
    db_session.refresh(pairs[1][1])
    db_session.refresh(pairs[2][1])
    assert pairs[0][1].state == "question_shown"
    assert pairs[1][1].state == "question_shown"
    assert pairs[1][1].queue_position is None
    assert pairs[2][1].state == "waiting"
    assert pairs[2][1].queue_position == 1

    # Lowering cap from 2 -> 1 does NOT remove or interrupt running students 1 & 2.
    lower_resp = client.patch(
        f"/api/v1/assignments/{assignment.id}",
        json={"settings": {"concurrency_cap": 1}},
        headers=csrf_headers(client),
    )
    assert lower_resp.status_code == 200, lower_resp.text

    db_session.refresh(pairs[0][1])
    db_session.refresh(pairs[1][1])
    db_session.refresh(pairs[2][1])
    assert pairs[0][1].state == "question_shown"
    assert pairs[1][1].state == "question_shown"
    assert pairs[2][1].state == "waiting"
    assert pairs[2][1].queue_position == 1

    # A 4th student starting while 2 > lowered cap 1 joins behind student 3 at position 2.
    _, body4 = _attach_and_start(client, *pairs[3])
    assert body4["state"] == "waiting"
    db_session.refresh(pairs[3][1])
    assert pairs[3][1].queue_position == 2


def test_removing_student_from_course_frees_slot_and_compacts_queue(
    client: TestClient, db_session: Session
) -> None:
    lecturer, course, _, pairs = _setup_assignment_and_students(db_session, cap=1, num_students=3)
    _attach_and_start(client, *pairs[0])
    _attach_and_start(client, *pairs[1])
    _attach_and_start(client, *pairs[2])

    sign_in(client, lecturer)
    rem = client.delete(
        f"/api/v1/courses/{course.id}/members/{pairs[0][0].id}",
        headers=csrf_headers(client),
    )
    assert rem.status_code == 204, rem.text

    db_session.refresh(pairs[0][1])
    db_session.refresh(pairs[1][1])
    db_session.refresh(pairs[2][1])
    assert pairs[0][1].state == "cancelled"
    assert pairs[0][1].queue_position is None
    assert pairs[1][1].state == "question_shown"
    assert pairs[1][1].queue_position is None
    assert pairs[2][1].state == "waiting"
    assert pairs[2][1].queue_position == 1


def test_overdue_waiting_student_is_expired_so_next_student_promotes(
    client: TestClient, db_session: Session
) -> None:
    now = datetime.now(UTC)
    _, _, assignment, pairs = _setup_assignment_and_students(
        db_session, cap=1, num_students=3, now=now
    )
    student1, viva1 = pairs[0]
    student2, viva2 = pairs[1]
    student3, viva3 = pairs[2]

    # Give student3 an extended deadline so they stay open after assignment closes.
    db_session.add(
        Accommodation(
            user_id=student3.id,
            assignment_id=assignment.id,
            extended_until=now + timedelta(days=2),
        )
    )
    db_session.commit()

    _attach_and_start(client, student1, viva1)
    _attach_and_start(client, student2, viva2)
    tab3, _ = _attach_and_start(client, student3, viva3)

    # Move assignment close far into the past so student2's grace ended, and free slot 1.
    assignment.viva_closes_at = now - timedelta(hours=3)
    viva1.state = "scoring"
    db_session.commit()

    # Student 3 polling GET /next reconciles: student 2 expires, student 3 promotes and gets Q1.
    sign_in(client, student3)
    resp = client.get(f"/api/v1/vivas/{viva3.id}/next", headers=viva_headers(client, tab3))
    assert resp.status_code == 200, resp.text
    assert resp.json()["state"] == "question_shown"
    assert resp.json()["turn"] is not None

    db_session.refresh(viva2)
    db_session.refresh(viva3)
    assert viva2.state == "expired"
    assert viva2.queue_position is None
    assert viva3.state == "question_shown"
    assert viva3.queue_position is None


def test_tick_releases_interrupted_slot_after_10_minutes_and_returning_student_resumes(
    client: TestClient, db_session: Session
) -> None:
    # Anchor Part A 30 minutes in the past so DB-generated wall-clock `updated_at` /
    # `created_at` timestamps in Part B stay strictly monotonic after `viva2.started_at`.
    t0 = datetime.now(UTC) - timedelta(minutes=30)
    lecturer, _, assignment, pairs = _setup_assignment_and_students(
        db_session, cap=1, num_students=3, now=t0
    )
    student1, viva1 = pairs[0]
    student2, viva2 = pairs[1]
    student3, viva3 = pairs[2]

    tab1, _ = _attach_and_start(client, student1, viva1)
    tab2, _ = _attach_and_start(client, student2, viva2)
    # Serve Q1 to student1 so they are mid-viva before interrupting.
    sign_in(client, student1)
    first_next = client.get(f"/api/v1/vivas/{viva1.id}/next", headers=viva_headers(client, tab1))
    assert first_next.status_code == 200

    # Student 1 reloads -> enters interrupted with interrupted_at = t0.
    tab1_reloaded = viva_service.attach_tab(db_session, student1, viva1.id, now=t0).tab_token
    db_session.refresh(viva1)
    assert viva1.state == "interrupted"
    assert viva1.interrupted_at == t0

    # At t0 + 9m 59s: student1 STILL holds the slot; tick changes nothing.
    changed_before = viva_expiry.release_interrupted_queue_places(
        db_session, t0 + timedelta(minutes=9, seconds=59)
    )
    assert changed_before == 0
    db_session.refresh(viva1)
    db_session.refresh(viva2)
    assert viva1.interrupted_at == t0
    assert viva2.state == "waiting"
    assert viva2.queue_position == 1

    # At t0 + 10m 00s: tick releases student1's slot and promotes student2.
    t_release = t0 + timedelta(minutes=10)
    changed_at = viva_expiry.release_interrupted_queue_places(db_session, t_release)
    db_session.commit()
    assert changed_at == 2  # 1 slot released + 1 waiting viva promoted
    db_session.refresh(viva1)
    db_session.refresh(viva2)
    assert viva1.state == "interrupted"
    assert viva1.interrupted_at is None
    assert viva2.state == "question_shown"
    assert viva2.queue_position is None

    # Running the tick a second time is completely idempotent.
    assert viva_expiry.release_interrupted_queue_places(db_session, t_release) == 0

    # Gap rule (§10): student 1 returns after 10-minute hold ended while cap (1) is full
    # (student 2 is running). Student 1 is allowed to resume (temporarily 2 > cap 1).
    sign_in(client, student1)
    resume = client.get(
        f"/api/v1/vivas/{viva1.id}/next",
        headers=viva_headers(client, tab1_reloaded),
    )
    assert resume.status_code == 200, resume.text
    assert resume.json()["state"] == "question_shown"
    db_session.refresh(viva1)
    assert viva1.state == "question_shown"
    assert viva1.interrupted_at is None

    # While cap is exceeded (2 running > cap 1), a 3rd student starting still waits.
    _, body3 = _attach_and_start(client, student3, viva3)
    assert body3["state"] == "waiting"
    db_session.refresh(viva3)
    assert viva3.queue_position == 1

    # Continuing a paused viva sets interrupted_at (and empty-queue tick clears it after 10m).
    viva3.state = "paused"
    viva3.paused_reason = "interruptions"
    viva3.paused_at = t_release
    viva3.queue_position = None
    db_session.commit()
    review_service.continue_viva(db_session, lecturer, viva3.id, now=t_release)
    db_session.refresh(viva3)
    assert viva3.state == "interrupted"
    assert viva3.interrupted_at == t_release

    released_only = viva_expiry.release_interrupted_queue_places(
        db_session, t_release + timedelta(minutes=10)
    )
    db_session.commit()
    assert released_only == 1
    db_session.refresh(viva3)
    assert viva3.interrupted_at is None
    assert (
        viva_expiry.release_interrupted_queue_places(db_session, t_release + timedelta(minutes=10))
        == 0
    )
    assert assignment.id and tab2


def test_full_tick_submits_overdue_and_promotes_waiting_in_one_run(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    now = datetime.now(UTC)
    _, _, assignment, pairs = _setup_assignment_and_students(
        db_session, cap=1, num_students=2, now=now
    )
    student1, viva1 = pairs[0]
    student2, viva2 = pairs[1]

    # Give student2 an extended deadline so only student1 is overdue after close.
    db_session.add(
        Accommodation(
            user_id=student2.id,
            assignment_id=assignment.id,
            extended_until=now + timedelta(days=2),
        )
    )
    db_session.commit()

    _attach_and_start(client, student1, viva1)
    _attach_and_start(client, student2, viva2)
    assignment.viva_closes_at = now - timedelta(hours=3)
    db_session.commit()

    results = {r.task: r for r in run_tick(db_session, now)}
    assert results["submit_overdue_vivas"].ok is True
    assert results["submit_overdue_vivas"].changed == 1
    assert results["release_interrupted_queue_places"].ok is True
    assert results["release_interrupted_queue_places"].changed == 1

    db_session.refresh(viva1)
    db_session.refresh(viva2)
    assert viva1.state == "scoring"
    assert viva2.state == "question_shown"
    assert viva2.queue_position is None

    # Also check POST /internal/tick HTTP route returns 200 with the registered task.
    resp = client.post(
        "/api/v1/internal/tick",
        headers={"X-Cron-Secret": test_settings.cron_secret.get_secret_value()},
    )
    assert resp.status_code == 200
    assert any(
        item["task"] == "release_interrupted_queue_places" and item["ok"] is True
        for item in resp.json()["tasks"]
    )


def test_concurrent_start_on_two_connections_respects_cap_of_one(
    db_engine: Engine,
) -> None:
    assert (db_engine.url.database or "").endswith("_test")
    session_factory = sessionmaker(
        bind=db_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    now = datetime.now(UTC)

    with session_factory() as setup_session:
        _, _, _, pairs = _setup_assignment_and_students(
            setup_session, cap=1, num_students=2, now=now
        )
        student1_id, viva1_id = pairs[0][0].id, pairs[0][1].id
        student2_id, viva2_id = pairs[1][0].id, pairs[1][1].id
        tab1 = viva_service.attach_tab(setup_session, pairs[0][0], viva1_id, now=now).tab_token
        tab2 = viva_service.attach_tab(setup_session, pairs[1][0], viva2_id, now=now).tab_token

    barrier = threading.Barrier(2, timeout=10.0)
    results_lock = threading.Lock()
    outcomes: list[tuple[uuid.UUID, str]] = []
    errors: list[BaseException] = []

    def _worker(user_id: uuid.UUID, viva_id: uuid.UUID, tab_token: str) -> None:
        with session_factory() as thread_session:
            try:
                user = thread_session.get(User, user_id)
                assert user is not None
                barrier.wait(timeout=10.0)
                started = viva_service.start_viva(
                    thread_session,
                    user,
                    viva_id,
                    tab_token=tab_token,
                    now=now,
                )
                with results_lock:
                    outcomes.append((viva_id, started.state))
            except BaseException as exc:  # pragma: no cover
                with results_lock:
                    errors.append(exc)

    try:
        t1 = threading.Thread(target=_worker, args=(student1_id, viva1_id, tab1))
        t2 = threading.Thread(target=_worker, args=(student2_id, viva2_id, tab2))
        t1.start()
        t2.start()
        t1.join(timeout=15.0)
        t2.join(timeout=15.0)
        assert not t1.is_alive()
        assert not t2.is_alive()

        assert errors == []
        assert len(outcomes) == 2
        states = sorted(state for _, state in outcomes)
        assert states == ["question_shown", "waiting"]

        with session_factory() as check_session:
            v1 = check_session.get(VivaSession, viva1_id)
            v2 = check_session.get(VivaSession, viva2_id)
            assert v1 is not None and v2 is not None
            rows = [v1, v2]
            started_rows = [r for r in rows if r.state == "question_shown"]
            waiting_rows = [r for r in rows if r.state == "waiting"]
            assert len(started_rows) == 1
            assert started_rows[0].queue_position is None
            assert len(waiting_rows) == 1
            assert waiting_rows[0].queue_position == 1
        assert db_engine.pool.checkedout() == 0
    finally:
        assert (db_engine.url.database or "").endswith("_test")
        with session_factory() as cleanup_session:
            cleanup_session.execute(text('TRUNCATE TABLE "user" CASCADE'))
            cleanup_session.commit()


def test_next_on_running_viva_does_not_lock_assignment_during_ai(db_engine: Engine) -> None:
    """Real two-connection check: GET /next on an active viva must NOT lock Assignment
    (or VivaSession) while the follow-up AI decider is running."""
    assert (db_engine.url.database or "").endswith("_test")
    session_factory = sessionmaker(
        bind=db_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    now = datetime.now(UTC)

    try:
        with session_factory() as setup_session:
            _, _, assignment, pairs = _setup_assignment_and_students(
                setup_session, cap=2, num_students=1, now=now
            )
            student, viva = pairs[0]
            tab = viva_service.attach_tab(setup_session, student, viva.id, now=now).tab_token
            viva_service.start_viva(setup_session, student, viva.id, tab_token=tab, now=now)
            first = viva_service.get_next_turn(
                setup_session, student, viva.id, tab_token=tab, now=now
            )
            assert first.turn is not None
            q_turn = setup_session.get(Turn, first.turn.id)
            assert q_turn is not None
            setup_session.add(
                Turn(
                    session_id=viva.id,
                    question_id=q_turn.question_id,
                    reply_to_turn_id=q_turn.id,
                    seq=2,
                    kind="answer",
                    text="It validates inputs before saving.",
                )
            )
            viva.state = "deciding"
            setup_session.commit()
            assignment_id = assignment.id
            student_id = student.id
            viva_id = viva.id

        assignment_unlocked = False
        viva_unlocked = False

        def _decider_checks_no_locks(**_kwargs: object) -> str:
            nonlocal assignment_unlocked, viva_unlocked
            with session_factory() as second_session:
                locked_assignment = second_session.scalar(
                    select(Assignment)
                    .where(Assignment.id == assignment_id)
                    .with_for_update(nowait=True)
                )
                locked_viva = second_session.scalar(
                    select(VivaSession)
                    .where(VivaSession.id == viva_id)
                    .with_for_update(nowait=True)
                )
                assert locked_assignment is not None
                assert locked_viva is not None
                assignment_unlocked = True
                viva_unlocked = True
                second_session.rollback()
            return "What happens if the input is empty?"

        with session_factory() as req_session:
            student_row = req_session.get(User, student_id)
            assert student_row is not None
            res = viva_service.get_next_turn(
                req_session,
                student_row,
                viva_id,
                tab_token=tab,
                now=now + timedelta(seconds=10),
                follow_up_decider=_decider_checks_no_locks,
            )
            assert assignment_unlocked is True
            assert viva_unlocked is True
            assert res.turn is not None
            assert res.turn.kind == "follow_up"
    finally:
        assert (db_engine.url.database or "").endswith("_test")
        with session_factory() as cleanup_session:
            cleanup_session.execute(text('TRUNCATE TABLE "user" CASCADE'))
            cleanup_session.commit()


def test_promoted_student_who_never_calls_next_releases_slot_after_claim_window(
    db_session: Session,
) -> None:
    """A promoted student who leaves before ever calling /next holds a place only for
    the 2-minute claim window; after that the next waiting student is promoted, and
    the abandoned student can still return and resume."""
    # Anchor Part A 30 minutes in the past so DB-generated wall-clock `updated_at` /
    # `created_at` timestamps in Part B stay strictly monotonic after `viva2.started_at`.
    t0 = datetime.now(UTC) - timedelta(minutes=30)
    _, _, _, pairs = _setup_assignment_and_students(db_session, cap=1, num_students=3, now=t0)
    student1, viva1 = pairs[0]
    student2, viva2 = pairs[1]
    student3, viva3 = pairs[2]

    tab1 = viva_service.attach_tab(db_session, student1, viva1.id, now=t0).tab_token
    tab2 = viva_service.attach_tab(db_session, student2, viva2.id, now=t0).tab_token
    tab3 = viva_service.attach_tab(db_session, student3, viva3.id, now=t0).tab_token

    viva_service.start_viva(db_session, student1, viva1.id, tab_token=tab1, now=t0)
    viva_service.get_next_turn(db_session, student1, viva1.id, tab_token=tab1, now=t0)
    viva_service.start_viva(db_session, student2, viva2.id, tab_token=tab2, now=t0)
    viva_service.start_viva(db_session, student3, viva3.id, tab_token=tab3, now=t0)

    # Promote student 2 at t_promote (for example when student 1 pauses on 4th interruption).
    t_promote = t0 + timedelta(minutes=1)
    viva1.state = "paused"
    viva1.paused_reason = "interruptions"
    viva1.paused_at = t_promote
    viva1.active_tab_token = None
    db_session.commit()

    # Student 2 is promoted by polling /queue (never calls /next to load Question 1).
    q2 = viva_service.get_queue_status(
        db_session, student2, viva2.id, tab_token=tab2, now=t_promote
    )
    assert q2.position == 0
    db_session.refresh(viva2)
    db_session.refresh(viva3)
    assert viva2.state == "question_shown"
    assert viva2.started_at == t_promote
    assert viva3.state == "waiting" and viva3.queue_position == 1

    # At t_promote + 1m 59s: student 2 still holds the slot during the 2-minute claim window.
    q3_before = viva_service.get_queue_status(
        db_session,
        student3,
        viva3.id,
        tab_token=tab3,
        now=t_promote + timedelta(minutes=1, seconds=59),
    )
    assert q3_before.position == 1
    db_session.refresh(viva3)
    assert viva3.state == "waiting"

    # At t_promote + 2m 00s: student 2 never loaded Q1, so student 3 is promoted.
    t_expired = t_promote + timedelta(minutes=2)
    q3_after = viva_service.get_queue_status(
        db_session, student3, viva3.id, tab_token=tab3, now=t_expired
    )
    assert q3_after.position == 0
    db_session.refresh(viva3)
    assert viva3.state == "question_shown"
    assert viva3.queue_position is None

    # Student 2 can still come back later and resume directly on /next (serving Q1).
    late_return = viva_service.get_next_turn(
        db_session, student2, viva2.id, tab_token=tab2, now=t_expired + timedelta(seconds=30)
    )
    assert late_return.state == "question_shown"
    assert late_return.turn is not None
    assert late_return.turn.index == 1


def test_returning_after_a_place_opened_but_before_question_1_is_not_an_interruption(
    db_session: Session,
) -> None:
    """A student whose waiting-room tab was closed when a place opened has had no question
    yet, so coming back costs no reload; one after question 1 is served still counts."""
    now = datetime.now(UTC)
    _, _, _, pairs = _setup_assignment_and_students(db_session, cap=1, num_students=2, now=now)
    student1, viva1 = pairs[0]
    student2, viva2 = pairs[1]
    tab1 = viva_service.attach_tab(db_session, student1, viva1.id, now=now).tab_token
    tab2 = viva_service.attach_tab(db_session, student2, viva2.id, now=now).tab_token
    viva_service.start_viva(db_session, student1, viva1.id, tab_token=tab1, now=now)
    viva_service.start_viva(db_session, student2, viva2.id, tab_token=tab2, now=now)

    # Student 1 reloads for the 4th time while student 2's tab is closed: student 2 gets the place.
    viva_service.get_next_turn(db_session, student1, viva1.id, tab_token=tab1, now=now)
    viva1.interruptions = 3
    db_session.commit()
    with pytest.raises(AppError):
        viva_service.attach_tab(db_session, student1, viva1.id, now=now + timedelta(seconds=10))
    db_session.refresh(viva2)
    assert viva2.state == "question_shown"

    def reload_events() -> int:
        return len(
            db_session.scalars(
                select(IntegrityEvent).where(
                    IntegrityEvent.session_id == viva2.id, IntegrityEvent.type == "reload"
                )
            ).all()
        )

    back = now + timedelta(seconds=30)
    tab2 = viva_service.attach_tab(db_session, student2, viva2.id, now=back).tab_token
    db_session.refresh(viva2)
    assert (viva2.state, viva2.interruptions, reload_events()) == ("question_shown", 0, 0)

    served = viva_service.get_next_turn(db_session, student2, viva2.id, tab_token=tab2, now=back)
    assert served.turn is not None and served.turn.index == 1

    viva_service.attach_tab(db_session, student2, viva2.id, now=back + timedelta(seconds=10))
    db_session.refresh(viva2)
    assert (viva2.state, viva2.interruptions, reload_events()) == ("interrupted", 1, 1)


def test_tick_release_queue_places_does_not_lock_busy_assignment(db_engine: Engine) -> None:
    """Prove release_interrupted_queue_places does not lock an Assignment (or its waiting
    vivas) when the cap is full and there are no expired 10-minute holds to release."""
    assert (db_engine.url.database or "").endswith("_test")
    session_factory = sessionmaker(
        bind=db_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    now = datetime.now(UTC)

    try:
        with session_factory() as setup_session:
            _, _, assignment, pairs = _setup_assignment_and_students(
                setup_session, cap=1, num_students=2, now=now
            )
            student1, viva1 = pairs[0]
            student2, viva2 = pairs[1]
            tab1 = viva_service.attach_tab(setup_session, student1, viva1.id, now=now).tab_token
            tab2 = viva_service.attach_tab(setup_session, student2, viva2.id, now=now).tab_token
            viva_service.start_viva(setup_session, student1, viva1.id, tab_token=tab1, now=now)
            viva_service.get_next_turn(setup_session, student1, viva1.id, tab_token=tab1, now=now)
            viva_service.start_viva(setup_session, student2, viva2.id, tab_token=tab2, now=now)
            assignment_id = assignment.id
            waiting_viva_id = viva2.id

        probe_ran = False

        def _probe_locks(_session: Session, _now: datetime) -> int:
            nonlocal probe_ran
            # Runs inside the same tick transaction after release_interrupted_queue_places,
            # before commit. NOWAIT would fail if the busy assignment or waiting viva were locked.
            with session_factory() as second_session:
                locked_assignment = second_session.scalar(
                    select(Assignment)
                    .where(Assignment.id == assignment_id)
                    .with_for_update(nowait=True)
                )
                locked_waiting = second_session.scalar(
                    select(VivaSession)
                    .where(VivaSession.id == waiting_viva_id)
                    .with_for_update(nowait=True)
                )
                assert locked_assignment is not None
                assert locked_waiting is not None
                second_session.rollback()
            probe_ran = True
            return 0

        release_task = tick_module.release_interrupted_queue_places
        with session_factory() as tick_session:
            results = run_tick(
                tick_session,
                now + timedelta(seconds=30),
                tasks={
                    "release_interrupted_queue_places": release_task,
                    "probe_locks": _probe_locks,
                },
            )

        assert probe_ran is True
        assert all(r.ok for r in results)
        assert next(r.changed for r in results if r.task == "release_interrupted_queue_places") == 0
    finally:
        assert (db_engine.url.database or "").endswith("_test")
        with session_factory() as cleanup_session:
            cleanup_session.execute(text('TRUNCATE TABLE "user" CASCADE'))
            cleanup_session.commit()


def test_mid_viva_abandoned_question_and_deciding_release_slot_after_10_minutes(
    db_session: Session,
) -> None:
    """A student who closes the laptop mid-viva without calling /attach stops holding a
    concurrency slot 10 minutes after their open question's answer_deadline (or 10 minutes
    after last activity in deciding), letting the next waiting student start while still
    allowing the abandoned student to resume if they return."""
    # Anchor Part A 30 minutes in the past so DB-generated wall-clock `updated_at` /
    # `created_at` timestamps in Part B stay strictly monotonic after `viva2.started_at`.
    t0 = datetime.now(UTC) - timedelta(minutes=30)
    _, _, _, pairs = _setup_assignment_and_students(db_session, cap=1, num_students=3, now=t0)
    student1, viva1 = pairs[0]
    student2, viva2 = pairs[1]
    student3, viva3 = pairs[2]

    tab1 = viva_service.attach_tab(db_session, student1, viva1.id, now=t0).tab_token
    tab2 = viva_service.attach_tab(db_session, student2, viva2.id, now=t0).tab_token
    tab3 = viva_service.attach_tab(db_session, student3, viva3.id, now=t0).tab_token

    # Part A: student 1 loads Q1 and walks away without ever calling /attach or /answers.
    viva_service.start_viva(db_session, student1, viva1.id, tab_token=tab1, now=t0)
    first = viva_service.get_next_turn(db_session, student1, viva1.id, tab_token=tab1, now=t0)
    assert first.turn is not None and first.timing is not None
    q1_deadline = first.timing.answer_deadline

    viva_service.start_viva(db_session, student2, viva2.id, tab_token=tab2, now=t0)
    db_session.refresh(viva2)
    assert viva2.state == "waiting" and viva2.queue_position == 1

    # At answer_deadline + 9m 59s: student 1 still holds the slot; tick changes nothing.
    before_release = q1_deadline + timedelta(minutes=9, seconds=59)
    assert viva_expiry.release_interrupted_queue_places(db_session, before_release) == 0
    db_session.refresh(viva2)
    assert viva2.state == "waiting" and viva2.queue_position == 1

    # At answer_deadline + 10m 00s: tick releases the slot and promotes student 2.
    at_release = q1_deadline + timedelta(minutes=10)
    assert viva_expiry.release_interrupted_queue_places(db_session, at_release) == 1
    db_session.commit()
    db_session.refresh(viva1)
    db_session.refresh(viva2)
    assert viva1.state == "question_shown"
    assert viva2.state == "question_shown"
    assert viva2.queue_position is None

    # Student 1 returns later: Q1 closes as no_answer and Q2 is served directly.
    resumed1 = viva_service.get_next_turn(
        db_session, student1, viva1.id, tab_token=tab1, now=at_release + timedelta(seconds=30)
    )
    assert resumed1.state == "question_shown"
    assert resumed1.turn is not None and resumed1.turn.index == 2

    # Move student 1 out of the way (scoring) so we can test Part B (`deciding` walk-away).
    viva1.state = "scoring"
    db_session.commit()

    # Part B: student 2 loads Q1, answers it (`deciding` with no open prompt), and leaves.
    t_s2 = at_release + timedelta(minutes=1)
    s2_first = viva_service.get_next_turn(db_session, student2, viva2.id, tab_token=tab2, now=t_s2)
    assert s2_first.turn is not None
    s2_q1 = db_session.get(Turn, s2_first.turn.id)
    assert s2_q1 is not None
    s2_ans = Turn(
        session_id=viva2.id,
        question_id=s2_q1.question_id,
        reply_to_turn_id=s2_q1.id,
        seq=2,
        kind="answer",
        text="It returns the cached entry.",
    )
    db_session.add(s2_ans)
    viva2.state = "deciding"
    db_session.commit()
    db_session.refresh(viva2)
    db_session.refresh(s2_q1)
    db_session.refresh(s2_ans)
    last_activity = max(
        viva2.updated_at,
        s2_q1.updated_at,
        s2_q1.created_at,
        s2_ans.updated_at,
        s2_ans.created_at,
    )
    assert viva2.started_at is not None and last_activity >= viva2.started_at

    # Student 3 joins the queue while student 2 is in deciding.
    viva_service.start_viva(
        db_session, student3, viva3.id, tab_token=tab3, now=last_activity + timedelta(seconds=5)
    )
    db_session.refresh(viva3)
    assert viva3.state == "waiting" and viva3.queue_position == 1

    # At last_activity + 9m 59s: student 2 still holds the slot.
    q3_before = viva_service.get_queue_status(
        db_session,
        student3,
        viva3.id,
        tab_token=tab3,
        now=last_activity + timedelta(minutes=9, seconds=59),
    )
    assert q3_before.position == 1

    # At last_activity + 10m 00s: student 2 stops holding the slot and student 3 promotes.
    q3_after = viva_service.get_queue_status(
        db_session,
        student3,
        viva3.id,
        tab_token=tab3,
        now=last_activity + timedelta(minutes=10),
    )
    assert q3_after.position == 0
    db_session.refresh(viva3)
    assert viva3.state == "question_shown" and viva3.queue_position is None

    # Student 2 can still come back and get Q2.
    resumed2 = viva_service.get_next_turn(
        db_session,
        student2,
        viva2.id,
        tab_token=tab2,
        now=last_activity + timedelta(minutes=11),
    )
    assert resumed2.state == "question_shown"
    assert resumed2.turn is not None and resumed2.turn.index == 2


class _FakeAudioUpload:
    filename = "answer.webm"
    content_type = "audio/webm"

    def __init__(self, data: bytes) -> None:
        self.file = io.BytesIO(data)


def test_reload_and_removal_during_slow_transcription_do_not_deadlock_or_block_start(
    db_engine: Engine,
    test_settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real multi-connection test covering:
    1. Student A reloads (1st reload) during a slow transcription: upload succeeds,
       reload succeeds, and Student B's /start completes without waiting on A.
    2. Student A, with 3 interruptions, reloads during a slow transcription: Assignment
       lock uses FOR NO KEY UPDATE so upload commits cleanly (no FK deadlock). The answer
       is in by then, so the reload doesn't count. A reload on the next question does: it
       pauses A and promotes waiting Student C.
    3. Lecturer removes Student B from the course during a slow transcription:
       cancel_open_vivas() uses FOR NO KEY UPDATE on Assignment so upload commits
       cleanly before B's viva is cancelled.
    """
    assert (db_engine.url.database or "").endswith("_test")
    session_factory = sessionmaker(
        bind=db_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    audio_storage = LocalAudioStorage(tmp_path)  # type: ignore[arg-type]

    transcribe_started = threading.Event()
    release_transcribe = threading.Event()

    def _slow_transcribe(
        self: FakeProvider,
        audio: bytes,
        language: str,
        *,
        filename: str = "audio.wav",
        content_type: str = "audio/wav",
        model: str | None = None,
    ) -> Transcript:
        transcribe_started.set()
        assert release_transcribe.wait(timeout=10.0)
        return Transcript(text="It validates the cache key before querying.")

    monkeypatch.setattr(FakeProvider, "transcribe", _slow_transcribe)

    t0 = datetime.now(UTC)
    try:
        with session_factory() as setup_session:
            lecturer, course, _, pairs = _setup_assignment_and_students(
                setup_session, cap=2, num_students=3, now=t0
            )
            sa, va = pairs[0]
            sb, vb = pairs[1]
            sc, vc = pairs[2]
            tab_a = viva_service.attach_tab(setup_session, sa, va.id, now=t0).tab_token
            tab_b = viva_service.attach_tab(setup_session, sb, vb.id, now=t0).tab_token
            tab_c = viva_service.attach_tab(setup_session, sc, vc.id, now=t0).tab_token

            viva_service.start_viva(setup_session, sa, va.id, tab_token=tab_a, now=t0)
            q1_a = viva_service.get_next_turn(setup_session, sa, va.id, tab_token=tab_a, now=t0)
            assert q1_a.turn is not None
            lecturer_id = lecturer.id
            course_id = course.id
            sa_id, va_id, q1_a_id = sa.id, va.id, q1_a.turn.id
            sb_id, vb_id = sb.id, vb.id
            sc_id, vc_id = sc.id, vc.id

        # 1. Non-pausing reload during slow transcription must not deadlock or block B's /start.
        errors: list[BaseException] = []
        attach_result: list[str] = []

        def _upload_a_q1() -> None:
            with session_factory() as sess:
                try:
                    u = sess.get(User, sa_id)
                    assert u is not None
                    viva_service.submit_answer(
                        sess,
                        test_settings,
                        audio_storage,
                        u,
                        va_id,
                        turn_id=q1_a_id,
                        audio_upload=_FakeAudioUpload(FAKE_WEBM),
                        tab_token=tab_a,
                        now=t0 + timedelta(seconds=10),
                    )
                except BaseException as exc:  # pragma: no cover
                    errors.append(exc)

        def _reload_a_once() -> None:
            assert transcribe_started.wait(timeout=10.0)
            with session_factory() as sess:
                try:
                    u = sess.get(User, sa_id)
                    assert u is not None
                    out = viva_service.attach_tab(sess, u, va_id, now=t0 + timedelta(seconds=12))
                    attach_result.append(out.tab_token)
                except BaseException as exc:  # pragma: no cover
                    errors.append(exc)

        t_upload = threading.Thread(target=_upload_a_q1)
        t_reload = threading.Thread(target=_reload_a_once)
        t_upload.start()
        t_reload.start()
        assert transcribe_started.wait(timeout=10.0)
        # Let A's reload reach the VivaSession row lock before B calls /start.
        time.sleep(0.15)

        # Student B calls /start WHILE A's transcription is STILL blocked and A's reload is waiting.
        def _start_b() -> None:
            with session_factory() as sess:
                try:
                    u = sess.get(User, sb_id)
                    assert u is not None
                    viva_service.start_viva(
                        sess, u, vb_id, tab_token=tab_b, now=t0 + timedelta(seconds=13)
                    )
                except BaseException as exc:  # pragma: no cover
                    errors.append(exc)

        t_start_b = threading.Thread(target=_start_b)
        t_start_b.start()
        t_start_b.join(timeout=5.0)
        assert not t_start_b.is_alive(), "Student B /start waited on Student A's reload"
        assert errors == []

        # Now let A's transcription finish; both upload and reload must succeed without deadlock.
        release_transcribe.set()
        t_upload.join(timeout=10.0)
        t_reload.join(timeout=10.0)
        assert not t_upload.is_alive() and not t_reload.is_alive()
        assert errors == []
        assert len(attach_result) == 1
        tab_a = attach_result[0]

        with session_factory() as check_session:
            va_row = check_session.get(VivaSession, va_id)
            vb_row = check_session.get(VivaSession, vb_id)
            assert va_row is not None
            assert va_row.state == "deciding"
            assert va_row.interruptions == 0
            assert vb_row is not None and vb_row.state == "question_shown"
            ans_turn = check_session.scalar(
                select(Turn).where(
                    Turn.session_id == va_id,
                    Turn.reply_to_turn_id == q1_a_id,
                    Turn.kind == "answer",
                )
            )
            assert ans_turn is not None
            assert ans_turn.text == "It validates the cache key before querying."

        # 2. 4th reload during slow transcription (holds Assignment FOR NO KEY UPDATE).
        t_p2 = t0 + timedelta(minutes=2)
        with session_factory() as prep_session:
            sa_u = prep_session.get(User, sa_id)
            sc_u = prep_session.get(User, sc_id)
            assert sa_u is not None and sc_u is not None
            next_a = viva_service.get_next_turn(
                prep_session, sa_u, va_id, tab_token=tab_a, now=t_p2
            )
            assert next_a.turn is not None
            q2_a_id = next_a.turn.id
            va_row = prep_session.get(VivaSession, va_id)
            assert va_row is not None
            va_row.interruptions = 3
            prep_session.commit()

            # Cap=2 is full (A + B), so C joins the waiting room.
            viva_service.start_viva(prep_session, sc_u, vc_id, tab_token=tab_c, now=t_p2)
            vc_row = prep_session.get(VivaSession, vc_id)
            assert vc_row is not None and vc_row.state == "waiting"

        transcribe_started.clear()
        release_transcribe.clear()
        attach_result.clear()

        def _upload_a_q2() -> None:
            with session_factory() as sess:
                try:
                    u = sess.get(User, sa_id)
                    assert u is not None
                    viva_service.submit_answer(
                        sess,
                        test_settings,
                        audio_storage,
                        u,
                        va_id,
                        turn_id=q2_a_id,
                        audio_upload=_FakeAudioUpload(FAKE_WEBM),
                        tab_token=tab_a,
                        now=t_p2 + timedelta(seconds=10),
                    )
                except BaseException as exc:  # pragma: no cover
                    errors.append(exc)

        def _reload_a_fourth() -> None:
            assert transcribe_started.wait(timeout=10.0)
            with session_factory() as sess:
                try:
                    u = sess.get(User, sa_id)
                    assert u is not None
                    out = viva_service.attach_tab(sess, u, va_id, now=t_p2 + timedelta(seconds=12))
                    attach_result.append(out.tab_token)
                except BaseException as exc:  # pragma: no cover
                    errors.append(exc)

        t_upload2 = threading.Thread(target=_upload_a_q2)
        t_reload4 = threading.Thread(target=_reload_a_fourth)
        t_upload2.start()
        t_reload4.start()
        assert transcribe_started.wait(timeout=10.0)
        # Let 4th reload take Assignment FOR NO KEY UPDATE and wait on VivaSession.
        time.sleep(0.15)
        release_transcribe.set()
        t_upload2.join(timeout=10.0)
        t_reload4.join(timeout=10.0)
        assert not t_upload2.is_alive() and not t_reload4.is_alive()
        assert errors == []
        assert len(attach_result) == 1

        # The uncounted reload left A active; the same reload with Question 3 open pauses A.
        with session_factory() as pause_session:
            sa_u = pause_session.get(User, sa_id)
            assert sa_u is not None
            va_row = pause_session.get(VivaSession, va_id)
            assert va_row is not None
            assert va_row.state == "deciding" and va_row.interruptions == 3
            q3_a = viva_service.get_next_turn(
                pause_session,
                sa_u,
                va_id,
                tab_token=attach_result[0],
                now=t_p2 + timedelta(seconds=20),
            )
            assert q3_a.turn is not None
            with pytest.raises(AppError) as paused:
                viva_service.attach_tab(
                    pause_session, sa_u, va_id, now=t_p2 + timedelta(seconds=30)
                )
            assert paused.value.code == "conflict"

        with session_factory() as check_session:
            va_row = check_session.get(VivaSession, va_id)
            vc_row = check_session.get(VivaSession, vc_id)
            assert va_row is not None
            assert va_row.state == "paused" and va_row.interruptions == 4
            assert vc_row is not None
            assert vc_row.state == "question_shown" and vc_row.queue_position is None
            q2_ans = check_session.scalar(
                select(Turn).where(
                    Turn.session_id == va_id,
                    Turn.reply_to_turn_id == q2_a_id,
                    Turn.kind == "answer",
                )
            )
            assert q2_ans is not None

        # 3. courses.remove_member() -> cancel_open_vivas() during B's slow transcription.
        t_p3 = t0 + timedelta(minutes=3)
        with session_factory() as prep_session:
            sb_u = prep_session.get(User, sb_id)
            assert sb_u is not None
            q1_b = viva_service.get_next_turn(prep_session, sb_u, vb_id, tab_token=tab_b, now=t_p3)
            assert q1_b.turn is not None
            q1_b_id = q1_b.turn.id

        transcribe_started.clear()
        release_transcribe.clear()

        def _upload_b_q1() -> None:
            with session_factory() as sess:
                try:
                    u = sess.get(User, sb_id)
                    assert u is not None
                    viva_service.submit_answer(
                        sess,
                        test_settings,
                        audio_storage,
                        u,
                        vb_id,
                        turn_id=q1_b_id,
                        audio_upload=_FakeAudioUpload(FAKE_WEBM),
                        tab_token=tab_b,
                        now=t_p3 + timedelta(seconds=10),
                    )
                except BaseException as exc:  # pragma: no cover
                    errors.append(exc)

        def _remove_b_from_course() -> None:
            assert transcribe_started.wait(timeout=10.0)
            with session_factory() as sess:
                try:
                    lec = sess.get(User, lecturer_id)
                    assert lec is not None
                    course_service.remove_member(sess, lec, course_id, sb_id)
                except BaseException as exc:  # pragma: no cover
                    errors.append(exc)

        t_upload_b = threading.Thread(target=_upload_b_q1)
        t_remove_b = threading.Thread(target=_remove_b_from_course)
        t_upload_b.start()
        t_remove_b.start()
        assert transcribe_started.wait(timeout=10.0)
        time.sleep(0.15)
        release_transcribe.set()
        t_upload_b.join(timeout=10.0)
        t_remove_b.join(timeout=10.0)
        assert not t_upload_b.is_alive() and not t_remove_b.is_alive()
        assert errors == []

        with session_factory() as check_session:
            vb_row = check_session.get(VivaSession, vb_id)
            assert vb_row is not None and vb_row.state == "cancelled"
    finally:
        assert (db_engine.url.database or "").endswith("_test")
        with session_factory() as cleanup_session:
            cleanup_session.execute(text('TRUNCATE TABLE "user" CASCADE'))
            cleanup_session.commit()


def test_attach_tab_rechecks_interruptions_and_escalates_to_assignment_lock(
    db_engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If another reload raises interruptions to 3 between attach_tab()'s unlocked peek
    and acquiring the VivaSession lock, attach_tab() must roll back, re-acquire
    Assignment -> VivaSession in canonical order, pause the viva, and promote waiting."""
    assert (db_engine.url.database or "").endswith("_test")
    session_factory = sessionmaker(
        bind=db_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    t0 = datetime.now(UTC)

    try:
        with session_factory() as setup_session:
            _, _, _, pairs = _setup_assignment_and_students(
                setup_session, cap=1, num_students=2, now=t0
            )
            sa, va = pairs[0]
            sb, vb = pairs[1]
            tab_a = viva_service.attach_tab(setup_session, sa, va.id, now=t0).tab_token
            tab_b = viva_service.attach_tab(setup_session, sb, vb.id, now=t0).tab_token
            viva_service.start_viva(setup_session, sa, va.id, tab_token=tab_a, now=t0)
            viva_service.get_next_turn(setup_session, sa, va.id, tab_token=tab_a, now=t0)
            viva_service.start_viva(setup_session, sb, vb.id, tab_token=tab_b, now=t0)
            va_row = setup_session.get(VivaSession, va.id)
            assert va_row is not None
            va_row.interruptions = 2
            setup_session.commit()
            sa_id, va_id, vb_id = sa.id, va.id, vb.id

        real_own_viva = viva_service._own_viva
        real_own_viva_with_lock = viva_service._own_viva_with_assignment_lock
        injected = False
        escalated_calls = 0

        def _inject_concurrent_reload_then_lock(
            session: Session,
            user: User,
            viva_id: uuid.UUID,
            *,
            populate_existing: bool = False,
        ) -> tuple[VivaSession, Assignment, Course]:
            nonlocal injected
            if not injected and viva_id == va_id:
                injected = True
                # Commit a 3rd reload on a separate connection after peek saw 2.
                with session_factory() as other:
                    other_viva = other.get(VivaSession, va_id)
                    assert other_viva is not None
                    other_viva.interruptions = 3
                    other.add(
                        IntegrityEvent(
                            session_id=va_id,
                            turn_id=None,
                            type="reload",
                            source="server",
                            at=t0 + timedelta(seconds=5),
                            detail={},
                        )
                    )
                    other.commit()
            return real_own_viva(session, user, viva_id, populate_existing=populate_existing)

        def _count_escalated_lock(
            session: Session, user: User, viva_id: uuid.UUID
        ) -> tuple[VivaSession, Assignment, Course]:
            nonlocal escalated_calls
            escalated_calls += 1
            return real_own_viva_with_lock(session, user, viva_id)

        monkeypatch.setattr(viva_service, "_own_viva", _inject_concurrent_reload_then_lock)
        monkeypatch.setattr(viva_service, "_own_viva_with_assignment_lock", _count_escalated_lock)

        with session_factory() as sess:
            sa_u = sess.get(User, sa_id)
            assert sa_u is not None
            with pytest.raises(AppError) as err:
                viva_service.attach_tab(sess, sa_u, va_id, now=t0 + timedelta(seconds=30))
            assert err.value.code == "conflict"

        assert injected is True
        assert escalated_calls == 1

        with session_factory() as verify_session:
            va_row = verify_session.get(VivaSession, va_id)
            vb_row = verify_session.get(VivaSession, vb_id)
            assert va_row is not None
            assert va_row.state == "paused" and va_row.interruptions == 4
            assert vb_row is not None
            assert vb_row.state == "question_shown" and vb_row.queue_position is None
    finally:
        assert (db_engine.url.database or "").endswith("_test")
        with session_factory() as cleanup_session:
            cleanup_session.execute(text('TRUNCATE TABLE "user" CASCADE'))
            cleanup_session.commit()
