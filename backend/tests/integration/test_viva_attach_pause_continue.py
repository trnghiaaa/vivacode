"""Integration tests for PBI-33: POST /vivas/{id}/attach, X-Viva-Tab enforcement,
4th-interruption pause, and POST /vivas/{id}/continue."""

import hashlib
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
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
    csrf_headers,
    sign_in,
    viva_headers,
)

from vivacode.config import Settings
from vivacode.errors import AppError
from vivacode.models import (
    Accommodation,
    Assignment,
    AuditLog,
    IntegrityEvent,
    Question,
    Turn,
    User,
    VivaSession,
)
from vivacode.services import reviews as review_service
from vivacode.services import vivas as viva_service
from vivacode.storage import LocalAudioStorage
from vivacode.viva.consent import CONSENT_VERSION
from vivacode.viva.timing import Timings, grace_minutes


def _setup_viva(
    db_session: Session,
    *,
    state: str = "question_shown",
    num_questions: int = 3,
    closes_at: datetime | None = None,
    started_at: datetime | None = None,
) -> tuple[User, User, User, Assignment, VivaSession, list[Question]]:
    now = datetime.now(UTC)
    closes = closes_at or (now + timedelta(days=2))
    lecturer = create_user(db_session, role="lecturer")
    tutor = create_user(db_session, role="tutor")
    student = create_user(db_session, role="student")
    course = create_course(db_session, owner=lecturer)
    add_course_member(db_session, course=course, user=lecturer, role="lecturer")
    add_course_member(db_session, course=course, user=tutor, role="tutor")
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
        started_at=started_at
        if started_at is not None
        else (
            None
            if state in ("not_open", "ready", "consent", "mic_check", "declined")
            else now - timedelta(minutes=2)
        ),
    )
    viva.consent_at = now - timedelta(minutes=5)
    viva.consent_version = CONSENT_VERSION
    viva.mic_check_tries = 1
    viva.mic_check_confirmed_at = now - timedelta(minutes=4)
    db_session.commit()
    return lecturer, tutor, student, assignment, viva, questions


def test_attach_stores_hashed_token_and_enforces_x_viva_tab_on_all_viva_routes(
    client: TestClient, db_session: Session
) -> None:
    now = datetime.now(UTC)
    lecturer, _, student, _, viva, _ = _setup_viva(db_session, state="mic_check")
    outsider = create_user(db_session, role="student")

    # Wrong roles / another student get 404 on /attach and on viva routes even without X-Viva-Tab.
    sign_in(client, outsider)
    assert (
        client.post(f"/api/v1/vivas/{viva.id}/attach", headers=csrf_headers(client)).status_code
        == 404
    )
    assert client.get(f"/api/v1/vivas/{viva.id}/next").status_code == 404
    assert (
        client.post(f"/api/v1/vivas/{viva.id}/start", headers=csrf_headers(client)).status_code
        == 404
    )

    sign_in(client, lecturer)
    assert (
        client.post(f"/api/v1/vivas/{viva.id}/attach", headers=csrf_headers(client)).status_code
        == 404
    )

    # Missing X-Viva-Tab before attach -> 409 conflict on every live viva route (no second_tab).
    sign_in(client, student)
    assert (
        client.post(f"/api/v1/vivas/{viva.id}/start", headers=csrf_headers(client)).status_code
        == 409
    )
    assert client.get(f"/api/v1/vivas/{viva.id}/next").status_code == 409
    assert (
        client.post(
            f"/api/v1/vivas/{viva.id}/events",
            json={"events": [{"type": "blur", "at": now.isoformat()}]},
            headers=csrf_headers(client),
        ).status_code
        == 409
    )
    assert (
        client.post(f"/api/v1/vivas/{viva.id}/finish", headers=csrf_headers(client)).status_code
        == 409
    )

    # Attach issues raw token and persists only its SHA-256 hash.
    raw_token = attach_viva(client, viva.id)
    assert len(raw_token) >= 32
    db_session.refresh(viva)
    assert viva.active_tab_token == hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    assert viva.active_tab_token != raw_token
    assert viva.interruptions == 0

    # Start and /next succeed with X-Viva-Tab; missing header on /answers returns 409.
    assert (
        client.post(
            f"/api/v1/vivas/{viva.id}/start", headers=viva_headers(client, raw_token)
        ).status_code
        == 200
    )
    nxt = client.get(
        f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, raw_token, write=False)
    )
    assert nxt.status_code == 200
    turn_id = nxt.json()["turn"]["id"]
    assert (
        client.post(
            f"/api/v1/vivas/{viva.id}/answers",
            data={"turn_id": turn_id},
            files={"audio": ("answer.webm", FAKE_WEBM, "audio/webm")},
            headers=csrf_headers(client),
        ).status_code
        == 409
    )

    # Zero second_tab events logged for missing headers.
    assert (
        db_session.scalars(
            select(IntegrityEvent).where(
                IntegrityEvent.session_id == viva.id,
                IntegrityEvent.type == "second_tab",
            )
        ).all()
        == []
    )


