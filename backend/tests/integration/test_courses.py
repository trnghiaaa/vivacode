import uuid
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker
from tests.factories import (
    add_course_member,
    add_team_member,
    cleanup_committed_records,
    create_assignment,
    create_course,
    create_repository,
    create_team,
    create_user,
    create_viva_session,
    csrf_headers,
    run_while_locked,
    sign_in,
)

from vivacode.errors import AppError
from vivacode.models import AuditLog, Course, CourseMember, TeamMember, User, VivaSession
from vivacode.schemas.courses import UpdateCourseRequest
from vivacode.services import courses as course_service


def _send(client: TestClient, method: str, path: str, body: Any = None) -> Any:
    return client.request(method, f"/api/v1{path}", json=body, headers=csrf_headers(client))


def _staff(db_session: Session, course: Course, role: str, name: str = "Staff") -> User:
    """A staff account that is a member of the course: lecturer (co-owner) or tutor."""
    user = create_user(db_session, role=role, display_name=name)
    add_course_member(db_session, course=course, user=user, role=role)
    return user


def _student(
    db_session: Session,
    course: Course,
    name: str = "Student",
    *,
    password: str | None = None,
    number: str = "s3900001",
) -> User:
    user = create_user(db_session, role="student", display_name=name, password=password)
    add_course_member(db_session, course=course, user=user, role="student", student_number=number)
    return user


# Create and list -------------------------------------------------------------------------


