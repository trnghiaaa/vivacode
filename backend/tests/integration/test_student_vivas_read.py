"""Student viva read routes (PBI-20): GET /me/vivas, GET /vivas/current, GET /vivas/{id}."""

import uuid
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from tests.factories import (
    add_course_member,
    create_assignment,
    create_course,
    create_turn,
    create_user,
    create_viva_session,
    sign_in,
)

from vivacode.models import Accommodation, Flag, SurveyResponse
from vivacode.viva.consent import CONSENT_VERSION


def test_list_my_vivas_lists_student_assignments_and_statuses(
    client: TestClient, db_session: Session
) -> None:
    now = datetime.now(UTC)
    owner = create_user(db_session, role="lecturer", display_name="Dr Owner")
    course = create_course(db_session, owner=owner, code="COMP101", name="Software Engineering")
    student = create_user(db_session, role="student", display_name="An Nguyen")
    add_course_member(db_session, course=course, user=student, role="student")

    # Assignment 1: no VivaSession row yet -> not_open, id=None.
    a1 = create_assignment(
        db_session,
        course=course,
        title="Assignment 1",
        deadline=now - timedelta(days=3),
        viva_opens_at=now - timedelta(days=2),
        viva_closes_at=now + timedelta(days=2),
    )
    # Assignment 2: reset attempt 1, submitted attempt 2 with extra time accommodation.
    a2 = create_assignment(
        db_session,
        course=course,
        title="Assignment 2",
        deadline=now - timedelta(days=1),
        viva_opens_at=now - timedelta(days=1),
        viva_closes_at=now + timedelta(days=5),
    )
    extended_close = now + timedelta(days=8)
    db_session.add(
        Accommodation(
            user_id=student.id,
            assignment_id=a2.id,
            extra_time_pct=50,
            extended_until=extended_close,
            short_viva_questions=4,
        )
    )
    create_viva_session(db_session, assignment=a2, user=student, attempt=1, state="reset")
    attempt2 = create_viva_session(
        db_session,
        assignment=a2,
        user=student,
        attempt=2,
        state="submitted",
        started_at=now - timedelta(minutes=20),
    )
    attempt2.finished_at = now - timedelta(minutes=5)
    db_session.commit()

    # Unrelated course must not appear.
    other_assignment = create_assignment(db_session, title="Other Course")
    create_viva_session(db_session, assignment=other_assignment, state="ready")

    sign_in(client, student)
    resp = client.get("/api/v1/me/vivas")
    assert resp.status_code == 200, resp.text
    items = resp.json()
    assert len(items) == 2

    first, second = items
    assert first["id"] is None
    assert first["assignment"] == {"id": str(a1.id), "title": "Assignment 1"}
    assert first["course"] == {
        "id": str(course.id),
        "code": "COMP101",
        "name": "Software Engineering",
    }
    assert first["status"] == "not_open"
    assert first["timings"] == {
        "thinking_seconds": 10,
        "answer_seconds": 90,
        "standard_minutes": 17,
        "longest_minutes": 27,
    }
    assert first["submitted_at"] is None
    assert first["reopened"] is None

    assert second["id"] == str(attempt2.id)
    assert second["status"] == "submitted"
    assert second["submitted_at"] is not None
    assert second["reopened"]["attempt"] == 2
    assert second["timings"]["thinking_seconds"] == 15
    assert second["timings"]["answer_seconds"] == 135
    assert datetime.fromisoformat(second["closes_at"]) == extended_close


def test_list_my_vivas_tells_a_waiting_viva_from_one_under_way(
    client: TestClient, db_session: Session
) -> None:
    """A student in the queue (M19) has no question open, so ST1 must not say the viva runs."""
    now = datetime.now(UTC)
    course = create_course(db_session)
    student = create_user(db_session, role="student")
    add_course_member(db_session, course=course, user=student, role="student")
    assignment = create_assignment(
        db_session,
        course=course,
        deadline=now - timedelta(days=2),
        viva_opens_at=now - timedelta(days=1),
        viva_closes_at=now + timedelta(days=5),
    )
    viva = create_viva_session(db_session, assignment=assignment, user=student, state="waiting")
    viva.queue_position = 1
    db_session.commit()

    sign_in(client, student)
    [waiting] = client.get("/api/v1/me/vivas").json()
    assert (waiting["id"], waiting["status"]) == (str(viva.id), "waiting")

    viva.state = "question_shown"
    viva.queue_position = None
    db_session.commit()
    [under_way] = client.get("/api/v1/me/vivas").json()
    assert under_way["status"] == "started"