def test_attach_refuses_non_attachable_states_and_closed_window(
    client: TestClient, db_session: Session
) -> None:
    now = datetime.now(UTC)
    for bad_state in ("ready", "scoring", "expired"):
        _, _, student, _, viva, _ = _setup_viva(db_session, state=bad_state)
        sign_in(client, student)
        resp = client.post(f"/api/v1/vivas/{viva.id}/attach", headers=csrf_headers(client))
        assert resp.status_code == 409, f"Expected 409 for state={bad_state}"
        assert resp.json()["error"]["code"] == "conflict"

    # Closed window in mic_check -> 409 viva_window_closed.
    _, _, student2, _, closed_viva, _ = _setup_viva(
        db_session, state="mic_check", closes_at=now - timedelta(minutes=5)
    )
    sign_in(client, student2)
    resp2 = client.post(f"/api/v1/vivas/{closed_viva.id}/attach", headers=csrf_headers(client))
    assert resp2.status_code == 409
    assert resp2.json()["error"]["code"] == "viva_window_closed"


def test_paused_viva_allows_attach_shows_paused_on_next_and_resumes_after_continue(
    client: TestClient, db_session: Session
) -> None:
    """Paused -> attach (no interruption) -> /next returns state='paused' + paused_reason
    -> Continue -> /next with the same tab token returns the open turn."""
    now = datetime.now(UTC)
    lecturer, _, student, _, viva, questions = _setup_viva(db_session, state="paused")
    prompt = create_turn(
        db_session, viva_session=viva, seq=1, kind="question", text=questions[0].text
    )
    prompt.question_id = questions[0].id
    prompt.shown_at = now - timedelta(seconds=30)
    prompt.answer_deadline = now + timedelta(seconds=80)
    viva.current_question = 1
    viva.interruptions = 4
    viva.paused_reason = "interruptions"
    viva.paused_at = now - timedelta(seconds=10)
    viva.active_tab_token = None
    db_session.commit()

    sign_in(client, student)
    tab = attach_viva(client, viva.id)
    db_session.refresh(viva)
    assert viva.state == "paused"
    assert viva.interruptions == 4
    assert (
        db_session.scalars(
            select(IntegrityEvent).where(
                IntegrityEvent.session_id == viva.id,
                IntegrityEvent.type == "reload",
            )
        ).all()
        == []
    )

    paused_next = client.get(
        f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, tab, write=False)
    )
    assert paused_next.status_code == 200, paused_next.text
    assert paused_next.json()["state"] == "paused"
    assert paused_next.json()["paused_reason"] == "interruptions"
    assert paused_next.json()["turn"] is None

    sign_in(client, lecturer)
    cont = client.post(f"/api/v1/vivas/{viva.id}/continue", headers=csrf_headers(client))
    assert cont.status_code == 204, cont.text

    sign_in(client, student)
    resumed = client.get(
        f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, tab, write=False)
    )
    assert resumed.status_code == 200, resumed.text
    body = resumed.json()
    assert body["state"] == "question_shown"
    assert body["turn"]["id"] == str(prompt.id)
    assert body["paused_reason"] is None