def test_create_course_creator_becomes_owner_and_lecturer_member(
    client: TestClient, db_session: Session
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    sign_in(client, lecturer)

    resp = _send(
        client,
        "POST",
        "/courses",
        {"name": "  Software Project ", "code": "ISYS2101", "term": "2026B", "data_mode": "real"},
    )

    assert resp.status_code == 201
    body = resp.json()
    assert body["name"] == "Software Project"
    assert body["my_role"] == "owner"
    assert body["data_mode"] == "real"
    assert (body["student_count"], body["assignment_count"], body["vivas_to_review"]) == (0, 0, 0)
    course = db_session.get(Course, uuid.UUID(body["id"]))
    assert course is not None and course.owner_id == lecturer.id
    member = db_session.scalar(select(CourseMember).where(CourseMember.course_id == course.id))
    assert member is not None and (member.user_id, member.role) == (lecturer.id, "lecturer")


def test_create_course_invalid_fields_returns_validation_error(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, create_user(db_session, role="lecturer"))

    resp = _send(
        client,
        "POST",
        "/courses",
        {"name": "   ", "code": "ISYS2101", "term": "2026B", "data_mode": "live", "extra": 1},
    )

    assert resp.status_code == 422
    fields = resp.json()["error"]["fields"]
    assert {"name", "data_mode", "extra"} <= fields.keys()


def test_create_course_tutor_returns_not_found(client: TestClient, db_session: Session) -> None:
    sign_in(client, create_user(db_session, role="tutor"))

    resp = _send(
        client, "POST", "/courses", {"name": "C", "code": "C1", "term": "T", "data_mode": "demo"}
    )

    assert resp.status_code == 404


def test_list_courses_only_own_courses_with_roles_and_counts(
    client: TestClient, db_session: Session
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    owned = create_course(db_session, owner=lecturer, name="Owned")
    co_owned = create_course(db_session, name="Co-owned")
    add_course_member(db_session, course=co_owned, user=lecturer, role="lecturer")
    create_course(db_session, name="Someone else's")
    student_only = create_course(db_session, name="Joined as nothing staff")
    add_course_member(db_session, course=student_only, user=lecturer, role="student")

    _student(db_session, owned, "A")
    _student(db_session, owned, "B")
    assignment = create_assignment(db_session, course=owned)
    create_assignment(db_session, course=owned)
    create_viva_session(db_session, assignment=assignment, state="submitted")
    create_viva_session(db_session, assignment=assignment, state="reviewed")
    create_viva_session(db_session, assignment=assignment, state="consent")
    sign_in(client, lecturer)

    resp = client.get("/api/v1/courses", params={"sort": "name"})

    assert resp.status_code == 200
    body = resp.json()
    assert (body["total"], body["page"], body["page_size"]) == (2, 1, 25)
    by_name = {item["name"]: item for item in body["items"]}
    assert list(by_name) == ["Co-owned", "Owned"]
    assert by_name["Co-owned"]["my_role"] == "co_owner"
    owned_item = by_name["Owned"]
    assert owned_item["my_role"] == "owner"
    assert owned_item["student_count"] == 2
    assert owned_item["assignment_count"] == 2
    assert owned_item["vivas_to_review"] == 1


def test_list_courses_tutor_sees_tutor_role(client: TestClient, db_session: Session) -> None:
    course = create_course(db_session)
    tutor = _staff(db_session, course, "tutor")
    sign_in(client, tutor)

    items = client.get("/api/v1/courses").json()["items"]

    assert [(item["id"], item["my_role"]) for item in items] == [(str(course.id), "tutor")]


def test_list_courses_pages_and_sort(client: TestClient, db_session: Session) -> None:
    lecturer = create_user(db_session, role="lecturer")
    for name in ("Charlie", "Alpha", "Bravo"):
        create_course(db_session, owner=lecturer, name=name)
    sign_in(client, lecturer)

    first = client.get("/api/v1/courses", params={"sort": "-name", "page_size": 2}).json()
    second = client.get(
        "/api/v1/courses", params={"sort": "-name", "page_size": 2, "page": 2}
    ).json()

    assert first["total"] == 3
    assert [c["name"] for c in first["items"]] == ["Charlie", "Bravo"]
    assert [c["name"] for c in second["items"]] == ["Alpha"]


def test_list_courses_bad_query_returns_validation_error(
    client: TestClient, db_session: Session
) -> None:
    sign_in(client, create_user(db_session, role="lecturer"))

    assert client.get("/api/v1/courses", params={"sort": "owner"}).status_code == 422
    assert client.get("/api/v1/courses", params={"page_size": 101}).status_code == 422
    assert client.get("/api/v1/courses", params={"page": 0}).status_code == 422


# Detail and update -----------------------------------------------------------------------


def test_get_course_staff_owner_first_and_assignments_latest_deadline_first(
    client: TestClient, db_session: Session
) -> None:
    owner = create_user(db_session, role="lecturer", display_name="Owner")
    course = create_course(db_session, owner=owner)
    add_course_member(db_session, course=course, user=owner, role="lecturer")
    _staff(db_session, course, "tutor", "Aaron Tutor")
    _staff(db_session, course, "lecturer", "Zoe Co-owner")
    _staff(db_session, course, "lecturer", "Bea Co-owner")
    early = create_assignment(db_session, course=course, title="Early")
    late = create_assignment(
        db_session,
        course=course,
        title="Late",
        deadline=early.deadline.replace(year=early.deadline.year + 1),
    )
    team_a = create_team(db_session, assignment=late)
    create_team(db_session, assignment=late)
    students = [_student(db_session, course, f"S{i}") for i in range(4)]
    for student in students[:3]:
        add_team_member(db_session, team=team_a, user=student)
    for student, state in zip(
        students, ("submitted", "reviewed", "consent", "not_open"), strict=True
    ):
        create_viva_session(db_session, assignment=late, user=student, state=state)
    sign_in(client, owner)

    resp = client.get(f"/api/v1/courses/{course.id}")

    assert resp.status_code == 200
    body = resp.json()
    assert body["my_role"] == "owner"
    assert [(s["display_name"], s["role"]) for s in body["staff"]] == [
        ("Owner", "owner"),
        ("Bea Co-owner", "co_owner"),
        ("Zoe Co-owner", "co_owner"),
        ("Aaron Tutor", "tutor"),
    ]
    assert [a["title"] for a in body["assignments"]] == ["Late", "Early"]
    assert body["assignments"][0]["progress"] == {
        "repos_imported": {"done": 0, "total": 2},
        "questions_approved": {"done": 0, "total": 3},
        "vivas_done": {"done": 2, "total": 3},
        "vivas_reviewed": {"done": 1, "total": 2},
    }
    assert body["retention_until"] == course.retention_until.isoformat()


def test_patch_course_co_owner_edits_only_fields_sent(
    client: TestClient, db_session: Session
) -> None:
    course = create_course(db_session, name="Old name", term="2026B")
    co_owner = _staff(db_session, course, "lecturer")
    sign_in(client, co_owner)
    later = (course.retention_until + timedelta(days=30)).isoformat()

    resp = _send(
        client,
        "PATCH",
        f"/courses/{course.id}",
        {"name": "New name", "data_mode": "real", "retention_until": later},
    )

    assert resp.status_code == 200
    body = resp.json()
    assert (body["name"], body["term"], body["data_mode"]) == ("New name", "2026B", "real")
    assert body["retention_until"] == later
    assert body["my_role"] == "co_owner"


@pytest.mark.parametrize("days", [-30, 0])
def test_patch_course_refuses_a_new_retention_date_that_is_not_after_today(
    client: TestClient, db_session: Session, days: int
) -> None:
    """The next tick would delete the course's data."""
    course = create_course(db_session)
    before = course.retention_until
    sign_in(client, _staff(db_session, course, "lecturer"))
    day = datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).date() + timedelta(days=days)

    resp = _send(
        client,
        "PATCH",
        f"/courses/{course.id}",
        {"name": "New name", "retention_until": day.isoformat()},
    )

    assert resp.status_code == 422
    assert resp.json()["error"]["fields"] == {"retention_until": "Choose a date after today."}
    db_session.refresh(course)
    assert course.retention_until == before
    assert course.name != "New name"


def test_patch_course_past_its_retention_date_still_saves_the_other_fields(
    client: TestClient, db_session: Session
) -> None:
    course = create_course(db_session)
    course.retention_until = date(2020, 1, 1)
    db_session.commit()
    sign_in(client, _staff(db_session, course, "lecturer"))

    resp = _send(
        client,
        "PATCH",
        f"/courses/{course.id}",
        {"name": "New name", "retention_until": "2020-01-01"},
    )

    assert resp.status_code == 200
    assert resp.json()["name"] == "New name"


def _dated_course(db_session: Session) -> tuple[Course, User, User]:
    """A course that keeps its data until 31 May 2099, its owner and a co-owner."""
    owner = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=owner, name="Old name")
    add_course_member(db_session, course=course, user=owner, role="lecturer")
    co_owner = _staff(db_session, course, "lecturer")
    course.retention_until = date(2099, 5, 31)
    db_session.commit()
    return course, owner, co_owner


