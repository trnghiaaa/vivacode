"""Consent and declining consent (M9, ST2, PBI-10): POST /vivas/{id}/consent and
POST /vivas/{id}/decline-consent, on factory-made vivas (vivas open from week 7)."""

from datetime import UTC, datetime, timedelta, timezone
from typing import cast

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from tests.factories import (
    FAKE_WEBM,
    add_course_member,
    create_assignment,
    create_course,
    create_user,
    create_viva_session,
    csrf_headers,
    sign_in,
    webm_recording,
)

from vivacode.ai.router import LLMRouter
from vivacode.email import Mailer, MemoryBackend
from vivacode.errors import AppError
from vivacode.models import Accommodation, AuditLog, EmailLog, VivaSession
from vivacode.schemas.vivas import ConsentRequest
from vivacode.services import vivas as viva_service
from vivacode.services.audio import MAX_AUDIO_BYTES
from vivacode.viva.consent import CONSENT_VERSION

VIETNAM = timezone(timedelta(hours=7))


@pytest.fixture()
def outbox(client: TestClient) -> MemoryBackend:
    backend = MemoryBackend()
    cast(FastAPI, client.app).state.mailer = Mailer(
        backend=backend, frontend_url="http://localhost:3000"
    )
    return backend


class Setup:
    def __init__(self, db_session: Session, *, state: str = "ready", **window: datetime) -> None:
        now = datetime.now(UTC)
        self.owner = create_user(db_session, role="lecturer", display_name="Dr Ha")
        self.course = create_course(db_session, owner=self.owner, name="Software Project")
        add_course_member(db_session, course=self.course, user=self.owner, role="lecturer")
        self.co_owner = create_user(db_session, role="lecturer", display_name="Dr Minh")
        add_course_member(db_session, course=self.course, user=self.co_owner, role="lecturer")
        self.tutor = create_user(db_session, role="tutor", display_name="Tutor Lan")
        add_course_member(db_session, course=self.course, user=self.tutor, role="tutor")
        self.student = create_user(db_session, role="student", display_name="An Nguyen")
        add_course_member(db_session, course=self.course, user=self.student, role="student")
        opens = window.get("viva_opens_at", now - timedelta(days=1))
        self.assignment = create_assignment(
            db_session,
            course=self.course,
            title="Group project",
            deadline=opens - timedelta(days=1),
            viva_opens_at=opens,
            viva_closes_at=window.get("viva_closes_at", now + timedelta(days=6)),
        )
        self.viva = create_viva_session(
            db_session, assignment=self.assignment, user=self.student, state=state
        )


def _consent(
    client: TestClient, viva: VivaSession, version: str = CONSENT_VERSION
) -> httpx.Response:
    response: httpx.Response = client.post(
        f"/api/v1/vivas/{viva.id}/consent",
        json={"consent_version": version},
        headers=csrf_headers(client),
    )
    return response


def _decline(client: TestClient, viva: VivaSession) -> httpx.Response:
    response: httpx.Response = client.post(
        f"/api/v1/vivas/{viva.id}/decline-consent", headers=csrf_headers(client)
    )
    return response


def _audit(db_session: Session, viva: VivaSession) -> list[AuditLog]:
    return list(
        db_session.scalars(
            select(AuditLog).where(AuditLog.entity_id == viva.id).order_by(AuditLog.at)
        ).all()
    )


def _emails(db_session: Session, viva: VivaSession) -> list[EmailLog]:
    return list(
        db_session.scalars(
            select(EmailLog).where(EmailLog.related_id == viva.id).order_by(EmailLog.to_email)
        ).all()
    )


def _short_recorded_webm() -> bytes:
    """A short clip's bytes; the fake transcriber never decodes them."""
    return b"\x1aE\xdf\xa3fake webm audio bytes"


def _mic_check(
    client: TestClient,
    viva: VivaSession,
    *,
    data: bytes | None = None,
    content_type: str = "audio/webm",
) -> httpx.Response:
    return client.post(
        f"/api/v1/vivas/{viva.id}/mic-check",
        files={"file": ("mic-check.webm", data or _short_recorded_webm(), content_type)},
        headers=csrf_headers(client),
    )


