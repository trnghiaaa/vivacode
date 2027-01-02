"""Integration tests for PBI-35 / M20: POST /vivas/{id}/reset, unseen question
enforcement (`is_seen`), `can_reset`, scoring-job race guard, email/student privacy,
and two-connection concurrency tests."""

import io
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker
from tests.factories import (
    FAKE_WEBM,
    add_course_member,
    add_team_member,
    create_assignment,
    create_course,
    create_job,
    create_question,
    create_repository,
    create_team,
    create_turn,
    create_user,
    create_viva_session,
    csrf_headers,
    sign_in,
)

from vivacode.ai.fake import FakeProvider
from vivacode.ai.provider import Transcript
from vivacode.config import Settings
from vivacode.email import Mailer, MemoryBackend
from vivacode.errors import AppError
from vivacode.jobs import JobFailure
from vivacode.models import (
    AnalysisFlag,
    Assignment,
    AuditLog,
    Course,
    EmailLog,
    Question,
    Score,
    Team,
    Turn,
    User,
    VivaSession,
)
from vivacode.schemas.assignments import default_assignment_settings
from vivacode.schemas.questions import OpenVivasRequest
from vivacode.schemas.reviews import ResetVivaRequest
from vivacode.services import question_approval as approval_service
from vivacode.services import reviews as review_service
from vivacode.services import scoring as scoring_service
from vivacode.services import vivas as viva_service
from vivacode.services.questions import is_seen
from vivacode.storage import LocalAudioStorage
from vivacode.viva.consent import CONSENT_VERSION
from vivacode.viva.deadlines import DEFAULT_RESET_WINDOW

_MIX: tuple[str, ...] = ("explain", "explain", "why", "why", "why", "what_if", "what_if", "trace")
_EXTRA_POOL: tuple[str, ...] = (
    "explain",
    "explain",
    "why",
    "why",
    "why",
    "what_if",
    "what_if",
    "trace",
)


@pytest.fixture()
def outbox(client: TestClient) -> MemoryBackend:
    backend = MemoryBackend()
    cast(FastAPI, client.app).state.mailer = Mailer(
        backend=backend, frontend_url="http://localhost:3000"
    )
    return backend


def _send(client: TestClient, method: str, path: str, body: Any = None) -> Any:
    return client.request(method, path, json=body, headers=csrf_headers(client))


def _seed_pool(
    db_session: Session,
    *,
    assignment: Assignment,
    student: User,
    now: datetime,
    include_extra_pool: bool = True,
) -> tuple[list[Question], list[Question]]:
    """Create 8 approved selected questions (matching default mix) and optionally 8
    valid unapproved `pool` questions matching the same mix."""
    selected: list[Question] = []
    for idx, q_type in enumerate(_MIX, start=1):
        selected.append(
            create_question(
                db_session,
                assignment=assignment,
                user=student,
                type=q_type,
                text=f"Selected Q{idx}: explain line {idx}?",
                status="selected",
                approved_at=now,
                passed=True,
            )
        )
    pool: list[Question] = []
    if include_extra_pool:
        for idx, q_type in enumerate(_EXTRA_POOL, start=1):
            pool.append(
                create_question(
                    db_session,
                    assignment=assignment,
                    user=student,
                    type=q_type,
                    text=f"Pool Q{idx}: explain line {idx + 20}?",
                    status="pool",
                    approved_at=None,
                    passed=True,
                )
            )
    return selected, pool


def _setup_course(
    db_session: Session,
    *,
    now: datetime | None = None,
    closes_delta: timedelta = timedelta(days=5),
    cap: int = 4,
) -> tuple[User, User, Course, Assignment, User]:
    current = now or datetime.now(UTC)
    lecturer = create_user(db_session, role="lecturer", display_name="Dr Reviewer")
    tutor = create_user(db_session, role="tutor", display_name="Tutor Staff")
    course = create_course(db_session, owner=lecturer)
    add_course_member(db_session, course=course, user=tutor, role="tutor")
    settings = default_assignment_settings()
    settings["concurrency_cap"] = cap
    closes_at = current + closes_delta
    opens_at = min(current - timedelta(days=1), closes_at - timedelta(days=1))
    assignment = create_assignment(
        db_session,
        course=course,
        deadline=opens_at - timedelta(days=1),
        viva_opens_at=opens_at,
        viva_closes_at=closes_at,
        settings=settings,
    )
    team = create_team(db_session, assignment=assignment, name="Team 1")
    student = create_user(db_session, role="student", display_name="An Student")
    add_course_member(db_session, course=course, user=student, role="student")
    add_team_member(db_session, team=team, user=student)
    return lecturer, tutor, course, assignment, student


