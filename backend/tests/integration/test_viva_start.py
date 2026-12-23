"""POST /vivas/{id}/start (PBI-20): consent/mic/window/approval gates, locking settings,
setting started_at (blocking team repo re-import), and voice/text mode."""

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from tests.factories import (
    add_course_member,
    add_team_member,
    attach_viva,
    create_assignment,
    create_course,
    create_question,
    create_repository,
    create_team,
    create_user,
    create_viva_session,
    csrf_headers,
    sign_in,
    viva_headers,
)

from vivacode.models import Accommodation, Assignment, User, VivaSession
from vivacode.viva.consent import CONSENT_VERSION

_DEFAULT_MIX = ("explain", "explain", "why", "why", "why", "what_if", "what_if", "trace")


def _approve_questions(
    db_session: Session,
    assignment: Assignment,
    student: User,
    types: tuple[str, ...] = _DEFAULT_MIX,
) -> None:
    now = datetime.now(UTC)
    for idx, q_type in enumerate(types, start=1):
        create_question(
            db_session,
            assignment=assignment,
            user=student,
            type=q_type,
            text=f"Question {idx}: explain line {idx} in process_order?",
            status="selected",
            approved_at=now,
            passed=True,
        )


def _ready_to_start_viva(
    db_session: Session,
    assignment: Assignment,
    student: User,
    *,
    attempt: int = 1,
    confirmed: bool = True,
    consented: bool = True,
    approve_questions: bool = True,
) -> VivaSession:
    now = datetime.now(UTC)
    viva = create_viva_session(
        db_session,
        assignment=assignment,
        user=student,
        attempt=attempt,
        state="mic_check" if consented else "ready",
    )
    if consented:
        viva.consent_at = now - timedelta(minutes=5)
        viva.consent_version = CONSENT_VERSION
    if confirmed:
        viva.mic_check_tries = 1
        viva.mic_check_transcript = "I am ready."
        viva.mic_check_confirmed_at = now - timedelta(minutes=4)
    db_session.commit()
    if approve_questions:
        _approve_questions(db_session, assignment, student)
    return viva


def test_start_viva_sets_started_at_locks_settings_and_blocks_reimport(
    client: TestClient, db_session: Session
) -> None:
    now = datetime.now(UTC)
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    student1 = create_user(db_session, role="student")
    student2 = create_user(db_session, role="student")
    add_course_member(db_session, course=course, user=student1, role="student")
    add_course_member(db_session, course=course, user=student2, role="student")

    assignment = create_assignment(
        db_session,
        course=course,
        deadline=now - timedelta(days=2),
        viva_opens_at=now - timedelta(days=1),
        viva_closes_at=now + timedelta(days=5),
    )
    team = create_team(db_session, assignment=assignment, name="Team Alpha")
    add_team_member(db_session, team=team, user=student1)
    add_team_member(db_session, team=team, user=student2)
    create_repository(db_session, team=team, status="analysed", analysed_at=now)

    viva1 = _ready_to_start_viva(db_session, assignment, student1)
    viva2 = _ready_to_start_viva(db_session, assignment, student2)

    sign_in(client, student1)
    tab1 = attach_viva(client, viva1.id)
    start1 = client.post(f"/api/v1/vivas/{viva1.id}/start", headers=viva_headers(client, tab1))
    assert start1.status_code == 200, start1.text
    assert start1.json()["state"] == "question_shown"
    assert start1.json()["mode"] == "voice"

    db_session.refresh(viva1)
    db_session.refresh(assignment)
    assert viva1.state == "question_shown"
    assert viva1.started_at is not None
    first_lock = assignment.settings_locked_at
    assert first_lock is not None

    # Starting again is refused with conflict.
    repeat = client.post(f"/api/v1/vivas/{viva1.id}/start", headers=viva_headers(client, tab1))
    assert repeat.status_code == 409
    assert repeat.json()["error"]["code"] == "conflict"

    # Second student starting leaves settings_locked_at unchanged.
    sign_in(client, student2)
    tab2 = attach_viva(client, viva2.id)
    start2 = client.post(f"/api/v1/vivas/{viva2.id}/start", headers=viva_headers(client, tab2))
    assert start2.status_code == 200
    db_session.refresh(assignment)
    assert assignment.settings_locked_at == first_lock

    # Lecturer can no longer change timings or re-import the team's repository.
    sign_in(client, lecturer)
    patch_settings = client.patch(
        f"/api/v1/assignments/{assignment.id}",
        json={"settings": {"answer_seconds": 60}},
        headers=csrf_headers(client),
    )
    assert patch_settings.status_code == 409
    assert patch_settings.json()["error"]["code"] == "conflict"

    reimport = client.post(
        f"/api/v1/teams/{team.id}/repository",
        json={
            "url": "https://github.com/example-org/another-repo",
            "commit": {"kind": "before_deadline", "value": None},
            "exclude_patterns": [],
        },
        headers=csrf_headers(client),
    )
    assert reimport.status_code == 409
    assert reimport.json()["error"]["code"] == "conflict"