def test_mic_check_transcribes_short_clip_and_decrements_tries(
    client: TestClient, db_session: Session
) -> None:
    setup = Setup(db_session)
    sign_in(client, setup.student)
    assert _consent(client, setup.viva).status_code == 200

    response = _mic_check(client, setup.viva)

    assert response.status_code == 200, response.text
    assert response.json() == {
        "id": str(setup.viva.id),
        "transcript": "Fake transcript.",
        "segments": [],
        "tries_left": 2,
    }
    db_session.refresh(setup.viva)
    assert setup.viva.mic_check_tries == 1
    assert setup.viva.mic_check_transcript == "Fake transcript."


def test_mic_check_stops_after_three_attempts_and_confirmation_is_stored(
    client: TestClient, db_session: Session
) -> None:
    setup = Setup(db_session)
    sign_in(client, setup.student)
    assert _consent(client, setup.viva).status_code == 200

    responses = [_mic_check(client, setup.viva) for _ in range(3)]
    assert [response.json()["tries_left"] for response in responses] == [2, 1, 0]
    exhausted = _mic_check(client, setup.viva)
    assert exhausted.status_code == 409
    assert exhausted.json()["error"]["code"] == "conflict"

    first_confirm = client.post(
        f"/api/v1/vivas/{setup.viva.id}/mic-check/confirm", headers=csrf_headers(client)
    )
    second_confirm = client.post(
        f"/api/v1/vivas/{setup.viva.id}/mic-check/confirm", headers=csrf_headers(client)
    )
    assert first_confirm.status_code == second_confirm.status_code == 200
    assert first_confirm.json() == second_confirm.json()
    db_session.refresh(setup.viva)
    assert setup.viva.mic_check_confirmed_at is not None


def test_mic_check_rejects_non_audio_and_files_over_five_mb(
    client: TestClient, db_session: Session
) -> None:
    setup = Setup(db_session)
    sign_in(client, setup.student)
    assert _consent(client, setup.viva).status_code == 200

    wrong_type = _mic_check(client, setup.viva, content_type="text/plain")
    too_large = _mic_check(
        client,
        setup.viva,
        data=b"0" * (MAX_AUDIO_BYTES + 1),
    )

    assert wrong_type.status_code == 422
    assert too_large.status_code == 413
    assert too_large.json()["error"]["code"] == "file_too_large"
    db_session.refresh(setup.viva)
    assert setup.viva.mic_check_tries == 0


def test_mic_check_before_consent_is_a_conflict(client: TestClient, db_session: Session) -> None:
    setup = Setup(db_session)
    sign_in(client, setup.student)

    response = _mic_check(client, setup.viva)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict"
    db_session.refresh(setup.viva)
    assert setup.viva.mic_check_tries == 0