def _date_changes(session: Session, course_id: uuid.UUID) -> list[tuple[Any, Any, Any]]:
    """Who changed the retention date, from what and to what, as the audit log holds it."""
    rows = session.scalars(
        select(AuditLog)
        .where(AuditLog.course_id == course_id, AuditLog.action == "change_retention")
        .order_by(AuditLog.at)
    )
    return [
        (row.actor_id, (row.before or {})["retention_until"], (row.after or {})["retention_until"])
        for row in rows
    ]


@pytest.mark.parametrize(
    ("role", "day"),
    [("owner", "2098-12-31"), ("owner", "2099-06-30"), ("co_owner", "2099-06-30")],
)
def test_patch_course_moves_the_retention_date_and_records_it_once(
    client: TestClient, db_session: Session, role: str, day: str
) -> None:
    course, owner, co_owner = _dated_course(db_session)
    user = owner if role == "owner" else co_owner
    sign_in(client, user)

    resp = _send(client, "PATCH", f"/courses/{course.id}", {"retention_until": day})

    assert resp.status_code == 200
    assert (resp.json()["my_role"], resp.json()["retention_until"]) == (role, day)
    assert _date_changes(db_session, course.id) == [(user.id, "2099-05-31", day)]


def test_patch_course_co_owner_cannot_move_the_retention_date_earlier(
    client: TestClient, db_session: Session
) -> None:
    """Only the owner can delete all course data, and an early date would do the same."""
    course, _, co_owner = _dated_course(db_session)
    sign_in(client, co_owner)

    resp = _send(
        client,
        "PATCH",
        f"/courses/{course.id}",
        {"name": "New name", "retention_until": "2099-05-30"},
    )

    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "validation_error"
    assert resp.json()["error"]["fields"] == {
        "retention_until": "Only the course's owner can choose an earlier date."
    }
    db_session.refresh(course)
    assert (course.name, course.retention_until) == ("Old name", date(2099, 5, 31))
    assert _date_changes(db_session, course.id) == []


