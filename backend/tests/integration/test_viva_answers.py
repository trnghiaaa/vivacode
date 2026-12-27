"""Integration tests for PBI-21 (answer transcription) and PBI-22 (follow-up decision)
wired through POST /vivas/{id}/answers and GET /vivas/{id}/next."""

import time
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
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
    create_user,
    create_viva_session,
    sign_in,
    viva_headers,
    webm_recording,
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
    tab = attach_viva(client, viva.id)
    turn_id = client.get(
        f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, tab, write=False)
    ).json()["turn"]["id"]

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
        headers=viva_headers(client, tab),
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

    next_resp = client.get(
        f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, tab, write=False)
    )
    assert next_resp.status_code == 200
    assert next_resp.json()["turn"]["kind"] == "question"
    assert next_resp.json()["turn"]["index"] == 2
    assert follow_up_called is False


def test_silent_clip_from_whisper_no_speech_prob_hides_hallucinated_text(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    viva, _, student = _setup_started_viva(db_session)
    sign_in(client, student)
    tab = attach_viva(client, viva.id)
    turn_id = client.get(
        f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, tab, write=False)
    ).json()["turn"]["id"]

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
        headers=viva_headers(client, tab),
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
    tab = attach_viva(client, viva.id)
    turn_id = client.get(
        f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, tab, write=False)
    ).json()["turn"]["id"]

    def _outage(*_a: object, **_k: object) -> Transcript:
        raise AppError("ai_unavailable", "down")

    monkeypatch.setattr(LLMRouter, "transcribe", _outage)

    resp = client.post(
        f"/api/v1/vivas/{viva.id}/answers",
        data={"turn_id": turn_id, "speech_start_ms": "1200", "pauses_ms": "[]"},
        files={"audio": ("answer.webm", FAKE_WEBM, "audio/webm")},
        headers=viva_headers(client, tab),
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

    next_resp = client.get(
        f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, tab, write=False)
    )
    assert next_resp.status_code == 200
    assert next_resp.json()["turn"]["kind"] == "question"
    assert next_resp.json()["turn"]["index"] == 2


def test_follow_up_decision_runs_in_next_sets_deadline_and_flags_injection(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    viva, questions, student = _setup_started_viva(db_session, num_questions=3)
    sign_in(client, student)
    tab = attach_viva(client, viva.id)
    q1_turn_id = client.get(
        f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, tab, write=False)
    ).json()["turn"]["id"]

    ans1 = client.post(
        f"/api/v1/vivas/{viva.id}/answers",
        data={"turn_id": q1_turn_id, "speech_start_ms": "900", "pauses_ms": "[]"},
        files={"audio": ("answer.webm", FAKE_WEBM, "audio/webm")},
        headers=viva_headers(client, tab),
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

    fu_resp = client.get(
        f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, tab, write=False)
    )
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
            headers=viva_headers(client, tab),
        ).status_code
        == 200
    )
    for _ in range(2):
        q_turn_id = client.get(
            f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, tab, write=False)
        ).json()["turn"]["id"]
        assert (
            client.post(
                f"/api/v1/vivas/{viva.id}/answers",
                data={"turn_id": q_turn_id, "speech_start_ms": "700", "pauses_ms": "[]"},
                files={"audio": ("answer.webm", FAKE_WEBM, "audio/webm")},
                headers=viva_headers(client, tab),
            ).status_code
            == 200
        )

    done_resp = client.get(
        f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, tab, write=False)
    )
    assert done_resp.status_code == 200, done_resp.text
    assert done_resp.json()["turn"] is None

    flag = db_session.scalar(
        select(Flag).where(Flag.session_id == viva.id, Flag.type == "injection")
    )
    assert flag is not None
    assert flag.severity == "review"
    assert flag.turn_id is not None


def test_quiet_mic_keeps_transcript_when_whisper_reports_speech(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    viva, _, student = _setup_started_viva(db_session)
    sign_in(client, student)
    tab = attach_viva(client, viva.id)
    turn_id = client.get(
        f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, tab, write=False)
    ).json()["turn"]["id"]

    monkeypatch.setattr(
        LLMRouter,
        "transcribe",
        lambda *_a, **_k: Transcript(
            text="I cached the response to avoid extra queries.",
            segments=(
                {
                    "start": 0.1,
                    "end": 2.4,
                    "text": "I cached the response to avoid extra queries.",
                    "no_speech_prob": 0.04,
                },
            ),
        ),
    )

    # Browser mic never crossed threshold so speech_start_ms is omitted, but Whisper heard speech.
    resp = client.post(
        f"/api/v1/vivas/{viva.id}/answers",
        data={"turn_id": turn_id, "pauses_ms": "[]"},
        files={"audio": ("answer.webm", FAKE_WEBM, "audio/webm")},
        headers=viva_headers(client, tab),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "turn_id": turn_id,
        "transcript": "I cached the response to avoid extra queries.",
    }

    answer = db_session.scalar(
        select(Turn).where(Turn.session_id == viva.id, Turn.kind == "answer")
    )
    assert answer is not None
    assert answer.silent is False
    assert answer.text == "I cached the response to avoid extra queries."
    assert (
        db_session.scalar(
            select(Flag).where(Flag.session_id == viva.id, Flag.type == "silent_audio")
        )
        is None
    )


