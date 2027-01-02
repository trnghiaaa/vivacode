"""Integration and concurrency tests for invites (M1, P2, L3, PBI-06)."""

import base64
import logging
import re
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine, delete, select, text
from sqlalchemy.orm import Session
from tests.factories import (
    add_course_member,
    create_course,
    create_invite,
    create_user,
    csrf_headers,
    sign_in,
)

from vivacode.config import Settings
from vivacode.email import Mailer, MemoryBackend
from vivacode.email.backends import OutgoingEmail
from vivacode.errors import AppError
from vivacode.models import Course, CourseMember, EmailLog, Invite, User
from vivacode.schemas.invites import (
    AcceptInviteRequest,
    SendInvitesRequest,
    StaffInviteRequest,
)
from vivacode.services import invites as invite_service
from vivacode.services.password_reset import hash_token
from vivacode.services.passwords import verify_password

_INVITE_TOKEN_RE = re.compile(r"/invite/([A-Za-z0-9_\-]+)")
_VALID_PASSWORD = "Correct-Horse-Battery-99!"


@pytest.fixture()
def outbox(client: TestClient) -> MemoryBackend:
    backend = MemoryBackend()
    client.app.state.mailer = Mailer(backend=backend, frontend_url="http://localhost:3000")
    return backend


def _post(client: TestClient, path: str, body: Any = None) -> httpx.Response:
    return client.post(f"/api/v1{path}", json=body, headers=csrf_headers(client))


def _token_from_email(email: OutgoingEmail) -> str:
    match = _INVITE_TOKEN_RE.search(email.text)
    assert match is not None
    return match.group(1)


class _CommitTracker:
    """Track rows committed across real worker/concurrency sessions for teardown."""

    def __init__(self) -> None:
        self.course_ids: list[uuid.UUID] = []
        self.user_ids: list[uuid.UUID] = []
        self.emails: list[str] = []

    def cleanup(self, engine: Engine) -> None:
        db_name = engine.url.database or ""
        assert db_name.endswith("_test"), f"Refusing to clean non-test database: {db_name!r}"
        with Session(bind=engine) as cleanup_session:
            if self.course_ids:
                cleanup_session.execute(
                    delete(EmailLog).where(EmailLog.course_id.in_(self.course_ids))
                )
                cleanup_session.execute(delete(Invite).where(Invite.course_id.in_(self.course_ids)))
                cleanup_session.execute(
                    delete(CourseMember).where(CourseMember.course_id.in_(self.course_ids))
                )
                cleanup_session.execute(delete(Course).where(Course.id.in_(self.course_ids)))
            if self.emails:
                cleanup_session.execute(delete(EmailLog).where(EmailLog.to_email.in_(self.emails)))
                cleanup_session.execute(delete(User).where(User.email.in_(self.emails)))
            if self.user_ids:
                cleanup_session.execute(delete(User).where(User.id.in_(self.user_ids)))
            cleanup_session.commit()


# ---- Student invites ---------------------------------------------------------------------