@pytest.mark.parametrize("body", [{}, {"retention_until": "2099-05-31"}])
@pytest.mark.parametrize("role", ["owner", "co_owner"])
def test_patch_course_same_retention_date_is_not_recorded(
    client: TestClient, db_session: Session, role: str, body: dict[str, str]
) -> None:
    course, owner, co_owner = _dated_course(db_session)
    sign_in(client, owner if role == "owner" else co_owner)

    resp = _send(client, "PATCH", f"/courses/{course.id}", {"name": "New name", **body})

    assert resp.status_code == 200
    assert (resp.json()["name"], resp.json()["retention_until"]) == ("New name", "2099-05-31")
    assert _date_changes(db_session, course.id) == []


def _save_date(user_id: uuid.UUID, course_id: uuid.UUID, day: date) -> Callable[[Session], None]:
    """PATCH the date in a session that read the course before it had to wait."""

    def save(session: Session) -> None:
        # Kept in a variable: the session forgets a course nothing refers to.
        user, loaded = session.get(User, user_id), session.get(Course, course_id)
        assert user is not None and loaded is not None
        course_service.update_course(
            session, user, course_id, UpdateCourseRequest(retention_until=day)
        )
        assert loaded.retention_until == day

    return save


def test_two_saves_of_the_retention_date_follow_each_other(db_engine: Engine) -> None:
    """The second save is checked against, and logs, the date the first one saved."""
    factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with cleanup_committed_records(db_engine) as tracker:
        with factory() as session:
            course, owner, co_owner = _dated_course(session)
            tracker["courses"].append(course.id)
            tracker["users"] += [owner.id, co_owner.id]

        def owner_moves_it_to(day: date) -> Callable[[Session], None]:
            def move(session: Session) -> None:
                locked = session.get(Course, course.id, with_for_update={"key_share": True})
                assert locked is not None
                locked.retention_until = day

            return move

        # Later than the date the co-owner's page had, but earlier than the new one.
        refused = run_while_locked(
            factory,
            owner_moves_it_to(date(2099, 12, 31)),
            _save_date(co_owner.id, course.id, date(2099, 8, 31)),
        )
        assert isinstance(refused, AppError)
        assert refused.fields == {
            "retention_until": "Only the course's owner can choose an earlier date."
        }
        with factory() as check:
            saved = check.get(Course, course.id)
            assert saved is not None and saved.retention_until == date(2099, 12, 31)
            assert _date_changes(check, course.id) == []

        raised = run_while_locked(
            factory,
            owner_moves_it_to(date(2099, 7, 31)),
            _save_date(co_owner.id, course.id, date(2099, 8, 31)),
        )
        assert raised is None
        with factory() as check:
            assert _date_changes(check, course.id) == [(co_owner.id, "2099-07-31", "2099-08-31")]


