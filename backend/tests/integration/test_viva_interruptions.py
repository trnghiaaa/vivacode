"""Integration tests for PBI-31: reload states, concurrency ordering, grace deadline,
and AI-unavailable pause-between-questions."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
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
    sign_in,
    viva_headers,
)

from vivacode.ai.provider import LLMResult, Message, ProviderError, Task, Transcript
from vivacode.ai.router import LLMRouter
from vivacode.config import Settings
from vivacode.errors import AppError
from vivacode.models import (
    Accommodation,
    Assignment,
    IntegrityEvent,
    LLMCall,
    Question,
    Turn,
    User,
    VivaSession,
)
from vivacode.services import vivas as viva_service
from vivacode.viva.consent import CONSENT_VERSION
from vivacode.viva.timing import Timings, grace_minutes

FAKE_WEBM = b"\x1a\x45\xdf\xa3" + b"\x00" * 64


def _setup_viva(
    db_session: Session,
    *,
    state: str = "question_shown",
    num_questions: int = 3,
    extra_time_pct: int = 0,
    closes_at: datetime | None = None,
) -> tuple[User, User, Assignment, VivaSession, list[Question]]:
    now = datetime.now(UTC)
    closes = closes_at or (now + timedelta(days=2))
    lecturer = create_user(db_session, role="lecturer")
    student = create_user(db_session, role="student")
    course = create_course(db_session, owner=lecturer)
    add_course_member(db_session, course=course, user=student, role="student")
    assignment = create_assignment(
        db_session,
        course=course,
        deadline=closes - timedelta(days=4),
        viva_opens_at=closes - timedelta(days=3),
        viva_closes_at=closes,
    )
    db_session.add(
        Accommodation(
            user_id=student.id,
            assignment_id=assignment.id,
            short_viva_questions=num_questions,
            extra_time_pct=extra_time_pct,
        )
    )
    questions: list[Question] = []
    for idx in range(num_questions):
        q = create_question(
            db_session,
            assignment=assignment,
            user=student,
            status="selected",
            file_path=f"src/file_{idx + 1}.py",
            start_line=10,
            end_line=20,
            text=f"Explain why file_{idx + 1} handles edge case {idx + 1}.",
        )
        q.approved_at = now - timedelta(hours=1)
        questions.append(q)

    viva = create_viva_session(
        db_session,
        assignment=assignment,
        user=student,
        state=state,
        started_at=now - timedelta(minutes=2),
    )
    viva.consent_at = now - timedelta(minutes=5)
    viva.consent_version = CONSENT_VERSION
    viva.mic_check_tries = 1
    viva.mic_check_confirmed_at = now - timedelta(minutes=4)
    db_session.commit()
    return lecturer, student, assignment, viva, questions


@pytest.mark.parametrize(
    "pre_reload_state",
    ["question_shown", "thinking", "recording", "transcribing"],
)
def test_reload_from_active_unanswered_state_returns_same_question_with_remaining_time(
    client: TestClient, db_session: Session, pre_reload_state: str
) -> None:
    now = datetime.now(UTC)
    _, student, _, viva, questions = _setup_viva(db_session, state=pre_reload_state)
    shown_at = now - timedelta(seconds=30)
    deadline = shown_at + timedelta(seconds=110)
    prompt = create_turn(
        db_session,
        viva_session=viva,
        seq=1,
        kind="question",
        text=questions[0].text,
    )
    prompt.question_id = questions[0].id
    prompt.shown_at = shown_at
    prompt.answer_deadline = deadline
    viva.current_question = 1
    db_session.commit()

    sign_in(client, student)
    # Initial attach binds the tab before the reload; the second attach represents the reload.
    attach_viva(client, viva.id)
    reloaded_tab = attach_viva(client, viva.id)

    db_session.refresh(viva)
    assert viva.state == "interrupted"
    assert viva.interruptions == 1
    reload_events = db_session.scalars(
        select(IntegrityEvent).where(
            IntegrityEvent.session_id == viva.id,
            IntegrityEvent.type == "reload",
        )
    ).all()
    assert len(reload_events) == 1
    assert reload_events[0].source == "server"
    assert reload_events[0].turn_id == prompt.id

    # Return via GET /next before deadline: restores question_shown with same turn and less time.
    nxt = client.get(
        f"/api/v1/vivas/{viva.id}/next",
        headers=viva_headers(client, reloaded_tab, write=False),
    )
    assert nxt.status_code == 200, nxt.text
    body = nxt.json()
    assert body["state"] == "question_shown"
    assert body["turn"]["id"] == str(prompt.id)
    assert body["timing"]["shown_at"] == shown_at.isoformat().replace("+00:00", "Z")
    assert body["timing"]["answer_deadline"] == deadline.isoformat().replace("+00:00", "Z")
    assert 0 < body["timing"]["seconds_left"] <= 80

    db_session.refresh(viva)
    assert viva.state == "question_shown"


def test_reload_from_deciding_after_saved_answer_returns_to_deciding_not_answered_question(
    client: TestClient, db_session: Session
) -> None:
    now = datetime.now(UTC)
    _, student, _, viva, questions = _setup_viva(db_session, state="deciding", num_questions=3)
    q1_turn = create_turn(
        db_session, viva_session=viva, seq=1, kind="question", text=questions[0].text
    )
    q1_turn.question_id = questions[0].id
    q1_turn.shown_at = now - timedelta(seconds=60)
    q1_turn.answer_deadline = now + timedelta(seconds=50)
    ans1 = create_turn(db_session, viva_session=viva, seq=2, kind="answer", text="My answer to Q1.")
    ans1.question_id = questions[0].id
    ans1.reply_to_turn_id = q1_turn.id
    viva.current_question = 1
    db_session.commit()

    sign_in(client, student)
    attach_viva(client, viva.id)
    tab = attach_viva(client, viva.id)
    db_session.refresh(viva)
    # No question is open, so the reload is logged but is no interruption.
    assert viva.state == "deciding"
    assert viva.interruptions == 0
    reload_event = db_session.scalars(
        select(IntegrityEvent).where(IntegrityEvent.session_id == viva.id)
    ).one()
    assert (reload_event.type, reload_event.turn_id) == ("reload", None)
    assert reload_event.detail == {"counted": False}

    # Return via GET /next with a follow-up decider: must evaluate the saved answer
    # (never re-serve Q1!) and move to Q2 when no follow-up is requested.
    decider_calls: list[str] = []

    def _decider(**kwargs: object) -> str | None:
        viva_arg: VivaSession = kwargs["viva"]  # type: ignore[assignment]
        decider_calls.append(viva_arg.state)
        return None

    out = viva_service.get_next_turn(
        db_session, student, viva.id, tab_token=tab, follow_up_decider=_decider
    )
    assert decider_calls == ["deciding"]
    assert out.state == "question_shown"
    assert out.turn is not None
    assert out.turn.index == 2
    assert out.turn.text == questions[1].text

    # Answer Q2 and Q3 (last question), reload in deciding, and check /next returns deciding.
    ans2 = create_turn(db_session, viva_session=viva, seq=4, kind="answer", text="My answer to Q2.")
    ans2.question_id = questions[1].id
    ans2.reply_to_turn_id = out.turn.id
    viva.state = "deciding"
    db_session.commit()

    out3 = viva_service.get_next_turn(db_session, student, viva.id, tab_token=tab)
    assert out3.turn is not None
    assert out3.turn.index == 3

    ans3 = create_turn(db_session, viva_session=viva, seq=6, kind="answer", text="My answer to Q3.")
    ans3.question_id = questions[2].id
    ans3.reply_to_turn_id = out3.turn.id
    viva.state = "deciding"
    db_session.commit()

    for ev in db_session.scalars(
        select(IntegrityEvent).where(
            IntegrityEvent.session_id == viva.id,
            IntegrityEvent.type == "reload",
        )
    ).all():
        ev.at = ev.at - timedelta(seconds=10)
    db_session.commit()

    tab2 = attach_viva(client, viva.id)
    db_session.refresh(viva)
    assert viva.state == "deciding"
    assert viva.interruptions == 0

    done = client.get(
        f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, tab2, write=False)
    )
    assert done.status_code == 200
    assert done.json()["state"] == "deciding"
    assert done.json()["turn"] is None
    db_session.refresh(viva)
    assert viva.state == "deciding"


def test_reload_event_in_waiting_does_not_interrupt_or_increment(
    client: TestClient, db_session: Session
) -> None:
    now = datetime.now(UTC)
    _, student, _, viva, _ = _setup_viva(db_session, state="waiting")

    sign_in(client, student)
    attach_viva(client, viva.id)
    tab = attach_viva(client, viva.id)
    resp = client.post(
        f"/api/v1/vivas/{viva.id}/events",
        json={"events": [{"type": "reload", "at": now.isoformat()}]},
        headers=viva_headers(client, tab),
    )
    assert resp.status_code == 204
    db_session.refresh(viva)
    assert viva.state == "waiting"
    assert viva.interruptions == 0


def test_reload_and_upload_both_orders_succeed_cleanly(
    client: TestClient, db_session: Session
) -> None:
    now = datetime.now(UTC)
    # Order A: reload arrives first (question_shown -> interrupted), then upload arrives.
    _, student_a, _, viva_a, _ = _setup_viva(db_session, state="question_shown", num_questions=3)
    sign_in(client, student_a)
    tab_a1 = attach_viva(client, viva_a.id)
    q1_a = client.get(
        f"/api/v1/vivas/{viva_a.id}/next", headers=viva_headers(client, tab_a1, write=False)
    ).json()["turn"]["id"]

    tab_a2 = attach_viva(client, viva_a.id)
    db_session.refresh(viva_a)
    assert viva_a.state == "interrupted"

    upload_a = client.post(
        f"/api/v1/vivas/{viva_a.id}/answers",
        data={
            "turn_id": q1_a,
            "speech_start_ms": "1200",
            "saved_before_reload": "true",
            "recorded_at": now.isoformat(),
        },
        files={"audio": ("answer.webm", FAKE_WEBM, "audio/webm")},
        headers=viva_headers(client, tab_a2),
    )
    assert upload_a.status_code == 200, upload_a.text
    db_session.refresh(viva_a)
    assert viva_a.state == "deciding"
    assert viva_a.interruptions == 1

    # Order B: upload first (question_shown -> deciding), then reload. The answer is in and
    # no question is open, so the reload isn't an interruption.
    _, student_b, _, viva_b, questions_b = _setup_viva(
        db_session, state="question_shown", num_questions=3
    )
    sign_in(client, student_b)
    tab_b1 = attach_viva(client, viva_b.id)
    q1_b = client.get(
        f"/api/v1/vivas/{viva_b.id}/next", headers=viva_headers(client, tab_b1, write=False)
    ).json()["turn"]["id"]

    upload_b = client.post(
        f"/api/v1/vivas/{viva_b.id}/answers",
        data={"turn_id": q1_b, "speech_start_ms": "900"},
        files={"audio": ("answer.webm", FAKE_WEBM, "audio/webm")},
        headers=viva_headers(client, tab_b1),
    )
    assert upload_b.status_code == 200, upload_b.text
    db_session.refresh(viva_b)
    assert viva_b.state == "deciding"

    tab_b2 = attach_viva(client, viva_b.id)
    db_session.refresh(viva_b)
    assert viva_b.state == "deciding"
    assert viva_b.interruptions == 0

    next_b = client.get(
        f"/api/v1/vivas/{viva_b.id}/next", headers=viva_headers(client, tab_b2, write=False)
    )
    assert next_b.status_code == 200, next_b.text
    assert next_b.json()["turn"]["index"] == 2
    assert next_b.json()["turn"]["text"] == questions_b[1].text


def test_expired_turn_logs_server_no_answer_event_on_next(
    client: TestClient, db_session: Session
) -> None:
    now = datetime.now(UTC)
    _, student, _, viva, questions = _setup_viva(db_session, state="interrupted", num_questions=3)
    prompt = create_turn(
        db_session, viva_session=viva, seq=1, kind="question", text=questions[0].text
    )
    prompt.question_id = questions[0].id
    prompt.shown_at = now - timedelta(minutes=5)
    prompt.answer_deadline = now - timedelta(minutes=2)
    db_session.commit()

    sign_in(client, student)
    tab = attach_viva(client, viva.id)
    resp = client.get(
        f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, tab, write=False)
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["turn"]["index"] == 2

    no_answer_events = db_session.scalars(
        select(IntegrityEvent).where(
            IntegrityEvent.session_id == viva.id,
            IntegrityEvent.type == "no_answer",
        )
    ).all()
    assert len(no_answer_events) == 1
    assert no_answer_events[0].source == "server"


def test_grace_deadline_uses_assignment_max_extra_time_while_turn_uses_own_accommodation(
    client: TestClient, db_session: Session
) -> None:
    now = datetime.now(UTC)
    closes_at = now - timedelta(minutes=50)  # Past 45-min default grace, inside 50%-scaled grace.
    lecturer, student, assignment, viva, questions = _setup_viva(
        db_session,
        state="question_shown",
        num_questions=3,
        extra_time_pct=0,
        closes_at=closes_at,
    )
    # Another student in the same assignment has 50% extra time -> assignment grace stretches.
    other = create_user(db_session, role="student")
    db_session.add(Accommodation(user_id=other.id, assignment_id=assignment.id, extra_time_pct=50))
    db_session.commit()

    scaled_grace = grace_minutes(Timings.from_settings(assignment.settings), max_extra_time_pct=50)
    assert scaled_grace > 50

    sign_in(client, lecturer)
    est = client.get(f"/api/v1/assignments/{assignment.id}/timing-estimate")
    assert est.status_code == 200
    assert est.json()["grace_minutes"] == scaled_grace

    # Student with 0% extra time can still get next turn at closes_at + 50m (inside scaled grace),
    # and their own turn timing STILL uses their own 0% extra time (90s answer, 10s thinking).
    sign_in(client, student)
    tab = attach_viva(client, viva.id)
    nxt = client.get(
        f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, tab, write=False)
    )
    assert nxt.status_code == 200, nxt.text
    assert nxt.json()["timing"]["thinking_seconds"] == 10
    assert nxt.json()["timing"]["answer_seconds"] == 90

    # Past the assignment's scaled grace deadline, /next refuses with viva_window_closed.
    past_grace = closes_at + timedelta(minutes=scaled_grace)
    with pytest.raises(AppError) as caught:
        viva_service.get_next_turn(db_session, student, viva.id, tab_token=tab, now=past_grace)
    assert caught.value.code == "viva_window_closed"


def test_reloads_during_an_ai_outage_never_pause_the_viva(
    client: TestClient, db_session: Session
) -> None:
    """The student may reload as often as they like while no question is open (section 10):
    even with 3 interruptions already counted, the viva isn't paused."""
    now = datetime.now(UTC)
    _, student, _, viva, questions = _setup_viva(db_session, state="deciding", num_questions=3)
    asked = create_turn(
        db_session, viva_session=viva, seq=1, kind="question", text=questions[0].text
    )
    asked.question_id = questions[0].id
    asked.shown_at = now - timedelta(seconds=60)
    asked.answer_deadline = now + timedelta(seconds=50)
    answer = create_turn(db_session, viva_session=viva, seq=2, kind="answer", text="My answer.")
    answer.question_id = questions[0].id
    answer.reply_to_turn_id = asked.id
    viva.interruptions = 3
    db_session.commit()

    viva_service.attach_tab(db_session, student, viva.id, now=now)
    for reload in range(1, 6):
        tab = viva_service.attach_tab(
            db_session, student, viva.id, now=now + timedelta(seconds=10 * reload)
        ).tab_token

    db_session.refresh(viva)
    assert (viva.state, viva.interruptions) == ("deciding", 3)
    out = viva_service.get_next_turn(db_session, student, viva.id, tab_token=tab)
    assert out.turn is not None and out.turn.index == 2

    # A question is open again, so the next reload counts: the 4th pauses.
    with pytest.raises(AppError):
        viva_service.attach_tab(db_session, student, viva.id, now=now + timedelta(seconds=90))
    db_session.refresh(viva)
    assert (viva.state, viva.interruptions) == ("paused", 4)