def test_retried_attach_within_dedup_window_does_not_double_count(
    db_session: Session,
) -> None:
    """A retried /attach within ATTACH_RETRY_DEDUP_WINDOW issues a fresh token without
    double-counting interruptions or writing a second reload IntegrityEvent."""
    t0 = datetime.now(UTC)
    _, _, student, _, viva, _ = _setup_viva(
        db_session, state="question_shown", started_at=t0 - timedelta(minutes=1)
    )
    tok0 = viva_service.attach_tab(db_session, student, viva.id, now=t0).tab_token
    # Question 1 is on screen: before it, a reload interrupts nothing.
    viva_service.get_next_turn(db_session, student, viva.id, tab_token=tok0, now=t0)

    # First real reload at t0 + 10s -> counted as interruption 1.
    tok1 = viva_service.attach_tab(
        db_session, student, viva.id, now=t0 + timedelta(seconds=10)
    ).tab_token
    db_session.refresh(viva)
    assert viva.interruptions == 1
    assert viva.state == "interrupted"

    # Retried /attach 2 seconds later (lost HTTP response) -> fresh token, NOT double-counted.
    tok2 = viva_service.attach_tab(
        db_session, student, viva.id, now=t0 + timedelta(seconds=12)
    ).tab_token
    assert tok2 != tok1
    db_session.refresh(viva)
    assert viva.interruptions == 1
    reload_events = db_session.scalars(
        select(IntegrityEvent).where(
            IntegrityEvent.session_id == viva.id,
            IntegrityEvent.type == "reload",
        )
    ).all()
    assert len(reload_events) == 1

    # Another real reload past the 5-second dedup window -> counted as interruption 2.
    viva_service.attach_tab(db_session, student, viva.id, now=t0 + timedelta(seconds=20))
    db_session.refresh(viva)
    assert viva.interruptions == 2
    reload_events_after = db_session.scalars(
        select(IntegrityEvent).where(
            IntegrityEvent.session_id == viva.id,
            IntegrityEvent.type == "reload",
        )
    ).all()
    assert len(reload_events_after) == 2


def test_second_tab_rejects_older_tab_and_deduplicates_event_per_minute(
    client: TestClient, db_session: Session
) -> None:
    now = datetime.now(UTC)
    _, _, student, _, viva, _ = _setup_viva(db_session, state="mic_check")
    sign_in(client, student)

    tab1 = attach_viva(client, viva.id)
    assert (
        client.post(
            f"/api/v1/vivas/{viva.id}/start", headers=viva_headers(client, tab1)
        ).status_code
        == 200
    )
    q1 = client.get(
        f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, tab1, write=False)
    ).json()["turn"]["id"]

    # Second tab takes over.
    tab2 = attach_viva(client, viva.id)
    assert tab2 != tab1

    # Older tab gets 409 conflict on /next, /answers, /events, /finish.
    r_next = client.get(
        f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, tab1, write=False)
    )
    assert r_next.status_code == 409
    assert r_next.json()["error"]["code"] == "conflict"

    r_ans = client.post(
        f"/api/v1/vivas/{viva.id}/answers",
        data={"turn_id": q1},
        files={"audio": ("answer.webm", FAKE_WEBM, "audio/webm")},
        headers=viva_headers(client, tab1),
    )
    assert r_ans.status_code == 409

    r_ev = client.post(
        f"/api/v1/vivas/{viva.id}/events",
        json={"events": [{"type": "blur", "at": now.isoformat()}]},
        headers=viva_headers(client, tab1),
    )
    assert r_ev.status_code == 409

    r_fin = client.post(f"/api/v1/vivas/{viva.id}/finish", headers=viva_headers(client, tab1))
    assert r_fin.status_code == 409

    # Deduplicated to 1 second_tab event within a minute, with empty detail (no token-derived data).
    db_session.expire_all()
    second_tab_events = db_session.scalars(
        select(IntegrityEvent)
        .where(
            IntegrityEvent.session_id == viva.id,
            IntegrityEvent.type == "second_tab",
        )
        .order_by(IntegrityEvent.at.asc())
    ).all()
    assert len(second_tab_events) == 1
    assert second_tab_events[0].source == "server"
    assert second_tab_events[0].turn_id == uuid.UUID(q1)
    assert second_tab_events[0].detail == {}

    # After more than 1 minute, another stale-tab probe logs a second event.
    with pytest.raises(AppError) as caught:
        viva_service.get_next_turn(
            db_session,
            student,
            viva.id,
            tab_token=tab1,
            now=second_tab_events[0].at + timedelta(seconds=61),
        )
    assert caught.value.code == "conflict"

    second_tab_events_after = db_session.scalars(
        select(IntegrityEvent).where(
            IntegrityEvent.session_id == viva.id,
            IntegrityEvent.type == "second_tab",
        )
    ).all()
    assert len(second_tab_events_after) == 2

    # Newer tab (tab2) continues running cleanly.
    ok_next = client.get(
        f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, tab2, write=False)
    )
    assert ok_next.status_code == 200
    assert ok_next.json()["turn"]["id"] == q1


