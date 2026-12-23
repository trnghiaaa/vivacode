"""Integration tests for concurrency cap, FIFO waiting room, GET /queue, and
10-minute interrupted slot release (M19, PBI-34)."""

import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker
from tests.factories import (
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

from vivacode.config import Settings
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
from vivacode.services import reviews as review_service
from vivacode.services import viva_expiry
from vivacode.services import vivas as viva_service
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

    _attach_and_start(client, student1, viva1)
    _attach_and_start(client, student2, viva2)
    assert viva2.state == "waiting"

    # 3 reloads keep student1 in interrupted (with interrupted_at set); 4th pauses and promotes 2.
    sign_in(client, student1)
    for expected_interruptions in (1, 2, 3):
        resp = client.post(f"/api/v1/vivas/{viva1.id}/attach", headers=csrf_headers(client))
        assert resp.status_code == 200
        db_session.refresh(viva1)
        assert viva1.state == "interrupted"
        assert viva1.interruptions == expected_interruptions
        assert viva1.interrupted_at is not None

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
    t0 = datetime.now(UTC)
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
