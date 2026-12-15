"""Stage 5 turn loop (PBI-20): GET /vivas/{id}/next and POST /vivas/{id}/answers."""

import uuid
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from tests.factories import (
    FAKE_WEBM,
    TEST_AUDIO_DIR,
    add_course_member,
    create_assignment,
    create_course,
    create_question,
    create_turn,
    create_user,
    create_viva_session,
    csrf_headers,
    sign_in,
)

from vivacode.models import Accommodation, Assignment, Question, Turn, User, VivaSession
from vivacode.services import vivas as viva_service
from vivacode.services.audio import MAX_AUDIO_BYTES
from vivacode.storage import LocalAudioStorage
from vivacode.viva.consent import CONSENT_VERSION


def _setup_started_viva(
    db_session: Session,
    *,
    num_questions: int = 8,
    short_viva: int | None = None,
    extra_time_pct: int = 0,
) -> tuple[User, User, Assignment, VivaSession, list[Question]]:
    now = datetime.now(UTC)
    lecturer = create_user(db_session, role="lecturer")
    student = create_user(db_session, role="student")
    course = create_course(db_session, owner=lecturer)
    add_course_member(db_session, course=course, user=lecturer, role="lecturer")
    add_course_member(db_session, course=course, user=student, role="student")
    assignment = create_assignment(
        db_session,
        course=course,
        deadline=now - timedelta(days=2),
        viva_opens_at=now - timedelta(days=1),
        viva_closes_at=now + timedelta(days=5),
    )
    if short_viva is not None or extra_time_pct:
        db_session.add(
            Accommodation(
                user_id=student.id,
                assignment_id=assignment.id,
                short_viva_questions=short_viva,
                extra_time_pct=extra_time_pct,
            )
        )
    mix_types = ("explain", "explain", "why", "why", "why", "what_if", "what_if", "trace")
    questions: list[Question] = []
    for idx in range(num_questions):
        q = create_question(
            db_session,
            assignment=assignment,
            user=student,
            type=mix_types[idx % len(mix_types)],
            text=f"Question {idx + 1}: why does process_order handle step {idx + 1}?",
            file_path=f"src/file_{idx + 1}.py",
            start_line=10 + idx,
            end_line=15 + idx,
            snippet=f"def step_{idx + 1}():\n    return {idx + 1}",
            status="selected",
            approved_at=now - timedelta(hours=1),
            passed=True,
        )
        questions.append(q)

    viva = create_viva_session(
        db_session,
        assignment=assignment,
        user=student,
        state="question_shown",
        started_at=now - timedelta(minutes=1),
    )
    viva.consent_at = now - timedelta(minutes=3)
    viva.consent_version = CONSENT_VERSION
    viva.mic_check_tries = 1
    viva.mic_check_confirmed_at = now - timedelta(minutes=2)
    db_session.commit()
    return lecturer, student, assignment, viva, questions


def test_next_serves_approved_questions_locks_seen_and_handles_reload(
    client: TestClient, db_session: Session
) -> None:
    lecturer, student, assignment, viva, questions = _setup_started_viva(
        db_session, num_questions=4, short_viva=4, extra_time_pct=50
    )

    sign_in(client, student)
    first = client.get(f"/api/v1/vivas/{viva.id}/next")
    assert first.status_code == 200, first.text
    body1 = first.json()
    assert body1["session_id"] == str(viva.id)
    assert body1["state"] == "question_shown"
    assert body1["turn"]["index"] == 1
    assert body1["turn"]["total"] == 4
    assert body1["turn"]["kind"] == "question"
    assert body1["turn"]["code"]["file_path"] == "src/file_1.py"
    assert body1["timing"]["thinking_seconds"] == 15
    assert body1["timing"]["answer_seconds"] == 135
    assert body1["timing"]["seconds_left"] > 0

    # Question.first_shown_at is set in the same transaction; L9 now locks edits (fix-later.md).
    db_session.refresh(questions[0])
    assert questions[0].first_shown_at is not None
    assert questions[1].first_shown_at is None

    sign_in(client, lecturer)
    pool_resp = client.get(f"/api/v1/students/{student.id}/questions?assignment={assignment.id}")
    assert pool_resp.status_code == 200
    locked_by_id = {q["id"]: q["locked"] for q in pool_resp.json()["questions"]}
    assert locked_by_id[str(questions[0].id)] is True
    assert locked_by_id[str(questions[1].id)] is False
    edit_locked = client.patch(
        f"/api/v1/questions/{questions[0].id}",
        json={"text": "Updated question text that should be locked."},
        headers=csrf_headers(client),
    )
    assert edit_locked.status_code == 409

    # Reload returns the exact same turn with unchanged shown_at and answer_deadline.
    sign_in(client, student)
    reloaded = client.get(f"/api/v1/vivas/{viva.id}/next")
    assert reloaded.status_code == 200
    body2 = reloaded.json()
    assert body2["turn"]["id"] == body1["turn"]["id"]
    assert body2["timing"]["shown_at"] == body1["timing"]["shown_at"]
    assert body2["timing"]["answer_deadline"] == body1["timing"]["answer_deadline"]
    assert body2["timing"]["seconds_left"] <= body1["timing"]["seconds_left"]