def test_get_student_viva_and_current_return_details_without_scores_or_flags(
    client: TestClient, db_session: Session
) -> None:
    now = datetime.now(UTC)
    owner = create_user(db_session, role="lecturer", display_name="Dr Ha")
    co_owner = create_user(db_session, role="lecturer", display_name="Dr Minh")
    tutor = create_user(db_session, role="tutor", display_name="Tutor Lan")
    student = create_user(db_session, role="student", display_name="An Nguyen")
    other_student = create_user(db_session, role="student", display_name="Binh Tran")
    course = create_course(db_session, owner=owner, code="ISYS2101", name="Project")
    add_course_member(db_session, course=course, user=owner, role="lecturer")
    add_course_member(db_session, course=course, user=co_owner, role="lecturer")
    add_course_member(db_session, course=course, user=tutor, role="tutor")
    add_course_member(db_session, course=course, user=student, role="student")

    assignment = create_assignment(
        db_session,
        course=course,
        title="Team Project",
        deadline=now - timedelta(days=2),
        viva_opens_at=now - timedelta(days=1),
        viva_closes_at=now + timedelta(days=5),
    )
    viva = create_viva_session(db_session, assignment=assignment, user=student, state="submitted")
    viva.consent_at = now - timedelta(minutes=15)
    viva.consent_version = CONSENT_VERSION
    viva.mic_check_tries = 2
    viva.mic_check_transcript = "I am ready."
    viva.mic_check_confirmed_at = now - timedelta(minutes=14)
    viva.finished_at = now - timedelta(minutes=1)
    db_session.commit()

    q1 = create_turn(db_session, viva_session=viva, seq=1, kind="question", text="Question 1")
    create_turn(db_session, viva_session=viva, seq=2, kind="answer", text="Ans 1", reply_to=q1)
    f1 = create_turn(db_session, viva_session=viva, seq=3, kind="follow_up", text="Follow up 1")
    create_turn(db_session, viva_session=viva, seq=4, kind="answer", text="Ans 2", reply_to=f1)
    db_session.add(Flag(session_id=viva.id, type="slow_start", reason="Slow", severity="review"))
    db_session.add(SurveyResponse(session_id=viva.id, answers={"q1": 5}))
    db_session.commit()

    sign_in(client, student)
    by_id = client.get(f"/api/v1/vivas/{viva.id}")
    assert by_id.status_code == 200, by_id.text
    body = by_id.json()
    assert body["id"] == str(viva.id)
    assert body["state"] == "submitted"
    assert body["mode"] == "voice"
    assert body["attempt"] == 1
    assert body["reviewers"] == {"lecturers": ["Dr Ha", "Dr Minh"], "tutors": True}
    assert body["vertex_ai"] is False
    assert body["consent"]["version"] == CONSENT_VERSION
    assert body["consent"]["given_at"] is not None
    assert body["mic_check"] == {
        "tries_left": 1,
        "confirmed": True,
        "last_transcript": "I am ready.",
    }
    assert body["mic_check_sentence"] == "I am ready to start my viva for Team Project."
    assert body["submitted"]["questions"] == 1
    assert body["submitted"]["follow_ups"] == 1
    assert body["survey_sent"] is True
    assert body["timings"]["questions"] == 8
    assert "scores" not in body
    assert "flags" not in body

    current = client.get(f"/api/v1/vivas/current?assignment={assignment.id}")
    assert current.status_code == 200, current.text
    assert current.json() == body

    # Missing viva or missing current viva returns 404; another student gets 404.
    assert client.get(f"/api/v1/vivas/{uuid.uuid4()}").status_code == 404
    assert client.get(f"/api/v1/vivas/current?assignment={uuid.uuid4()}").status_code == 404

    sign_in(client, other_student)
    assert client.get(f"/api/v1/vivas/{viva.id}").status_code == 404
    assert client.get(f"/api/v1/vivas/current?assignment={assignment.id}").status_code == 404

    sign_in(client, owner)
    assert client.get("/api/v1/me/vivas").status_code == 404
    assert client.get(f"/api/v1/vivas/{viva.id}").status_code == 404