def test_refresh_during_follow_up_call_is_not_logged_as_second_tab(
    db_session: Session,
) -> None:
    """A refresh while /next waits for the follow-up AI refuses the old request and logs
    one reload (not an interruption: no question is open), but no second_tab. The older
    tab's next request does."""
    now = datetime.now(UTC)
    _, _, student, _, viva, questions = _setup_viva(db_session, state="deciding")
    prompt = create_turn(
        db_session, viva_session=viva, seq=1, kind="question", text=questions[0].text
    )
    prompt.question_id = questions[0].id
    prompt.shown_at = now - timedelta(minutes=1)
    prompt.answer_deadline = now + timedelta(minutes=1)
    answer = create_turn(db_session, viva_session=viva, seq=2, kind="answer", text="Answer 1")
    answer.question_id = questions[0].id
    answer.reply_to_turn_id = prompt.id
    viva.current_question = 1
    db_session.commit()
    old_tab = viva_service.attach_tab(db_session, student, viva.id, now=now).tab_token

    def refresh_meanwhile(**_: object) -> None:
        viva_service.attach_tab(db_session, student, viva.id, now=now + timedelta(seconds=3))

    def event_types() -> list[str]:
        return list(
            db_session.scalars(
                select(IntegrityEvent.type)
                .where(IntegrityEvent.session_id == viva.id)
                .order_by(IntegrityEvent.at.asc())
            ).all()
        )

    with pytest.raises(AppError) as refused:
        viva_service.get_next_turn(
            db_session,
            student,
            viva.id,
            tab_token=old_tab,
            now=now,
            follow_up_decider=refresh_meanwhile,
        )
    assert refused.value.code == "conflict"
    assert event_types() == ["reload"]
    db_session.refresh(viva)
    assert viva.interruptions == 0

    with pytest.raises(AppError) as still_open:
        viva_service.get_next_turn(
            db_session, student, viva.id, tab_token=old_tab, now=now + timedelta(seconds=5)
        )
    assert still_open.value.code == "conflict"
    assert event_types() == ["reload", "second_tab"]


def test_events_accepts_and_ignores_reload_while_attach_is_sole_counter(
    client: TestClient, db_session: Session
) -> None:
    now = datetime.now(UTC)
    _, _, student, _, viva, _ = _setup_viva(db_session, state="question_shown")
    sign_in(client, student)
    tab = attach_viva(client, viva.id)

    # Sending reload in /events (even retried twice) is accepted (204) and ignored;
    # other browser events in the same batch are still stored.
    for _ in range(2):
        resp = client.post(
            f"/api/v1/vivas/{viva.id}/events",
            json={
                "events": [
                    {"type": "reload", "at": now.isoformat()},
                    {"type": "blur", "at": (now + timedelta(seconds=1)).isoformat()},
                ]
            },
            headers=viva_headers(client, tab),
        )
        assert resp.status_code == 204

    db_session.refresh(viva)
    assert viva.state == "question_shown"
    assert viva.interruptions == 0
    all_events = db_session.scalars(
        select(IntegrityEvent).where(IntegrityEvent.session_id == viva.id)
    ).all()
    assert [e.type for e in all_events] == ["blur", "blur"]


def test_fourth_interruption_pauses_viva_commits_before_409_and_enables_can_continue(
    client: TestClient, db_session: Session
) -> None:
    lecturer, _, student, assignment, viva, _ = _setup_viva(db_session, state="mic_check")
    sign_in(client, student)

    tab = attach_viva(client, viva.id)
    assert (
        client.post(f"/api/v1/vivas/{viva.id}/start", headers=viva_headers(client, tab)).status_code
        == 200
    )
    assert (
        client.get(
            f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, tab, write=False)
        ).status_code
        == 200
    )

    # Reloads 1, 2, 3 (each spaced past the 5s retry dedup window) move the viva to interrupted.
    for expected in (1, 2, 3):
        for ev in db_session.scalars(
            select(IntegrityEvent).where(
                IntegrityEvent.session_id == viva.id,
                IntegrityEvent.type == "reload",
            )
        ).all():
            ev.at = ev.at - timedelta(seconds=10)
        db_session.commit()
        tab = attach_viva(client, viva.id)
        db_session.refresh(viva)
        assert viva.interruptions == expected
        assert viva.state == "interrupted"

    # 4th interruption pauses the viva and commits BEFORE returning 409 conflict.
    for ev in db_session.scalars(
        select(IntegrityEvent).where(
            IntegrityEvent.session_id == viva.id,
            IntegrityEvent.type == "reload",
        )
    ).all():
        ev.at = ev.at - timedelta(seconds=10)
    db_session.commit()
    fourth = client.post(f"/api/v1/vivas/{viva.id}/attach", headers=csrf_headers(client))
    assert fourth.status_code == 409
    assert fourth.json()["error"]["code"] == "conflict"

    db_session.expire_all()
    fresh = db_session.get(VivaSession, viva.id)
    assert fresh is not None
    assert fresh.state == "paused"
    assert fresh.paused_reason == "interruptions"
    assert fresh.paused_at is not None
    assert fresh.active_tab_token is None
    assert fresh.interruptions == 4

    reload_events = db_session.scalars(
        select(IntegrityEvent).where(
            IntegrityEvent.session_id == viva.id,
            IntegrityEvent.type == "reload",
        )
    ).all()
    assert len(reload_events) == 4
    assert all(e.source == "server" for e in reload_events)

    # Staff review list (L10) and detail (L11) now offer Continue (`can_continue: true`).
    sign_in(client, lecturer)
    viva_list = client.get(f"/api/v1/assignments/{assignment.id}/vivas")
    assert viva_list.status_code == 200
    row = viva_list.json()["items"][0]
    assert row["status"] == "paused"
    assert row["paused"] == {"reason": "interruptions", "question": 1}
    assert row["can_continue"] is True

    review = client.get(f"/api/v1/vivas/{viva.id}/review")
    assert review.status_code == 200
    assert review.json()["can_continue"] is True
    assert review.json()["paused"] == {"reason": "interruptions", "question": 1}


