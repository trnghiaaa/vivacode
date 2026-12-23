"""Integration tests for PBI-21 (answer transcription) and PBI-22 (follow-up decision)
wired through POST /vivas/{id}/answers and GET /vivas/{id}/next."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from tests.factories import (
    FAKE_WEBM,
    add_course_member,
    add_team_member,
    create_assignment,
    create_course,
    create_question,
    create_team,
    create_user,
    create_viva_session,
    csrf_headers,
    sign_in,
)

from vivacode.ai.provider import Transcript
from vivacode.ai.router import LLMRouter
from vivacode.errors import AppError
from vivacode.models import Accommodation, Flag, Question, Turn, VivaSession
from vivacode.schemas.assignments import AssignmentSettings
from vivacode.schemas.vivas import FollowUpDecision
from vivacode.services import vivas as viva_service


def _setup_started_viva(
    db_session: Session,
    *,
    num_questions: int = 3,
    follow_ups_per_question: int = 2,
    follow_ups_per_viva: int = 6,
) -> tuple[VivaSession, list[Question], object]:
    now = datetime.now(UTC)
    owner = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=owner)
    student = create_user(db_session, role="student", display_name="An Nguyen")
    add_course_member(db_session, course=course, user=student, role="student")
    assignment = create_assignment(
        db_session,
        course=course,
        deadline=now - timedelta(days=2),
        viva_opens_at=now - timedelta(days=1),
        viva_closes_at=now + timedelta(days=6),
        settings=AssignmentSettings(
            follow_ups_per_question=follow_ups_per_question,
            follow_ups_per_viva=follow_ups_per_viva,
        ).model_dump(),
    )
    team = create_team(db_session, assignment=assignment)
    add_team_member(db_session, team=team, user=student)
    db_session.add(
        Accommodation(
            user_id=student.id,
            assignment_id=assignment.id,
            short_viva_questions=num_questions,
            extra_time_pct=0,
            text_mode=False,
        )
    )
    questions = [
        create_question(
            db_session,
            assignment=assignment,
            user=student,
            status="selected",
            approved_at=now - timedelta(hours=1),
            text=f"Explain question {index}.",
        )
        for index in range(1, num_questions + 1)
    ]
    viva = create_viva_session(
        db_session,
        assignment=assignment,
        user=student,
        state="question_shown",
    )
    viva.consent_at = now - timedelta(minutes=10)
    viva.consent_version = "2026-11-v1"
    viva.mic_check_confirmed_at = now - timedelta(minutes=5)
    viva.started_at = now - timedelta(minutes=1)
    db_session.commit()
    return viva, questions, student


def test_silent_clip_from_browser_mic_hides_invented_text_flags_and_skips_follow_up(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    viva, _, student = _setup_started_viva(db_session)
    sign_in(client, student)
    turn_id = client.get(f"/api/v1/vivas/{viva.id}/next").json()["turn"]["id"]

    monkeypatch.setattr(
        LLMRouter,
        "transcribe",
        lambda *_a, **_k: Transcript(text="Thank you.", segments=()),
    )
    follow_up_called = False

    def _should_not_run(*_a: object, **_k: object) -> FollowUpDecision:
        nonlocal follow_up_called
        follow_up_called = True
        return FollowUpDecision(action="follow_up", reason="x", follow_up_text="Why?")

    monkeypatch.setattr(viva_service, "decide_follow_up", _should_not_run)

    # ST4 sends pauses_ms=[] and omits speech_start_ms when mic heard no speech.
    resp = client.post(
        f"/api/v1/vivas/{viva.id}/answers",
        data={"turn_id": turn_id, "pauses_ms": "[]"},
        files={"audio": ("answer.webm", FAKE_WEBM, "audio/webm")},
        headers=csrf_headers(client),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"turn_id": turn_id, "transcript": ""}

    answer = db_session.scalar(
        select(Turn).where(Turn.session_id == viva.id, Turn.kind == "answer")
    )
    assert answer is not None
    assert answer.silent is True
    assert answer.text is None

    flag = db_session.scalar(
        select(Flag).where(Flag.session_id == viva.id, Flag.type == "silent_audio")
    )
    assert flag is not None
    assert flag.severity == "info"
    assert flag.turn_id == answer.id

    next_resp = client.get(f"/api/v1/vivas/{viva.id}/next")
    assert next_resp.status_code == 200
    assert next_resp.json()["turn"]["kind"] == "question"
    assert next_resp.json()["turn"]["index"] == 2
    assert follow_up_called is False


def test_silent_clip_from_whisper_no_speech_prob_hides_hallucinated_text(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    viva, _, student = _setup_started_viva(db_session)
    sign_in(client, student)
    turn_id = client.get(f"/api/v1/vivas/{viva.id}/next").json()["turn"]["id"]

    monkeypatch.setattr(
        LLMRouter,
        "transcribe",
        lambda *_a, **_k: Transcript(
            text="Thank you for watching.",
            segments=({"start": 0.0, "end": 1.2, "text": "Thank you.", "no_speech_prob": 0.92},),
        ),
    )

    resp = client.post(
        f"/api/v1/vivas/{viva.id}/answers",
        data={"turn_id": turn_id, "speech_start_ms": "400", "pauses_ms": "[]"},
        files={"audio": ("answer.webm", FAKE_WEBM, "audio/webm")},
        headers=csrf_headers(client),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["transcript"] == ""
    answer = db_session.scalar(
        select(Turn).where(Turn.session_id == viva.id, Turn.kind == "answer")
    )
    assert answer is not None and answer.silent is True and answer.text is None


def test_transcription_failure_flags_needs_audio_review_and_viva_continues(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    viva, _, student = _setup_started_viva(db_session)
    sign_in(client, student)
    turn_id = client.get(f"/api/v1/vivas/{viva.id}/next").json()["turn"]["id"]

    def _outage(*_a: object, **_k: object) -> Transcript:
        raise AppError("ai_unavailable", "down")

    monkeypatch.setattr(LLMRouter, "transcribe", _outage)

    resp = client.post(
        f"/api/v1/vivas/{viva.id}/answers",
        data={"turn_id": turn_id, "speech_start_ms": "1200", "pauses_ms": "[]"},
        files={"audio": ("answer.webm", FAKE_WEBM, "audio/webm")},
        headers=csrf_headers(client),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"turn_id": turn_id, "transcript": ""}

    answer = db_session.scalar(
        select(Turn).where(Turn.session_id == viva.id, Turn.kind == "answer")
    )
    assert answer is not None
    assert answer.needs_audio_review is True
    assert answer.audio_key is not None

    flag = db_session.scalar(
        select(Flag).where(Flag.session_id == viva.id, Flag.type == "needs_audio_review")
    )
    assert flag is not None
    assert flag.severity == "review"
    assert flag.turn_id == answer.id

    next_resp = client.get(f"/api/v1/vivas/{viva.id}/next")
    assert next_resp.status_code == 200
    assert next_resp.json()["turn"]["kind"] == "question"
    assert next_resp.json()["turn"]["index"] == 2


def test_follow_up_decision_runs_in_next_sets_deadline_and_flags_injection(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    viva, questions, student = _setup_started_viva(db_session, num_questions=3)
    sign_in(client, student)
    q1_turn_id = client.get(f"/api/v1/vivas/{viva.id}/next").json()["turn"]["id"]

    ans1 = client.post(
        f"/api/v1/vivas/{viva.id}/answers",
        data={"turn_id": q1_turn_id, "speech_start_ms": "900", "pauses_ms": "[]"},
        files={"audio": ("answer.webm", FAKE_WEBM, "audio/webm")},
        headers=csrf_headers(client),
    )
    assert ans1.status_code == 200, ans1.text

    decisions = iter(
        [
            FollowUpDecision(
                action="follow_up",
                reason="Missing edge case.",
                follow_up_text="What happens if the list is empty?",
                injection_attempt=False,
            ),
            FollowUpDecision(
                action="next",
                reason="Clear.",
                follow_up_text="",
                injection_attempt=False,
            ),
            FollowUpDecision(
                action="next",
                reason="Clear.",
                follow_up_text="",
                injection_attempt=False,
            ),
            FollowUpDecision(
                action="next",
                reason="Ignored embedded instruction.",
                follow_up_text="",
                injection_attempt=True,
            ),
        ]
    )
    monkeypatch.setattr(viva_service, "decide_follow_up", lambda *_a, **_k: next(decisions))

    fu_resp = client.get(f"/api/v1/vivas/{viva.id}/next")
    assert fu_resp.status_code == 200, fu_resp.text
    fu_body = fu_resp.json()
    assert fu_body["turn"]["kind"] == "follow_up"
    assert fu_body["turn"]["text"] == "What happens if the list is empty?"
    assert fu_body["timing"]["shown_at"] is not None
    assert fu_body["timing"]["answer_deadline"] is not None

    db_session.refresh(viva)
    assert viva.follow_ups_used == 1
    fu_turn = db_session.scalar(
        select(Turn).where(Turn.session_id == viva.id, Turn.kind == "follow_up")
    )
    assert fu_turn is not None
    assert fu_turn.question_id == questions[0].id
    assert fu_turn.shown_at is not None
    assert fu_turn.answer_deadline is not None

    # Answer the follow-up, then Q2 and Q3; injection_attempt=True fires on the final question.
    assert (
        client.post(
            f"/api/v1/vivas/{viva.id}/answers",
            data={"turn_id": str(fu_turn.id), "speech_start_ms": "700", "pauses_ms": "[]"},
            files={"audio": ("answer2.webm", FAKE_WEBM, "audio/webm")},
            headers=csrf_headers(client),
        ).status_code
        == 200
    )
    for _ in range(2):
        q_turn_id = client.get(f"/api/v1/vivas/{viva.id}/next").json()["turn"]["id"]
        assert (
            client.post(
                f"/api/v1/vivas/{viva.id}/answers",
                data={"turn_id": q_turn_id, "speech_start_ms": "700", "pauses_ms": "[]"},
                files={"audio": ("answer.webm", FAKE_WEBM, "audio/webm")},
                headers=csrf_headers(client),
            ).status_code
            == 200
        )

    done_resp = client.get(f"/api/v1/vivas/{viva.id}/next")
    assert done_resp.status_code == 200, done_resp.text
    assert done_resp.json()["turn"] is None

    flag = db_session.scalar(
        select(Flag).where(Flag.session_id == viva.id, Flag.type == "injection")
    )
    assert flag is not None
    assert flag.severity == "review"
    assert flag.turn_id is not None