def test_next_closes_expired_turn_as_no_answer_and_returns_done(
    client: TestClient, db_session: Session
) -> None:
    _, student, _, viva, questions = _setup_started_viva(db_session, num_questions=3, short_viva=3)
    past = datetime.now(UTC) - timedelta(minutes=5)
    expired_turn = create_turn(
        db_session,
        viva_session=viva,
        seq=1,
        kind="question",
        text=questions[0].text,
    )
    expired_turn.question_id = questions[0].id
    expired_turn.shown_at = past - timedelta(minutes=3)
    expired_turn.answer_deadline = past
    db_session.commit()

    sign_in(client, student)
    resp = client.get(f"/api/v1/vivas/{viva.id}/next")
    assert resp.status_code == 200, resp.text
    assert resp.json()["turn"]["index"] == 2
    assert resp.json()["turn"]["text"] == questions[1].text

    closed_answer = db_session.scalar(
        select(Turn).where(
            Turn.session_id == viva.id,
            Turn.reply_to_turn_id == expired_turn.id,
            Turn.kind == "answer",
        )
    )
    assert closed_answer is not None
    assert closed_answer.no_answer is True

    # Answer the 2nd and 3rd questions; then /next returns turn=None.
    second_turn_id = uuid.UUID(resp.json()["turn"]["id"])
    ans2 = client.post(
        f"/api/v1/vivas/{viva.id}/answers",
        data={"turn_id": str(second_turn_id), "speech_start_ms": "1200"},
        files={"audio": ("answer.webm", FAKE_WEBM, "audio/webm")},
        headers=csrf_headers(client),
    )
    assert ans2.status_code == 200, ans2.text

    third = client.get(f"/api/v1/vivas/{viva.id}/next")
    assert third.status_code == 200, third.text
    assert third.json()["turn"]["index"] == 3
    ans3 = client.post(
        f"/api/v1/vivas/{viva.id}/answers",
        data={"turn_id": third.json()["turn"]["id"], "speech_start_ms": "900"},
        files={"audio": ("answer.webm", FAKE_WEBM, "audio/webm")},
        headers=csrf_headers(client),
    )
    assert ans3.status_code == 200, ans3.text

    done = client.get(f"/api/v1/vivas/{viva.id}/next")
    assert done.status_code == 200
    assert done.json()["turn"] is None
    assert done.json()["state"] == "deciding"


