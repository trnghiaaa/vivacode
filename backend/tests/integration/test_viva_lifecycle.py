"""Stage 4 viva routes (PBI-20): POST /vivas/{id}/events, /finish, and /survey."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from tests.factories import (
    add_course_member,
    attach_viva,
    create_assignment,
    create_course,
    create_question,
    create_turn,
    create_user,
    create_viva_session,
    csrf_headers,
    sign_in,
    viva_headers,
)

from vivacode.email import Mailer, MemoryBackend
from vivacode.models import Accommodation, EmailLog, IntegrityEvent, Job, SurveyResponse, Turn


@pytest.fixture()
def outbox(client: TestClient) -> MemoryBackend:
    backend = MemoryBackend()
    cast(FastAPI, client.app).state.mailer = Mailer(
        backend=backend, frontend_url="http://localhost:3000"
    )
    return backend


def test_record_events_persists_browser_events_and_validates_turns(
    client: TestClient, db_session: Session
) -> None:
    now = datetime.now(UTC)
    course = create_course(db_session)
    student = create_user(db_session, role="student")
    other = create_user(db_session, role="student")
    add_course_member(db_session, course=course, user=student, role="student")
    add_course_member(db_session, course=course, user=other, role="student")
    assignment = create_assignment(
        db_session,
        course=course,
        deadline=now - timedelta(days=2),
        viva_opens_at=now - timedelta(days=1),
        viva_closes_at=now + timedelta(days=5),
    )
    viva = create_viva_session(
        db_session,
        assignment=assignment,
        user=student,
        state="question_shown",
        started_at=now - timedelta(minutes=2),
    )
    turn = create_turn(db_session, viva_session=viva, seq=1)

    other_viva = create_viva_session(
        db_session, assignment=assignment, user=other, state="question_shown"
    )
    foreign_turn = create_turn(db_session, viva_session=other_viva, seq=1)

    sign_in(client, student)
    tab = attach_viva(client, viva.id)
    resp = client.post(
        f"/api/v1/vivas/{viva.id}/events",
        json={
            "events": [
                {
                    "type": "tab_hidden",
                    "at": now.isoformat(),
                    "turn_id": str(turn.id),
                },
                {
                    "type": "tab_visible",
                    "at": (now + timedelta(seconds=6)).isoformat(),
                    "turn_id": str(turn.id),
                    "detail": {"seconds_away": 6},
                },
            ]
        },
        headers=viva_headers(client, tab),
    )
    assert resp.status_code == 204, resp.text
    rows = db_session.scalars(
        select(IntegrityEvent)
        .where(IntegrityEvent.session_id == viva.id)
        .order_by(IntegrityEvent.at.asc())
    ).all()
    assert len(rows) == 2
    assert [row.type for row in rows] == ["tab_hidden", "tab_visible"]
    assert all(row.source == "browser" for row in rows)
    assert rows[1].detail == {"seconds_away": 6}

    # Foreign turn_id is rejected with 422 validation_error.
    bad_turn = client.post(
        f"/api/v1/vivas/{viva.id}/events",
        json={"events": [{"type": "blur", "at": now.isoformat(), "turn_id": str(foreign_turn.id)}]},
        headers=viva_headers(client, tab),
    )
    assert bad_turn.status_code == 422
    assert bad_turn.json()["error"]["code"] == "validation_error"

    # Unknown event type is rejected with 422.
    bad_type = client.post(
        f"/api/v1/vivas/{viva.id}/events",
        json={"events": [{"type": "tab_shown", "at": now.isoformat()}]},
        headers=viva_headers(client, tab),
    )
    assert bad_type.status_code == 422

    # Another student gets 404.
    sign_in(client, other)
    assert (
        client.post(
            f"/api/v1/vivas/{viva.id}/events",
            json={"events": [{"type": "blur", "at": now.isoformat()}]},
            headers=csrf_headers(client),
        ).status_code
        == 404
    )

    # Unstarted viva gets 409.
    unstarted = create_viva_session(
        db_session, assignment=assignment, user=other, attempt=2, state="ready"
    )
    assert (
        client.post(
            f"/api/v1/vivas/{unstarted.id}/events",
            json={"events": [{"type": "blur", "at": now.isoformat()}]},
            headers=csrf_headers(client),
        ).status_code
        == 409
    )


def test_finish_viva_queues_scoring_and_emails_opted_in_lecturers(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    now = datetime.now(UTC)
    owner = create_user(db_session, role="lecturer", display_name="Dr Ha")
    co_owner_opted_out = create_user(db_session, role="lecturer", display_name="Dr Minh")
    co_owner_opted_out.notification_prefs = {"viva_submitted": False}
    tutor = create_user(db_session, role="tutor", display_name="Tutor Lan")
    student = create_user(db_session, role="student", display_name="An Nguyen")
    db_session.commit()

    course = create_course(db_session, owner=owner, name="Project")
    add_course_member(db_session, course=course, user=owner, role="lecturer")
    add_course_member(db_session, course=course, user=co_owner_opted_out, role="lecturer")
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
    db_session.add(
        Accommodation(
            user_id=student.id,
            assignment_id=assignment.id,
            short_viva_questions=3,
        )
    )
    mix_types = ("explain", "why", "what_if")
    questions = [
        create_question(
            db_session,
            assignment=assignment,
            user=student,
            type=mix_types[idx],
            text=f"Question {idx + 1}: explain module {idx + 1}.",
            status="selected",
            approved_at=now - timedelta(hours=1),
            passed=True,
        )
        for idx in range(3)
    ]
    viva = create_viva_session(
        db_session,
        assignment=assignment,
        user=student,
        state="question_shown",
        started_at=now - timedelta(minutes=10),
    )
    p1 = create_turn(db_session, viva_session=viva, seq=1, kind="question", text=questions[0].text)
    p1.question_id = questions[0].id
    db_session.commit()

    sign_in(client, student)
    tab = attach_viva(client, viva.id)
    # Early /finish from question_shown is refused.
    early_shown = client.post(f"/api/v1/vivas/{viva.id}/finish", headers=viva_headers(client, tab))
    assert early_shown.status_code == 409

    # Early /finish from deciding with unasked questions is also refused.
    db_session.add(
        Turn(
            session_id=viva.id,
            question_id=questions[0].id,
            reply_to_turn_id=p1.id,
            seq=2,
            kind="answer",
            text="Answer 1",
        )
    )
    viva.state = "deciding"
    db_session.commit()
    early_deciding = client.post(
        f"/api/v1/vivas/{viva.id}/finish", headers=viva_headers(client, tab)
    )
    assert early_deciding.status_code == 409

    # Ask and answer the remaining approved questions before finishing.
    seq = 3
    for q in questions[1:]:
        prompt = create_turn(db_session, viva_session=viva, seq=seq, kind="question", text=q.text)
        prompt.question_id = q.id
        db_session.flush()
        db_session.add(
            Turn(
                session_id=viva.id,
                question_id=q.id,
                reply_to_turn_id=prompt.id,
                seq=seq + 1,
                kind="answer",
                text="Answer",
            )
        )
        seq += 2
    db_session.commit()

    resp = client.post(f"/api/v1/vivas/{viva.id}/finish", headers=viva_headers(client, tab))
    assert resp.status_code == 204, resp.text

    db_session.refresh(viva)
    assert viva.state == "scoring"
    assert viva.finished_at is not None

    job = db_session.scalar(select(Job).where(Job.type == "score", Job.target_id == viva.id))
    assert job is not None
    assert job.status == "queued"
    assert job.course_id == course.id

    assert [msg.to for msg in outbox.outbox] == [owner.email]
    assert f"/vivas/{viva.id}/review" in outbox.outbox[0].text
    email_logs = db_session.scalars(
        select(EmailLog).where(
            EmailLog.related_id == viva.id, EmailLog.template == "viva_submitted"
        )
    ).all()
    assert len(email_logs) == 1
    assert email_logs[0].to_email == owner.email

    # Repeating /finish returns 409 conflict.
    again = client.post(f"/api/v1/vivas/{viva.id}/finish", headers=viva_headers(client, tab))
    assert again.status_code == 409


def test_submit_survey_requires_finished_viva_and_allows_once(
    client: TestClient, db_session: Session
) -> None:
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
    running = create_viva_session(
        db_session,
        assignment=assignment,
        user=student,
        attempt=1,
        state="question_shown",
        started_at=now - timedelta(minutes=2),
    )
    finished = create_viva_session(
        db_session,
        assignment=assignment,
        user=student,
        attempt=2,
        state="submitted",
        started_at=now - timedelta(minutes=10),
    )

    sign_in(client, student)
    # Before finish -> 409.
    early = client.post(
        f"/api/v1/vivas/{running.id}/survey",
        json={"answers": {"q1": 4}, "comment": "Too early"},
        headers=csrf_headers(client),
    )
    assert early.status_code == 409

    # Empty survey -> 422.
    empty = client.post(
        f"/api/v1/vivas/{finished.id}/survey",
        json={"answers": {}, "comment": "   "},
        headers=csrf_headers(client),
    )
    assert empty.status_code == 422

    # Valid survey -> 204 and saved.
    ok = client.post(
        f"/api/v1/vivas/{finished.id}/survey",
        json={"answers": {"q1": 5, "q3": 4}, "comment": " Clear questions. "},
        headers=csrf_headers(client),
    )
    assert ok.status_code == 204, ok.text
    row = db_session.scalar(select(SurveyResponse).where(SurveyResponse.session_id == finished.id))
    assert row is not None
    assert row.answers == {"q1": 5, "q3": 4}
    assert row.comment == "Clear questions."

    # Duplicate -> 409 conflict.
    dup = client.post(
        f"/api/v1/vivas/{finished.id}/survey",
        json={"answers": {"q2": 3}},
        headers=csrf_headers(client),
    )
    assert dup.status_code == 409
    assert (
        client.post(
            f"/api/v1/vivas/{uuid.uuid4()}/survey",
            json={"answers": {"q1": 5}},
            headers=csrf_headers(client),
        ).status_code
        == 404
    )