def test_start_viva_enforces_consent_mic_check_window_and_approval(
    client: TestClient, db_session: Session
) -> None:
    now = datetime.now(UTC)
    course = create_course(db_session)
    student = create_user(db_session, role="student")
    add_course_member(db_session, course=course, user=student, role="student")

    open_assignment = create_assignment(
        db_session,
        course=course,
        deadline=now - timedelta(days=2),
        viva_opens_at=now - timedelta(days=1),
        viva_closes_at=now + timedelta(days=5),
    )
    # 1. Missing consent -> 409 conflict.
    no_consent = _ready_to_start_viva(
        db_session, open_assignment, student, consented=False, confirmed=False
    )
    sign_in(client, student)
    r1 = client.post(f"/api/v1/vivas/{no_consent.id}/start", headers=csrf_headers(client))
    assert r1.status_code == 409
    assert r1.json()["error"]["code"] == "conflict"

    # 2. Missing mic-check confirmation in voice mode -> 409 conflict.
    no_mic = _ready_to_start_viva(
        db_session, open_assignment, student, attempt=2, consented=True, confirmed=False
    )
    tab_no_mic = attach_viva(client, no_mic.id)
    r2 = client.post(f"/api/v1/vivas/{no_mic.id}/start", headers=viva_headers(client, tab_no_mic))
    assert r2.status_code == 409
    assert r2.json()["error"]["code"] == "conflict"

    # 3. Unapproved questions -> 409 conflict.
    unapproved_assignment = create_assignment(
        db_session,
        course=course,
        deadline=now - timedelta(days=2),
        viva_opens_at=now - timedelta(days=1),
        viva_closes_at=now + timedelta(days=5),
    )
    no_questions = _ready_to_start_viva(
        db_session, unapproved_assignment, student, approve_questions=False
    )
    tab_no_q = attach_viva(client, no_questions.id)
    r3 = client.post(
        f"/api/v1/vivas/{no_questions.id}/start", headers=viva_headers(client, tab_no_q)
    )
    assert r3.status_code == 409
    assert r3.json()["error"]["code"] == "conflict"

    # 4. Closed window -> 409 viva_window_closed (attach while open, then window closes).
    closed_assignment = create_assignment(
        db_session,
        course=course,
        deadline=now - timedelta(days=4),
        viva_opens_at=now - timedelta(days=3),
        viva_closes_at=now + timedelta(hours=1),
    )
    closed_viva = _ready_to_start_viva(db_session, closed_assignment, student)
    tab_closed = attach_viva(client, closed_viva.id)
    closed_assignment.viva_closes_at = now - timedelta(hours=1)
    db_session.commit()
    r4 = client.post(
        f"/api/v1/vivas/{closed_viva.id}/start", headers=viva_headers(client, tab_closed)
    )
    assert r4.status_code == 409
    assert r4.json()["error"]["code"] == "viva_window_closed"


def test_start_viva_supports_text_mode_and_short_viva_accommodation(
    client: TestClient, db_session: Session
) -> None:
    now = datetime.now(UTC)
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    student = create_user(db_session, role="student")
    other = create_user(db_session, role="student")
    add_course_member(db_session, course=course, user=student, role="student")

    assignment = create_assignment(
        db_session,
        course=course,
        deadline=now - timedelta(days=2),
        viva_opens_at=now - timedelta(days=1),
        viva_closes_at=now + timedelta(days=5),
    )
    db_session.add(
        Accommodation(
            user_id=student.id,
            assignment_id=assignment.id,
            text_mode=True,
            short_viva_questions=4,
        )
    )
    viva = _ready_to_start_viva(
        db_session, assignment, student, confirmed=False, approve_questions=False
    )
    _approve_questions(db_session, assignment, student, types=("why", "why", "explain", "trace"))

    sign_in(client, student)
    tab = attach_viva(client, viva.id)
    resp = client.post(f"/api/v1/vivas/{viva.id}/start", headers=viva_headers(client, tab))
    assert resp.status_code == 200, resp.text
    assert resp.json()["mode"] == "text"
    db_session.refresh(viva)
    assert viva.mode == "text"

    # Outsider and staff receive 404.
    sign_in(client, other)
    assert (
        client.post(f"/api/v1/vivas/{viva.id}/start", headers=csrf_headers(client)).status_code
        == 404
    )
    sign_in(client, lecturer)
    assert (
        client.post(f"/api/v1/vivas/{viva.id}/start", headers=csrf_headers(client)).status_code
        == 404
    )