def test_continue_shifts_open_turn_deadline_immediately_resets_interruptions_and_validates_clip(
    db_session: Session, test_settings: Settings, tmp_path: object
) -> None:
    """Verify the full pause -> continue -> return flow:
    - Continue moves paused -> interrupted, shifts open turn answer_deadline by
      (continue_time - paused_at) immediately, clears paused_at & paused_reason,
      resets interruptions to 0 (recording the old count in AuditLog.before).
    - Return /attach after Continue does not add an interruption, and gives back the
      time the student was away since Continue.
    - A saved_before_reload clip is checked against the shifted deadline.
    - After Continue, the student gets 3 reloads again; the 4th pauses again.
    """
    t0 = datetime.now(UTC)
    lecturer, _, student, assignment, viva, questions = _setup_viva(
        db_session,
        state="question_shown",
        closes_at=t0 + timedelta(hours=2),
        started_at=t0 - timedelta(minutes=1),
    )
    tab = viva_service.attach_tab(db_session, student, viva.id, now=t0).tab_token
    first = viva_service.get_next_turn(db_session, student, viva.id, tab_token=tab, now=t0)
    assert first.turn is not None
    prompt = db_session.get(Turn, first.turn.id)
    assert prompt is not None
    original_deadline = prompt.answer_deadline
    assert original_deadline is not None

    # Pause on 4th interruption with 60 seconds left on Q1.
    paused_at = original_deadline - timedelta(seconds=60)
    viva.interruptions = 3
    db_session.commit()
    with pytest.raises(AppError) as pause_err:
        viva_service.attach_tab(db_session, student, viva.id, now=paused_at)
    assert pause_err.value.code == "conflict"

    # Lecturer continues 5 minutes later: deadline shifts immediately by 5 minutes,
    # paused_at is cleared, and interruptions resets to 0.
    continued_at = paused_at + timedelta(minutes=5)
    expected_shifted = continued_at + timedelta(seconds=60)
    review_service.continue_viva(db_session, lecturer, viva.id, now=continued_at)
    db_session.refresh(viva)
    db_session.refresh(prompt)
    assert viva.state == "interrupted"
    assert viva.paused_reason is None
    assert viva.paused_at is None
    assert viva.active_tab_token is None
    assert viva.interruptions == 0
    assert prompt.answer_deadline == expected_shifted

    audit = db_session.scalar(
        select(AuditLog).where(
            AuditLog.entity == "VivaSession",
            AuditLog.entity_id == viva.id,
            AuditLog.action == "continue",
        )
    )
    assert audit is not None
    assert audit.actor_id == lecturer.id
    assert audit.before["state"] == "paused"
    assert audit.before["interruptions"] == 4
    assert audit.after == {"state": "interrupted", "interruptions": 0}

    # Student returns 20 seconds after Continue and still has their 60 seconds.
    return_at = continued_at + timedelta(seconds=20)
    expected_shifted = return_at + timedelta(seconds=60)
    tab_after = viva_service.attach_tab(db_session, student, viva.id, now=return_at).tab_token
    db_session.refresh(viva)
    assert viva.interruptions == 0  # Return /attach does not add an interruption.

    resumed = viva_service.get_next_turn(
        db_session, student, viva.id, tab_token=tab_after, now=return_at
    )
    assert resumed.state == "question_shown"
    assert resumed.turn is not None
    assert resumed.turn.id == prompt.id
    assert resumed.timing is not None
    assert resumed.timing.answer_deadline == expected_shifted
    assert resumed.timing.seconds_left == 60

    # Check saved_before_reload clip against the SHIFTED deadline:
    # 1. Recorded AFTER shifted deadline -> rejected with 409 conflict.
    class _FakeUpload:
        filename = "answer.webm"
        content_type = "audio/webm"

        def __init__(self, data: bytes) -> None:
            self.file = __import__("io").BytesIO(data)

    audio_storage = LocalAudioStorage(tmp_path)  # type: ignore[arg-type]
    with pytest.raises(AppError) as late_err:
        viva_service.submit_answer(
            db_session,
            test_settings,
            audio_storage,
            student,
            viva.id,
            turn_id=prompt.id,
            audio_upload=_FakeUpload(FAKE_WEBM),
            saved_before_reload=True,
            recorded_at=expected_shifted + timedelta(seconds=5),
            tab_token=tab_after,
            now=expected_shifted + timedelta(seconds=20),
        )
    assert late_err.value.code == "conflict"

    # 2. Recorded AFTER original deadline but BEFORE shifted deadline -> ACCEPTED!
    recorded_in_shifted_window = expected_shifted - timedelta(seconds=15)
    assert recorded_in_shifted_window > original_deadline
    ans = viva_service.submit_answer(
        db_session,
        test_settings,
        audio_storage,
        student,
        viva.id,
        turn_id=prompt.id,
        audio_upload=_FakeUpload(FAKE_WEBM),
        saved_before_reload=True,
        recorded_at=recorded_in_shifted_window,
        tab_token=tab_after,
        now=expected_shifted + timedelta(seconds=20),
    )
    assert ans.turn_id == prompt.id
    db_session.refresh(viva)
    assert viva.state == "deciding"

    # After Continue reset interruptions to 0, reloads 1..3 of the next question succeed;
    # the 4th pauses again.
    second = viva_service.get_next_turn(
        db_session,
        student,
        viva.id,
        tab_token=tab_after,
        now=expected_shifted + timedelta(seconds=25),
    )
    assert second.turn is not None and second.turn.id != prompt.id
    for idx in (1, 2, 3):
        viva_service.attach_tab(
            db_session,
            student,
            viva.id,
            now=expected_shifted + timedelta(seconds=30 + idx * 10),
        )
        db_session.refresh(viva)
        assert viva.state == "interrupted"
        assert viva.interruptions == idx

    with pytest.raises(AppError) as fourth_after_continue:
        viva_service.attach_tab(
            db_session,
            student,
            viva.id,
            now=expected_shifted + timedelta(seconds=70),
        )
    assert fourth_after_continue.value.code == "conflict"
    db_session.refresh(viva)
    assert viva.state == "paused"
    assert viva.interruptions == 4