def test_submit_answer_stores_audio_is_idempotent_and_enforces_deadline(
    client: TestClient, db_session: Session
) -> None:
    _, student, _, viva, questions = _setup_started_viva(db_session, num_questions=3, short_viva=3)
    other = create_user(db_session, role="student")

    sign_in(client, student)
    first_turn = client.get(f"/api/v1/vivas/{viva.id}/next").json()["turn"]

    # Invalid content type -> 422; >5MB -> 413.
    bad_type = client.post(
        f"/api/v1/vivas/{viva.id}/answers",
        data={"turn_id": first_turn["id"]},
        files={"audio": ("note.txt", b"hello", "text/plain")},
        headers=csrf_headers(client),
    )
    assert bad_type.status_code == 422

    too_big = client.post(
        f"/api/v1/vivas/{viva.id}/answers",
        data={"turn_id": first_turn["id"]},
        files={"audio": ("huge.webm", b"0" * (MAX_AUDIO_BYTES + 1), "audio/webm")},
        headers=csrf_headers(client),
    )
    assert too_big.status_code == 413

    # First upload saves audio, transcribes, stores timing metadata, and moves to deciding.
    ok = client.post(
        f"/api/v1/vivas/{viva.id}/answers",
        data={
            "turn_id": first_turn["id"],
            "speech_start_ms": "2100",
            "pauses_ms": "[2400, 9100]",
            "clicked_line": "12",
            "click_ms": "3500",
        },
        files={"audio": ("answer.webm", FAKE_WEBM, "audio/webm")},
        headers=csrf_headers(client),
    )
    assert ok.status_code == 200, ok.text
    assert ok.json() == {"turn_id": first_turn["id"], "transcript": "Fake transcript."}

    ans_row = db_session.scalar(
        select(Turn).where(
            Turn.session_id == viva.id,
            Turn.reply_to_turn_id == uuid.UUID(first_turn["id"]),
        )
    )
    assert ans_row is not None
    assert ans_row.audio_key is not None
    assert LocalAudioStorage(TEST_AUDIO_DIR).playback(ans_row.audio_key) is not None
    assert ans_row.speech_start_ms == 2100
    assert ans_row.pauses_ms == [2400, 9100]
    assert ans_row.longest_pause_ms == 9100
    assert ans_row.clicked_line == 12
    assert ans_row.click_ms == 3500
    db_session.refresh(viva)
    assert viva.state == "deciding"

    # Uploading the same turn_id again returns the first result without creating a second turn.
    duplicate = client.post(
        f"/api/v1/vivas/{viva.id}/answers",
        data={"turn_id": first_turn["id"]},
        files={"audio": ("answer.webm", b"different bytes", "audio/webm")},
        headers=csrf_headers(client),
    )
    assert duplicate.status_code == 200
    assert duplicate.json() == ok.json()

    # Second turn: past deadline rejects normal upload (409) and saved_before_reload without a
    # pre-deadline recorded_at (409), but accepts saved_before_reload recorded before deadline.
    second_turn = client.get(f"/api/v1/vivas/{viva.id}/next").json()["turn"]
    prompt2 = db_session.get(Turn, uuid.UUID(second_turn["id"]))
    assert prompt2 is not None
    past_shown = datetime.now(UTC) - timedelta(minutes=3)
    past_deadline = datetime.now(UTC) - timedelta(minutes=1)
    prompt2.shown_at = past_shown
    prompt2.answer_deadline = past_deadline
    db_session.commit()

    late = client.post(
        f"/api/v1/vivas/{viva.id}/answers",
        data={"turn_id": second_turn["id"]},
        files={"audio": ("answer.webm", FAKE_WEBM, "audio/webm")},
        headers=csrf_headers(client),
    )
    assert late.status_code == 409

    late_without_recorded_at = client.post(
        f"/api/v1/vivas/{viva.id}/answers",
        data={"turn_id": second_turn["id"], "saved_before_reload": "true"},
        files={"audio": ("answer.webm", FAKE_WEBM, "audio/webm")},
        headers=csrf_headers(client),
    )
    assert late_without_recorded_at.status_code == 409

    late_recorded_after_deadline = client.post(
        f"/api/v1/vivas/{viva.id}/answers",
        data={
            "turn_id": second_turn["id"],
            "saved_before_reload": "true",
            "recorded_at": (past_deadline + timedelta(seconds=10)).isoformat(),
        },
        files={"audio": ("answer.webm", FAKE_WEBM, "audio/webm")},
        headers=csrf_headers(client),
    )
    assert late_recorded_after_deadline.status_code == 409

    valid_recorded_at = past_deadline - timedelta(seconds=20)
    saved_reload = client.post(
        f"/api/v1/vivas/{viva.id}/answers",
        data={
            "turn_id": second_turn["id"],
            "saved_before_reload": "true",
            "recorded_at": valid_recorded_at.isoformat(),
        },
        files={"audio": ("answer.webm", FAKE_WEBM, "audio/webm")},
        headers=csrf_headers(client),
    )
    assert saved_reload.status_code == 200, saved_reload.text
    ans2_row = db_session.scalar(
        select(Turn).where(
            Turn.session_id == viva.id,
            Turn.reply_to_turn_id == uuid.UUID(second_turn["id"]),
        )
    )
    assert ans2_row is not None
    assert ans2_row.started_at == valid_recorded_at

    # Another student gets 404 on both /next and /answers.
    sign_in(client, other)
    assert client.get(f"/api/v1/vivas/{viva.id}/next").status_code == 404
    assert (
        client.post(
            f"/api/v1/vivas/{viva.id}/answers",
            data={"turn_id": second_turn["id"]},
            files={"audio": ("answer.webm", FAKE_WEBM, "audio/webm")},
            headers=csrf_headers(client),
        ).status_code
        == 404
    )


def test_next_supports_pluggable_follow_up_decider_hook(db_session: Session) -> None:
    _, student, _, viva, _ = _setup_started_viva(db_session, num_questions=3, short_viva=3)
    first = viva_service.get_next_turn(db_session, student, viva.id)
    assert first.turn is not None
    prompt = db_session.get(Turn, first.turn.id)
    assert prompt is not None
    ans = Turn(
        session_id=viva.id,
        question_id=prompt.question_id,
        reply_to_turn_id=prompt.id,
        seq=2,
        kind="answer",
        text="Short answer.",
    )
    viva.state = "deciding"
    db_session.add(ans)
    db_session.commit()

    follow_up = viva_service.get_next_turn(
        db_session,
        student,
        viva.id,
        follow_up_decider=lambda **_kwargs: "Can you explain why you chose that loop?",
    )
    assert follow_up.turn is not None
    assert follow_up.turn.kind == "follow_up"
    assert follow_up.turn.text == "Can you explain why you chose that loop?"
    db_session.refresh(viva)
    assert viva.follow_ups_used == 1


def test_next_refuses_unapproved_questions_with_conflict(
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
    viva = create_viva_session(
        db_session,
        assignment=assignment,
        user=student,
        state="question_shown",
        started_at=now - timedelta(minutes=1),
    )
    sign_in(client, student)
    resp = client.get(f"/api/v1/vivas/{viva.id}/next")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "conflict"