def test_an_owner_who_just_handed_the_course_over_cannot_move_the_date_earlier(
    db_engine: Engine,
) -> None:
    factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with cleanup_committed_records(db_engine) as tracker:
        with factory() as session:
            course, owner, co_owner = _dated_course(session)
            tracker["courses"].append(course.id)
            tracker["users"] += [owner.id, co_owner.id]

        def transfer(session: Session) -> None:
            locked = session.get(Course, course.id, with_for_update={"key_share": True})
            assert locked is not None
            locked.owner_id = co_owner.id

        refused = run_while_locked(
            factory, transfer, _save_date(owner.id, course.id, date(2099, 1, 1))
        )

        assert isinstance(refused, AppError)
        assert refused.fields is not None and "retention_until" in refused.fields
        with factory() as check:
            saved = check.get(Course, course.id)
            assert saved is not None and saved.retention_until == date(2099, 5, 31)


def test_patch_course_explicit_null_or_unknown_field_returns_validation_error(
    client: TestClient, db_session: Session
) -> None:
    owner = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=owner)
    sign_in(client, owner)

    resp = _send(client, "PATCH", f"/courses/{course.id}", {"name": None, "owner_id": "x"})

    assert resp.status_code == 422
    assert {"name", "owner_id"} <= resp.json()["error"]["fields"].keys()


def test_course_routes_tutor_reads_but_cannot_change(
    client: TestClient, db_session: Session
) -> None:
    course = create_course(db_session)
    student = _student(db_session, course)
    sign_in(client, _staff(db_session, course, "tutor"))

    assert client.get(f"/api/v1/courses/{course.id}").status_code == 200
    assert client.get(f"/api/v1/courses/{course.id}/people").status_code == 200
    denied = [
        _send(client, "PATCH", f"/courses/{course.id}", {"name": "X"}),
        _send(
            client,
            "POST",
            f"/courses/{course.id}/members",
            {"name": "N", "student_id": "1", "email": "n@example.edu"},
        ),
        _send(client, "DELETE", f"/courses/{course.id}/members/{student.id}"),
        _send(
            client,
            "POST",
            f"/courses/{course.id}/assignments",
            {
                "title": "A",
                "deadline": "2027-01-01T00:00:00Z",
                "viva_opens_at": "2027-01-02T00:00:00Z",
                "viva_closes_at": "2027-01-03T00:00:00Z",
            },
        ),
    ]
    assert [r.status_code for r in denied] == [404, 404, 404, 404]
    assert db_session.get(User, student.id) is not None


def test_course_routes_another_course_returns_not_found(
    client: TestClient, db_session: Session
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    create_course(db_session, owner=lecturer)
    other = create_course(db_session)
    other_student = _student(db_session, other)
    sign_in(client, lecturer)

    responses = [
        client.get(f"/api/v1/courses/{other.id}"),
        client.get(f"/api/v1/courses/{other.id}/people"),
        client.get(f"/api/v1/courses/{uuid.uuid4()}"),
        _send(client, "PATCH", f"/courses/{other.id}", {"name": "Mine now"}),
        _send(client, "DELETE", f"/courses/{other.id}/members/{other_student.id}"),
    ]

    assert [r.status_code for r in responses] == [404] * 5
    assert {r.json()["error"]["code"] for r in responses} == {"not_found"}


# People ----------------------------------------------------------------------------------


def test_people_students_by_name_with_newest_assignment_team_and_invite_status(
    client: TestClient, db_session: Session
) -> None:
    owner = create_user(db_session, role="lecturer", display_name="Owner")
    course = create_course(db_session, owner=owner)
    tutor = _staff(db_session, course, "tutor", "Tutor")
    joined = _student(db_session, course, "bao", password="Correct-Horse-Battery-99!", number="s1")
    not_joined = _student(db_session, course, "An", number="s2")
    older = create_assignment(db_session, course=course)
    add_team_member(
        db_session, team=create_team(db_session, assignment=older, name="Old"), user=joined
    )
    newest = create_assignment(db_session, course=course)
    add_team_member(
        db_session, team=create_team(db_session, assignment=newest, name="New"), user=not_joined
    )
    sign_in(client, owner)

    body = client.get(f"/api/v1/courses/{course.id}/people").json()

    assert [
        (s["name"], s["student_id"], s["team"], s["invite_status"]) for s in body["students"]
    ] == [("An", "s2", "New", "not_sent"), ("bao", "s1", None, "joined")]
    assert body["students"][0]["email"] == not_joined.email
    assert [(s["id"], s["role"], s["invite_status"]) for s in body["staff"]] == [
        (str(owner.id), "owner", "joined"),
        (str(tutor.id), "tutor", "joined"),
    ]


def test_add_student_new_email_creates_account_without_password(
    client: TestClient, db_session: Session
) -> None:
    owner = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=owner, code="ISYS2101")
    sign_in(client, owner)

    resp = _send(
        client,
        "POST",
        f"/courses/{course.id}/members",
        {"name": " Nguyen An ", "student_id": "s3900001", "email": " An.Nguyen@Example.EDU "},
    )

    assert resp.status_code == 201
    body = resp.json()
    assert body["name"] == "Nguyen An"
    assert body["email"] == "an.nguyen@example.edu"
    assert (body["student_id"], body["team"], body["invite_status"]) == (
        "s3900001",
        None,
        "not_sent",
    )
    user = db_session.get(User, uuid.UUID(body["id"]))
    assert user is not None
    assert (user.role, user.password_hash) == ("student", None)