def test_reset_auto_opens_when_approved_unseen_questions_suffice_and_hides_reason_from_student(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    """When the student saw 0 questions (e.g. expired before Q1), already-approved
    unseen questions satisfy the gate: Attempt 2 opens immediately in `ready`,
    sends `viva_reopened` email, writes AuditLog, keeps Attempt 1 read-only, and
    never exposes `reset_reason` or `reset_by` in StudentVivaOut/MyVivaOut/email."""
    now = datetime.now(UTC)
    lecturer, tutor, course, assignment, student = _setup_course(
        db_session, now=now, closes_delta=timedelta(days=-1)
    )
    selected, _ = _seed_pool(db_session, assignment=assignment, student=student, now=now)
    viva1 = create_viva_session(db_session, assignment=assignment, user=student, state="expired")
    db_session.commit()

    secret_note = "INTERNAL-REASON-MIC-CRASHED-XYZ"
    sign_in(client, tutor)
    resp = _send(
        client,
        "POST",
        f"/api/v1/vivas/{viva1.id}/reset",
        {"type": "technical", "note": secret_note},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["attempt"] == 2
    assert body["needs_questions"] is False
    new_id = uuid.UUID(body["id"])
    assert new_id != viva1.id

    # Window had already closed -> extended to at least now + DEFAULT_RESET_WINDOW (48h).
    returned_close = datetime.fromisoformat(body["closes_at"])
    assert returned_close >= now + DEFAULT_RESET_WINDOW - timedelta(seconds=5)

    db_session.expire_all()
    old = db_session.get(VivaSession, viva1.id)
    new = db_session.get(VivaSession, new_id)
    assert old is not None and new is not None
    assert old.state == "reset"
    assert old.reset_type == "technical"
    assert old.reset_reason == secret_note
    assert old.reset_by == tutor.id
    assert new.state == "ready"
    assert new.attempt == 2
    assert new.deadline_override == returned_close
    assert all(
        q.status == "selected" and q.approved_at is not None and not is_seen(q)
        for q in [db_session.get(Question, q.id) for q in selected]
        if q is not None
    )

    # AuditLog written in the same transaction.
    audit = db_session.scalar(
        select(AuditLog).where(
            AuditLog.course_id == course.id,
            AuditLog.entity == "VivaSession",
            AuditLog.entity_id == viva1.id,
            AuditLog.action == "reset",
        )
    )
    assert audit is not None
    assert audit.actor_id == tutor.id
    assert audit.before == {"state": "expired"}
    assert audit.after is not None
    assert audit.after["reason"] == "technical"
    assert audit.after["new_session_id"] == str(new_id)
    assert audit.after["needs_questions"] is False
    # Staff reset notes never go into AuditLog (privacy rule, M18).
    assert secret_note not in repr(audit.after)

    # Email sent without reset_reason or reset_by.
    assert len(outbox.outbox) == 1
    sent_email = outbox.outbox[0]
    assert sent_email.to == student.email
    assert secret_note not in sent_email.subject
    assert secret_note not in sent_email.text
    assert secret_note not in sent_email.html
    assert tutor.display_name not in sent_email.text
    assert tutor.display_name not in sent_email.html
    assert str(tutor.id) not in sent_email.text
    assert str(tutor.id) not in sent_email.html

    email_log = db_session.scalar(
        select(EmailLog).where(EmailLog.template == "viva_reopened", EmailLog.related_id == new_id)
    )
    assert email_log is not None and email_log.status == "sent"

    # Attempt 1 is read-only and cannot be reset again.
    again = _send(
        client,
        "POST",
        f"/api/v1/vivas/{viva1.id}/reset",
        {"type": "second_chance", "note": "Try resetting again"},
    )
    assert again.status_code == 409

    # Review page shows Attempt 1's reset metadata and can_reset=False on both ready & reset.
    review_new = client.get(f"/api/v1/vivas/{new_id}/review")
    assert review_new.status_code == 200
    rbody = review_new.json()
    assert rbody["can_reset"] is False
    assert [(a["number"], a["reset"]) for a in rbody["attempts"]] == [
        (2, None),
        (1, {"type": "technical", "note": secret_note, "by": tutor.display_name}),
    ]

    # Student views (GET /me/vivas, GET /vivas/current, GET /vivas/{id}) show reopened
    # and the new deadline, and NEVER leak reset_reason or reset_by.
    sign_in(client, student)
    for url in (
        "/api/v1/me/vivas",
        f"/api/v1/vivas/current?assignment={assignment.id}",
        f"/api/v1/vivas/{new_id}",
    ):
        sresp = client.get(url)
        assert sresp.status_code == 200, sresp.text
        raw = sresp.text
        assert secret_note not in raw
        assert str(tutor.id) not in raw
        assert "reset_reason" not in raw
        assert "reset_by" not in raw
        assert "reset_type" not in raw

    my_vivas = client.get("/api/v1/me/vivas").json()
    assert len(my_vivas) == 1
    assert my_vivas[0]["id"] == str(new_id)
    assert my_vivas[0]["status"] == "ready"
    assert my_vivas[0]["reopened"]["attempt"] == 2
    assert datetime.fromisoformat(my_vivas[0]["closes_at"]) == returned_close

    # Lecturer can still read Attempt 1 review (with can_reset=False).
    sign_in(client, lecturer)
    old_review = client.get(f"/api/v1/vivas/{viva1.id}/review")
    assert old_review.status_code == 200
    assert old_review.json()["can_reset"] is False


def test_reset_never_auto_approves_unapproved_pool_questions_and_allows_l9_reopen(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    """Even when enough valid unseen `pool` questions exist to fill the mix, reset
    must NOT auto-approve them: Attempt 2 stays `not_open` with `needs_questions=True`
    and no email until staff auto-select (excluding seen questions), approve, and open."""
    now = datetime.now(UTC)
    lecturer, _, _, assignment, student = _setup_course(
        db_session, now=now, closes_delta=timedelta(days=-1)
    )
    selected, pool = _seed_pool(
        db_session, assignment=assignment, student=student, now=now, include_extra_pool=True
    )
    viva1 = create_viva_session(
        db_session, assignment=assignment, user=student, state="submitted", started_at=now
    )
    # Mark Q1..Q4 as seen in Attempt 1 (3 via first_shown_at, 1 via Turn backfill).
    for q in selected[:3]:
        q.first_shown_at = now - timedelta(minutes=10)
    create_turn(
        db_session,
        viva_session=viva1,
        question_id=selected[3].id,
        seq=1,
        kind="question",
        text=selected[3].text,
    )
    db_session.commit()

    sign_in(client, lecturer)
    resp = _send(
        client,
        "POST",
        f"/api/v1/vivas/{viva1.id}/reset",
        {"type": "second_chance", "note": "Audio dropped midway."},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["attempt"] == 2
    assert body["needs_questions"] is True
    viva2_id = uuid.UUID(body["id"])
    assert len(outbox.outbox) == 0  # not emailed until Attempt 2 actually opens

    db_session.expire_all()
    viva2 = db_session.get(VivaSession, viva2_id)
    assert viva2 is not None and viva2.state == "not_open"
    seen_ids = {q.id for q in selected[:4]}
    for qid in seen_ids:
        qrow = db_session.get(Question, qid)
        assert qrow is not None
        assert is_seen(qrow)
        assert qrow.status == "pool"
        assert qrow.approved_at is None
    for q in pool:
        qrow = db_session.get(Question, q.id)
        assert qrow is not None and qrow.approved_at is None and qrow.status == "pool"

    # L9 is NOT frozen because Attempt 1 is `reset` and Attempt 2 is `not_open`.
    auto_resp = _send(
        client,
        "POST",
        f"/api/v1/students/{student.id}/questions/selection?assignment={assignment.id}",
        {"action": "auto"},
    )
    assert auto_resp.status_code == 200, auto_resp.text
    chosen_ids = {
        uuid.UUID(item["id"]) for item in auto_resp.json()["questions"] if item["selected"]
    }
    assert len(chosen_ids) == 8
    assert chosen_ids.isdisjoint(seen_ids)

    approve_resp = _send(
        client,
        "POST",
        f"/api/v1/students/{student.id}/questions/selection?assignment={assignment.id}",
        {"action": "approve"},
    )
    assert approve_resp.status_code == 200, approve_resp.text
    assert approve_resp.json()["status"] == "approved"

    # Even though assignment.viva_closes_at is in the past, Attempt 2's deadline_override
    # lets open_vivas() open it and send the `viva_reopened` email.
    open_resp = _send(
        client,
        "POST",
        f"/api/v1/assignments/{assignment.id}/vivas/open",
        {"student_ids": [str(student.id)]},
    )
    assert open_resp.status_code == 200, open_resp.text
    assert open_resp.json() == {"opened": 1}
    db_session.expire_all()
    viva2 = db_session.get(VivaSession, viva2_id)
    assert viva2 is not None and viva2.state == "ready"
    assert len(outbox.outbox) == 1
    assert "reopened" in outbox.outbox[0].subject.lower()
    assert "Audio dropped midway." not in outbox.outbox[0].text
    assert lecturer.display_name not in outbox.outbox[0].text

    # Student consents, completes mic check, starts Attempt 2, and gets an unseen question.
    viva2.state = "mic_check"
    viva2.consent_at = now
    viva2.consent_version = CONSENT_VERSION
    viva2.mic_check_confirmed_at = now
    db_session.commit()
    tab2 = viva_service.attach_tab(db_session, student, viva2_id, now=now).tab_token
    viva_service.start_viva(db_session, student, viva2_id, tab_token=tab2, now=now)
    first = viva_service.get_next_turn(db_session, student, viva2_id, tab_token=tab2, now=now)
    assert first.turn is not None
    turn_row = db_session.get(Turn, first.turn.id)
    assert turn_row is not None and turn_row.question_id not in seen_ids


def test_is_seen_blocks_selecting_approving_short_viva_and_opening_seen_questions(
    client: TestClient, db_session: Session
) -> None:
    """Every path that selects, approves, or opens questions uses `is_seen(question)`:
    change_question(), auto selection, approve, set_accommodation() and open_vivas()."""
    now = datetime.now(UTC)
    lecturer, _, _, assignment, student = _setup_course(db_session, now=now)
    team = db_session.scalar(select(Team).where(Team.assignment_id == assignment.id))
    assert team is not None
    selected, pool = _seed_pool(
        db_session, assignment=assignment, student=student, now=now, include_extra_pool=True
    )
    repo = create_repository(db_session, team=team, status="analysed")
    db_session.add(
        AnalysisFlag(
            repository_id=repo.id,
            user_id=student.id,
            type="low_contribution",
            detail="Low share.",
        )
    )
    # Mark Q1 as seen and move it to pool; keep Q2..Q8 selected (unseen), Attempt 1 reset.
    seen_q = selected[0]
    seen_q.first_shown_at = now - timedelta(hours=1)
    seen_q.status = "pool"
    seen_q.approved_at = None
    create_viva_session(db_session, assignment=assignment, user=student, state="reset", attempt=1)
    create_viva_session(
        db_session, assignment=assignment, user=student, state="not_open", attempt=2
    )
    db_session.commit()
    sign_in(client, lecturer)

    # 1. change_question(selected=True) refuses seen question.
    select_seen = _send(client, "PATCH", f"/api/v1/questions/{seen_q.id}", {"selected": True})
    assert select_seen.status_code == 409

    # 2. change_question(text=...) and drop refuse seen question.
    edit_seen = _send(
        client, "PATCH", f"/api/v1/questions/{seen_q.id}", {"text": "New question text?"}
    )
    assert edit_seen.status_code == 409
    drop_seen = _send(client, "PATCH", f"/api/v1/questions/{seen_q.id}", {"dropped": True})
    assert drop_seen.status_code == 409

    # 3. auto selection skips seen_q and picks only unseen questions.
    auto_resp = _send(
        client,
        "POST",
        f"/api/v1/students/{student.id}/questions/selection?assignment={assignment.id}",
        {"action": "auto"},
    )
    assert auto_resp.status_code == 200
    selected_ids = {uuid.UUID(q["id"]) for q in auto_resp.json()["questions"] if q["selected"]}
    assert seen_q.id not in selected_ids
    assert len(selected_ids) == 8

    # 4. approve refuses when a seen question is in the selection (forced directly in DB).
    replacement_explain = next(
        q for q in [*selected[1:], *pool] if q.id in selected_ids and q.type == seen_q.type
    )
    replacement_explain.status = "pool"
    seen_q.status = "selected"
    seen_q.approved_at = None
    db_session.commit()

    approve_seen = _send(
        client,
        "POST",
        f"/api/v1/students/{student.id}/questions/selection?assignment={assignment.id}",
        {"action": "approve"},
    )
    assert approve_seen.status_code == 409

    # 5. set_accommodation (short viva, 3..7 questions) refuses when a seen question is selected.
    other_selected = [
        q for q in [*selected[1:], *pool] if q.status == "selected" and q.id != seen_q.id
    ]
    unselected_for_short = other_selected[:2]
    for q in unselected_for_short:
        q.status = "pool"
    db_session.commit()
    short_resp = _send(
        client,
        "PUT",
        f"/api/v1/students/{student.id}/accommodation?assignment={assignment.id}",
        {"short_viva_questions": 6},
    )
    assert short_resp.status_code == 409

    # 6. open_vivas refuses even if a seen selected question already has approved_at set.
    for q in unselected_for_short:
        q.status = "selected"
    for q in [*selected, *pool]:
        qrow = db_session.get(Question, q.id)
        if qrow is not None and qrow.status == "selected":
            qrow.approved_at = now
    db_session.commit()
    open_seen = _send(
        client,
        "POST",
        f"/api/v1/assignments/{assignment.id}/vivas/open",
        {"student_ids": [str(student.id)]},
    )
    assert open_seen.status_code == 409


def test_reset_deadline_defaults_validation_and_roles(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    """Verify DEFAULT_RESET_WINDOW (48h) max rule, explicit closes_at, validation
    errors, forbidden states, and 404 for students/outsiders."""
    now = datetime.now(UTC)

    # Case A: assignment closes in 5 days (> 48h) -> keeps 5-day close, deadline_override None.
    lec_a, _, _, asgn_a, stu_a = _setup_course(db_session, now=now, closes_delta=timedelta(days=5))
    _seed_pool(db_session, assignment=asgn_a, student=stu_a, now=now, include_extra_pool=False)
    viva_a = create_viva_session(db_session, assignment=asgn_a, user=stu_a, state="expired")
    db_session.commit()

    # Student and outsider lecturer get 404.
    sign_in(client, stu_a)
    assert (
        _send(
            client,
            "POST",
            f"/api/v1/vivas/{viva_a.id}/reset",
            {"type": "technical", "note": "No access"},
        ).status_code
        == 404
    )
    outsider = create_user(db_session, role="lecturer")
    create_course(db_session, owner=outsider)
    db_session.commit()
    sign_in(client, outsider)
    assert (
        _send(
            client,
            "POST",
            f"/api/v1/vivas/{viva_a.id}/reset",
            {"type": "technical", "note": "Other course"},
        ).status_code
        == 404
    )

    # Validation errors: empty note, >500-char note, past closes_at, naive closes_at.
    sign_in(client, lec_a)
    bad_note = _send(
        client, "POST", f"/api/v1/vivas/{viva_a.id}/reset", {"type": "technical", "note": "   "}
    )
    assert bad_note.status_code == 422 and "note" in bad_note.json()["error"]["fields"]
    long_note = _send(
        client,
        "POST",
        f"/api/v1/vivas/{viva_a.id}/reset",
        {"type": "technical", "note": "x" * 501},
    )
    assert long_note.status_code == 422 and "note" in long_note.json()["error"]["fields"]
    past_close = _send(
        client,
        "POST",
        f"/api/v1/vivas/{viva_a.id}/reset",
        {
            "type": "technical",
            "note": "Past deadline",
            "closes_at": (now - timedelta(hours=1)).isoformat(),
        },
    )
    assert past_close.status_code == 422 and "closes_at" in past_close.json()["error"]["fields"]
    naive_close = _send(
        client,
        "POST",
        f"/api/v1/vivas/{viva_a.id}/reset",
        {"type": "technical", "note": "Naive tz", "closes_at": "2027-01-01T12:00:00"},
    )
    assert naive_close.status_code == 422 and "closes_at" in naive_close.json()["error"]["fields"]

    # Valid reset keeps 5-day close when > 48h.
    ok_a = _send(
        client,
        "POST",
        f"/api/v1/vivas/{viva_a.id}/reset",
        {"type": "second_chance", "note": "Keep existing close"},
    )
    assert ok_a.status_code == 200
    assert datetime.fromisoformat(ok_a.json()["closes_at"]) == asgn_a.viva_closes_at
    new_a = db_session.get(VivaSession, uuid.UUID(ok_a.json()["id"]))
    assert new_a is not None and new_a.deadline_override is None

    # Case B: assignment closes in 6 hours (< 48h) -> extends to now + 48h.
    lec_b, _, _, asgn_b, stu_b = _setup_course(db_session, now=now, closes_delta=timedelta(hours=6))
    _seed_pool(db_session, assignment=asgn_b, student=stu_b, now=now, include_extra_pool=False)
    viva_b = create_viva_session(db_session, assignment=asgn_b, user=stu_b, state="paused")
    db_session.commit()
    sign_in(client, lec_b)
    ok_b = _send(
        client,
        "POST",
        f"/api/v1/vivas/{viva_b.id}/reset",
        {"type": "technical", "note": "Near close"},
    )
    assert ok_b.status_code == 200
    close_b = datetime.fromisoformat(ok_b.json()["closes_at"])
    assert close_b >= now + DEFAULT_RESET_WINDOW - timedelta(seconds=5)
    new_b = db_session.get(VivaSession, uuid.UUID(ok_b.json()["id"]))
    assert new_b is not None and new_b.deadline_override == close_b

    # Case C: explicit future closes_at overrides default.
    lec_c, _, course_c, asgn_c, stu_c = _setup_course(
        db_session, now=now, closes_delta=timedelta(days=1)
    )
    _seed_pool(db_session, assignment=asgn_c, student=stu_c, now=now, include_extra_pool=False)
    viva_c = create_viva_session(db_session, assignment=asgn_c, user=stu_c, state="reviewed")
    db_session.commit()
    explicit = (now + timedelta(days=10)).replace(microsecond=0)
    sign_in(client, lec_c)
    ok_c = _send(
        client,
        "POST",
        f"/api/v1/vivas/{viva_c.id}/reset",
        {"type": "second_chance", "note": "Custom close", "closes_at": explicit.isoformat()},
    )
    assert ok_c.status_code == 200
    assert datetime.fromisoformat(ok_c.json()["closes_at"]) == explicit
    new_c = db_session.get(VivaSession, uuid.UUID(ok_c.json()["id"]))
    assert new_c is not None and new_c.deadline_override == explicit

    # Forbidden states return 409.
    team_c = db_session.scalar(select(Team).where(Team.assignment_id == asgn_c.id))
    assert team_c is not None
    for bad_state in ("not_open", "ready", "consent", "mic_check", "declined", "cancelled"):
        stu_x = create_user(db_session, role="student")
        add_course_member(db_session, course=course_c, user=stu_x, role="student")
        add_team_member(db_session, team=team_c, user=stu_x)
        vx = create_viva_session(db_session, assignment=asgn_c, user=stu_x, state=bad_state)
        db_session.commit()
        r = _send(
            client,
            "POST",
            f"/api/v1/vivas/{vx.id}/reset",
            {"type": "technical", "note": f"Cannot reset {bad_state}"},
        )
        assert r.status_code == 409, bad_state


def test_reset_frees_concurrency_slot_and_promotes_waiting_student(
    client: TestClient, db_session: Session
) -> None:
    """Resetting an active viva frees its concurrency slot and promotes the next
    waiting student immediately in the same transaction."""
    now = datetime.now(UTC)
    lecturer, _, course, assignment, stu1 = _setup_course(db_session, now=now, cap=1)
    team = db_session.scalar(select(Team).where(Team.assignment_id == assignment.id))
    assert team is not None
    stu2 = create_user(db_session, role="student", display_name="Binh Waiting")
    add_course_member(db_session, course=course, user=stu2, role="student")
    add_team_member(db_session, team=team, user=stu2)
    _seed_pool(db_session, assignment=assignment, student=stu1, now=now, include_extra_pool=False)
    _seed_pool(db_session, assignment=assignment, student=stu2, now=now, include_extra_pool=False)

    v1 = create_viva_session(db_session, assignment=assignment, user=stu1, state="mic_check")
    v1.consent_at = now
    v1.consent_version = CONSENT_VERSION
    v1.mic_check_confirmed_at = now
    v2 = create_viva_session(db_session, assignment=assignment, user=stu2, state="mic_check")
    v2.consent_at = now
    v2.consent_version = CONSENT_VERSION
    v2.mic_check_confirmed_at = now
    db_session.commit()

    tab1 = viva_service.attach_tab(db_session, stu1, v1.id, now=now).tab_token
    tab2 = viva_service.attach_tab(db_session, stu2, v2.id, now=now).tab_token
    viva_service.start_viva(db_session, stu1, v1.id, tab_token=tab1, now=now)
    viva_service.get_next_turn(db_session, stu1, v1.id, tab_token=tab1, now=now)
    viva_service.start_viva(db_session, stu2, v2.id, tab_token=tab2, now=now)
    db_session.refresh(v2)
    assert v2.state == "waiting" and v2.queue_position == 1

    sign_in(client, lecturer)
    resp = _send(
        client,
        "POST",
        f"/api/v1/vivas/{v1.id}/reset",
        {"type": "technical", "note": "Resetting active viva"},
    )
    assert resp.status_code == 200, resp.text
    db_session.expire_all()
    v1_ref = db_session.get(VivaSession, v1.id)
    v2_ref = db_session.get(VivaSession, v2.id)
    assert v1_ref is not None and v1_ref.state == "reset" and v1_ref.active_tab_token is None
    assert v2_ref is not None and v2_ref.state == "question_shown" and v2_ref.queue_position is None


def test_reset_refuses_active_scoring_job_allows_failed_and_scorer_skips_reset_viva(
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A viva in `scoring` with a queued/running score job cannot be reset (and shows
    `can_reset=False`); once the score job fails it can be reset; and `run_scoring_job()`
    re-checks `viva.state == 'scoring'` under lock before writing scores even if the
    viva moved to `reset` while the AI scoring call was in flight."""
    now = datetime.now(UTC)
    lecturer, _, course, assignment, stu1 = _setup_course(db_session, now=now)
    _seed_pool(db_session, assignment=assignment, student=stu1, now=now, include_extra_pool=False)
    viva = create_viva_session(db_session, assignment=assignment, user=stu1, state="scoring")
    job = create_job(
        db_session, course=course, job_type="score", target_id=viva.id, status="running"
    )
    db_session.commit()

    sign_in(client, lecturer)
    assert client.get(f"/api/v1/vivas/{viva.id}/review").json()["can_reset"] is False
    list_rows = client.get(f"/api/v1/assignments/{assignment.id}/vivas").json()["items"]
    assert list_rows[0]["can_reset"] is False
    refused = _send(
        client,
        "POST",
        f"/api/v1/vivas/{viva.id}/reset",
        {"type": "technical", "note": "Still scoring"},
    )
    assert refused.status_code == 409

    # Once the scoring job fails, can_reset flips True and reset succeeds.
    job.status = "failed"
    db_session.commit()
    assert client.get(f"/api/v1/vivas/{viva.id}/review").json()["can_reset"] is True
    ok = _send(
        client,
        "POST",
        f"/api/v1/vivas/{viva.id}/reset",
        {"type": "technical", "note": "Scoring job permanently failed"},
    )
    assert ok.status_code == 200

    # Verify scoring handler re-checks under lock if viva flips to `reset` mid-flight.
    stu2 = create_user(db_session, role="student")
    add_course_member(db_session, course=course, user=stu2, role="student")
    q_list, _ = _seed_pool(
        db_session, assignment=assignment, student=stu2, now=now, include_extra_pool=False
    )
    viva2 = create_viva_session(db_session, assignment=assignment, user=stu2, state="scoring")
    q_turn = create_turn(
        db_session,
        viva_session=viva2,
        question_id=q_list[0].id,
        seq=1,
        kind="question",
        text=q_list[0].text,
    )
    create_turn(
        db_session,
        viva_session=viva2,
        question_id=q_list[0].id,
        reply_to=q_turn,
        seq=2,
        kind="answer",
        text="It validates inputs first.",
    )
    db_session.commit()

    real_score_viva = scoring_service.score_viva

    def _score_while_viva_is_reset(*args: Any, **kwargs: Any) -> Any:
        result = real_score_viva(*args, **kwargs)
        viva2.state = "reset"
        db_session.flush()
        return result

    monkeypatch.setattr(scoring_service, "score_viva", _score_while_viva_is_reset)
    with pytest.raises(JobFailure):
        scoring_service.run_scoring_job(db_session, test_settings, viva2.id)
    db_session.refresh(viva2)
    assert viva2.state == "reset"
    assert db_session.scalars(select(Score).where(Score.session_id == viva2.id)).all() == []


class _FakeAudioUpload:
    filename = "answer.webm"
    content_type = "audio/webm"

    def __init__(self, data: bytes) -> None:
        self.file = io.BytesIO(data)


def test_two_staff_reset_same_viva_concurrently_creates_exactly_one_new_attempt(
    db_engine: Engine,
) -> None:
    """Real two-connection race: lecturer and tutor call reset_viva() at the same time;
    exactly one succeeds with attempt=2 and the other receives 409 conflict."""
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
            lecturer, tutor, _, assignment, student = _setup_course(setup_session, now=now)
            _seed_pool(
                setup_session,
                assignment=assignment,
                student=student,
                now=now,
                include_extra_pool=False,
            )
            viva1 = create_viva_session(
                setup_session, assignment=assignment, user=student, state="submitted"
            )
            setup_session.commit()
            lecturer_id, tutor_id = lecturer.id, tutor.id
            assignment_id, student_id, viva1_id = assignment.id, student.id, viva1.id

        barrier = threading.Barrier(2, timeout=10.0)
        outcomes: list[tuple[str, Any]] = []
        lock = threading.Lock()

        def _worker(staff_id: uuid.UUID, label: str) -> None:
            backend = MemoryBackend()
            mailer = Mailer(
                backend=backend,
                sender="VivaCode <noreply@vivacode.test>",
                frontend_url="http://localhost:3000",
            )
            with session_factory() as sess:
                staff = sess.get(User, staff_id)
                assert staff is not None
                barrier.wait()
                try:
                    out = review_service.reset_viva(
                        sess,
                        mailer,
                        staff,
                        viva1_id,
                        ResetVivaRequest(type="technical", note=f"Reset by {label}"),
                        now=now,
                    )
                    with lock:
                        outcomes.append(("ok", out.attempt))
                except AppError as exc:
                    with lock:
                        outcomes.append(("app_error", exc.code))
                except BaseException as exc:  # pragma: no cover
                    with lock:
                        outcomes.append(("unexpected", exc))

        t1 = threading.Thread(target=_worker, args=(lecturer_id, "lecturer"))
        t2 = threading.Thread(target=_worker, args=(tutor_id, "tutor"))
        t1.start()
        t2.start()
        t1.join(timeout=15.0)
        t2.join(timeout=15.0)
        assert not t1.is_alive() and not t2.is_alive()
        assert sorted(outcomes) == [("app_error", "conflict"), ("ok", 2)]

        with session_factory() as verify_session:
            vivas = list(
                verify_session.scalars(
                    select(VivaSession)
                    .where(
                        VivaSession.assignment_id == assignment_id,
                        VivaSession.user_id == student_id,
                    )
                    .order_by(VivaSession.attempt.asc())
                ).all()
            )
            assert [(v.attempt, v.state) for v in vivas] == [(1, "reset"), (2, "ready")]
    finally:
        assert (db_engine.url.database or "").endswith("_test")
        with session_factory() as cleanup_session:
            cleanup_session.execute(text('TRUNCATE TABLE "user" CASCADE'))
            cleanup_session.commit()


def test_reset_while_student_uploads_answer_does_not_deadlock(
    db_engine: Engine,
    test_settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real two-connection concurrency test: while the student's `submit_answer()` holds
    VivaSession across a slow transcription (updating VivaSession twice and triggering
    Postgres FK `FOR KEY SHARE` on Assignment), staff calling `reset_viva()` locks
    Assignment with `FOR NO KEY UPDATE` so neither request deadlocks."""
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
        return Transcript(text="I used a hash map for O(1) lookup.")

    monkeypatch.setattr(FakeProvider, "transcribe", _slow_transcribe)
    t0 = datetime.now(UTC)

    try:
        with session_factory() as setup_session:
            lecturer, _, _, assignment, student = _setup_course(setup_session, now=t0)
            _seed_pool(
                setup_session,
                assignment=assignment,
                student=student,
                now=t0,
                include_extra_pool=False,
            )
            viva1 = create_viva_session(
                setup_session,
                assignment=assignment,
                user=student,
                state="mic_check",
            )
            viva1.consent_at = t0
            viva1.consent_version = CONSENT_VERSION
            viva1.mic_check_confirmed_at = t0
            setup_session.commit()
            tab = viva_service.attach_tab(setup_session, student, viva1.id, now=t0).tab_token
            viva_service.start_viva(setup_session, student, viva1.id, tab_token=tab, now=t0)
            first = viva_service.get_next_turn(
                setup_session, student, viva1.id, tab_token=tab, now=t0
            )
            assert first.turn is not None
            lecturer_id, student_id, assignment_id = lecturer.id, student.id, assignment.id
            viva1_id, q1_turn_id = viva1.id, first.turn.id

        errors: list[BaseException] = []
        reset_out: list[Any] = []

        def _upload_answer() -> None:
            with session_factory() as sess:
                try:
                    u = sess.get(User, student_id)
                    assert u is not None
                    viva_service.submit_answer(
                        sess,
                        test_settings,
                        audio_storage,
                        u,
                        viva1_id,
                        turn_id=q1_turn_id,
                        audio_upload=_FakeAudioUpload(FAKE_WEBM),
                        tab_token=tab,
                        now=t0 + timedelta(seconds=10),
                    )
                except BaseException as exc:  # pragma: no cover
                    errors.append(exc)

        def _staff_reset() -> None:
            assert transcribe_started.wait(timeout=10.0)
            mailer = Mailer(
                backend=MemoryBackend(),
                sender="VivaCode <noreply@vivacode.test>",
                frontend_url="http://localhost:3000",
            )
            with session_factory() as sess:
                try:
                    lec = sess.get(User, lecturer_id)
                    assert lec is not None
                    out = review_service.reset_viva(
                        sess,
                        mailer,
                        lec,
                        viva1_id,
                        ResetVivaRequest(type="technical", note="Student mic failed mid-upload"),
                        now=t0 + timedelta(seconds=12),
                    )
                    reset_out.append(out)
                except BaseException as exc:  # pragma: no cover
                    errors.append(exc)

        t_upload = threading.Thread(target=_upload_answer)
        t_reset = threading.Thread(target=_staff_reset)
        t_upload.start()
        t_reset.start()
        assert transcribe_started.wait(timeout=10.0)
        # Let reset_viva acquire Assignment (FOR NO KEY UPDATE) and wait on VivaSession.
        time.sleep(0.15)
        release_transcribe.set()
        t_upload.join(timeout=15.0)
        t_reset.join(timeout=15.0)
        assert not t_upload.is_alive() and not t_reset.is_alive()
        assert errors == []
        assert len(reset_out) == 1
        assert reset_out[0].attempt == 2
        assert reset_out[0].needs_questions is True  # Q1 was already shown

        with session_factory() as verify_session:
            v1_row = verify_session.get(VivaSession, viva1_id)
            v2_row = verify_session.get(VivaSession, reset_out[0].id)
            assert v1_row is not None and v1_row.state == "reset"
            assert v2_row is not None and v2_row.state == "not_open" and v2_row.attempt == 2
            ans = verify_session.scalar(
                select(Turn).where(
                    Turn.session_id == viva1_id,
                    Turn.reply_to_turn_id == q1_turn_id,
                    Turn.kind == "answer",
                )
            )
            assert ans is not None and ans.text == "I used a hash map for O(1) lookup."
            assert (
                verify_session.scalar(
                    select(VivaSession.id).where(
                        VivaSession.assignment_id == assignment_id,
                        VivaSession.user_id == student_id,
                        VivaSession.attempt == 2,
                    )
                )
                == v2_row.id
            )
    finally:
        assert (db_engine.url.database or "").endswith("_test")
        with session_factory() as cleanup_session:
            cleanup_session.execute(text('TRUNCATE TABLE "user" CASCADE'))
            cleanup_session.commit()


def test_assignment_detail_unlocks_viva_open_after_reset_needing_questions(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    """GET /assignments/{id} excludes `reset` attempts from `viva_open` (L5/L9):
    after a reset where Attempt 2 stays `not_open`, `viva_open` is False until staff
    opens Attempt 2; when a reset auto-opens Attempt 2 in `ready`, `viva_open` is True."""
    now = datetime.now(UTC)
    lecturer, _, course, assignment, stu_needs_q = _setup_course(db_session, now=now)
    team = db_session.scalar(select(Team).where(Team.assignment_id == assignment.id))
    assert team is not None
    stu_auto_open = create_user(db_session, role="student", display_name="Binh AutoOpen")
    add_course_member(db_session, course=course, user=stu_auto_open, role="student")
    add_team_member(db_session, team=team, user=stu_auto_open)

    selected_a, _ = _seed_pool(
        db_session, assignment=assignment, student=stu_needs_q, now=now, include_extra_pool=True
    )
    selected_a[0].first_shown_at = now - timedelta(minutes=10)
    viva_a = create_viva_session(
        db_session, assignment=assignment, user=stu_needs_q, state="submitted", started_at=now
    )
    _seed_pool(
        db_session, assignment=assignment, student=stu_auto_open, now=now, include_extra_pool=False
    )
    viva_b = create_viva_session(
        db_session, assignment=assignment, user=stu_auto_open, state="expired"
    )
    db_session.commit()

    sign_in(client, lecturer)
    assert (
        _send(
            client,
            "POST",
            f"/api/v1/vivas/{viva_a.id}/reset",
            {"type": "technical", "note": "Needs new questions"},
        ).status_code
        == 200
    )
    assert (
        _send(
            client,
            "POST",
            f"/api/v1/vivas/{viva_b.id}/reset",
            {"type": "technical", "note": "Auto-opens immediately"},
        ).status_code
        == 200
    )

    detail = client.get(f"/api/v1/assignments/{assignment.id}")
    assert detail.status_code == 200, detail.text
    students_by_id = {uuid.UUID(s["id"]): s for s in detail.json()["students"]}
    assert students_by_id[stu_needs_q.id]["viva_open"] is False
    assert students_by_id[stu_auto_open.id]["viva_open"] is True
    assert detail.json()["progress"]["vivas_done"] == {"done": 0, "total": 1}

    # Select, approve, and open Attempt 2 -> viva_open flips back to True.
    assert (
        _send(
            client,
            "POST",
            f"/api/v1/students/{stu_needs_q.id}/questions/selection?assignment={assignment.id}",
            {"action": "auto"},
        ).status_code
        == 200
    )
    assert (
        _send(
            client,
            "POST",
            f"/api/v1/students/{stu_needs_q.id}/questions/selection?assignment={assignment.id}",
            {"action": "approve"},
        ).status_code
        == 200
    )
    open_resp = _send(
        client,
        "POST",
        f"/api/v1/assignments/{assignment.id}/vivas/open",
        {"student_ids": [str(stu_needs_q.id)]},
    )
    assert open_resp.status_code == 200 and open_resp.json() == {"opened": 1}

    detail_after = client.get(f"/api/v1/assignments/{assignment.id}").json()
    students_after = {uuid.UUID(s["id"]): s for s in detail_after["students"]}
    assert students_after[stu_needs_q.id]["viva_open"] is True
    assert detail_after["progress"]["vivas_done"] == {"done": 0, "total": 2}


def _viva_steps(client: TestClient, assignment: Assignment) -> tuple[str, str]:
    steps = client.get(f"/api/v1/assignments/{assignment.id}").json()["teams"][0]["steps"]
    return steps["vivas_done"], steps["reviewed"]


def test_a_reset_takes_the_teams_viva_steps_back_until_the_new_attempt_is_done(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    """L5 follows each member's newest attempt: the old one, read-only, no longer counts."""
    now = datetime.now(UTC)
    lecturer, _, course, assignment, student = _setup_course(db_session, now=now)
    team = db_session.scalar(select(Team).where(Team.assignment_id == assignment.id))
    teammate = create_user(db_session, role="student", display_name="Binh Student")
    add_course_member(db_session, course=course, user=teammate, role="student")
    add_team_member(db_session, team=team, user=teammate)
    selected, _ = _seed_pool(
        db_session, assignment=assignment, student=student, now=now, include_extra_pool=True
    )
    selected[0].first_shown_at = now - timedelta(minutes=10)
    viva = create_viva_session(
        db_session, assignment=assignment, user=student, state="reviewed", started_at=now
    )
    other_viva = create_viva_session(
        db_session, assignment=assignment, user=teammate, state="reviewed", started_at=now
    )
    db_session.commit()
    sign_in(client, lecturer)
    assert _viva_steps(client, assignment) == ("done", "done")

    _reset(client, viva.id)

    # The new attempt waits for questions, and is not open yet; the teammate's still counts.
    attempt = db_session.scalars(
        select(VivaSession).where(VivaSession.user_id == student.id, VivaSession.attempt == 2)
    ).one()
    assert attempt.state == "not_open"
    assert _viva_steps(client, assignment) == ("running", "running")

    for state, expected in (
        ("ready", ("running", "running")),
        ("submitted", ("done", "running")),
        ("reviewed", ("done", "done")),
    ):
        attempt.state = state
        db_session.commit()
        assert _viva_steps(client, assignment) == expected

    # Nobody has an opened viva once the teammate's is reset too and the new one is cancelled.
    other_viva.state, attempt.state = "reset", "cancelled"
    db_session.commit()
    assert _viva_steps(client, assignment) == ("not_started", "not_started")


def _reset(client: TestClient, viva_id: uuid.UUID, closes_at: datetime | None = None) -> Any:
    body: dict[str, Any] = {"type": "technical", "note": "Microphone failed"}
    if closes_at is not None:
        body["closes_at"] = closes_at.isoformat()
    response = _send(client, "POST", f"/api/v1/vivas/{viva_id}/reset", body)
    assert response.status_code == 200, response.text
    return response.json()


def _approve_unseen(client: TestClient, assignment: Assignment, student: User) -> None:
    """Auto-select and approve the student's unseen questions, as staff do on L9."""
    for action in ("auto", "approve"):
        response = _send(
            client,
            "POST",
            f"/api/v1/students/{student.id}/questions/selection?assignment={assignment.id}",
            {"action": action},
        )
        assert response.status_code == 200, response.text


def _open_at(
    db_session: Session,
    outbox: MemoryBackend,
    lecturer: User,
    assignment: Assignment,
    student: User,
    now: datetime,
) -> VivaSession:
    """Open the student's newest attempt at `now`, as a lecturer does on L5."""
    opened = approval_service.open_vivas(
        db_session,
        Mailer(backend=outbox, frontend_url="http://localhost:3000"),
        lecturer,
        assignment.id,
        OpenVivasRequest(student_ids=[student.id]),
        now=now,
    )
    assert opened.opened == 1
    db_session.expire_all()
    viva = db_session.scalar(
        select(VivaSession)
        .where(VivaSession.assignment_id == assignment.id, VivaSession.user_id == student.id)
        .order_by(VivaSession.attempt.desc())
        .limit(1)
    )
    assert viva is not None and viva.state == "ready"
    return viva


def _viva_with_a_seen_question(
    db_session: Session,
    *,
    now: datetime,
    closes_delta: timedelta,
    own_close: datetime | None = None,
) -> tuple[User, Assignment, User, VivaSession]:
    """A submitted viva whose reset needs questions: one selected question was seen."""
    lecturer, _, _, assignment, student = _setup_course(
        db_session, now=now, closes_delta=closes_delta
    )
    selected, _ = _seed_pool(db_session, assignment=assignment, student=student, now=now)
    selected[0].first_shown_at = now - timedelta(minutes=5)
    viva = create_viva_session(
        db_session,
        assignment=assignment,
        user=student,
        state="submitted",
        started_at=now,
    )
    viva.deadline_override = own_close
    db_session.commit()
    return lecturer, assignment, student, viva


def test_reopened_attempt_gets_48_hours_from_opening(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    """Without a chosen date, the 48-hour minimum starts when the attempt opens,
    even more than 48 hours after the reset."""
    now = datetime.now(UTC)
    lecturer, assignment, student, viva = _viva_with_a_seen_question(
        db_session, now=now, closes_delta=timedelta(days=-1)
    )
    sign_in(client, lecturer)
    result = _reset(client, viva.id)
    assert result["needs_questions"] is True
    pending = db_session.get(VivaSession, uuid.UUID(result["id"]), populate_existing=True)
    assert pending is not None and pending.deadline_override is None

    _approve_unseen(client, assignment, student)
    later = now + timedelta(hours=72)
    opened = _open_at(db_session, outbox, lecturer, assignment, student, later)
    assert opened.deadline_override == later + DEFAULT_RESET_WINDOW
    assert len(outbox.outbox) == 1
    assert "reopened" in outbox.outbox[0].subject.lower()


@pytest.mark.parametrize("closes_delta", [timedelta(days=-1), timedelta(days=3)])
def test_chosen_date_that_passed_before_opening_gives_way_to_the_default(
    client: TestClient, db_session: Session, outbox: MemoryBackend, closes_delta: timedelta
) -> None:
    """The attempt still opens, without moving the whole class's closing date: it gets
    48 hours from opening, unless the assignment closes later than that."""
    now = datetime.now(UTC)
    lecturer, assignment, student, viva = _viva_with_a_seen_question(
        db_session, now=now, closes_delta=closes_delta
    )
    class_close = assignment.viva_closes_at
    sign_in(client, lecturer)
    chosen = now + timedelta(hours=6)
    result = _reset(client, viva.id, chosen)
    assert datetime.fromisoformat(result["closes_at"]) == chosen

    _approve_unseen(client, assignment, student)
    later = now + timedelta(hours=12)
    opened = _open_at(db_session, outbox, lecturer, assignment, student, later)
    expected = max(class_close, later + DEFAULT_RESET_WINDOW)
    assert viva_service.effective_closes_at(opened, assignment, None) == expected
    assert assignment.viva_closes_at == class_close


def test_chosen_date_still_ahead_at_opening_is_used_as_it_is(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    """Staff chose it for this attempt, so it can be under 48 hours away, and before
    the assignment closes."""
    now = datetime.now(UTC)
    lecturer, assignment, student, viva = _viva_with_a_seen_question(
        db_session, now=now, closes_delta=timedelta(days=5)
    )
    sign_in(client, lecturer)
    chosen = now + timedelta(hours=20)
    _reset(client, viva.id, chosen)
    _approve_unseen(client, assignment, student)
    opened = _open_at(db_session, outbox, lecturer, assignment, student, now + timedelta(hours=10))
    assert opened.deadline_override == chosen


@pytest.mark.parametrize(
    ("own_close_hours", "opened_after_hours", "closes_after_hours"),
    [
        pytest.param(240, 1, 240, id="kept"),
        pytest.param(30, 24, 24 + 48, id="kept date nearly over: 48 hours from opening"),
        pytest.param(30, 72, 72 + 48, id="kept date passed: 48 hours from opening"),
    ],
)
def test_reset_without_a_date_keeps_the_later_date_the_student_had(
    client: TestClient,
    db_session: Session,
    outbox: MemoryBackend,
    own_close_hours: int,
    opened_after_hours: int,
    closes_after_hours: int,
) -> None:
    """A date chosen at an earlier reset outlives the next reset, also when the new
    attempt has to wait for questions."""
    now = datetime.now(UTC)
    own_close = now + timedelta(hours=own_close_hours)
    lecturer, assignment, student, viva = _viva_with_a_seen_question(
        db_session, now=now, closes_delta=timedelta(hours=2), own_close=own_close
    )
    sign_in(client, lecturer)
    result = _reset(client, viva.id)
    assert result["needs_questions"] is True
    assert datetime.fromisoformat(result["closes_at"]) >= own_close

    _approve_unseen(client, assignment, student)
    opened_at = now + timedelta(hours=opened_after_hours)
    opened = _open_at(db_session, outbox, lecturer, assignment, student, opened_at)
    assert opened.deadline_override == now + timedelta(hours=closes_after_hours)


def test_kept_date_survives_leaving_and_rejoining_the_team(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    now = datetime.now(UTC)
    own_close = now + timedelta(days=10)
    lecturer, assignment, student, viva = _viva_with_a_seen_question(
        db_session, now=now, closes_delta=timedelta(days=1), own_close=own_close
    )
    team = db_session.scalar(select(Team).where(Team.assignment_id == assignment.id))
    assert team is not None
    sign_in(client, lecturer)
    _reset(client, viva.id)
    members = f"/api/v1/teams/{team.id}/members"
    assert _send(client, "DELETE", f"{members}/{student.id}").status_code == 204
    assert _send(client, "POST", members, {"user_id": str(student.id)}).status_code == 204

    _approve_unseen(client, assignment, student)
    opened = _open_at(db_session, outbox, lecturer, assignment, student, now + timedelta(hours=1))
    assert opened.attempt == 3
    assert opened.deadline_override == own_close


def test_reset_without_a_date_never_closes_before_the_assignment(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    """An earlier date chosen for the old attempt was for that attempt only."""
    now = datetime.now(UTC)
    lecturer, _, _, assignment, student = _setup_course(
        db_session, now=now, closes_delta=timedelta(days=21)
    )
    _seed_pool(db_session, assignment=assignment, student=student, now=now)
    viva = create_viva_session(
        db_session,
        assignment=assignment,
        user=student,
        state="expired",
    )
    viva.deadline_override = now - timedelta(hours=1)
    db_session.commit()
    sign_in(client, lecturer)
    result = _reset(client, viva.id)
    assert result["needs_questions"] is False
    assert datetime.fromisoformat(result["closes_at"]) == assignment.viva_closes_at


def test_resetting_an_attempt_a_colleague_already_reset_says_so(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    now = datetime.now(UTC)
    lecturer, _, _, viva = _viva_with_a_seen_question(
        db_session, now=now, closes_delta=timedelta(days=5)
    )
    sign_in(client, lecturer)
    _reset(client, viva.id)
    again = _send(
        client, "POST", f"/api/v1/vivas/{viva.id}/reset", {"type": "technical", "note": "Late"}
    )
    assert again.status_code == 409
    assert again.json()["error"]["message"] == "A newer attempt already exists for this student."


def test_reset_refused_and_can_reset_false_for_student_removed_from_team_or_course(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    """A student removed from their team or from the course cannot be reset,
    must not receive a Viva reopened email, and shows `can_reset: false` on L10/L11."""
    now = datetime.now(UTC)
    lecturer, _, course, assignment, stu_left_team = _setup_course(db_session, now=now)
    team = db_session.scalar(select(Team).where(Team.assignment_id == assignment.id))
    assert team is not None
    stu_left_course = create_user(db_session, role="student", display_name="Binh LeftCourse")
    add_course_member(db_session, course=course, user=stu_left_course, role="student")
    add_team_member(db_session, team=team, user=stu_left_course)

    _seed_pool(
        db_session, assignment=assignment, student=stu_left_team, now=now, include_extra_pool=False
    )
    _seed_pool(
        db_session,
        assignment=assignment,
        student=stu_left_course,
        now=now,
        include_extra_pool=False,
    )
    viva_team = create_viva_session(
        db_session, assignment=assignment, user=stu_left_team, state="expired"
    )
    viva_course = create_viva_session(
        db_session, assignment=assignment, user=stu_left_course, state="expired"
    )
    db_session.commit()

    sign_in(client, lecturer)
    # Remove stu_left_team from the team (expired stays expired), and stu_left_course from course.
    assert (
        _send(client, "DELETE", f"/api/v1/teams/{team.id}/members/{stu_left_team.id}").status_code
        == 204
    )
    assert (
        _send(
            client, "DELETE", f"/api/v1/courses/{course.id}/members/{stu_left_course.id}"
        ).status_code
        == 204
    )

    # L10 list shows stu_left_team with team=None and can_reset=False.
    list_rows = {
        uuid.UUID(r["student"]["id"]): r
        for r in client.get(f"/api/v1/assignments/{assignment.id}/vivas").json()["items"]
    }
    assert stu_left_team.id in list_rows
    assert list_rows[stu_left_team.id]["team"] is None
    assert list_rows[stu_left_team.id]["can_reset"] is False
    assert stu_left_course.id not in list_rows

    # L11 review shows can_reset=False for both.
    assert client.get(f"/api/v1/vivas/{viva_team.id}/review").json()["can_reset"] is False
    assert client.get(f"/api/v1/vivas/{viva_course.id}/review").json()["can_reset"] is False

    # POST /vivas/{id}/reset is refused with 409 for both, with no new attempt and no email.
    for target_viva in (viva_team, viva_course):
        resp = _send(
            client,
            "POST",
            f"/api/v1/vivas/{target_viva.id}/reset",
            {"type": "technical", "note": "Should be refused"},
        )
        assert resp.status_code == 409
        attempts = db_session.scalars(
            select(VivaSession).where(
                VivaSession.assignment_id == assignment.id,
                VivaSession.user_id == target_viva.user_id,
            )
        ).all()
        assert len(attempts) == 1 and attempts[0].state == "expired"
    assert len(outbox.outbox) == 0


def test_open_vivas_opens_new_attempt_when_student_rejoins_team_after_reset_and_cancel(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    """If a student is reset (Attempt 1 `reset`, Attempt 2 `not_open`), removed from
    their team (Attempt 2 `cancelled`), and added back, `open_vivas()` looks at the
    newest attempt (`cancelled`) and opens Attempt 3 instead of silently skipping them."""
    now = datetime.now(UTC)
    lecturer, _, _, assignment, student = _setup_course(db_session, now=now)
    team = db_session.scalar(select(Team).where(Team.assignment_id == assignment.id))
    assert team is not None
    selected, _ = _seed_pool(
        db_session, assignment=assignment, student=student, now=now, include_extra_pool=True
    )
    selected[0].first_shown_at = now - timedelta(minutes=10)
    viva1 = create_viva_session(
        db_session, assignment=assignment, user=student, state="submitted", started_at=now
    )
    db_session.commit()

    sign_in(client, lecturer)
    reset_resp = _send(
        client,
        "POST",
        f"/api/v1/vivas/{viva1.id}/reset",
        {"type": "technical", "note": "Reset before removal"},
    )
    assert reset_resp.status_code == 200 and reset_resp.json()["needs_questions"] is True

    # Remove student from team -> Attempt 2 becomes cancelled.
    assert (
        _send(client, "DELETE", f"/api/v1/teams/{team.id}/members/{student.id}").status_code == 204
    )
    # Add student back to the team.
    assert (
        _send(
            client,
            "POST",
            f"/api/v1/teams/{team.id}/members",
            {"user_id": str(student.id)},
        ).status_code
        == 204
    )

    db_session.expire_all()
    attempts_before = list(
        db_session.scalars(
            select(VivaSession)
            .where(VivaSession.assignment_id == assignment.id, VivaSession.user_id == student.id)
            .order_by(VivaSession.attempt.asc())
        ).all()
    )
    assert [(v.attempt, v.state) for v in attempts_before] == [(1, "reset"), (2, "cancelled")]

    # L5/L9 sees viva_open=False so questions can be selected, approved, and opened.
    detail = client.get(f"/api/v1/assignments/{assignment.id}").json()
    student_row = next(s for s in detail["students"] if uuid.UUID(s["id"]) == student.id)
    assert student_row["viva_open"] is False

    assert (
        _send(
            client,
            "POST",
            f"/api/v1/students/{student.id}/questions/selection?assignment={assignment.id}",
            {"action": "auto"},
        ).status_code
        == 200
    )
    assert (
        _send(
            client,
            "POST",
            f"/api/v1/students/{student.id}/questions/selection?assignment={assignment.id}",
            {"action": "approve"},
        ).status_code
        == 200
    )

    open_resp = _send(
        client,
        "POST",
        f"/api/v1/assignments/{assignment.id}/vivas/open",
        {"student_ids": [str(student.id)]},
    )
    assert open_resp.status_code == 200, open_resp.text
    assert open_resp.json() == {"opened": 1}

    db_session.expire_all()
    attempts_after = list(
        db_session.scalars(
            select(VivaSession)
            .where(VivaSession.assignment_id == assignment.id, VivaSession.user_id == student.id)
            .order_by(VivaSession.attempt.asc())
        ).all()
    )
    assert [(v.attempt, v.state) for v in attempts_after] == [
        (1, "reset"),
        (2, "cancelled"),
        (3, "ready"),
    ]
    assert len(outbox.outbox) == 1
    assert "reopened" in outbox.outbox[0].subject.lower()