def test_send_student_invites_single_and_batch_sends_emails_and_hashes_token(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    lecturer = create_user(db_session, role="lecturer", display_name="Dr. Lan")
    course = create_course(db_session, owner=lecturer, name="Software Project")
    s1 = create_user(db_session, role="student", password=None, display_name="An")
    s2 = create_user(db_session, role="student", password=None, display_name="Binh")
    add_course_member(db_session, course=course, user=s1, role="student", student_number="s1")
    add_course_member(db_session, course=course, user=s2, role="student", student_number="s2")
    sign_in(client, lecturer)

    resp = _post(
        client,
        f"/courses/{course.id}/invites",
        {"student_ids": [str(s1.id), str(s2.id), str(s1.id)]},
    )

    assert resp.status_code == 200
    assert resp.json() == {"sent": 2}
    assert len(outbox.outbox) == 2

    tokens = [_token_from_email(mail) for mail in outbox.outbox]
    for mail, raw_token in zip(outbox.outbox, tokens, strict=True):
        assert "/privacy" in mail.text
        assert "Dr. Lan" in mail.text
        assert "Software Project" in mail.text
        invite = db_session.scalar(select(Invite).where(Invite.email == mail.to))
        assert invite is not None
        assert invite.token_hash == hash_token(raw_token)
        assert invite.token_hash != raw_token
        log_row = db_session.scalar(
            select(EmailLog).where(
                EmailLog.related_id == invite.id,
                EmailLog.template == "student_invite",
            )
        )
        assert log_row is not None
        assert log_row.status == "sent"
        assert log_row.course_id == course.id


def test_send_student_invites_skips_already_joined_and_returns_real_count(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    joined = create_user(db_session, role="student", password=_VALID_PASSWORD)
    pending = create_user(db_session, role="student", password=None)
    add_course_member(db_session, course=course, user=joined, role="student")
    add_course_member(db_session, course=course, user=pending, role="student")
    sign_in(client, lecturer)

    resp = _post(
        client,
        f"/courses/{course.id}/invites",
        {"student_ids": [str(joined.id), str(pending.id)]},
    )
    assert resp.status_code == 200
    assert resp.json() == {"sent": 1}
    assert [mail.to for mail in outbox.outbox] == [pending.email]

    only_joined = _post(
        client,
        f"/courses/{course.id}/invites",
        {"student_ids": [str(joined.id)]},
    )
    assert only_joined.status_code == 200
    assert only_joined.json() == {"sent": 0}
    assert len(outbox.outbox) == 1


def test_send_student_invites_unknown_or_other_course_student_returns_not_found(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    other_course = create_course(db_session)
    outsider = create_user(db_session, role="student", password=None)
    add_course_member(db_session, course=other_course, user=outsider, role="student")
    sign_in(client, lecturer)

    resp = _post(client, f"/courses/{course.id}/invites", {"student_ids": [str(outsider.id)]})
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "not_found"
    assert outbox.outbox == []


def test_send_student_invites_mailer_failure_keeps_invite_and_returns_zero_sent(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    student = create_user(db_session, role="student", password=None)
    add_course_member(db_session, course=course, user=student, role="student")
    outbox.fail_with = "SMTP server unreachable"
    sign_in(client, lecturer)

    resp = _post(client, f"/courses/{course.id}/invites", {"student_ids": [str(student.id)]})

    assert resp.status_code == 200
    assert resp.json() == {"sent": 0}
    invite = db_session.scalar(select(Invite).where(Invite.course_id == course.id))
    assert invite is not None and invite.used_at is None
    log_row = db_session.scalar(select(EmailLog).where(EmailLog.related_id == invite.id))
    assert log_row is not None and log_row.status == "failed"


def test_send_student_invites_does_not_hold_course_lock_across_email_send(
    db_engine: Engine,
) -> None:
    tracker = _CommitTracker()
    lock_observations: list[tuple[bool, int]] = []

    class _LockInspectingBackend:
        def __init__(self, course_id: uuid.UUID, req_session: Session) -> None:
            self.course_id = course_id
            self.req_session = req_session
            self.outbox: list[OutgoingEmail] = []

        def send(self, email: OutgoingEmail) -> None:
            with Session(bind=db_engine) as probe:
                locks = probe.execute(
                    text(
                        """
                        SELECT count(*)
                        FROM pg_locks l
                        JOIN pg_class c ON l.relation = c.oid
                        WHERE c.relname = 'course'
                          AND l.mode IN ('RowExclusiveLock', 'ShareLock', 'ExclusiveLock')
                          AND l.granted
                        """
                    )
                ).scalar_one()
                lock_observations.append((self.req_session.in_transaction(), int(locks)))
            self.outbox.append(email)

    with Session(bind=db_engine, expire_on_commit=False) as setup_session:
        lecturer = create_user(setup_session, role="lecturer")
        course = create_course(setup_session, owner=lecturer)
        student = create_user(setup_session, role="student", password=None)
        add_course_member(setup_session, course=course, user=student, role="student")
        course_id = course.id
        lecturer_id = lecturer.id
        student_id = student.id
        tracker.course_ids.append(course_id)
        tracker.user_ids.extend([lecturer_id, student_id])
        tracker.emails.extend([lecturer.email, student.email])

    try:
        with Session(bind=db_engine, expire_on_commit=False) as req_session:
            req_lecturer = req_session.get(User, lecturer_id)
            assert req_lecturer is not None
            backend = _LockInspectingBackend(course_id, req_session)
            mailer = Mailer(backend=backend, frontend_url="http://localhost:3000")
            result = invite_service.send_student_invites(
                req_session,
                mailer,
                req_lecturer,
                course_id,
                SendInvitesRequest(student_ids=[student_id]),
            )
            assert result.sent == 1
            assert lock_observations == [(False, 0)]
    finally:
        tracker.cleanup(db_engine)


# ---- Staff invites -----------------------------------------------------------------------


def test_staff_invite_tutor_and_co_owner_sends_email_and_normalizes_email(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    lecturer = create_user(db_session, role="lecturer", display_name="Owner")
    course = create_course(db_session, owner=lecturer, name="Capstone")
    sign_in(client, lecturer)

    resp_tutor = _post(
        client,
        f"/courses/{course.id}/staff-invites",
        {"email": " Tutor.One@Example.EDU ", "role": "tutor"},
    )
    resp_lecturer = _post(
        client,
        f"/courses/{course.id}/staff-invites",
        {"email": "CoOwner@Example.EDU", "role": "lecturer"},
    )

    assert resp_tutor.status_code == 201
    assert resp_lecturer.status_code == 201
    assert resp_tutor.json() == resp_lecturer.json() == {"sent": 1}
    assert len(outbox.outbox) == 2
    assert outbox.outbox[0].to == "tutor.one@example.edu"
    assert "a tutor" in outbox.outbox[0].text
    assert "/privacy" in outbox.outbox[0].text
    assert outbox.outbox[1].to == "coowner@example.edu"
    assert "a lecturer" in outbox.outbox[1].text


def test_staff_invite_existing_member_student_or_duplicate_invite_errors(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer, code="ISYS2101")
    tutor = create_user(db_session, role="tutor")
    add_course_member(db_session, course=course, user=tutor, role="tutor")
    student = create_user(db_session, role="student")
    sign_in(client, lecturer)

    already_member = _post(
        client,
        f"/courses/{course.id}/staff-invites",
        {"email": tutor.email, "role": "tutor"},
    )
    assert already_member.status_code == 409
    assert tutor.email not in already_member.text

    student_err = _post(
        client,
        f"/courses/{course.id}/staff-invites",
        {"email": student.email, "role": "tutor"},
    )
    assert student_err.status_code == 422
    assert "email" in student_err.json()["error"]["fields"]

    first = _post(
        client,
        f"/courses/{course.id}/staff-invites",
        {"email": "newstaff@example.edu", "role": "tutor"},
    )
    assert first.status_code == 201

    duplicate = _post(
        client,
        f"/courses/{course.id}/staff-invites",
        {"email": "newstaff@example.edu", "role": "lecturer"},
    )
    assert duplicate.status_code == 409
    assert "newstaff@example.edu" not in duplicate.text


def test_staff_invite_expired_allows_reinvite_and_mailer_failure_keeps_invite(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    expired_time = datetime.now(UTC) - timedelta(days=1)
    invite, old_token = create_invite(
        db_session,
        course=course,
        email="late.staff@example.edu",
        role="tutor",
        expires_at=expired_time,
    )
    outbox.fail_with = "Resend 503"
    sign_in(client, lecturer)

    resp = _post(
        client,
        f"/courses/{course.id}/staff-invites",
        {"email": "late.staff@example.edu", "role": "lecturer"},
    )
    assert resp.status_code == 201
    assert resp.json() == {"sent": 0}
    db_session.expire_all()
    refreshed = db_session.get(Invite, invite.id)
    assert refreshed is not None
    assert refreshed.role == "lecturer"
    assert refreshed.token_hash != hash_token(old_token)
    assert refreshed.expires_at > datetime.now(UTC)
    assert client.get(f"/api/v1/invites/{old_token}").status_code == 404


# ---- Resend & Copy link ------------------------------------------------------------------


def test_resend_invite_invalidates_old_link_and_revives_expired_invite(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    invite, old_token = create_invite(
        db_session,
        course=course,
        email="student.resend@example.edu",
        role="student",
        expires_at=t0 - timedelta(hours=2),
    )

    mailer = Mailer(backend=outbox, frontend_url="http://localhost:3000")
    invite_service.resend_invite(db_session, mailer, lecturer, invite.id, now=t0)

    assert len(outbox.outbox) == 1
    new_token = _token_from_email(outbox.outbox[0])
    assert new_token != old_token

    db_session.expire_all()
    refreshed = db_session.get(Invite, invite.id)
    assert refreshed is not None
    assert refreshed.expires_at == t0 + timedelta(days=14)
    assert refreshed.token_hash == hash_token(new_token)

    assert client.get(f"/api/v1/invites/{old_token}").status_code == 404
    preview = invite_service.get_invite_preview(db_session, new_token, now=t0 + timedelta(days=1))
    assert preview.status == "open"


@pytest.mark.parametrize("role", ["student", "tutor", "lecturer"])
def test_resend_says_when_the_email_failed_and_the_link_can_be_copied_instead(
    client: TestClient, db_session: Session, outbox: MemoryBackend, role: str
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    invite, _ = create_invite(db_session, course=course, role=role)
    sign_in(client, lecturer)

    sent = _post(client, f"/invites/{invite.id}/resend")
    assert (sent.status_code, sent.json()) == (200, {"sent": 1})

    outbox.fail_with = "SMTP server unreachable"
    failed = _post(client, f"/invites/{invite.id}/resend")
    assert (failed.status_code, failed.json()) == (200, {"sent": 0})

    link = _post(client, f"/invites/{invite.id}/link")
    assert link.status_code == 200
    token = link.json()["url"].rsplit("/invite/", maxsplit=1)[1]
    preview = client.get(f"/api/v1/invites/{token}").json()
    assert (preview["status"], preview["role"]) == ("open", role)


def test_resend_and_copy_link_used_invite_returns_conflict(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    invite, _ = create_invite(
        db_session,
        course=course,
        role="student",
        used_at=datetime.now(UTC),
    )
    sign_in(client, lecturer)

    assert _post(client, f"/invites/{invite.id}/resend").status_code == 409
    assert _post(client, f"/invites/{invite.id}/link").status_code == 409


def test_create_invite_link_invalidates_emailed_link_and_sends_no_email(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    invite, old_token = create_invite(db_session, course=course, role="student")
    sign_in(client, lecturer)

    resp = _post(client, f"/invites/{invite.id}/link")
    assert resp.status_code == 200
    body = resp.json()
    assert body["url"].startswith("http://localhost:3000/invite/")
    assert outbox.outbox == []

    new_token = body["url"].rsplit("/invite/", maxsplit=1)[1]
    assert new_token != old_token
    assert client.get(f"/api/v1/invites/{old_token}").status_code == 404
    preview_resp = client.get(f"/api/v1/invites/{new_token}")
    assert preview_resp.status_code == 200
    assert preview_resp.json()["status"] == "open"


# ---- Preview (GET /invites/{token}) ------------------------------------------------------


def test_get_invite_preview_states_account_check_and_missing_inviter(
    client: TestClient, db_session: Session
) -> None:
    lecturer = create_user(db_session, role="lecturer", display_name="Prof. Minh")
    course = create_course(db_session, owner=lecturer, code="ISYS2101", name="Project")

    stub = create_user(db_session, role="student", password=None)
    add_course_member(db_session, course=course, user=stub, role="student")
    _, stub_token = create_invite(db_session, course=course, email=stub.email, role="student")

    existing = create_user(db_session, role="student", password=_VALID_PASSWORD)
    _, existing_token = create_invite(
        db_session, course=course, email=existing.email, role="student"
    )

    _, expired_token = create_invite(
        db_session,
        course=course,
        role="tutor",
        expires_at=datetime.now(UTC) - timedelta(seconds=1),
    )
    used_invite, used_token = create_invite(
        db_session,
        course=course,
        role="student",
        used_at=datetime.now(UTC) - timedelta(minutes=5),
    )
    used_invite.invited_by = None
    db_session.commit()

    stub_resp = client.get(f"/api/v1/invites/{stub_token}")
    assert stub_resp.status_code == 200
    assert stub_resp.json() == {
        "email": stub.email,
        "role": "student",
        "status": "open",
        "has_account": False,
        "course": {"id": str(course.id), "code": "ISYS2101", "name": "Project"},
        "inviter_name": "Prof. Minh",
    }

    existing_resp = client.get(f"/api/v1/invites/{existing_token}")
    assert existing_resp.status_code == 200
    assert existing_resp.json()["has_account"] is True

    expired_resp = client.get(f"/api/v1/invites/{expired_token}")
    assert expired_resp.status_code == 200
    assert expired_resp.json()["status"] == "expired"

    used_resp = client.get(f"/api/v1/invites/{used_token}")
    assert used_resp.status_code == 200
    assert used_resp.json()["status"] == "used"
    assert used_resp.json()["inviter_name"] is None

    unknown_resp = client.get("/api/v1/invites/not-a-real-token")
    assert unknown_resp.status_code == 404


# ---- Accept (POST /invites/{token}/accept) -----------------------------------------------


def test_accept_invite_new_student_completes_stub_sets_cookie_and_notifies(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    lecturer = create_user(db_session, role="lecturer", display_name="Prof. Lan")
    course = create_course(db_session, owner=lecturer, name="Capstone")
    stub = create_user(db_session, role="student", password=None, display_name="CSV Name")
    add_course_member(db_session, course=course, user=stub, role="student", student_number="s3901")
    invite, token = create_invite(
        db_session, course=course, email=stub.email, role="student", invited_by=lecturer
    )

    resp = _post(
        client,
        f"/invites/{token}/accept",
        {"display_name": "  Real Student Name ", "password": _VALID_PASSWORD},
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["id"] == str(stub.id)
    assert body["display_name"] == "Real Student Name"
    assert body["role"] == "student"
    assert "vivacode_session" in client.cookies

    me_resp = client.get("/api/v1/me")
    assert me_resp.status_code == 200
    assert me_resp.json()["id"] == str(stub.id)

    db_session.expire_all()
    refreshed_user = db_session.get(User, stub.id)
    assert refreshed_user is not None and refreshed_user.password_hash is not None
    assert verify_password(_VALID_PASSWORD, refreshed_user.password_hash)
    assert refreshed_user.email_verified_at is not None

    members = db_session.scalars(
        select(CourseMember).where(
            CourseMember.course_id == course.id, CourseMember.user_id == stub.id
        )
    ).all()
    assert len(members) == 1
    assert members[0].student_number == "s3901"

    refreshed_invite = db_session.get(Invite, invite.id)
    assert refreshed_invite is not None
    assert refreshed_invite.used_at is not None
    assert refreshed_invite.accepted_user_id == stub.id

    assert len(outbox.outbox) == 1
    accepted_mail = outbox.outbox[0]
    assert accepted_mail.to == lecturer.email
    assert "Real Student Name" in accepted_mail.text
    assert "/privacy" in accepted_mail.text

    # Re-using the same invite link fails with 409 conflict.
    again = _post(
        client,
        f"/invites/{token}/accept",
        {"password": _VALID_PASSWORD},
    )
    assert again.status_code == 409


def test_accept_invite_new_staff_respects_notification_prefs(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    lecturer.notification_prefs = {"invite_accepted": False}
    db_session.commit()
    course = create_course(db_session, owner=lecturer)
    _, token = create_invite(
        db_session,
        course=course,
        email="new.tutor@example.edu",
        role="tutor",
        invited_by=lecturer,
    )

    resp = _post(
        client,
        f"/invites/{token}/accept",
        {"display_name": "New Tutor", "password": _VALID_PASSWORD},
    )

    assert resp.status_code == 200
    assert resp.json()["role"] == "tutor"
    assert outbox.outbox == []


def test_accept_invite_existing_account_joins_with_password_and_keeps_name(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    other_course = create_course(db_session)
    existing = create_user(
        db_session,
        email="existing.student@example.edu",
        password=_VALID_PASSWORD,
        role="student",
        display_name="Original Name",
    )
    add_course_member(db_session, course=other_course, user=existing, role="student")

    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    _, token = create_invite(
        db_session,
        course=course,
        email=existing.email,
        role="student",
        invited_by=lecturer,
    )

    resp = _post(client, f"/invites/{token}/accept", {"password": _VALID_PASSWORD})

    assert resp.status_code == 200
    assert resp.json()["id"] == str(existing.id)
    assert resp.json()["display_name"] == "Original Name"
    assert len(outbox.outbox) == 1
    member = db_session.scalar(
        select(CourseMember).where(
            CourseMember.course_id == course.id, CourseMember.user_id == existing.id
        )
    )
    assert member is not None and member.role == "student"


def test_accept_invite_validation_errors_role_mismatch_and_csrf(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    course = create_course(db_session)
    _, token = create_invite(db_session, course=course, email="bad@example.edu", role="student")

    no_csrf = client.post(
        f"/api/v1/invites/{token}/accept",
        json={"display_name": "Valid Name", "password": _VALID_PASSWORD},
    )
    assert no_csrf.status_code == 403
    assert no_csrf.json()["error"]["code"] == "csrf_failed"

    bad = _post(
        client,
        f"/invites/{token}/accept",
        {"display_name": "   ", "password": "Password123"},
    )
    assert bad.status_code == 422
    assert set(bad.json()["error"]["fields"]) == {"display_name", "password"}

    # Invite stays open after validation error.
    assert client.get(f"/api/v1/invites/{token}").json()["status"] == "open"

    # Role mismatch: existing lecturer invited as student.
    staff = create_user(db_session, role="lecturer", password=_VALID_PASSWORD)
    _, mismatch_token = create_invite(db_session, course=course, email=staff.email, role="student")
    mismatch_resp = _post(
        client,
        f"/invites/{mismatch_token}/accept",
        {"password": _VALID_PASSWORD},
    )
    assert mismatch_resp.status_code == 409


def test_accept_invite_wrong_password_counts_toward_lockout_and_uses_dummy_hash(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    course = create_course(db_session)
    existing = create_user(
        db_session,
        email="lockout.invite@example.edu",
        password=_VALID_PASSWORD,
        role="student",
    )
    _, token = create_invite(db_session, course=course, email=existing.email, role="student")

    for expected_tries_left in (4, 3, 2, 1):
        resp = _post(client, f"/invites/{token}/accept", {"password": "wrong-password-123"})
        assert resp.status_code == 401
        assert resp.json()["error"]["code"] == "unauthenticated"
        assert str(expected_tries_left) in resp.json()["error"]["message"]

    fifth = _post(client, f"/invites/{token}/accept", {"password": "wrong-password-123"})
    assert fifth.status_code == 429
    assert fifth.json()["error"]["code"] == "rate_limited"
    assert fifth.headers["Retry-After"] == "60"

    # While locked, verify dummy hash path runs instead of real user hash.
    from vivacode.services import auth as auth_service

    seen_hashes: list[str] = []
    real_verify = auth_service.verify_password

    def _spy_verify(password: str, hashed: str) -> bool:
        seen_hashes.append(hashed)
        return real_verify(password, hashed)

    monkeypatch.setattr(auth_service, "verify_password", _spy_verify)
    sixth = _post(client, f"/invites/{token}/accept", {"password": _VALID_PASSWORD})
    assert sixth.status_code == 429
    assert int(sixth.headers["Retry-After"]) >= 1
    assert seen_hashes == [auth_service.get_dummy_password_hash()]


# ---- Parallel / Concurrency tests --------------------------------------------------------


def test_parallel_accept_same_invite_allows_exactly_one_success(db_engine: Engine) -> None:
    tracker = _CommitTracker()
    email = f"parallel.same.{uuid.uuid4().hex[:8]}@example.edu"
    tracker.emails.append(email)

    with Session(bind=db_engine, expire_on_commit=False) as setup_session:
        lecturer = create_user(setup_session, role="lecturer")
        course = create_course(setup_session, owner=lecturer)
        invite, raw_token = create_invite(
            setup_session,
            course=course,
            email=email,
            role="student",
            invited_by=lecturer,
        )
        course_id = course.id
        invite_id = invite.id
        tracker.course_ids.append(course_id)
        tracker.user_ids.append(lecturer.id)
        tracker.emails.append(lecturer.email)

    barrier = threading.Barrier(2, timeout=10)
    real_hash = invite_service.hash_password

    def _synchronized_hash(password: str) -> str:
        digest = real_hash(password)
        barrier.wait()
        return digest

    original_hash = invite_service.hash_password
    invite_service.hash_password = _synchronized_hash  # type: ignore[assignment]
    try:

        def _worker(name: str) -> tuple[str, uuid.UUID | str]:
            backend = MemoryBackend()
            mailer = Mailer(backend=backend, frontend_url="http://localhost:3000")
            with Session(bind=db_engine, expire_on_commit=False) as thread_session:
                try:
                    user = invite_service.accept_invite(
                        thread_session,
                        mailer,
                        raw_token,
                        AcceptInviteRequest(display_name=name, password=_VALID_PASSWORD),
                    )
                    return ("ok", user.id)
                except AppError as exc:
                    return (exc.code, exc.message)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(_worker, "First Runner"),
                pool.submit(_worker, "Second Runner"),
            ]
            results = [f.result(timeout=15) for f in futures]

        statuses = sorted(r[0] for r in results)
        assert statuses == ["conflict", "ok"]

        with Session(bind=db_engine) as verify_session:
            users = verify_session.scalars(select(User).where(User.email == email)).all()
            assert len(users) == 1
            members = verify_session.scalars(
                select(CourseMember).where(
                    CourseMember.course_id == course_id,
                    CourseMember.user_id == users[0].id,
                )
            ).all()
            assert len(members) == 1
            refreshed_invite = verify_session.get(Invite, invite_id)
            assert refreshed_invite is not None and refreshed_invite.used_at is not None
    finally:
        invite_service.hash_password = original_hash  # type: ignore[assignment]
        tracker.cleanup(db_engine)


def test_parallel_accept_same_email_different_courses_handles_unique_conflict_cleanly(
    db_engine: Engine,
) -> None:
    tracker = _CommitTracker()
    email = f"parallel.cross.{uuid.uuid4().hex[:8]}@example.edu"
    tracker.emails.append(email)

    with Session(bind=db_engine, expire_on_commit=False) as setup_session:
        lecturer = create_user(setup_session, role="lecturer")
        course_a = create_course(setup_session, owner=lecturer)
        course_b = create_course(setup_session, owner=lecturer)
        inv_a, tok_a = create_invite(
            setup_session, course=course_a, email=email, role="student", invited_by=lecturer
        )
        inv_b, tok_b = create_invite(
            setup_session, course=course_b, email=email, role="student", invited_by=lecturer
        )
        course_a_id = course_a.id
        course_b_id = course_b.id
        inv_a_id = inv_a.id
        inv_b_id = inv_b.id
        tracker.course_ids.extend([course_a_id, course_b_id])
        tracker.user_ids.append(lecturer.id)
        tracker.emails.append(lecturer.email)

    barrier = threading.Barrier(2, timeout=10)
    real_hash = invite_service.hash_password

    def _synchronized_hash(password: str) -> str:
        digest = real_hash(password)
        barrier.wait()
        return digest

    original_hash = invite_service.hash_password
    invite_service.hash_password = _synchronized_hash  # type: ignore[assignment]
    try:

        def _worker(tok: str) -> tuple[str, str]:
            backend = MemoryBackend()
            mailer = Mailer(backend=backend, frontend_url="http://localhost:3000")
            with Session(bind=db_engine, expire_on_commit=False) as thread_session:
                try:
                    user = invite_service.accept_invite(
                        thread_session,
                        mailer,
                        tok,
                        AcceptInviteRequest(display_name="Cross Course", password=_VALID_PASSWORD),
                    )
                    return ("ok", str(user.id))
                except AppError as exc:
                    return (exc.code, tok)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(_worker, tok_a), pool.submit(_worker, tok_b)]
            results = [f.result(timeout=15) for f in futures]

        assert sorted(r[0] for r in results) == ["conflict", "ok"]
        remaining_token = next(r[1] for r in results if r[0] == "conflict")

        # The losing invite remains open and can now be accepted as an existing account!
        with Session(bind=db_engine, expire_on_commit=False) as follow_up_session:
            mailer = Mailer(backend=MemoryBackend(), frontend_url="http://localhost:3000")
            joined = invite_service.accept_invite(
                follow_up_session,
                mailer,
                remaining_token,
                AcceptInviteRequest(password=_VALID_PASSWORD),
            )
            users = follow_up_session.scalars(select(User).where(User.email == email)).all()
            assert len(users) == 1
            assert joined.id == users[0].id
            memberships = follow_up_session.scalars(
                select(CourseMember).where(CourseMember.user_id == users[0].id)
            ).all()
            assert {m.course_id for m in memberships} == {course_a_id, course_b_id}
            refreshed_a = follow_up_session.get(Invite, inv_a_id)
            refreshed_b = follow_up_session.get(Invite, inv_b_id)
            assert refreshed_a is not None and refreshed_a.used_at is not None
            assert refreshed_b is not None and refreshed_b.used_at is not None
    finally:
        invite_service.hash_password = original_hash  # type: ignore[assignment]
        tracker.cleanup(db_engine)


# ---- Rate limit (100/course/hour) --------------------------------------------------------


def test_course_invite_rate_limit_counts_emailed_invites_excludes_link_and_resets_after_hour(
    db_session: Session,
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    other_course = create_course(db_session, owner=lecturer)

    students = [create_user(db_session, role="student", password=None) for _ in range(98)]
    for student in students:
        add_course_member(db_session, course=course, user=student, role="student")
    extra_student = create_user(db_session, role="student", password=None)
    add_course_member(db_session, course=course, user=extra_student, role="student")

    outbox = MemoryBackend()
    mailer = Mailer(backend=outbox, frontend_url="http://localhost:3000")
    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)

    # 98 student invites + 1 staff invite + 1 resend = 100
    res = invite_service.send_student_invites(
        db_session,
        mailer,
        lecturer,
        course.id,
        SendInvitesRequest(student_ids=[s.id for s in students]),
        now=t0,
    )
    assert res.sent == 98

    invite_service.create_staff_invite(
        db_session,
        mailer,
        lecturer,
        course.id,
        StaffInviteRequest(email="staff.limit@example.edu", role="tutor"),
        now=t0 + timedelta(minutes=5),
    )

    first_invite = db_session.scalar(
        select(Invite).where(Invite.course_id == course.id, Invite.role == "student")
    )
    assert first_invite is not None
    invite_service.resend_invite(
        db_session,
        mailer,
        lecturer,
        first_invite.id,
        now=t0 + timedelta(minutes=10),
    )

    # 101st emailed invite at T0 + 15m fails with rate_limited and Retry-After.
    # Backdate the committed EmailLog rows so the 1-hour sliding window math is deterministic.
    db_session.execute(
        text(
            "UPDATE email_log SET sent_at = :ts "
            "WHERE course_id = :cid AND template = 'student_invite'"
        ),
        {"ts": t0, "cid": course.id},
    )
    db_session.execute(
        text(
            "UPDATE email_log SET sent_at = :ts "
            "WHERE course_id = :cid AND template = 'staff_invite'"
        ),
        {"ts": t0 + timedelta(minutes=5), "cid": course.id},
    )
    db_session.commit()

    with pytest.raises(AppError) as exc_info:
        invite_service.create_staff_invite(
            db_session,
            mailer,
            lecturer,
            course.id,
            StaffInviteRequest(email="over.limit@example.edu", role="tutor"),
            now=t0 + timedelta(minutes=15),
        )
    assert exc_info.value.code == "rate_limited"
    assert exc_info.value.headers is not None
    assert int(exc_info.value.headers["Retry-After"]) == 2700

    # Student batch at the limit fails with rate_limited without sending or adding invites.
    before_count = len(outbox.outbox)
    with pytest.raises(AppError) as batch_exc:
        invite_service.send_student_invites(
            db_session,
            mailer,
            lecturer,
            course.id,
            SendInvitesRequest(student_ids=[extra_student.id]),
            now=t0 + timedelta(minutes=15),
        )
    assert batch_exc.value.code == "rate_limited"
    assert len(outbox.outbox) == before_count

    # Copy link is NOT counted and still works at the limit.
    link_settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://vivacode:vivacode@localhost:5433/vivacode_test",
        session_secret=SecretStr("test-secret"),
        token_encryption_key=SecretStr(
            base64.urlsafe_b64encode(b"test-token-encryption-key-32byte").decode("ascii")
        ),
        cron_secret=SecretStr("test-cron"),
        frontend_url="http://localhost:3000",
    )
    link = invite_service.create_invite_link(
        db_session,
        link_settings,
        lecturer,
        first_invite.id,
        now=t0 + timedelta(minutes=20),
    )
    assert link.url.startswith("http://localhost:3000/invite/")

    # Another course is unaffected.
    invite_service.create_staff_invite(
        db_session,
        mailer,
        lecturer,
        other_course.id,
        StaffInviteRequest(email="other.course@example.edu", role="tutor"),
        now=t0 + timedelta(minutes=20),
    )

    # After 1 hour passes from T0, the 98 slots at T0 expire and sending works again.
    res_after = invite_service.send_student_invites(
        db_session,
        mailer,
        lecturer,
        course.id,
        SendInvitesRequest(student_ids=[extra_student.id]),
        now=t0 + timedelta(minutes=61),
    )
    assert res_after.sent == 1


# ---- PII & secret hygiene ----------------------------------------------------------------


def test_invite_flows_never_log_or_leak_tokens_emails_or_passwords(
    client: TestClient,
    db_session: Session,
    outbox: MemoryBackend,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    lecturer = create_user(
        db_session,
        email="secret.lecturer@example.edu",
        role="lecturer",
        password=_VALID_PASSWORD,
    )
    course = create_course(db_session, owner=lecturer)
    student = create_user(
        db_session,
        email="secret.student@example.edu",
        role="student",
        password=None,
    )
    add_course_member(db_session, course=course, user=student, role="student")
    sign_in(client, lecturer)

    _post(client, f"/courses/{course.id}/invites", {"student_ids": [str(student.id)]})
    emailed_token = _token_from_email(outbox.outbox[-1])

    client.get(f"/api/v1/invites/{emailed_token}")
    invite_id = db_session.scalar(select(Invite.id).where(Invite.course_id == course.id))
    link_resp = _post(client, f"/invites/{invite_id}/link")
    copied_token = link_resp.json()["url"].rsplit("/invite/", maxsplit=1)[1]

    outbox.fail_with = "SMTP down for secret.student@example.edu"
    _post(
        client,
        f"/courses/{course.id}/staff-invites",
        {"email": "secret.staff@example.edu", "role": "tutor"},
    )
    outbox.fail_with = None

    client.cookies.clear()
    client.get(f"/api/v1/invites/{copied_token}")
    bad_accept = _post(
        client,
        f"/invites/{copied_token}/accept",
        {"display_name": " ", "password": "BadPassword123!"},
    )
    assert bad_accept.status_code == 422

    ok_accept = _post(
        client,
        f"/invites/{copied_token}/accept",
        {"display_name": "Secret Student", "password": _VALID_PASSWORD},
    )
    assert ok_accept.status_code == 200

    # Check server logs (excluding TestClient's own httpx client request logger) contain zero
    # raw tokens, emails, or passwords.
    combined_logs = "\n".join(
        record.getMessage() for record in caplog.records if not record.name.startswith("httpx")
    )
    for sensitive in (
        emailed_token,
        copied_token,
        "secret.lecturer@example.edu",
        "secret.student@example.edu",
        "secret.staff@example.edu",
        _VALID_PASSWORD,
        "BadPassword123!",
    ):
        assert sensitive not in combined_logs

    assert "secret.student@example.edu" not in bad_accept.text
    assert "BadPassword123!" not in bad_accept.text


# ---- L3 People & Member removal ----------------------------------------------------------


def test_people_shows_invite_statuses_and_pending_staff_entries(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    owner = create_user(db_session, role="lecturer", display_name="Owner")
    course = create_course(db_session, owner=owner)
    not_sent = create_user(db_session, role="student", password=None, display_name="An")
    sent_student = create_user(db_session, role="student", password=None, display_name="Binh")
    joined_student = create_user(
        db_session, role="student", password=_VALID_PASSWORD, display_name="Chi"
    )
    for idx, student in enumerate((not_sent, sent_student, joined_student), start=1):
        add_course_member(
            db_session, course=course, user=student, role="student", student_number=f"s{idx}"
        )

    sign_in(client, owner)
    _post(client, f"/courses/{course.id}/invites", {"student_ids": [str(sent_student.id)]})
    _post(
        client,
        f"/courses/{course.id}/staff-invites",
        {"email": "pending.coowner@example.edu", "role": "lecturer"},
    )
    _post(
        client,
        f"/courses/{course.id}/staff-invites",
        {"email": "pending.tutor@example.edu", "role": "tutor"},
    )

    people = client.get(f"/api/v1/courses/{course.id}/people").json()
    students_by_name = {s["name"]: s for s in people["students"]}
    assert students_by_name["An"]["invite_status"] == "not_sent"
    assert students_by_name["An"]["invite_id"] is None
    assert students_by_name["Binh"]["invite_status"] == "sent"
    assert students_by_name["Binh"]["invite_id"] is not None
    assert students_by_name["Binh"]["invite_sent_at"] is not None
    assert students_by_name["Chi"]["invite_status"] == "joined"

    staff_by_email = {s["email"]: s for s in people["staff"]}
    assert staff_by_email[owner.email]["role"] == "owner"
    assert staff_by_email[owner.email]["invite_status"] == "joined"
    assert staff_by_email["pending.coowner@example.edu"]["role"] == "co_owner"
    assert staff_by_email["pending.coowner@example.edu"]["display_name"] is None
    assert staff_by_email["pending.coowner@example.edu"]["invite_status"] == "sent"
    assert staff_by_email["pending.tutor@example.edu"]["role"] == "tutor"
    assert staff_by_email["pending.tutor@example.edu"]["invite_status"] == "sent"


def test_remove_member_deletes_unused_invites_and_invalidates_link(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    owner = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=owner)
    student = create_user(db_session, role="student", password=None)
    add_course_member(db_session, course=course, user=student, role="student")
    sign_in(client, owner)

    _post(client, f"/courses/{course.id}/invites", {"student_ids": [str(student.id)]})
    token = _token_from_email(outbox.outbox[0])

    del_resp = client.delete(
        f"/api/v1/courses/{course.id}/members/{student.id}",
        headers=csrf_headers(client),
    )
    assert del_resp.status_code == 204
    assert db_session.scalar(select(Invite).where(Invite.course_id == course.id)) is None
    assert client.get(f"/api/v1/invites/{token}").status_code == 404


# ---- Security review hardening tests (M1, M2, L1, L2, L4, L5) ----------------------------


def test_parallel_send_student_invites_rotates_single_invite_row(db_engine: Engine) -> None:
    tracker = _CommitTracker()
    with Session(bind=db_engine, expire_on_commit=False) as setup_session:
        lecturer = create_user(setup_session, role="lecturer")
        course = create_course(setup_session, owner=lecturer)
        student = create_user(setup_session, role="student", password=None)
        add_course_member(
            setup_session,
            course=course,
            user=student,
            role="student",
            student_number="s77",
        )
        lecturer_id = lecturer.id
        course_id = course.id
        student_id = student.id
        student_email = student.email
        tracker.course_ids.append(course_id)
        tracker.user_ids.extend([lecturer_id, student_id])
        tracker.emails.extend([lecturer.email, student_email])

    barrier = threading.Barrier(2, timeout=10)
    real_get_course = invite_service.get_course

    def _synchronized_get_course(*args: Any, **kwargs: Any) -> Any:
        result = real_get_course(*args, **kwargs)
        barrier.wait(timeout=10)
        return result

    invite_service.get_course = _synchronized_get_course  # type: ignore[assignment]
    try:

        def _worker() -> tuple[int, str]:
            backend = MemoryBackend()
            mailer = Mailer(backend=backend, frontend_url="http://localhost:3000")
            with Session(bind=db_engine, expire_on_commit=False) as thread_session:
                actor = thread_session.get(User, lecturer_id)
                assert actor is not None
                res = invite_service.send_student_invites(
                    thread_session,
                    mailer,
                    actor,
                    course_id,
                    SendInvitesRequest(student_ids=[student_id]),
                )
                assert len(backend.outbox) == 1
                return res.sent, _token_from_email(backend.outbox[0])

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(_worker), pool.submit(_worker)]
            results = [f.result(timeout=15) for f in futures]

        assert [r[0] for r in results] == [1, 1]
        emailed_hashes = {hash_token(r[1]) for r in results}
        assert len(emailed_hashes) == 2

        with Session(bind=db_engine) as verify_session:
            unused = verify_session.scalars(
                select(Invite).where(
                    Invite.course_id == course_id,
                    Invite.email == student_email,
                    Invite.used_at.is_(None),
                )
            ).all()
            assert len(unused) == 1
            assert unused[0].token_hash in emailed_hashes
    finally:
        invite_service.get_course = real_get_course  # type: ignore[assignment]
        tracker.cleanup(db_engine)


def test_get_invite_preview_redacts_email_and_has_account_for_expired_and_used(
    client: TestClient, db_session: Session
) -> None:
    lecturer = create_user(db_session, role="lecturer", display_name="Dr. Preview")
    course = create_course(db_session, owner=lecturer, code="ISYS9999", name="Architecture")
    existing = create_user(
        db_session,
        email="existing.preview@example.edu",
        role="student",
        password=_VALID_PASSWORD,
    )
    _, expired_token = create_invite(
        db_session,
        course=course,
        email=existing.email,
        role="student",
        invited_by=lecturer,
        expires_at=datetime.now(UTC) - timedelta(seconds=1),
    )
    _, used_token = create_invite(
        db_session,
        course=course,
        email=existing.email,
        role="tutor",
        invited_by=lecturer,
        used_at=datetime.now(UTC) - timedelta(minutes=1),
    )

    expired_resp = client.get(f"/api/v1/invites/{expired_token}")
    assert expired_resp.status_code == 200
    assert expired_resp.json() == {
        "email": "",
        "role": "student",
        "status": "expired",
        "has_account": False,
        "course": {"id": str(course.id), "code": "ISYS9999", "name": "Architecture"},
        "inviter_name": "Dr. Preview",
    }

    used_resp = client.get(f"/api/v1/invites/{used_token}")
    assert used_resp.status_code == 200
    assert used_resp.json() == {
        "email": "",
        "role": "tutor",
        "status": "used",
        "has_account": False,
        "course": {"id": str(course.id), "code": "ISYS9999", "name": "Architecture"},
        "inviter_name": "Dr. Preview",
    }


def test_accept_invite_lost_race_still_resets_lockout_counters_on_valid_password(
    db_engine: Engine,
) -> None:
    tracker = _CommitTracker()
    with Session(bind=db_engine, expire_on_commit=False) as setup_session:
        lecturer = create_user(setup_session, role="lecturer")
        course = create_course(setup_session, owner=lecturer)
        student = create_user(
            setup_session,
            email=f"race.lockout.{uuid.uuid4().hex[:8]}@example.edu",
            password=_VALID_PASSWORD,
            role="student",
        )
        student.failed_logins = 4
        student.locked_until = None
        setup_session.commit()
        invite, raw_token = create_invite(
            setup_session,
            course=course,
            email=student.email,
            role="student",
            invited_by=lecturer,
        )
        course_id = course.id
        invite_id = invite.id
        student_id = student.id
        tracker.course_ids.append(course_id)
        tracker.user_ids.extend([lecturer.id, student_id])
        tracker.emails.extend([lecturer.email, student.email])

    verified_barrier = threading.Barrier(2, timeout=10)
    invite_claimed_barrier = threading.Barrier(2, timeout=10)
    real_verify_lockout = invite_service.verify_user_password_with_lockout

    def _pause_after_verify(*args: Any, **kwargs: Any) -> str | None:
        res = real_verify_lockout(*args, **kwargs)
        verified_barrier.wait(timeout=10)
        invite_claimed_barrier.wait(timeout=10)
        return res

    invite_service.verify_user_password_with_lockout = _pause_after_verify  # type: ignore[assignment]
    try:

        def _accept_worker() -> str:
            mailer = Mailer(backend=MemoryBackend(), frontend_url="http://localhost:3000")
            with Session(bind=db_engine, expire_on_commit=False) as thread_session:
                try:
                    invite_service.accept_invite(
                        thread_session,
                        mailer,
                        raw_token,
                        AcceptInviteRequest(password=_VALID_PASSWORD),
                    )
                    return "ok"
                except AppError as exc:
                    return exc.code

        def _claim_invite_worker() -> None:
            verified_barrier.wait(timeout=10)
            with Session(bind=db_engine, expire_on_commit=False) as racer_session:
                raced_invite = racer_session.get(Invite, invite_id)
                assert raced_invite is not None
                raced_invite.used_at = datetime.now(UTC)
                racer_session.commit()
            invite_claimed_barrier.wait(timeout=10)

        with ThreadPoolExecutor(max_workers=2) as pool:
            accept_future = pool.submit(_accept_worker)
            claim_future = pool.submit(_claim_invite_worker)
            accept_result = accept_future.result(timeout=15)
            claim_future.result(timeout=15)

        assert accept_result == "conflict"

        with Session(bind=db_engine) as verify_session:
            refreshed = verify_session.get(User, student_id)
            assert refreshed is not None
            assert refreshed.failed_logins == 0
            assert refreshed.locked_until is None
    finally:
        invite_service.verify_user_password_with_lockout = real_verify_lockout  # type: ignore[assignment]
        tracker.cleanup(db_engine)


def test_accept_invite_stub_activation_clears_lockout_counters(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    stub = create_user(db_session, role="student", password=None)
    stub.failed_logins = 5
    stub.locked_until = datetime.now(UTC) + timedelta(seconds=60)
    db_session.commit()
    add_course_member(db_session, course=course, user=stub, role="student")
    _, token = create_invite(
        db_session,
        course=course,
        email=stub.email,
        role="student",
        invited_by=lecturer,
    )

    resp = _post(
        client,
        f"/invites/{token}/accept",
        {"display_name": "Cleared Stub", "password": _VALID_PASSWORD},
    )
    assert resp.status_code == 200

    db_session.expire_all()
    refreshed = db_session.get(User, stub.id)
    assert refreshed is not None
    assert refreshed.password_hash is not None
    assert refreshed.failed_logins == 0
    assert refreshed.locked_until is None


def test_accept_invite_existing_member_with_different_role_returns_conflict_without_using_invite(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    owner = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=owner)
    tutor = create_user(
        db_session,
        email="role.conflict.tutor@example.edu",
        role="tutor",
        password=_VALID_PASSWORD,
    )
    add_course_member(db_session, course=course, user=tutor, role="tutor")
    invite, token = create_invite(
        db_session,
        course=course,
        email=tutor.email,
        role="lecturer",
        invited_by=owner,
    )

    resp = _post(client, f"/invites/{token}/accept", {"password": _VALID_PASSWORD})
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "conflict"
    assert outbox.outbox == []

    db_session.expire_all()
    refreshed_invite = db_session.get(Invite, invite.id)
    assert refreshed_invite is not None
    assert refreshed_invite.used_at is None
    assert refreshed_invite.accepted_user_id is None
    member = db_session.scalar(
        select(CourseMember).where(
            CourseMember.course_id == course.id,
            CourseMember.user_id == tutor.id,
        )
    )
    assert member is not None and member.role == "tutor"


def test_resend_and_link_reject_existing_members_but_allow_unaccepted_student_stub(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    owner = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=owner)
    stub = create_user(db_session, role="student", password=None)
    joined_student = create_user(db_session, role="student", password=_VALID_PASSWORD)
    joined_tutor = create_user(db_session, role="tutor", password=_VALID_PASSWORD)
    add_course_member(db_session, course=course, user=stub, role="student")
    add_course_member(db_session, course=course, user=joined_student, role="student")
    add_course_member(db_session, course=course, user=joined_tutor, role="tutor")

    stub_invite, _ = create_invite(db_session, course=course, email=stub.email, role="student")
    joined_student_invite, _ = create_invite(
        db_session, course=course, email=joined_student.email, role="student"
    )
    joined_tutor_invite, _ = create_invite(
        db_session, course=course, email=joined_tutor.email, role="tutor"
    )
    owner_invite, _ = create_invite(db_session, course=course, email=owner.email, role="lecturer")

    sign_in(client, owner)

    # Unaccepted student stub remains allowed (approved L5 carve-out).
    assert _post(client, f"/invites/{stub_invite.id}/resend").status_code == 200
    assert len(outbox.outbox) == 1
    assert _post(client, f"/invites/{stub_invite.id}/link").status_code == 200

    # Active members (joined student, joined staff, owner) are rejected with 409 conflict.
    for blocked_invite in (joined_student_invite, joined_tutor_invite, owner_invite):
        old_hash = blocked_invite.token_hash
        resend_resp = _post(client, f"/invites/{blocked_invite.id}/resend")
        assert resend_resp.status_code == 409
        assert resend_resp.json()["error"]["code"] == "conflict"

        link_resp = _post(client, f"/invites/{blocked_invite.id}/link")
        assert link_resp.status_code == 409
        assert link_resp.json()["error"]["code"] == "conflict"

        db_session.expire_all()
        reloaded = db_session.get(Invite, blocked_invite.id)
        assert reloaded is not None and reloaded.token_hash == old_hash

    assert len(outbox.outbox) == 1


def test_tutor_account_cannot_be_invited_or_accept_as_co_owner_lecturer(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    owner = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=owner)
    tutor = create_user(
        db_session,
        email="existing.tutor@example.edu",
        role="tutor",
        password=_VALID_PASSWORD,
    )
    sign_in(client, owner)

    blocked = _post(
        client,
        f"/courses/{course.id}/staff-invites",
        {"email": tutor.email, "role": "lecturer"},
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "conflict"
    assert tutor.email not in blocked.text
    assert outbox.outbox == []

    # Inviting the same tutor account as a tutor still succeeds.
    allowed = _post(
        client,
        f"/courses/{course.id}/staff-invites",
        {"email": tutor.email, "role": "tutor"},
    )
    assert allowed.status_code == 201
    assert len(outbox.outbox) == 1

    # Even if a pending lecturer invite already existed before the tutor registered,
    # accepting it with a tutor account is refused with 409 conflict.
    other_course = create_course(db_session, owner=owner)
    invite, token = create_invite(
        db_session,
        course=other_course,
        email=tutor.email,
        role="lecturer",
        invited_by=owner,
    )
    client.cookies.clear()
    accept_resp = _post(client, f"/invites/{token}/accept", {"password": _VALID_PASSWORD})
    assert accept_resp.status_code == 409
    assert accept_resp.json()["error"]["code"] == "conflict"
    db_session.expire_all()
    refreshed = db_session.get(Invite, invite.id)
    assert refreshed is not None and refreshed.used_at is None


def test_send_student_invites_partial_quota_and_over_100_students(
    db_session: Session,
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    students = [create_user(db_session, role="student", password=None) for _ in range(120)]
    for student in students:
        add_course_member(db_session, course=course, user=student, role="student")

    outbox = MemoryBackend()
    mailer = Mailer(backend=outbox, frontend_url="http://localhost:3000")
    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)

    # First 95 invites at t0.
    first_batch = invite_service.send_student_invites(
        db_session,
        mailer,
        lecturer,
        course.id,
        SendInvitesRequest(student_ids=[s.id for s in students[:95]]),
        now=t0,
    )
    assert first_batch.sent == 95
    db_session.execute(
        text("UPDATE email_log SET sent_at = :ts WHERE course_id = :cid"),
        {"ts": t0, "cid": course.id},
    )
    db_session.commit()

    # Next batch of 25 only has 5 slots left: sends 5, leaves 20 unsent (no Invite rows).
    partial = invite_service.send_student_invites(
        db_session,
        mailer,
        lecturer,
        course.id,
        SendInvitesRequest(student_ids=[s.id for s in students[95:]]),
        now=t0 + timedelta(minutes=10),
    )
    assert partial.sent == 5
    db_session.execute(
        text("UPDATE email_log SET sent_at = :ts WHERE course_id = :cid AND sent_at > :t0"),
        {"ts": t0 + timedelta(minutes=10), "cid": course.id, "t0": t0},
    )
    db_session.commit()

    invited_emails = set(
        db_session.scalars(select(Invite.email).where(Invite.course_id == course.id)).all()
    )
    assert len(invited_emails) == 100
    for s in students[100:]:
        assert s.email not in invited_emails

    # With 0 slots left, sending the remaining 20 raises rate_limited with Retry-After
    # pointing to when the oldest slot frees (t0 + 60m - (t0 + 10m) = 3000s).
    with pytest.raises(AppError) as exc_info:
        invite_service.send_student_invites(
            db_session,
            mailer,
            lecturer,
            course.id,
            SendInvitesRequest(student_ids=[s.id for s in students[100:]]),
            now=t0 + timedelta(minutes=10),
        )
    assert exc_info.value.code == "rate_limited"
    assert exc_info.value.headers == {"Retry-After": "3000"}

    # After 1 hour from t0, the 95 slots at t0 expire and the remaining 20 send cleanly.
    final_batch = invite_service.send_student_invites(
        db_session,
        mailer,
        lecturer,
        course.id,
        SendInvitesRequest(student_ids=[s.id for s in students[100:]]),
        now=t0 + timedelta(minutes=61),
    )
    assert final_batch.sent == 20
    assert len(outbox.outbox) == 120