def test_follow_up_ai_outage_keeps_viva_retryable_and_resumes_on_retry(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    viva, _, student = _setup_started_viva(db_session, num_questions=3)
    sign_in(client, student)
    tab = attach_viva(client, viva.id)
    q1_turn_id = client.get(
        f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, tab, write=False)
    ).json()["turn"]["id"]
    assert (
        client.post(
            f"/api/v1/vivas/{viva.id}/answers",
            data={"turn_id": q1_turn_id, "speech_start_ms": "800", "pauses_ms": "[]"},
            files={"audio": ("answer.webm", FAKE_WEBM, "audio/webm")},
            headers=viva_headers(client, tab),
        ).status_code
        == 200
    )

    should_fail = True

    def _flaky_decider(*_a: object, **_k: object) -> FollowUpDecision:
        if should_fail:
            raise AppError("ai_unavailable", "All AI providers failed.")
        return FollowUpDecision(
            action="follow_up",
            reason="Need detail.",
            follow_up_text="You mentioned caching — what happens on a cache miss?",
            injection_attempt=False,
        )

    monkeypatch.setattr(viva_service, "decide_follow_up", _flaky_decider)

    outage_resp = client.get(
        f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, tab, write=False)
    )
    assert outage_resp.status_code == 503, outage_resp.text
    err = outage_resp.json()["error"]
    assert err["code"] == "ai_unavailable"
    assert "paused" in err["message"].lower()
    assert "try again" in err["message"].lower()

    db_session.refresh(viva)
    assert viva.state == "deciding"
    assert viva.interruptions == 0
    assert viva.follow_ups_used == 0
    turns = list(db_session.scalars(select(Turn).where(Turn.session_id == viva.id)).all())
    assert len(turns) == 2  # only Q1 + A1; no new turn or timer started

    # Once the AI recovers, retrying GET /next creates the follow-up cleanly.
    should_fail = False
    retry_resp = client.get(
        f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, tab, write=False)
    )
    assert retry_resp.status_code == 200, retry_resp.text
    body = retry_resp.json()
    assert body["turn"]["kind"] == "follow_up"
    assert body["turn"]["text"] == "You mentioned caching — what happens on a cache miss?"
    assert body["timing"]["seconds_left"] > 0


@pytest.mark.parametrize("action", ["follow_up", "next"])
def test_next_turn_clock_starts_after_a_slow_follow_up_decision(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    """The student sees the turn only when the AI has answered, so its time starts then."""
    viva, _, student = _setup_started_viva(db_session, num_questions=3)
    sign_in(client, student)
    tab = attach_viva(client, viva.id)
    q1_turn_id = client.get(
        f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, tab, write=False)
    ).json()["turn"]["id"]
    answered = client.post(
        f"/api/v1/vivas/{viva.id}/answers",
        data={"turn_id": q1_turn_id, "speech_start_ms": "800", "pauses_ms": "[]"},
        files={"audio": ("answer.webm", FAKE_WEBM, "audio/webm")},
        headers=viva_headers(client, tab),
    )
    assert answered.status_code == 200, answered.text

    decided_at: list[datetime] = []

    def _slow_decider(*_a: object, **_k: object) -> FollowUpDecision:
        time.sleep(0.2)
        decided_at.append(datetime.now(UTC))
        return FollowUpDecision(
            action=action,
            reason="Need detail.",
            follow_up_text="What happens on a cache miss?" if action == "follow_up" else "",
            injection_attempt=False,
        )

    monkeypatch.setattr(viva_service, "decide_follow_up", _slow_decider)
    resp = client.get(
        f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, tab, write=False)
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["turn"]["kind"] == ("follow_up" if action == "follow_up" else "question")
    assert datetime.fromisoformat(body["timing"]["shown_at"]) >= decided_at[0]