def test_add_student_existing_student_account_joins_and_keeps_its_name(
    client: TestClient, db_session: Session
) -> None:
    owner = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=owner)
    existing = _student(
        db_session, create_course(db_session), "Real Name", password="Correct-Horse-Battery-99!"
    )
    sign_in(client, owner)

    resp = _send(
        client,
        "POST",
        f"/courses/{course.id}/members",
        {"name": "Typed Name", "student_id": "s9", "email": existing.email.upper()},
    )

    assert resp.status_code == 201
    assert (resp.json()["id"], resp.json()["name"]) == (str(existing.id), "Real Name")
    assert resp.json()["invite_status"] == "joined"


def test_add_student_already_in_course_returns_conflict(
    client: TestClient, db_session: Session
) -> None:
    owner = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=owner, code="ISYS2101")
    student = _student(db_session, course)
    sign_in(client, owner)

    resp = _send(
        client,
        "POST",
        f"/courses/{course.id}/members",
        {"name": "Again", "student_id": "s1", "email": student.email},
    )

    assert resp.status_code == 409
    assert resp.json()["error"]["message"] == "This student is already in ISYS2101."


def test_add_student_staff_email_or_bad_email_returns_validation_error(
    client: TestClient, db_session: Session
) -> None:
    owner = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=owner)
    tutor = create_user(db_session, role="tutor")
    sign_in(client, owner)

    staff = _send(
        client,
        "POST",
        f"/courses/{course.id}/members",
        {"name": "T", "student_id": "s1", "email": tutor.email},
    )
    bad = _send(
        client,
        "POST",
        f"/courses/{course.id}/members",
        {"name": "T", "student_id": "s1", "email": "not-an-email", "role": "tutor"},
    )

    assert staff.status_code == 422
    assert staff.json()["error"]["fields"] == {"email": "This email belongs to a staff account."}
    assert bad.status_code == 422
    assert {"email", "role"} <= bad.json()["error"]["fields"].keys()


# Removing people -------------------------------------------------------------------------


