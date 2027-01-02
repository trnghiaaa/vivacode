"""Reject text and JSON that PostgreSQL can't store, above all NUL characters (PBI-68)."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from tests.factories import (
    add_course_member,
    attach_viva,
    create_assignment,
    create_course,
    create_invite,
    create_repository,
    create_repository_file,
    create_team,
    create_user,
    create_viva_session,
    csrf_headers,
    sign_in,
    viva_headers,
)

from vivacode.errors import AppError
from vivacode.models import (
    Accommodation,
    Assignment,
    Course,
    CourseMember,
    IntegrityEvent,
    SurveyResponse,
    Team,
    User,
)
from vivacode.schemas.common import MAX_JSON_DEPTH
from vivacode.services import auth as auth_service

NUL = "abc\x00def"


def _assert_nul_error(response: Any, expected_field: str) -> None:
    assert response.status_code == 422, response.text
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert expected_field in error["fields"], error["fields"]
    assert "nul" in error["fields"][expected_field].lower()


def test_survey_comment_rejects_nul(client: TestClient, db_session: Session) -> None:
    course = create_course(db_session)
    student = create_user(db_session, role="student")
    add_course_member(db_session, course=course, user=student, role="student")
    assignment = create_assignment(db_session, course=course)
    viva = create_viva_session(db_session, assignment=assignment, user=student, state="submitted")

    sign_in(client, student)
    response = client.post(
        f"/api/v1/vivas/{viva.id}/survey",
        json={"answers": {"q1": 4}, "comment": NUL},
        headers=csrf_headers(client),
    )

    _assert_nul_error(response, "comment")
    assert db_session.scalar(select(func.count()).select_from(SurveyResponse)) == 0


def _post_event(client: TestClient, db_session: Session, detail: dict[str, Any]) -> Any:
    """Send one browser event with this detail for a viva under way."""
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
        started_at=now - timedelta(minutes=2),
    )

    sign_in(client, student)
    tab = attach_viva(client, viva.id)
    body = {"events": [{"type": "blur", "at": now.isoformat(), "detail": detail}]}
    return client.post(
        f"/api/v1/vivas/{viva.id}/events",
        # Not json=: the test client refuses to send NaN and infinity.
        content=json.dumps(body),
        headers={**viva_headers(client, tab), "Content-Type": "application/json"},
    )


@pytest.mark.parametrize(
    "detail",
    [
        {"reason": NUL},
        {NUL: "value"},
        {"nested": {"inner": [1, {"k": NUL}]}},
        {"nested": {"items": [NUL]}},
    ],
)
def test_events_detail_rejects_nul_in_keys_and_values(
    client: TestClient, db_session: Session, detail: dict[str, Any]
) -> None:
    response = _post_event(client, db_session, detail)

    _assert_nul_error(response, "events.0.detail")
    assert db_session.scalar(select(func.count()).select_from(IntegrityEvent)) == 0


@pytest.mark.parametrize(
    ("detail", "message"),
    [
        ({"reason": "a\ud800b"}, "incomplete Unicode character"),
        ({"\udc00": "value"}, "incomplete Unicode character"),
        ({"nested": [float("nan")]}, "NaN or infinity"),
        ({"seconds_away": float("inf")}, "NaN or infinity"),
        ({"seconds_away": float("-inf")}, "NaN or infinity"),
    ],
)
def test_events_detail_rejects_other_values_jsonb_cannot_hold(
    client: TestClient, db_session: Session, detail: dict[str, Any], message: str
) -> None:
    response = _post_event(client, db_session, detail)

    assert response.status_code == 422, response.text
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert message in error["fields"]["events.0.detail"]
    assert db_session.scalar(select(func.count()).select_from(IntegrityEvent)) == 0


def _nested(levels: int) -> dict[str, Any]:
    detail: dict[str, Any] = {"k": 1}
    for _ in range(levels - 1):
        detail = {"k": detail}
    return detail


@pytest.mark.parametrize("levels", [MAX_JSON_DEPTH + 1, 900])
def test_events_detail_nested_too_deep_is_rejected(
    client: TestClient, db_session: Session, levels: int
) -> None:
    response = _post_event(client, db_session, _nested(levels))

    assert response.status_code == 422, response.text
    assert "levels of nesting" in response.json()["error"]["fields"]["events.0.detail"]
    assert db_session.scalar(select(func.count()).select_from(IntegrityEvent)) == 0


def test_events_detail_nested_to_the_limit_is_saved(
    client: TestClient, db_session: Session
) -> None:
    response = _post_event(client, db_session, _nested(MAX_JSON_DEPTH))

    assert response.status_code == 204, response.text
    assert db_session.scalar(select(func.count()).select_from(IntegrityEvent)) == 1


def test_events_detail_normal_values_are_saved(client: TestClient, db_session: Session) -> None:
    detail = {"seconds_away": 14.5, "note": "Tiếng Việt 😀", "items": [1, None, True, ""]}

    response = _post_event(client, db_session, detail)

    assert response.status_code == 204, response.text
    assert db_session.scalar(select(IntegrityEvent.detail)) == detail


def test_update_me_display_name_rejects_nul(client: TestClient, db_session: Session) -> None:
    user = create_user(db_session, role="lecturer", display_name="Original Name")
    sign_in(client, user)

    response = client.patch(
        "/api/v1/me",
        json={"display_name": NUL},
        headers=csrf_headers(client),
    )

    _assert_nul_error(response, "display_name")
    db_session.refresh(user)
    assert user.display_name == "Original Name"


def test_accept_invite_display_name_rejects_nul(client: TestClient, db_session: Session) -> None:
    course = create_course(db_session)
    invite, token = create_invite(db_session, course=course, role="student")

    response = client.post(
        f"/api/v1/invites/{token}/accept",
        json={"display_name": NUL, "password": "A-Strong-Password-123"},
        headers=csrf_headers(client),
    )

    _assert_nul_error(response, "display_name")
    db_session.refresh(invite)
    assert invite.used_at is None
    assert db_session.scalar(select(User).where(User.email == invite.email)) is None


def test_create_user_display_name_rejects_nul(db_session: Session) -> None:
    with pytest.raises(AppError) as exc_info:
        auth_service.create_user(
            db_session,
            email="new-user@example.edu",
            display_name=NUL,
            role="student",
            password="A-Strong-Password-123",
        )

    assert exc_info.value.code == "validation_error"
    assert exc_info.value.fields is not None
    assert "display_name" in exc_info.value.fields
    assert "nul" in exc_info.value.fields["display_name"].lower()


@pytest.mark.parametrize("field", ["name", "code", "term"])
def test_course_create_and_update_reject_nul(
    client: TestClient, db_session: Session, field: str
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer, name="Original", code="CS101", term="2026")
    add_course_member(db_session, course=course, user=lecturer, role="lecturer")
    sign_in(client, lecturer)

    create_body = {"name": "Course", "code": "CS102", "term": "2026-S2", "data_mode": "demo"}
    create_body[field] = NUL
    created = client.post("/api/v1/courses", json=create_body, headers=csrf_headers(client))
    _assert_nul_error(created, field)
    assert db_session.scalar(select(func.count()).select_from(Course)) == 1

    updated = client.patch(
        f"/api/v1/courses/{course.id}",
        json={field: NUL},
        headers=csrf_headers(client),
    )
    _assert_nul_error(updated, field)
    db_session.refresh(course)
    assert getattr(course, field) in {"Original", "CS101", "2026"}


def test_assignment_create_and_update_reject_nul(client: TestClient, db_session: Session) -> None:
    now = datetime.now(UTC)
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    add_course_member(db_session, course=course, user=lecturer, role="lecturer")
    assignment = create_assignment(db_session, course=course, title="Original Title")
    sign_in(client, lecturer)

    created = client.post(
        f"/api/v1/courses/{course.id}/assignments",
        json={
            "title": NUL,
            "deadline": (now + timedelta(days=1)).isoformat(),
            "viva_opens_at": (now + timedelta(days=2)).isoformat(),
            "viva_closes_at": (now + timedelta(days=5)).isoformat(),
        },
        headers=csrf_headers(client),
    )
    _assert_nul_error(created, "title")
    assert db_session.scalar(select(func.count()).select_from(Assignment)) == 1

    cases = [
        ({"title": NUL}, "title"),
        ({"settings": {"exclude_patterns": [NUL]}}, "settings.exclude_patterns.0"),
        (
            {
                "settings": {
                    "rubric": {
                        "criteria": [{"key": NUL, "name": "Understanding", "levels": ["L0"]}]
                    }
                }
            },
            "settings.rubric.criteria.0.key",
        ),
        (
            {"settings": {"rubric": {"criteria": [{"key": "u", "name": NUL, "levels": ["L0"]}]}}},
            "settings.rubric.criteria.0.name",
        ),
        (
            {
                "settings": {
                    "rubric": {"criteria": [{"key": "u", "name": "Understanding", "levels": [NUL]}]}
                }
            },
            "settings.rubric.criteria.0.levels.0",
        ),
    ]
    for body, expected_field in cases:
        response = client.patch(
            f"/api/v1/assignments/{assignment.id}",
            json=body,
            headers=csrf_headers(client),
        )
        _assert_nul_error(response, expected_field)

    db_session.refresh(assignment)
    assert assignment.title == "Original Title"


def test_team_create_rejects_nul(client: TestClient, db_session: Session) -> None:
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    add_course_member(db_session, course=course, user=lecturer, role="lecturer")
    assignment = create_assignment(db_session, course=course)
    sign_in(client, lecturer)

    response = client.post(
        f"/api/v1/assignments/{assignment.id}/teams",
        json={"name": NUL},
        headers=csrf_headers(client),
    )

    _assert_nul_error(response, "name")
    assert db_session.scalar(select(func.count()).select_from(Team)) == 0


@pytest.mark.parametrize("field", ["name", "student_id"])
def test_add_course_member_rejects_nul(client: TestClient, db_session: Session, field: str) -> None:
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    add_course_member(db_session, course=course, user=lecturer, role="lecturer")
    sign_in(client, lecturer)

    body = {"name": "Student Name", "student_id": "s1234567", "email": "student@example.edu"}
    body[field] = NUL
    response = client.post(
        f"/api/v1/courses/{course.id}/members",
        json=body,
        headers=csrf_headers(client),
    )

    _assert_nul_error(response, field)
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(CourseMember)
            .where(CourseMember.course_id == course.id)
        )
        == 1
    )


def test_accommodation_note_rejects_nul(client: TestClient, db_session: Session) -> None:
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    add_course_member(db_session, course=course, user=lecturer, role="lecturer")
    student = create_user(db_session, role="student")
    add_course_member(db_session, course=course, user=student, role="student")
    assignment = create_assignment(db_session, course=course)
    sign_in(client, lecturer)

    response = client.put(
        f"/api/v1/students/{student.id}/accommodation",
        params={"assignment": str(assignment.id)},
        json={"short_viva_questions": 4, "note": NUL},
        headers=csrf_headers(client),
    )

    _assert_nul_error(response, "note")
    assert db_session.scalar(select(func.count()).select_from(Accommodation)) == 0


def test_repository_authorship_file_query_rejects_nul(
    client: TestClient, db_session: Session
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    add_course_member(db_session, course=course, user=lecturer, role="lecturer")
    assignment = create_assignment(db_session, course=course)
    team = create_team(db_session, assignment=assignment)
    repo = create_repository(
        db_session,
        team=team,
        status="analysed",
        commit_sha="a" * 40,
        commit_committed_at=datetime.now(UTC),
        analysed_at=datetime.now(UTC),
    )
    create_repository_file(db_session, repository=repo, file_path="src/App.java")
    sign_in(client, lecturer)

    response = client.get(
        f"/api/v1/repositories/{repo.id}/authorship",
        params={"file": "src/a\x00b.py"},
    )

    _assert_nul_error(response, "file")