def test_continue_caps_shifted_deadline_at_grace_and_accepts_saved_clip_before_next(
    db_session: Session, test_settings: Settings, tmp_path: object
) -> None:
    """continue_viva() caps the shifted answer_deadline at the viva grace deadline and
    clears paused_at immediately; a saved clip uploaded before /next validates against it."""
    t0 = datetime.now(UTC)
    closes_at = t0 + timedelta(minutes=1)
    lecturer, _, student, assignment, viva, questions = _setup_viva(
        db_session,
        state="question_shown",
        closes_at=closes_at,
        started_at=t0 - timedelta(minutes=1),
    )
    grace_end = closes_at + timedelta(
        minutes=grace_minutes(Timings.from_settings(assignment.settings))
    )

    tab = viva_service.attach_tab(db_session, student, viva.id, now=t0).tab_token
    q1 = viva_service.get_next_turn(db_session, student, viva.id, tab_token=tab, now=t0)
    assert q1.turn is not None
    prompt1 = db_session.get(Turn, q1.turn.id)
    assert prompt1 is not None
    assert prompt1.answer_deadline is not None

    # Pause with 80s left on Q1, continue 30s before grace_end -> deadline caps at grace_end.
    paused_at = prompt1.answer_deadline - timedelta(seconds=80)
    viva.state = "paused"
    viva.paused_reason = "interruptions"
    viva.paused_at = paused_at
    viva.active_tab_token = None
    db_session.commit()

    continued_at = grace_end - timedelta(seconds=30)
    review_service.continue_viva(db_session, lecturer, viva.id, now=continued_at)
    db_session.refresh(viva)
    db_session.refresh(prompt1)
    assert viva.paused_at is None
    assert prompt1.answer_deadline == grace_end

    return_at = grace_end - timedelta(seconds=10)
    tab2 = viva_service.attach_tab(db_session, student, viva.id, now=return_at).tab_token

    class _FakeUpload:
        filename = "answer.webm"
        content_type = "audio/webm"

        def __init__(self, data: bytes) -> None:
            self.file = __import__("io").BytesIO(data)

    audio_storage = LocalAudioStorage(tmp_path)  # type: ignore[arg-type]
    out = viva_service.submit_answer(
        db_session,
        test_settings,
        audio_storage,
        student,
        viva.id,
        turn_id=prompt1.id,
        audio_upload=_FakeUpload(FAKE_WEBM),
        saved_before_reload=True,
        recorded_at=return_at - timedelta(seconds=5),
        tab_token=tab2,
        now=return_at,
    )
    assert out.turn_id == prompt1.id


