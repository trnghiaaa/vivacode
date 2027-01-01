"""Scoring job DB wiring (PBI-23): finished vivas are scored with evidence,
flags carry proper severities and turn_ids, and POST /vivas/{id}/finish queues scoring."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from tests.factories import (
    FAKE_WEBM,
    add_course_member,
    attach_viva,
    create_assignment,
    create_course,
    create_question,
    create_turn,
    create_user,
    create_viva_session,
    sign_in,
    viva_headers,
)

from vivacode.config import Settings
from vivacode.jobs import JobFailure
from vivacode.jobs.worker import JobWorker
from vivacode.models import (
    Accommodation,
    Assignment,
    Flag,
    IntegrityEvent,
    Job,
    Question,
    Score,
    Turn,
    User,
    VivaSession,
)
from vivacode.schemas.vivas import QuestionScores, QuestionScoring, ScoreValue, ScoringResult
from vivacode.services import scoring as scoring_service
from vivacode.services.scoring import make_scoring_job_handler, run_scoring_job


def _setup(db_session: Session) -> tuple[VivaSession, Question, Turn]:
    now = datetime.now(UTC)
    owner = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=owner)
    student = create_user(db_session, role="student")
    assignment = create_assignment(
        db_session,
        course=course,
        deadline=now - timedelta(days=2),
        viva_opens_at=now - timedelta(days=1),
        viva_closes_at=now + timedelta(days=6),
    )
    question = create_question(db_session, assignment=assignment, user=student)
    viva = create_viva_session(db_session, assignment=assignment, user=student, state="scoring")
    create_turn(
        db_session,
        viva_session=viva,
        seq=1,
        kind="question",
        text=question.text,
        question_id=question.id,
    )
    answer = create_turn(
        db_session,
        viva_session=viva,
        seq=2,
        kind="answer",
        text="It returns its input, so nothing is changed on the way.",
        question_id=question.id,
    )
    return viva, question, answer


def test_run_scoring_job_persists_scores_and_moves_the_viva_to_submitted(
    db_session: Session, test_settings: Settings
) -> None:
    viva, question, _ = _setup(db_session)

    run_scoring_job(db_session, test_settings, viva.id)

    db_session.refresh(viva)
    assert viva.state == "submitted"
    scores = list(db_session.scalars(select(Score).where(Score.session_id == viva.id)))
    assert {score.criterion for score in scores} == {"understanding", "reasoning", "ownership"}
    assert all(score.question_id == question.id for score in scores)
    assert all(score.source == "ai" for score in scores)
    assert all(
        score.evidence_quote == "It returns its input, so nothing is changed on the way."
        for score in scores
    )
    assert not list(db_session.scalars(select(Flag).where(Flag.session_id == viva.id)))


def test_run_scoring_job_persists_single_big_gap_info_flag_and_turn_linked_flags(
    db_session: Session, test_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    viva, q1, ans1 = _setup(db_session)
    assert viva.assignment_id is not None
    assignment = db_session.get(Assignment, viva.assignment_id)
    student = db_session.get(User, viva.user_id)
    assert assignment is not None and student is not None
    q2 = create_question(db_session, assignment=assignment, user=student)
    q2_turn = create_turn(
        db_session,
        viva_session=viva,
        seq=3,
        kind="question",
        text=q2.text,
        question_id=q2.id,
    )
    # Note: q2 intentionally has no answer turn (e.g. grace-expired viva).

    class _FakeRouter:
        def complete(self, *_a, **_k):
            strong = ScoreValue(value=3, evidence="It returns its input")
            weak = ScoreValue(value=0, evidence="")
            return type(
                "Res",
                (),
                {
                    "parsed": ScoringResult(
                        questions=[
                            QuestionScoring(
                                question_id=str(q1.id),
                                scores=QuestionScores(
                                    understanding=strong, reasoning=strong, ownership=strong
                                ),
                                confidence="low",
                            ),
                            QuestionScoring(
                                question_id=str(q2.id),
                                scores=QuestionScores(
                                    understanding=weak, reasoning=weak, ownership=weak
                                ),
                                confidence="high",
                            ),
                        ],
                        overall_note="Wide gap.",
                    )
                },
            )()

    monkeypatch.setattr(scoring_service, "get_router", lambda *_a, **_k: _FakeRouter())

    run_scoring_job(db_session, test_settings, viva.id)

    flags = list(db_session.scalars(select(Flag).where(Flag.session_id == viva.id)).all())
    big_gap_flags = [f for f in flags if f.type == "big_gap"]
    assert len(big_gap_flags) == 1
    assert big_gap_flags[0].severity == "info"
    assert big_gap_flags[0].turn_id is None

    low_conf = [f for f in flags if f.type == "low_confidence"]
    assert len(low_conf) == 1
    assert low_conf[0].severity == "info"
    assert low_conf[0].turn_id == ans1.id

    # Both q1 and the unanswered q2 were scored.
    q2_scores = list(
        db_session.scalars(
            select(Score).where(Score.session_id == viva.id, Score.question_id == q2.id)
        ).all()
    )
    assert len(q2_scores) == 3
    assert all(s.value == 0 for s in q2_scores)
    assert q2_turn.id is not None


def test_run_scoring_job_leaves_an_answer_that_needs_an_audio_review_unscored(
    db_session: Session, test_settings: Settings
) -> None:
    viva, question, answer = _setup(db_session)
    answer.text = None
    answer.needs_audio_review = True
    db_session.commit()

    run_scoring_job(db_session, test_settings, viva.id)

    db_session.refresh(viva)
    assert viva.state == "submitted"
    scores = list(db_session.scalars(select(Score).where(Score.session_id == viva.id)))
    assert [(s.question_id, s.value, s.confidence) for s in scores] == [(question.id, 0, None)] * 3
    assert not list(db_session.scalars(select(Flag).where(Flag.session_id == viva.id)))


def test_run_scoring_job_refuses_a_viva_not_in_scoring_state(
    db_session: Session, test_settings: Settings
) -> None:
    viva, _, _ = _setup(db_session)
    viva.state = "question_shown"
    db_session.commit()

    with pytest.raises(JobFailure):
        run_scoring_job(db_session, test_settings, viva.id)


def test_finish_enqueues_score_job_and_worker_submits_viva(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    now = datetime.now(UTC)
    owner = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=owner)
    student = create_user(db_session, role="student")
    add_course_member(db_session, course=course, user=student, role="student")
    assignment = create_assignment(
        db_session,
        course=course,
        deadline=now - timedelta(days=2),
        viva_opens_at=now - timedelta(days=1),
        viva_closes_at=now + timedelta(days=6),
    )
    db_session.add(
        Accommodation(
            user_id=student.id,
            assignment_id=assignment.id,
            short_viva_questions=3,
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
        for index in range(1, 4)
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

    sign_in(client, student)
    tab = attach_viva(client, viva.id)
    for _ in range(3):
        turn_id = client.get(
            f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, tab, write=False)
        ).json()["turn"]["id"]
        assert (
            client.post(
                f"/api/v1/vivas/{viva.id}/answers",
                data={"turn_id": turn_id, "speech_start_ms": "800", "pauses_ms": "[]"},
                files={"audio": ("answer.webm", FAKE_WEBM, "audio/webm")},
                headers=viva_headers(client, tab),
            ).status_code
            == 200
        )
    assert (
        client.post(
            f"/api/v1/vivas/{viva.id}/finish", headers=viva_headers(client, tab)
        ).status_code
        == 204
    )

    job = db_session.scalar(select(Job).where(Job.type == "score", Job.target_id == viva.id))
    assert job is not None

    factory = sessionmaker(
        bind=db_session.connection(),
        autoflush=False,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    worker = JobWorker(
        session_factory=factory,
        handlers={"score": make_scoring_job_handler(test_settings)},
    )
    assert worker.run_once()

    db_session.refresh(job)
    db_session.refresh(viva)
    assert job.status == "done"
    assert viva.state == "submitted"
    scores = list(db_session.scalars(select(Score).where(Score.session_id == viva.id)).all())
    assert len(scores) == len(questions) * 3


def test_scoring_raises_integrity_flags_with_design_severities(
    db_session: Session, test_settings: Settings
) -> None:
    viva, _, answer = _setup(db_session)
    answer.longest_pause_ms = 9000
    for kind, source in (("blur", "browser"), ("reload", "server"), ("reload", "server")):
        db_session.add(
            IntegrityEvent(
                session_id=viva.id, type=kind, source=source, at=datetime.now(UTC), detail={}
            )
        )
    db_session.commit()

    run_scoring_job(db_session, test_settings, viva.id)

    flags = db_session.scalars(select(Flag).where(Flag.session_id == viva.id)).all()
    assert {(f.type, f.severity) for f in flags} == {
        ("long_pause", "info"),
        ("left_page", "info"),
        ("repeated_reloads", "review"),
    }