def test_get_next_turn_releases_viva_row_lock_during_ai_and_prevents_double_follow_up(
    db_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real two-connection check: VivaSession is unlocked while decide_follow_up runs,
    and if another /next call commits a follow-up in the meantime, this call returns
    that follow-up instead of creating a second one."""
    SessionMaker = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    try:
        with SessionMaker() as setup_session:
            viva, questions, student = _setup_started_viva(setup_session, num_questions=3)
            q_turn = Turn(
                session_id=viva.id,
                question_id=questions[0].id,
                seq=1,
                kind="question",
                text=questions[0].text,
                shown_at=datetime.now(UTC) - timedelta(seconds=30),
                answer_deadline=datetime.now(UTC) + timedelta(seconds=60),
            )
            setup_session.add(q_turn)
            setup_session.flush()
            a_turn = Turn(
                session_id=viva.id,
                question_id=questions[0].id,
                reply_to_turn_id=q_turn.id,
                seq=2,
                kind="answer",
                text="It checks the cache first.",
            )
            setup_session.add(a_turn)
            viva.state = "deciding"
            viva.current_question = 1
            setup_session.commit()
            viva_id = viva.id
            student_id = student.id
            q1_id = questions[0].id

        nowait_locked = False
        concurrent_follow_up_id = None

        def _decider_while_unlocked(**_kwargs: object) -> str:
            nonlocal nowait_locked, concurrent_follow_up_id
            # Second independent connection must be able to acquire FOR UPDATE NOWAIT
            # while the AI call is in flight (proving no row lock is held), AND commits
            # a competing follow-up to simulate two overlapping /next requests.
            with SessionMaker() as other:
                locked = other.scalar(
                    select(VivaSession)
                    .where(VivaSession.id == viva_id)
                    .with_for_update(nowait=True)
                )
                assert locked is not None
                nowait_locked = True
                winning_fu = Turn(
                    session_id=viva_id,
                    question_id=q1_id,
                    seq=3,
                    kind="follow_up",
                    text="First request's follow-up.",
                    shown_at=datetime.now(UTC),
                    answer_deadline=datetime.now(UTC) + timedelta(seconds=90),
                )
                other.add(winning_fu)
                locked.follow_ups_used = 1
                locked.state = "question_shown"
                other.commit()
                concurrent_follow_up_id = winning_fu.id
            return "Second request's duplicate follow-up."

        with SessionMaker() as req_session:
            from vivacode.models import User

            student_row = req_session.get(User, student_id)
            assert student_row is not None
            tab_token = viva_service.attach_tab(req_session, student_row, viva_id).tab_token
            result = viva_service.get_next_turn(
                req_session,
                student_row,
                viva_id,
                tab_token=tab_token,
                follow_up_decider=_decider_while_unlocked,
            )
            assert nowait_locked is True
            assert result.turn is not None
            assert result.turn.id == concurrent_follow_up_id
            assert result.turn.text == "First request's follow-up."

        with SessionMaker() as verify_session:
            follow_ups = list(
                verify_session.scalars(
                    select(Turn).where(Turn.session_id == viva_id, Turn.kind == "follow_up")
                ).all()
            )
            assert len(follow_ups) == 1
            refreshed = verify_session.get(VivaSession, viva_id)
            assert refreshed is not None and refreshed.follow_ups_used == 1
    finally:
        with db_engine.begin() as conn:
            conn.execute(text('TRUNCATE TABLE "user" CASCADE'))


def _answer(client: TestClient, viva: VivaSession, student: object, audio: bytes) -> None:
    sign_in(client, student)
    tab = attach_viva(client, viva.id)
    turn_id = client.get(
        f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, tab, write=False)
    ).json()["turn"]["id"]
    resp = client.post(
        f"/api/v1/vivas/{viva.id}/answers",
        data={"turn_id": turn_id, "speech_start_ms": "1200", "pauses_ms": "[]"},
        files={"audio": ("answer.webm", audio, "audio/webm")},
        headers=viva_headers(client, tab),
    )
    assert resp.status_code == 200, resp.text


def _answer_length(db_session: Session, viva: VivaSession) -> float | None:
    db_session.expire_all()
    answer = db_session.scalars(
        select(Turn).where(Turn.session_id == viva.id, Turn.kind == "answer")
    ).one()
    return None if answer.audio_seconds is None else float(answer.audio_seconds)


def test_an_answers_length_is_saved_on_its_turn_and_on_the_ai_call(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    logged: list[dict[str, object]] = []
    monkeypatch.setattr(LLMRouter, "_log_call", lambda _self, **values: logged.append(values))
    viva, _, student = _setup_started_viva(db_session)

    _answer(client, viva, student, webm_recording(31.5))

    assert _answer_length(db_session, viva) == 31.5
    assert [(c["task"], c["ok"], c["audio_seconds"]) for c in logged] == [
        ("transcription", True, 31.5)
    ]


def test_an_answer_keeps_its_length_when_transcription_fails(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fails(*_a: object, **_k: object) -> Transcript:
        raise AppError("ai_unavailable", "Down.")

    monkeypatch.setattr(LLMRouter, "transcribe", fails)
    viva, _, student = _setup_started_viva(db_session)

    _answer(client, viva, student, webm_recording(40))

    assert _answer_length(db_session, viva) == 40


def test_an_answer_whose_length_cant_be_read_is_still_accepted(
    client: TestClient, db_session: Session
) -> None:
    viva, _, student = _setup_started_viva(db_session)

    _answer(client, viva, student, FAKE_WEBM)

    assert _answer_length(db_session, viva) is None