def test_confirming_before_any_mic_check_is_a_conflict(
    client: TestClient, db_session: Session
) -> None:
    setup = Setup(db_session)
    sign_in(client, setup.student)
    assert _consent(client, setup.viva).status_code == 200

    response = client.post(
        f"/api/v1/vivas/{setup.viva.id}/mic-check/confirm", headers=csrf_headers(client)
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict"
    db_session.refresh(setup.viva)
    assert setup.viva.mic_check_confirmed_at is None


def test_mic_check_outside_the_window_is_refused(client: TestClient, db_session: Session) -> None:
    now = datetime.now(UTC)
    setup = Setup(
        db_session,
        state="mic_check",
        viva_opens_at=now - timedelta(days=7),
        viva_closes_at=now - timedelta(minutes=1),
    )
    setup.viva.consent_at = now - timedelta(days=6)
    setup.viva.consent_version = CONSENT_VERSION
    db_session.commit()
    sign_in(client, setup.student)

    response = _mic_check(client, setup.viva)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "viva_window_closed"
    db_session.refresh(setup.viva)
    assert setup.viva.mic_check_tries == 0


def test_failed_transcription_does_not_use_up_a_try(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup = Setup(db_session)
    sign_in(client, setup.student)
    assert _consent(client, setup.viva).status_code == 200

    class _FailingRouter:
        def transcribe(self, *args: object, **kwargs: object) -> None:
            raise AppError("ai_unavailable", "AI services are temporarily unavailable.")

    monkeypatch.setattr(viva_service, "get_router", lambda session, settings: _FailingRouter())

    response = _mic_check(client, setup.viva)

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "ai_unavailable"
    db_session.refresh(setup.viva)
    assert setup.viva.mic_check_tries == 0
    assert setup.viva.mic_check_transcript is None


# Consent


@pytest.mark.parametrize("state", ["ready", "consent"])
def test_consent_stores_time_and_version_and_moves_to_mic_check(
    client: TestClient, db_session: Session, state: str
) -> None:
    s = Setup(db_session, state=state)
    sign_in(client, s.student)
    before = datetime.now(UTC)

    response = _consent(client, s.viva)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == str(s.viva.id)
    assert body["state"] == "mic_check"
    assert body["consent"]["version"] == "2026-11-v1"
    given_at = datetime.fromisoformat(body["consent"]["given_at"])
    assert before - timedelta(seconds=1) <= given_at <= datetime.now(UTC) + timedelta(seconds=1)

    db_session.refresh(s.viva)
    assert s.viva.state == "mic_check"
    assert s.viva.consent_version == CONSENT_VERSION
    assert s.viva.consent_at == given_at
    [entry] = _audit(db_session, s.viva)
    assert entry.action == "consent"
    assert entry.actor_id == s.student.id
    assert entry.course_id == s.course.id
    assert entry.before == {"state": state}
    assert entry.after == {"state": "mic_check", "consent_version": CONSENT_VERSION}


def test_consent_twice_keeps_the_first_time_and_writes_one_audit_row(
    client: TestClient, db_session: Session
) -> None:
    s = Setup(db_session)
    sign_in(client, s.student)

    first = _consent(client, s.viva)
    second = _consent(client, s.viva)

    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert len(_audit(db_session, s.viva)) == 1


def test_consent_with_an_old_text_version_is_refused(
    client: TestClient, db_session: Session
) -> None:
    s = Setup(db_session)
    sign_in(client, s.student)

    response = _consent(client, s.viva, version="2025-01-v0")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict"
    assert "consent text has changed" in response.json()["error"]["message"]
    db_session.refresh(s.viva)
    assert s.viva.state == "ready"
    assert s.viva.consent_at is None
    assert _audit(db_session, s.viva) == []


@pytest.mark.parametrize("body", [{}, {"consent_version": ""}, {"consent_version": "v1", "x": 1}])
def test_consent_needs_a_version(
    client: TestClient, db_session: Session, body: dict[str, object]
) -> None:
    s = Setup(db_session)
    sign_in(client, s.student)

    response = client.post(
        f"/api/v1/vivas/{s.viva.id}/consent", json=body, headers=csrf_headers(client)
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


@pytest.mark.parametrize(
    "state",
    ["not_open", "question_shown", "submitted", "reviewed", "expired", "cancelled", "reset"],
)
def test_consent_in_the_wrong_state_is_a_conflict(
    client: TestClient, db_session: Session, state: str
) -> None:
    s = Setup(db_session, state=state)
    sign_in(client, s.student)

    response = _consent(client, s.viva)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict"
    db_session.refresh(s.viva)
    assert s.viva.state == state
    assert s.viva.consent_at is None


def test_consent_after_declining_is_allowed_while_the_window_is_open(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    s = Setup(db_session)
    sign_in(client, s.student)

    assert _decline(client, s.viva).status_code == 200
    response = _consent(client, s.viva)

    assert response.status_code == 200
    assert response.json()["state"] == "mic_check"
    assert [a.action for a in _audit(db_session, s.viva)] == ["decline_consent", "consent"]


# Who may consent


def test_another_students_viva_is_not_found(client: TestClient, db_session: Session) -> None:
    s = Setup(db_session)
    classmate = create_user(db_session, role="student")
    add_course_member(db_session, course=s.course, user=classmate, role="student")
    sign_in(client, classmate)

    assert _consent(client, s.viva).status_code == 404
    assert _decline(client, s.viva).json()["error"]["code"] == "not_found"
    db_session.refresh(s.viva)
    assert s.viva.state == "ready"


@pytest.mark.parametrize("who", ["owner", "tutor"])
def test_course_staff_cannot_consent_for_the_student(
    client: TestClient, db_session: Session, who: str
) -> None:
    s = Setup(db_session)
    sign_in(client, s.owner if who == "owner" else s.tutor)

    assert _consent(client, s.viva).status_code == 404
    assert _decline(client, s.viva).status_code == 404


def test_unknown_viva_is_not_found(client: TestClient, db_session: Session) -> None:
    s = Setup(db_session)
    sign_in(client, s.student)

    response = client.post(
        "/api/v1/vivas/00000000-0000-4000-8000-000000000000/consent",
        json={"consent_version": CONSENT_VERSION},
        headers=csrf_headers(client),
    )

    assert response.status_code == 404


def test_practice_viva_takes_no_consent_here(db_session: Session) -> None:
    student = create_user(db_session, role="student")
    viva = VivaSession(user_id=student.id, assignment_id=None, is_practice=True, state="ready")
    db_session.add(viva)
    db_session.commit()

    with pytest.raises(AppError) as caught:
        viva_service.give_consent(
            db_session, student, viva.id, ConsentRequest(consent_version=CONSENT_VERSION)
        )
    assert caught.value.code == "conflict"


# The viva window


def test_consent_before_the_window_opens_is_refused(
    client: TestClient, db_session: Session
) -> None:
    now = datetime.now(UTC)
    s = Setup(db_session, viva_opens_at=now + timedelta(hours=1))
    sign_in(client, s.student)

    response = _consent(client, s.viva)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "viva_window_closed"


def test_consent_and_decline_after_the_window_closes_are_refused(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    now = datetime.now(UTC)
    s = Setup(
        db_session,
        viva_opens_at=now - timedelta(days=7),
        viva_closes_at=now - timedelta(minutes=1),
    )
    sign_in(client, s.student)

    consent = _consent(client, s.viva)
    decline = _decline(client, s.viva)

    assert consent.status_code == decline.status_code == 409
    assert consent.json()["error"]["code"] == "viva_window_closed"
    assert decline.json()["error"]["code"] == "viva_window_closed"
    db_session.refresh(s.viva)
    assert s.viva.state == "ready"
    assert outbox.outbox == []
    assert _emails(db_session, s.viva) == []


def test_a_reset_attempts_later_deadline_keeps_the_window_open(
    client: TestClient, db_session: Session
) -> None:
    now = datetime.now(UTC)
    s = Setup(
        db_session,
        viva_opens_at=now - timedelta(days=7),
        viva_closes_at=now - timedelta(days=1),
    )
    s.viva.attempt = 2
    s.viva.deadline_override = now + timedelta(days=2)
    db_session.commit()
    sign_in(client, s.student)

    assert _consent(client, s.viva).status_code == 200


@pytest.mark.parametrize(
    ("at", "allowed"),
    [
        # The window opens at 09:00 and closes at 23:59 on 20 Jan 2027, Vietnam time.
        (datetime(2027, 1, 20, 9, 0, tzinfo=VIETNAM), True),
        (datetime(2027, 1, 20, 8, 59, 59, tzinfo=VIETNAM), False),
        (datetime(2027, 1, 20, 16, 58, 59, tzinfo=UTC), True),
        (datetime(2027, 1, 20, 23, 59, tzinfo=VIETNAM), False),
        (datetime(2027, 1, 20, 16, 59, tzinfo=UTC), False),
    ],
)
def test_window_edges_in_utc_and_vietnam_time(
    db_session: Session, at: datetime, allowed: bool
) -> None:
    s = Setup(
        db_session,
        viva_opens_at=datetime(2027, 1, 20, 2, 0, tzinfo=UTC),
        viva_closes_at=datetime(2027, 1, 20, 23, 59, tzinfo=VIETNAM),
    )
    payload = ConsentRequest(consent_version=CONSENT_VERSION)

    if allowed:
        result = viva_service.give_consent(db_session, s.student, s.viva.id, payload, now=at)
        assert result.state == "mic_check"
        assert result.consent.given_at == at
    else:
        with pytest.raises(AppError) as caught:
            viva_service.give_consent(db_session, s.student, s.viva.id, payload, now=at)
        assert caught.value.code == "viva_window_closed"


# Declining


def test_decline_emails_every_course_lecturer_once_with_an_email_log_row(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    s = Setup(db_session)
    sign_in(client, s.student)

    response = _decline(client, s.viva)

    assert response.status_code == 200, response.text
    assert response.json() == {
        "id": str(s.viva.id),
        "state": "declined",
        "consent": {"version": None, "given_at": None},
    }
    db_session.refresh(s.viva)
    assert s.viva.state == "declined"
    assert s.viva.consent_at is None

    lecturers = sorted([s.owner.email, s.co_owner.email])
    assert sorted(m.to for m in outbox.outbox) == lecturers
    assert all(s.tutor.email != m.to for m in outbox.outbox)
    message = outbox.outbox[0]
    assert message.subject == "An Nguyen did not consent to the viva for Group project"
    assert f"/assignments/{s.assignment.id}/vivas" in message.text

    rows = _emails(db_session, s.viva)
    assert [r.to_email for r in rows] == lecturers
    assert {(r.template, r.status, r.course_id) for r in rows} == {
        ("consent_declined", "sent", s.course.id)
    }
    [entry] = _audit(db_session, s.viva)
    assert entry.action == "decline_consent"
    assert entry.before == {"state": "ready"}
    assert entry.after == {"state": "declined"}


def test_declining_twice_sends_no_second_email(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    s = Setup(db_session)
    sign_in(client, s.student)

    first = _decline(client, s.viva)
    second = _decline(client, s.viva)

    assert first.status_code == second.status_code == 200
    assert second.json()["state"] == "declined"
    assert len(outbox.outbox) == 2
    assert len(_emails(db_session, s.viva)) == 2
    assert len(_audit(db_session, s.viva)) == 1


@pytest.mark.parametrize("state", ["mic_check", "not_open", "submitted", "expired"])
def test_decline_in_the_wrong_state_is_a_conflict_and_sends_nothing(
    client: TestClient, db_session: Session, outbox: MemoryBackend, state: str
) -> None:
    s = Setup(db_session, state=state)
    if state == "mic_check":
        s.viva.consent_at = datetime.now(UTC)
        s.viva.consent_version = CONSENT_VERSION
        db_session.commit()
    sign_in(client, s.student)

    response = _decline(client, s.viva)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict"
    db_session.refresh(s.viva)
    assert s.viva.state == state
    assert outbox.outbox == []
    assert _emails(db_session, s.viva) == []


def test_decline_still_succeeds_when_the_email_fails(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    outbox.fail_with = "Resend is down"
    s = Setup(db_session)
    sign_in(client, s.student)

    response = _decline(client, s.viva)

    assert response.status_code == 200
    assert {r.status for r in _emails(db_session, s.viva)} == {"failed"}
    db_session.refresh(s.viva)
    assert s.viva.state == "declined"


def test_lecturers_of_other_courses_get_no_email(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    s = Setup(db_session)
    other_course = create_course(db_session)
    outsider = create_user(db_session, role="lecturer")
    add_course_member(db_session, course=other_course, user=outsider, role="lecturer")
    sign_in(client, s.student)

    _decline(client, s.viva)

    assert outsider.email not in {m.to for m in outbox.outbox}


def test_extended_deadline_allows_consent_mic_check_and_decline(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    now = datetime.now(UTC)
    s = Setup(
        db_session,
        viva_opens_at=now - timedelta(days=5),
        viva_closes_at=now - timedelta(hours=1),
    )
    db_session.add(
        Accommodation(
            user_id=s.student.id,
            assignment_id=s.assignment.id,
            extended_until=now + timedelta(days=2),
        )
    )
    other_student = create_user(db_session, role="student", display_name="Binh Tran")
    add_course_member(db_session, course=s.course, user=other_student, role="student")
    other_viva = create_viva_session(
        db_session, assignment=s.assignment, user=other_student, state="ready"
    )
    db_session.add(
        Accommodation(
            user_id=other_student.id,
            assignment_id=s.assignment.id,
            extended_until=now + timedelta(days=2),
        )
    )
    db_session.commit()

    sign_in(client, s.student)
    viva_read = client.get(f"/api/v1/vivas/{s.viva.id}")
    assert viva_read.status_code == 200
    assert datetime.fromisoformat(viva_read.json()["closes_at"]) > now

    assert _consent(client, s.viva).status_code == 200
    mic = client.post(
        f"/api/v1/vivas/{s.viva.id}/mic-check",
        files={"file": ("mic.webm", FAKE_WEBM, "audio/webm")},
        headers=csrf_headers(client),
    )
    assert mic.status_code == 200, mic.text
    confirm = client.post(
        f"/api/v1/vivas/{s.viva.id}/mic-check/confirm",
        headers=csrf_headers(client),
    )
    assert confirm.status_code == 200, confirm.text

    sign_in(client, other_student)
    assert _decline(client, other_viva).status_code == 200
    assert len(outbox.outbox) == 2


def test_mic_check_logs_the_clips_length(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    logged: list[object] = []
    monkeypatch.setattr(
        LLMRouter, "_log_call", lambda _self, **values: logged.append(values["audio_seconds"])
    )
    setup = Setup(db_session)
    sign_in(client, setup.student)
    assert _consent(client, setup.viva).status_code == 200

    assert _mic_check(client, setup.viva, data=webm_recording(3)).status_code == 200

    assert logged == [3]