def test_remove_student_leaves_teams_cancels_open_vivas_and_writes_audit(
    client: TestClient, db_session: Session
) -> None:
    owner = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=owner)
    student = _student(db_session, course)
    first = create_assignment(db_session, course=course)
    second = create_assignment(db_session, course=course)
    add_team_member(db_session, team=create_team(db_session, assignment=first), user=student)
    open_viva = create_viva_session(db_session, assignment=first, user=student, state="consent")
    declined = create_viva_session(db_session, assignment=second, user=student, state="declined")
    finished = create_viva_session(
        db_session, assignment=first, user=student, state="submitted", attempt=2
    )
    elsewhere = create_viva_session(db_session, user=student, state="consent")
    sign_in(client, owner)

    resp = _send(client, "DELETE", f"/courses/{course.id}/members/{student.id}")

    assert resp.status_code == 204
    db_session.expire_all()
    assert (
        db_session.scalar(
            select(CourseMember).where(
                CourseMember.course_id == course.id, CourseMember.user_id == student.id
            )
        )
        is None
    )
    assert (
        db_session.scalars(select(TeamMember).where(TeamMember.user_id == student.id)).all() == []
    )
    states = {
        v.id: v.state
        for v in db_session.scalars(select(VivaSession).where(VivaSession.user_id == student.id))
    }
    assert states == {
        open_viva.id: "cancelled",
        declined.id: "cancelled",
        finished.id: "submitted",
        elsewhere.id: "consent",
    }
    audit = db_session.scalars(
        select(AuditLog).where(AuditLog.course_id == course.id).order_by(AuditLog.entity)
    ).all()
    cancels = [a for a in audit if a.entity == "VivaSession"]
    assert {a.entity_id for a in cancels} == {open_viva.id, declined.id}
    assert {a.action for a in cancels} == {"cancel"}
    assert {a.before["state"] for a in cancels} == {"consent", "declined"}
    assert all(a.after == {"state": "cancelled", "reason": "removed_from_course"} for a in cancels)
    assert all(a.actor_id == owner.id for a in audit)
    removals = [a for a in audit if a.entity == "CourseMember"]
    assert [(a.action, a.before) for a in removals] == [
        ("remove", {"user_id": str(student.id), "role": "student"})
    ]


def test_remove_tutor_removes_membership_and_writes_audit(
    client: TestClient, db_session: Session
) -> None:
    owner = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=owner)
    tutor = _staff(db_session, course, "tutor")
    sign_in(client, owner)

    resp = _send(client, "DELETE", f"/courses/{course.id}/members/{tutor.id}")

    assert resp.status_code == 204
    assert client.get(f"/api/v1/courses/{course.id}/people").json()["staff"][1:] == []
    audit = db_session.scalars(select(AuditLog).where(AuditLog.course_id == course.id)).all()
    assert [(a.entity, a.before) for a in audit] == [
        ("CourseMember", {"user_id": str(tutor.id), "role": "tutor"})
    ]


def test_remove_owner_returns_conflict_and_non_member_not_found(
    client: TestClient, db_session: Session
) -> None:
    owner = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=owner)
    co_owner = _staff(db_session, course, "lecturer")
    outsider = create_user(db_session, role="student")
    sign_in(client, co_owner)

    owner_resp = _send(client, "DELETE", f"/courses/{course.id}/members/{owner.id}")
    outsider_resp = _send(client, "DELETE", f"/courses/{course.id}/members/{outsider.id}")

    assert owner_resp.status_code == 409
    assert owner_resp.json()["error"]["code"] == "conflict"
    assert outsider_resp.status_code == 404


def test_get_course_assignment_progress_counts_only_analysed_repositories(
    client: TestClient,
    db_session: Session,
) -> None:
    owner = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=owner)
    first = create_assignment(db_session, course=course, title="First")
    second = create_assignment(
        db_session,
        course=course,
        title="Second",
        deadline=first.deadline.replace(year=first.deadline.year + 1),
    )

    for status in ("analysed", "analysed", "importing", "failed"):
        team = create_team(db_session, assignment=first)
        create_repository(db_session, team=team, status=status)

    pending_team = create_team(db_session, assignment=second)
    create_repository(db_session, team=pending_team, status="pending")

    sign_in(client, owner)
    resp = client.get(f"/api/v1/courses/{course.id}")

    assert resp.status_code == 200
    by_title = {a["title"]: a["progress"] for a in resp.json()["assignments"]}
    assert by_title["First"]["repos_imported"] == {"done": 2, "total": 4}
    assert by_title["Second"]["repos_imported"] == {"done": 0, "total": 1}