def test_continue_does_not_revive_turn_already_expired_before_pause(
    db_session: Session,
) -> None:
    t0 = datetime.now(UTC)
    lecturer, _, student, _, viva, questions = _setup_viva(db_session, state="paused")
    prompt = create_turn(
        db_session, viva_session=viva, seq=1, kind="question", text=questions[0].text
    )
    prompt.question_id = questions[0].id
    prompt.shown_at = t0 - timedelta(minutes=5)
    prompt.answer_deadline = t0 - timedelta(minutes=2)
    viva.paused_reason = "interruptions"
    viva.paused_at = t0 - timedelta(minutes=1)  # Paused AFTER deadline already expired.
    db_session.commit()

    review_service.continue_viva(db_session, lecturer, viva.id, now=t0)
    tab = viva_service.attach_tab(
        db_session, student, viva.id, now=t0 + timedelta(seconds=30)
    ).tab_token
    nxt = viva_service.get_next_turn(
        db_session, student, viva.id, tab_token=tab, now=t0 + timedelta(seconds=30)
    )
    assert nxt.turn is not None
    assert nxt.turn.index == 2  # Q1 closed as no_answer instead of getting extra time.
    db_session.refresh(viva)
    assert viva.paused_at is None


def test_continue_when_all_served_turns_answered_moves_to_deciding_and_clears_paused_at(
    client: TestClient, db_session: Session
) -> None:
    now = datetime.now(UTC)
    _, tutor, student, _, viva, questions = _setup_viva(db_session, state="paused")
    q1 = create_turn(db_session, viva_session=viva, seq=1, kind="question", text=questions[0].text)
    q1.question_id = questions[0].id
    q1.shown_at = now - timedelta(minutes=4)
    q1.answer_deadline = now - timedelta(minutes=2)
    ans1 = create_turn(db_session, viva_session=viva, seq=2, kind="answer", text="Answer 1")
    ans1.question_id = questions[0].id
    ans1.reply_to_turn_id = q1.id
    viva.paused_reason = "interruptions"
    viva.paused_at = now - timedelta(minutes=1)
    viva.interruptions = 4
    db_session.commit()

    # Tutors are allowed to continue a viva (M1).
    sign_in(client, tutor)
    resp = client.post(f"/api/v1/vivas/{viva.id}/continue", headers=csrf_headers(client))
    assert resp.status_code == 204, resp.text

    db_session.refresh(viva)
    assert viva.state == "deciding"
    assert viva.paused_reason is None
    assert viva.paused_at is None
    assert viva.active_tab_token is None

    # Student returns, attaches without interruption, and gets Q2.
    sign_in(client, student)
    tab = attach_viva(client, viva.id)
    db_session.refresh(viva)
    assert viva.interruptions == 0
    nxt = client.get(
        f"/api/v1/vivas/{viva.id}/next", headers=viva_headers(client, tab, write=False)
    )
    assert nxt.status_code == 200
    assert nxt.json()["turn"]["index"] == 2


def test_continue_enforces_roles_state_and_grace_deadline(
    client: TestClient, db_session: Session
) -> None:
    now = datetime.now(UTC)
    lecturer, _, student, _, viva, _ = _setup_viva(db_session, state="paused")
    viva.paused_reason = "interruptions"
    viva.paused_at = now - timedelta(minutes=1)
    db_session.commit()

    other_lecturer = create_user(db_session, role="lecturer")
    create_course(db_session, owner=other_lecturer)

    # Student and another course's lecturer get 404.
    sign_in(client, student)
    assert (
        client.post(f"/api/v1/vivas/{viva.id}/continue", headers=csrf_headers(client)).status_code
        == 404
    )

    sign_in(client, other_lecturer)
    assert (
        client.post(f"/api/v1/vivas/{viva.id}/continue", headers=csrf_headers(client)).status_code
        == 404
    )

    # Lecturer succeeds once, and repeating on a non-paused viva gets 409 conflict.
    sign_in(client, lecturer)
    assert (
        client.post(f"/api/v1/vivas/{viva.id}/continue", headers=csrf_headers(client)).status_code
        == 204
    )
    again = client.post(f"/api/v1/vivas/{viva.id}/continue", headers=csrf_headers(client))
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "conflict"

    # Paused viva past grace deadline gets 409 viva_window_closed.
    lec2, _, _, _, overdue_viva, _ = _setup_viva(
        db_session, state="paused", closes_at=now - timedelta(hours=3)
    )
    overdue_viva.paused_reason = "interruptions"
    overdue_viva.paused_at = now - timedelta(hours=2)
    db_session.commit()

    sign_in(client, lec2)
    overdue = client.post(f"/api/v1/vivas/{overdue_viva.id}/continue", headers=csrf_headers(client))
    assert overdue.status_code == 409
    assert overdue.json()["error"]["code"] == "viva_window_closed"