def test_ai_unavailable_commits_earlier_work_preserves_llm_call_and_resumes_on_retry(
    db_session: Session, test_settings: Settings
) -> None:
    """When follow_up_decider fails with ai_unavailable on return from interrupted:
    - AI runs before any VivaSession mutation, so 503 leaves the viva in `interrupted`
    - speculative writes inside the decider roll back
    - LLMCall rows written by LLMRouter survive the rollback (for S9)
    - zero interruptions added, zero turns created, retry runs the same path and resumes cleanly.
    """
    now = datetime.now(UTC)
    _, student, assignment, viva, questions = _setup_viva(
        db_session, state="interrupted", num_questions=3
    )
    q1 = create_turn(db_session, viva_session=viva, seq=1, kind="question", text=questions[0].text)
    q1.question_id = questions[0].id
    q1.shown_at = now - timedelta(seconds=60)
    q1.answer_deadline = now + timedelta(seconds=50)
    ans1 = create_turn(db_session, viva_session=viva, seq=2, kind="answer", text="Answer 1.")
    ans1.question_id = questions[0].id
    ans1.reply_to_turn_id = q1.id
    viva.interruptions = 1
    db_session.commit()
    tab = viva_service.attach_tab(db_session, student, viva.id, now=now).tab_token

    class _AlwaysDownProvider:
        name = "groq"

        def complete(
            self,
            task: Task,
            messages: list[Message],
            schema: object = None,
            *,
            model: str | None = None,
        ) -> LLMResult:
            raise ProviderError("upstream down", retryable=False, status_code=503)

        def transcribe(
            self,
            audio: bytes,
            language: str,
            *,
            filename: str = "audio.webm",
            content_type: str = "audio/webm",
            model: str | None = None,
        ) -> Transcript:
            raise ProviderError("unused", retryable=False)

    # Use a real LLMRouter whose _log_call commits on its own engine session,
    # with course_id=None so the separate connection doesn't depend on the uncommitted
    # test transaction's Course FK. Clean up committed LLMCall rows afterwards.
    sentinel_version = f"pbi31-ai-down-{uuid.uuid4().hex}"
    down_settings = test_settings.model_copy(update={"llm_provider_override": ""})
    router = LLMRouter(
        {"groq": _AlwaysDownProvider()},
        session=db_session,
        settings=down_settings,
        backoff_seconds=0.0,
    )

    def _failing_decider(**kwargs: object) -> str | None:
        session_arg: Session = kwargs["session"]  # type: ignore[assignment]
        viva_arg: VivaSession = kwargs["viva"]  # type: ignore[assignment]
        # Speculative write inside savepoint that MUST roll back on ai_unavailable:
        session_arg.add(
            IntegrityEvent(
                session_id=viva_arg.id,
                type="injection",
                source="server",
                at=now,
                detail={"speculative": True},
            )
        )
        session_arg.flush()
        # Real router call that logs an LLMCall row on its own session and raises ai_unavailable:
        router.complete(
            "follow_up_decision",
            [{"role": "user", "content": "check"}],
            data_mode="real",
            prompt_version=sentinel_version,
        )
        return None

    try:
        with pytest.raises(AppError) as caught:
            viva_service.get_next_turn(
                db_session,
                student,
                viva.id,
                tab_token=tab,
                now=now,
                follow_up_decider=_failing_decider,
            )
        assert caught.value.code == "ai_unavailable"
        assert caught.value.message == viva_service._AI_PAUSE_MESSAGE

        # Re-read viva fresh from DB: AI runs before mutating state, so 503 leaves it interrupted.
        db_session.expire_all()
        reloaded_viva = db_session.get(VivaSession, viva.id)
        assert reloaded_viva is not None
        assert reloaded_viva.state == "interrupted"
        assert reloaded_viva.interruptions == 1  # Not counted as an interruption.

        # Speculative write inside the decider was rolled back, and no new Turn created.
        assert (
            db_session.scalars(
                select(IntegrityEvent).where(
                    IntegrityEvent.session_id == viva.id,
                    IntegrityEvent.type == "injection",
                )
            ).all()
            == []
        )
        turns_after_503 = db_session.scalars(select(Turn).where(Turn.session_id == viva.id)).all()
        assert len(turns_after_503) == 2

        # LLMCall logged by LLMRouter survived the savepoint rollback (visible on engine session).
        with router._new_log_session() as verify_session:
            logged_calls = verify_session.scalars(
                select(LLMCall).where(LLMCall.prompt_version == sentinel_version)
            ).all()
            assert len(logged_calls) >= 1
            assert all(call.ok is False for call in logged_calls)

        # Retry after provider recovers (e.g. 90s later): serves follow-up with full fresh time.
        later = now + timedelta(seconds=90)
        resumed = viva_service.get_next_turn(
            db_session,
            student,
            viva.id,
            tab_token=tab,
            now=later,
            follow_up_decider=lambda **_: "Can you walk through that edge case?",
        )
        assert resumed.state == "question_shown"
        assert resumed.turn is not None
        assert resumed.turn.kind == "follow_up"
        assert resumed.timing is not None
        assert resumed.timing.shown_at == later
    finally:
        with router._new_log_session() as cleanup_session:
            cleanup_session.execute(
                delete(LLMCall).where(LLMCall.prompt_version == sentinel_version)
            )
            cleanup_session.commit()