def test_second_pause_before_next_shifts_each_paused_interval_accurately(
    db_session: Session,
) -> None:
    """Pause 1 -> Continue 1 -> Pause 2 before /next -> Continue 2 shifts only the two
    pauses, each until the student is back; the time between coming back and Pause 2
    still counts."""
    t0 = datetime.now(UTC)
    lecturer, _, student, _, viva, _ = _setup_viva(
        db_session,
        state="question_shown",
        closes_at=t0 + timedelta(hours=2),
        started_at=t0 - timedelta(minutes=1),
    )
    tab = viva_service.attach_tab(db_session, student, viva.id, now=t0).tab_token
    first = viva_service.get_next_turn(db_session, student, viva.id, tab_token=tab, now=t0)
    assert first.turn is not None
    prompt = db_session.get(Turn, first.turn.id)
    assert prompt is not None
    assert prompt.answer_deadline is not None

    # 1. Pause 1 on the 4th interruption with 60s left on Q1.
    paused_at_1 = prompt.answer_deadline - timedelta(seconds=60)
    viva.interruptions = 3
    db_session.commit()
    with pytest.raises(AppError) as first_pause:
        viva_service.attach_tab(db_session, student, viva.id, now=paused_at_1)
    assert first_pause.value.code == "conflict"

    # 2. Continue 1 shifts deadline to continued_1 + 60s, clears paused_at, resets interruptions.
    continued_1 = paused_at_1 + timedelta(minutes=5)
    review_service.continue_viva(db_session, lecturer, viva.id, now=continued_1)
    db_session.refresh(viva)
    db_session.refresh(prompt)
    assert viva.state == "interrupted"
    assert viva.paused_at is None
    assert viva.interruptions == 0
    assert prompt.answer_deadline == continued_1 + timedelta(seconds=60)

    # 3. Student is back at +1s and reloads 4 more times without calling /next -> Pause 2 at
    #    +30s (so 29s of the 60s were consumed while unpaused, leaving 31s remaining).
    viva_service.attach_tab(db_session, student, viva.id, now=continued_1 + timedelta(seconds=1))
    for step_s in (8, 16, 24):
        viva_service.attach_tab(
            db_session, student, viva.id, now=continued_1 + timedelta(seconds=step_s)
        )
    second_pause_at = continued_1 + timedelta(seconds=30)
    with pytest.raises(AppError) as second_pause:
        viva_service.attach_tab(db_session, student, viva.id, now=second_pause_at)
    assert second_pause.value.code == "conflict"

    db_session.refresh(viva)
    assert viva.state == "paused"
    assert viva.paused_reason == "interruptions"
    assert viva.interruptions == 4
    assert viva.paused_at == second_pause_at

    # 4. Continue 2 and the student's return shift the deadline -> return_at + 31s.
    continued_2 = second_pause_at + timedelta(minutes=4)
    review_service.continue_viva(db_session, lecturer, viva.id, now=continued_2)
    return_at = continued_2 + timedelta(seconds=5)
    final_tab = viva_service.attach_tab(db_session, student, viva.id, now=return_at).tab_token
    resumed = viva_service.get_next_turn(
        db_session, student, viva.id, tab_token=final_tab, now=return_at
    )
    assert resumed.state == "question_shown"
    assert resumed.turn is not None
    assert resumed.turn.id == prompt.id
    assert resumed.timing is not None
    assert resumed.timing.answer_deadline == return_at + timedelta(seconds=31)
    assert resumed.timing.seconds_left == 31

    db_session.refresh(viva)
    db_session.refresh(prompt)
    assert viva.paused_at is None
    assert prompt.answer_deadline == return_at + timedelta(seconds=31)
