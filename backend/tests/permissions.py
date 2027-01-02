"""Declarative M1 route permission matrix and assertion helpers.

Every `/api/v1` route in the FastAPI app must have a matching `RoutePermission`
entry in `ROUTE_PERMISSIONS` (enforced by `test_route_permissions_table_covers_every_api_v1_route`).

How route owners add their routes:
1. Add one `RoutePermission(...)` entry to `ROUTE_PERMISSIONS` per HTTP method + path
   (using the exact FastAPI route template, e.g. `"/api/v1/courses/{course_id}"`).
2. Mark unauthenticated endpoints (such as `/api/v1/health`, sign-in, password reset,
   and public invite lookup) with `public=True`.
3. For authenticated endpoints, set `allowed_roles=frozenset({...})` using roles from
   `USER_ROLES` (`"lecturer"`, `"tutor"`, `"student"`).
4. For mutating endpoints that require a JSON body, pass `json_body={...}`.
5. For routes with path parameters or database preconditions, pass `setup=fn` where
   `fn(db_session)` creates the required fixtures and returns a `dict` of path
   parameter values (plus an optional `"json_body"` override and an optional
   `"query"` dict for query parameters such as `?assignment=`).
6. For course-scoped routes, pass `member_setup=fn`, where
   `fn(db_session, user, params)` runs for each signed-in role's new user with the
   params `setup` returned, so it can make that user a member of the course.
   `join_course()` adds them with the course role matching their account role
   (a lecturer joins as a co-owner). Without it every role would be an outsider and get 404.
   When `member_setup` is set, `assert_route_permissions` also checks that a user in each
   allowed role belonging to another course receives 404 `not_found`.
7. Call `assert_route_permissions(client, db_session, spec)` in your integration tests
   (or rely on `test_route_permissions_matrix_enforces_auth_and_roles` which runs all entries).
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from tests.factories import (
    add_course_member,
    add_team_member,
    create_answer_with_audio,
    create_assignment,
    create_course,
    create_flag,
    create_invite,
    create_job,
    create_question,
    create_repository,
    create_score,
    create_team,
    create_turn,
    create_user,
    create_viva_session,
    csrf_headers,
)

from vivacode.models import Appeal, Assignment, Course, CourseMember, Decision, VivaSession
from vivacode.models.users import USER_ROLES, User

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


@dataclass(frozen=True, slots=True)
class RoutePermission:
    """Expected access-control specification for one HTTP method and path template."""

    method: str
    path: str
    allowed_roles: frozenset[str] = frozenset()
    public: bool = False
    json_body: dict[str, Any] | None = None
    files: dict[str, Any] | None = None
    form_data: dict[str, Any] | None = None
    setup: Callable[[Session], dict[str, Any]] | None = None
    member_setup: Callable[[Session, User, dict[str, Any]], None] | None = None
    owner_only: bool = False
    student_own_resource: bool = False


def join_course(course_key: str = "course_id") -> Callable[[Session, User, dict[str, Any]], None]:
    """A `member_setup` that adds the signed-in user to the course named by
    `params[course_key]`, with the course role matching their account role."""

    def _join(db_session: Session, user: User, params: dict[str, Any]) -> None:
        db_session.add(CourseMember(course_id=params[course_key], user_id=user.id, role=user.role))
        db_session.commit()

    return _join


# Setups for the course, assignment and team routes (M2). Each returns the path
# params plus "course_id", which join_course() reads.


def _course(db_session: Session) -> dict[str, Any]:
    return {"course_id": create_course(db_session).id}


def _course_with_student(db_session: Session) -> dict[str, Any]:
    course = create_course(db_session)
    student = add_course_member(db_session, course=course, role="student")
    return {"course_id": course.id, "user_id": student.user_id}


def _assignment(db_session: Session) -> dict[str, Any]:
    assignment = create_assignment(db_session)
    return {"course_id": assignment.course_id, "assignment_id": assignment.id}


def _team(db_session: Session) -> dict[str, Any]:
    assignment = create_assignment(db_session)
    team = create_team(db_session, assignment=assignment)
    return {"course_id": assignment.course_id, "team_id": team.id}


def _repository(db_session: Session) -> dict[str, Any]:
    assignment = create_assignment(db_session)
    team = create_team(db_session, assignment=assignment)
    repo = create_repository(db_session, team=team)
    return {"course_id": assignment.course_id, "repository_id": repo.id}


def _analysed_repository(db_session: Session) -> dict[str, Any]:
    now = datetime.now(UTC)
    assignment = create_assignment(db_session)
    team = create_team(db_session, assignment=assignment)
    repo = create_repository(
        db_session,
        team=team,
        commit_sha="a" * 40,
        commit_committed_at=now - timedelta(hours=1),
        status="analysed",
        analysed_at=now,
    )
    return {"course_id": assignment.course_id, "repository_id": repo.id}


def _team_and_free_student(db_session: Session) -> dict[str, Any]:
    params = _team(db_session)
    course = db_session.get(Course, params["course_id"])
    assert course is not None
    student = add_course_member(db_session, course=course, role="student")
    return {**params, "json_body": {"user_id": str(student.user_id)}}


def _team_with_member(db_session: Session) -> dict[str, Any]:
    assignment = create_assignment(db_session)
    course = db_session.get(Course, assignment.course_id)
    assert course is not None
    team = create_team(db_session, assignment=assignment)
    other = create_team(db_session, assignment=assignment)
    student = add_course_member(db_session, course=course, role="student")
    user = db_session.get(User, student.user_id)
    add_team_member(db_session, team=team, user=user)
    return {
        "course_id": course.id,
        "team_id": team.id,
        "user_id": student.user_id,
        "json_body": {"team_id": str(other.id)},
    }


def join_as_owner(course_key: str = "course_id") -> Callable[[Session, User, dict[str, Any]], None]:
    """A `member_setup` for owner-only routes: a lecturer becomes the course owner (and a
    lecturer member, as create_course() makes them); other roles join as join_course() does."""

    def _join(db_session: Session, user: User, params: dict[str, Any]) -> None:
        db_session.add(CourseMember(course_id=params[course_key], user_id=user.id, role=user.role))
        if user.role == "lecturer":
            course = db_session.get(Course, params[course_key])
            assert course is not None
            course.owner_id = user.id
        db_session.commit()

    return _join


def _course_with_co_owner(db_session: Session) -> dict[str, Any]:
    course = create_course(db_session)
    co_owner = add_course_member(db_session, course=course, role="lecturer")
    return {"course_id": course.id, "json_body": {"user_id": str(co_owner.user_id)}}


def _course_with_student_data(db_session: Session) -> dict[str, Any]:
    assignment = create_assignment(db_session)
    course = db_session.get(Course, assignment.course_id)
    assert course is not None
    student = add_course_member(db_session, course=course, role="student")
    user = db_session.get(User, student.user_id)
    create_viva_session(db_session, assignment=assignment, user=user, state="submitted")
    return {"course_id": course.id, "student_id": student.user_id}


def _job(db_session: Session) -> dict[str, Any]:
    course = create_course(db_session)
    job = create_job(db_session, course=course)
    return {"course_id": course.id, "job_id": job.id}


def _failed_import_job(db_session: Session) -> dict[str, Any]:
    course = create_course(db_session)
    assignment = create_assignment(db_session, course=course)
    team = create_team(db_session, assignment=assignment)
    repo = create_repository(db_session, team=team, status="failed", error="Clone failed.")
    job = create_job(
        db_session,
        course=course,
        job_type="import",
        target_id=repo.id,
        status="failed",
        current_step="cloning",
        error="Clone failed.",
    )
    return {"course_id": course.id, "job_id": job.id}


def _course_and_stub_student(db_session: Session) -> dict[str, Any]:
    course = create_course(db_session)
    student = add_course_member(db_session, course=course, role="student")
    return {"course_id": course.id, "json_body": {"student_ids": [str(student.user_id)]}}


def _course_and_staff_invite_body(db_session: Session) -> dict[str, Any]:
    course = create_course(db_session)
    return {
        "course_id": course.id,
        "json_body": {"email": f"perm-staff-{uuid.uuid4().hex[:8]}@example.edu", "role": "tutor"},
    }


def _invite(db_session: Session) -> dict[str, Any]:
    course = create_course(db_session)
    invite, raw_token = create_invite(db_session, course=course, role="student")
    return {
        "course_id": course.id,
        "invite_id": invite.id,
        "token": raw_token,
        "json_body": {
            "display_name": "Perm Invited",
            "password": "Correct-Horse-Battery-99!",
        },
    }


def _student_viva_setup(db_session: Session) -> dict[str, Any]:
    """A ready viva whose window is open now, without a consent json_body override."""
    now = datetime.now(UTC)
    assignment = create_assignment(
        db_session,
        deadline=now - timedelta(days=2),
        viva_opens_at=now - timedelta(days=1),
        viva_closes_at=now + timedelta(days=6),
    )
    viva = create_viva_session(db_session, assignment=assignment, state="ready")
    return {
        "course_id": assignment.course_id,
        "viva_id": viva.id,
    }


def _open_viva(db_session: Session) -> dict[str, Any]:
    """A ready viva whose window is open now; join_viva() gives it to the student."""
    return {**_student_viva_setup(db_session), "json_body": {"consent_version": "2026-11-v1"}}


def _current_viva(db_session: Session) -> dict[str, Any]:
    params = _student_viva_setup(db_session)
    viva = db_session.get(VivaSession, params["viva_id"])
    assert viva is not None and viva.assignment_id is not None
    return {**params, "query": {"assignment": str(viva.assignment_id)}}


def _running_viva_answer(db_session: Session) -> dict[str, Any]:
    """A started viva with a question turn ready for POST /vivas/{id}/answers."""
    params = _student_viva_setup(db_session)
    viva = db_session.get(VivaSession, params["viva_id"])
    assert viva is not None
    now = datetime.now(UTC)
    viva.state = "question_shown"
    viva.started_at = now
    db_session.commit()
    turn = create_turn(db_session, viva_session=viva, seq=1)
    turn.shown_at = now
    turn.answer_deadline = now + timedelta(minutes=2)
    db_session.commit()
    return {
        **params,
        "form_data": {"turn_id": str(turn.id)},
    }


def join_viva(db_session: Session, user: User, params: dict[str, Any]) -> None:
    """A `member_setup` for the student's own viva routes: joins the course, and a
    student account takes over the viva, since only its own student may use it."""
    join_course()(db_session, user, params)
    if user.role == "student":
        viva = db_session.get(VivaSession, params["viva_id"])
        assert viva is not None
        viva.user_id = user.id
        db_session.commit()


def _answer_audio(db_session: Session) -> dict[str, Any]:
    """A submitted viva's answer with its audio saved."""
    answer = create_answer_with_audio(db_session)
    viva = db_session.get(VivaSession, answer.session_id)
    assert viva is not None and viva.assignment_id is not None
    assignment = db_session.get(Assignment, viva.assignment_id)
    assert assignment is not None
    return {"course_id": assignment.course_id, "turn_id": answer.id}


def _student_with_question(db_session: Session) -> dict[str, Any]:
    """A course student in a team with one valid pool question (L9 routes)."""
    assignment = create_assignment(db_session)
    course = db_session.get(Course, assignment.course_id)
    assert course is not None
    team = create_team(db_session, assignment=assignment)
    member = add_course_member(db_session, course=course, role="student")
    student = db_session.get(User, member.user_id)
    assert student is not None
    add_team_member(db_session, team=team, user=student)
    question = create_question(db_session, assignment=assignment, user=student)
    return {
        "course_id": course.id,
        "assignment_id": assignment.id,
        "student_id": student.id,
        "question_id": question.id,
        "query": {"assignment": str(assignment.id)},
    }


def _question(db_session: Session) -> dict[str, Any]:
    params = _student_with_question(db_session)
    return {
        "course_id": params["course_id"],
        "question_id": params["question_id"],
        "json_body": {"selected": True},
    }


def _student_pool(db_session: Session) -> dict[str, Any]:
    params = _student_with_question(db_session)
    return {
        "course_id": params["course_id"],
        "student_id": params["student_id"],
        "query": params["query"],
    }


def _open_vivas_body(db_session: Session) -> dict[str, Any]:
    params = _student_with_question(db_session)
    return {
        "course_id": params["course_id"],
        "assignment_id": params["assignment_id"],
        "json_body": {"student_ids": [str(params["student_id"])]},
    }


def _submitted_viva(db_session: Session) -> dict[str, Any]:
    """A submitted viva with one answer, for the review routes (L11)."""
    answer = create_answer_with_audio(db_session)
    viva = db_session.get(VivaSession, answer.session_id)
    assert viva is not None and viva.assignment_id is not None
    assignment = db_session.get(Assignment, viva.assignment_id)
    assert assignment is not None
    return {
        "course_id": assignment.course_id,
        "viva_id": viva.id,
        "turn_id": answer.id,
    }


def _decision_body(db_session: Session) -> dict[str, Any]:
    return {
        **_submitted_viva(db_session),
        "json_body": {"decision": "accept", "note": "", "version": 0},
    }


def _decided_viva(db_session: Session) -> dict[str, Any]:
    """A reviewed viva with its decision, for the result and the appeal (S19)."""
    params = _submitted_viva(db_session)
    viva = db_session.get(VivaSession, params["viva_id"])
    assert viva is not None
    viva.state = "reviewed"
    db_session.add(Decision(session_id=viva.id, outcome="concern"))
    db_session.commit()
    return params


def _appeal(db_session: Session) -> dict[str, Any]:
    params = _decided_viva(db_session)
    appeal = Appeal(session_id=params["viva_id"], text="I explained this in question 2.")
    db_session.add(appeal)
    db_session.commit()
    return {"course_id": params["course_id"], "appeal_id": appeal.id}


def _reset_viva_body(db_session: Session) -> dict[str, Any]:
    return {
        **_submitted_viva(db_session),
        "json_body": {"type": "technical", "note": "Microphone failed at question 2."},
    }


def _score_override(db_session: Session) -> dict[str, Any]:
    """A submitted viva with one scored question."""
    assignment = create_assignment(db_session)
    viva = create_viva_session(db_session, assignment=assignment, state="submitted")
    student = db_session.get(User, viva.user_id)
    assert student is not None
    question = create_question(db_session, assignment=assignment, user=student)
    create_turn(db_session, viva_session=viva, question_id=question.id)
    score = create_score(db_session, viva_session=viva, question_id=question.id)
    return {
        "course_id": assignment.course_id,
        "viva_id": viva.id,
        "json_body": {
            "question": 1,
            "criterion": "understanding",
            "score": 3,
            "note": "Right.",
            "based_on_id": str(score.id),
        },
    }


def _flag_change(db_session: Session) -> dict[str, Any]:
    params = _submitted_viva(db_session)
    viva = db_session.get(VivaSession, params["viva_id"])
    assert viva is not None
    flag = create_flag(db_session, viva_session=viva)
    return {
        "course_id": params["course_id"],
        "flag_id": flag.id,
        "json_body": {"not_useful": True},
    }


def _turn_change(db_session: Session) -> dict[str, Any]:
    return {**_submitted_viva(db_session), "json_body": {"not_accurate": True}}


_STAFF = frozenset({"lecturer", "tutor"})
_STUDENT = frozenset({"student"})
_LECTURER = frozenset({"lecturer"})
_ASSIGNMENT_BODY = {
    "title": "Permission check",
    "deadline": "2027-01-10T10:00:00Z",
    "viva_opens_at": "2027-01-11T02:00:00Z",
    "viva_closes_at": "2027-01-18T10:00:00Z",
}


ROUTE_PERMISSIONS: tuple[RoutePermission, ...] = (
    RoutePermission(
        method="GET",
        path="/api/v1/health",
        public=True,
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/auth/login",
        public=True,
        json_body={"email": "nobody@example.edu", "password": "wrong-password"},
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/auth/logout",
        public=True,
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/auth/password-reset",
        public=True,
        json_body={"email": "nobody@example.edu"},
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/auth/password-reset/confirm",
        public=True,
        # A made-up token answers not_found by design, which this table treats as
        # blocked, so send an empty one: validation_error proves the route is open.
        json_body={"token": "", "new_password": "x"},
    ),
    RoutePermission(
        method="GET",
        path="/api/v1/me",
        allowed_roles=frozenset({"lecturer", "tutor", "student"}),
    ),
    RoutePermission(
        method="PATCH",
        path="/api/v1/me",
        allowed_roles=frozenset({"lecturer", "tutor", "student"}),
        json_body={},
    ),
    RoutePermission(method="GET", path="/api/v1/courses", allowed_roles=_STAFF),
    RoutePermission(
        method="POST",
        path="/api/v1/courses",
        allowed_roles=_LECTURER,
        json_body={
            "name": "Permission check",
            "code": "PERM101",
            "term": "2026B",
            "data_mode": "demo",
        },
    ),
    RoutePermission(
        method="GET",
        path="/api/v1/courses/{course_id}",
        allowed_roles=_STAFF,
        setup=_course,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="PATCH",
        path="/api/v1/courses/{course_id}",
        allowed_roles=_LECTURER,
        json_body={"name": "Renamed"},
        setup=_course,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="DELETE",
        path="/api/v1/courses/{course_id}",
        allowed_roles=_LECTURER,
        setup=_course,
        member_setup=join_as_owner(),
        owner_only=True,
    ),
    RoutePermission(
        method="GET",
        path="/api/v1/courses/{course_id}/people",
        allowed_roles=_STAFF,
        setup=_course,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/courses/{course_id}/members",
        allowed_roles=_LECTURER,
        json_body={"name": "Perm Student", "student_id": "s0000001", "email": "perm@example.edu"},
        setup=_course,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/courses/{course_id}/students/import",
        allowed_roles=_LECTURER,
        files={"file": ("students.csv", b"name,student_id,email\n", "text/csv")},
        setup=_course,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="DELETE",
        path="/api/v1/courses/{course_id}/members/{user_id}",
        allowed_roles=_LECTURER,
        setup=_course_with_student,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="DELETE",
        path="/api/v1/courses/{course_id}/students/{student_id}/data",
        allowed_roles=_LECTURER,
        setup=_course_with_student_data,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="DELETE",
        path="/api/v1/courses/{course_id}/data",
        allowed_roles=_LECTURER,
        setup=_course,
        member_setup=join_as_owner(),
        owner_only=True,
    ),
    RoutePermission(
        method="GET",
        path="/api/v1/courses/{course_id}/audit-log",
        allowed_roles=_LECTURER,
        setup=_course,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/courses/{course_id}/transfer-ownership",
        allowed_roles=_LECTURER,
        setup=_course_with_co_owner,
        member_setup=join_as_owner(),
        owner_only=True,
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/courses/{course_id}/assignments",
        allowed_roles=_LECTURER,
        json_body=_ASSIGNMENT_BODY,
        setup=_course,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="GET",
        path="/api/v1/assignments/{assignment_id}",
        allowed_roles=_STAFF,
        setup=_assignment,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="GET",
        path="/api/v1/assignments/{assignment_id}/timing-estimate",
        allowed_roles=_STAFF,
        setup=_assignment,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="PATCH",
        path="/api/v1/assignments/{assignment_id}",
        allowed_roles=_LECTURER,
        json_body={"title": "Renamed"},
        setup=_assignment,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="DELETE",
        path="/api/v1/assignments/{assignment_id}",
        allowed_roles=_LECTURER,
        setup=_assignment,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/assignments/{assignment_id}/teams",
        allowed_roles=_LECTURER,
        json_body={"name": "Permission team"},
        setup=_assignment,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/assignments/{assignment_id}/teams/import",
        allowed_roles=_LECTURER,
        files={"file": ("teams.csv", b"team,email\n", "text/csv")},
        setup=_assignment,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="GET",
        path="/api/v1/teams/{team_id}",
        allowed_roles=_STAFF,
        setup=_team,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="DELETE",
        path="/api/v1/teams/{team_id}",
        allowed_roles=_LECTURER,
        setup=_team,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/teams/{team_id}/members",
        allowed_roles=_LECTURER,
        setup=_team_and_free_student,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="DELETE",
        path="/api/v1/teams/{team_id}/members/{user_id}",
        allowed_roles=_LECTURER,
        setup=_team_with_member,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/teams/{team_id}/members/{user_id}/move",
        allowed_roles=_LECTURER,
        setup=_team_with_member,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/teams/{team_id}/repository",
        allowed_roles=_LECTURER,
        json_body={
            "url": "https://github.com/example-org/perm-repo",
            "commit": {"kind": "before_deadline", "value": None},
            "template_commit": None,
            "exclude_patterns": [],
        },
        setup=_team,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="GET",
        path="/api/v1/repositories/{repository_id}",
        allowed_roles=_STAFF,
        setup=_repository,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="GET",
        path="/api/v1/repositories/{repository_id}/authors",
        allowed_roles=_STAFF,
        setup=_repository,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="PUT",
        path="/api/v1/repositories/{repository_id}/authors",
        allowed_roles=_LECTURER,
        json_body={"authors": []},
        setup=_repository,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="GET",
        path="/api/v1/repositories/{repository_id}/authorship",
        allowed_roles=_STAFF,
        setup=_analysed_repository,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="GET",
        path="/api/v1/repositories/{repository_id}/hotspots",
        allowed_roles=_STAFF,
        setup=_analysed_repository,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="GET",
        path="/api/v1/repositories/{repository_id}/flags",
        allowed_roles=_STAFF,
        setup=_analysed_repository,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="GET",
        path="/api/v1/jobs/{job_id}",
        allowed_roles=_STAFF,
        setup=_job,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/jobs/{job_id}/retry",
        allowed_roles=_LECTURER,
        setup=_failed_import_job,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/courses/{course_id}/invites",
        allowed_roles=_LECTURER,
        setup=_course_and_stub_student,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/courses/{course_id}/staff-invites",
        allowed_roles=_LECTURER,
        setup=_course_and_staff_invite_body,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="GET",
        path="/api/v1/invites/{token}",
        public=True,
        setup=_invite,
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/invites/{token}/accept",
        public=True,
        setup=_invite,
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/invites/{invite_id}/resend",
        allowed_roles=_LECTURER,
        setup=_invite,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/invites/{invite_id}/link",
        allowed_roles=_LECTURER,
        setup=_invite,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="GET",
        path="/api/v1/me/vivas",
        allowed_roles=_STUDENT,
    ),
    RoutePermission(
        method="GET",
        path="/api/v1/vivas/current",
        allowed_roles=_STUDENT,
        setup=_current_viva,
        member_setup=join_viva,
    ),
    RoutePermission(
        method="GET",
        path="/api/v1/vivas/{viva_id}",
        allowed_roles=_STUDENT,
        setup=_student_viva_setup,
        member_setup=join_viva,
        student_own_resource=True,
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/vivas/{viva_id}/consent",
        allowed_roles=_STUDENT,
        setup=_open_viva,
        member_setup=join_viva,
        student_own_resource=True,
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/vivas/{viva_id}/decline-consent",
        allowed_roles=_STUDENT,
        setup=_open_viva,
        member_setup=join_viva,
        student_own_resource=True,
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/vivas/{viva_id}/mic-check",
        allowed_roles=_STUDENT,
        files={"file": ("mic-check.webm", b"short clip", "audio/webm")},
        setup=_open_viva,
        member_setup=join_viva,
        student_own_resource=True,
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/vivas/{viva_id}/mic-check/confirm",
        allowed_roles=_STUDENT,
        setup=_open_viva,
        member_setup=join_viva,
        student_own_resource=True,
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/vivas/{viva_id}/start",
        allowed_roles=_STUDENT,
        setup=_student_viva_setup,
        member_setup=join_viva,
        student_own_resource=True,
    ),
    RoutePermission(
        method="GET",
        path="/api/v1/vivas/{viva_id}/next",
        allowed_roles=_STUDENT,
        setup=_student_viva_setup,
        member_setup=join_viva,
        student_own_resource=True,
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/vivas/{viva_id}/answers",
        allowed_roles=_STUDENT,
        files={"audio": ("answer.webm", b"fake webm audio", "audio/webm")},
        setup=_running_viva_answer,
        member_setup=join_viva,
        student_own_resource=True,
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/vivas/{viva_id}/attach",
        allowed_roles=_STUDENT,
        setup=_student_viva_setup,
        member_setup=join_viva,
        student_own_resource=True,
    ),
    RoutePermission(
        method="GET",
        path="/api/v1/vivas/{viva_id}/queue",
        allowed_roles=_STUDENT,
        setup=_student_viva_setup,
        member_setup=join_viva,
        student_own_resource=True,
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/vivas/{viva_id}/events",
        allowed_roles=_STUDENT,
        json_body={
            "events": [{"type": "tab_hidden", "at": "2026-12-15T00:00:00Z"}],
        },
        setup=_student_viva_setup,
        member_setup=join_viva,
        student_own_resource=True,
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/vivas/{viva_id}/technical-problem",
        allowed_roles=_STUDENT,
        setup=_student_viva_setup,
        member_setup=join_viva,
        student_own_resource=True,
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/vivas/{viva_id}/finish",
        allowed_roles=_STUDENT,
        setup=_student_viva_setup,
        member_setup=join_viva,
        student_own_resource=True,
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/vivas/{viva_id}/survey",
        allowed_roles=_STUDENT,
        json_body={"answers": {"q1": 5}, "comment": "Fair viva."},
        setup=_student_viva_setup,
        member_setup=join_viva,
        student_own_resource=True,
    ),
    RoutePermission(
        method="GET",
        path="/api/v1/vivas/{viva_id}/result",
        allowed_roles=_STUDENT,
        setup=_decided_viva,
        member_setup=join_viva,
        student_own_resource=True,
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/vivas/{viva_id}/appeal",
        allowed_roles=_STUDENT,
        json_body={"text": "I explained this in question 2."},
        setup=_decided_viva,
        member_setup=join_viva,
        student_own_resource=True,
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/appeals/{appeal_id}/reply",
        allowed_roles=_STAFF,
        json_body={"reply": "We can talk about it in class."},
        setup=_appeal,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="GET",
        path="/api/v1/turns/{turn_id}/audio",
        allowed_roles=_STAFF,
        setup=_answer_audio,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/assignments/{assignment_id}/questions/generate",
        allowed_roles=_STAFF,
        setup=_assignment,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="GET",
        path="/api/v1/students/{student_id}/questions",
        allowed_roles=_STAFF,
        setup=_student_pool,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="GET",
        path="/api/v1/assignments/{assignment_id}/vivas",
        allowed_roles=_STAFF,
        setup=_assignment,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="GET",
        path="/api/v1/assignments/{assignment_id}/export.csv",
        allowed_roles=_STAFF,
        setup=_assignment,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="GET",
        path="/api/v1/vivas/{viva_id}/review",
        allowed_roles=_STAFF,
        setup=_submitted_viva,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/vivas/{viva_id}/decision",
        allowed_roles=_STAFF,
        setup=_decision_body,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/vivas/{viva_id}/continue",
        allowed_roles=_STAFF,
        setup=_submitted_viva,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/vivas/{viva_id}/reset",
        allowed_roles=_STAFF,
        setup=_reset_viva_body,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="PATCH",
        path="/api/v1/questions/{question_id}",
        allowed_roles=_STAFF,
        setup=_question,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/questions/{question_id}/regenerate",
        allowed_roles=_STAFF,
        setup=_question,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/students/{student_id}/questions/regenerate",
        allowed_roles=_STAFF,
        setup=_student_pool,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/students/{student_id}/questions",
        allowed_roles=_STAFF,
        json_body={
            "text": "Why does this function return the order total?",
            "type": "why",
            "difficulty": "easy",
            "file_path": "src/orders.py",
            "start_line": 1,
            "end_line": 3,
            "expected_points": ["It reads the total", "It returns it unchanged"],
        },
        setup=_student_pool,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/students/{student_id}/questions/selection",
        allowed_roles=_STAFF,
        json_body={"action": "auto"},
        setup=_student_pool,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="PUT",
        path="/api/v1/students/{student_id}/accommodation",
        allowed_roles=_LECTURER,
        json_body={"short_viva_questions": None},
        setup=_student_pool,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/assignments/{assignment_id}/vivas/open",
        allowed_roles=_LECTURER,
        setup=_open_vivas_body,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="POST",
        path="/api/v1/vivas/{viva_id}/scores",
        allowed_roles=_STAFF,
        setup=_score_override,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="PATCH",
        path="/api/v1/flags/{flag_id}",
        allowed_roles=_STAFF,
        setup=_flag_change,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="PATCH",
        path="/api/v1/turns/{turn_id}",
        allowed_roles=_STAFF,
        setup=_turn_change,
        member_setup=join_course(),
    ),
    RoutePermission(
        method="GET",
        path="/api/v1/admin/llm-usage",
        allowed_roles=_LECTURER,
    ),
)


def _resolve_request(
    spec: RoutePermission, db_session: Session
) -> tuple[str, dict[str, Any] | None, dict[str, Any] | None, dict[str, Any]]:
    if spec.setup is None:
        return spec.path, spec.json_body, spec.form_data, {}
    params = dict(spec.setup(db_session))
    body = params.pop("json_body", spec.json_body)
    form_data = params.pop("form_data", spec.form_data)
    query = params.pop("query", None)
    path = spec.path.format(**params)
    if query:
        path = f"{path}?{urlencode(query)}"
    return path, body, form_data, params


def assert_route_permissions(
    client: TestClient,
    db_session: Session,
    spec: RoutePermission,
) -> None:
    """Assert unauthenticated (401), cross-course outsider (404), disallowed-role (404),
    and allowed-role behavior."""
    if not spec.public and not spec.allowed_roles:
        raise ValueError(f"Route {spec.method} {spec.path} must be public or allow >=1 role")

    resolved_path, body, form_data, params = _resolve_request(spec, db_session)
    if spec.files is not None:
        payload_kwargs: dict[str, Any] = {"files": spec.files}
        if form_data is not None:
            payload_kwargs["data"] = form_data
    else:
        payload_kwargs = {"json": body}
    is_mutating = spec.method.upper() not in SAFE_METHODS

    client.cookies.clear()
    unauth_headers = csrf_headers(client) if is_mutating else {}
    unauth_resp = client.request(
        spec.method,
        resolved_path,
        **payload_kwargs,
        headers=unauth_headers,
    )

    if spec.public:
        assert unauth_resp.status_code < 500, (
            f"Public route {spec.method} {spec.path} returned {unauth_resp.status_code}"
        )
        assert unauth_resp.status_code not in {403, 404}, (
            f"Public route {spec.method} {spec.path} returned {unauth_resp.status_code}"
        )
        return

    assert unauth_resp.status_code == 401, (
        f"Unauthenticated {spec.method} {spec.path} returned {unauth_resp.status_code}"
    )
    assert unauth_resp.json()["error"]["code"] == "unauthenticated"

    test_password = "Correct-Horse-Battery-99!"
    if spec.member_setup is not None:
        other_course = create_course(db_session)
        for role in sorted(spec.allowed_roles):
            client.cookies.clear()
            outsider = create_user(db_session, password=test_password, role=role)
            add_course_member(db_session, course=other_course, user=outsider, role=role)
            login_resp = client.post(
                "/api/v1/auth/login",
                json={"email": outsider.email, "password": test_password},
                headers=csrf_headers(client),
            )
            assert login_resp.status_code == 200

            req_headers = csrf_headers(client) if is_mutating else {}
            resp = client.request(
                spec.method,
                resolved_path,
                **payload_kwargs,
                headers=req_headers,
            )
            assert resp.status_code == 404, (
                f"Another course's {role!r} on {spec.method} {spec.path} got {resp.status_code}"
            )
            assert resp.json()["error"]["code"] == "not_found"

    if spec.owner_only:
        assert "course_id" in params, (
            f"owner_only route {spec.method} {spec.path} must return course_id from setup"
        )
        client.cookies.clear()
        co_owner = create_user(db_session, password=test_password, role="lecturer")
        course = db_session.get(Course, params["course_id"])
        assert course is not None
        add_course_member(db_session, course=course, user=co_owner, role="lecturer")
        login_resp = client.post(
            "/api/v1/auth/login",
            json={"email": co_owner.email, "password": test_password},
            headers=csrf_headers(client),
        )
        assert login_resp.status_code == 200
        req_headers = csrf_headers(client) if is_mutating else {}
        resp = client.request(
            spec.method,
            resolved_path,
            **payload_kwargs,
            headers=req_headers,
        )
        assert resp.status_code == 404, (
            f"Same-course co-owner on owner-only {spec.method} {spec.path} got {resp.status_code}"
        )
        assert resp.json()["error"]["code"] == "not_found"

    if spec.student_own_resource:
        assert "course_id" in params, (
            f"student_own_resource route {spec.method} {spec.path} must return course_id"
        )
        client.cookies.clear()
        classmate = create_user(db_session, password=test_password, role="student")
        course = db_session.get(Course, params["course_id"])
        assert course is not None
        add_course_member(db_session, course=course, user=classmate, role="student")
        login_resp = client.post(
            "/api/v1/auth/login",
            json={"email": classmate.email, "password": test_password},
            headers=csrf_headers(client),
        )
        assert login_resp.status_code == 200
        req_headers = csrf_headers(client) if is_mutating else {}
        resp = client.request(
            spec.method,
            resolved_path,
            **payload_kwargs,
            headers=req_headers,
        )
        assert resp.status_code == 404, (
            f"Same-course classmate on {spec.method} {spec.path} got {resp.status_code}"
        )
        assert resp.json()["error"]["code"] == "not_found"

    # Check disallowed roles before allowed ones so a DELETE route does not remove
    # the resource before another role tries to join it.
    for role in sorted(USER_ROLES, key=lambda r: r in spec.allowed_roles):
        client.cookies.clear()
        user = create_user(db_session, password=test_password, role=role)
        if spec.member_setup is not None:
            spec.member_setup(db_session, user, params)
        login_resp = client.post(
            "/api/v1/auth/login",
            json={"email": user.email, "password": test_password},
            headers=csrf_headers(client),
        )
        assert login_resp.status_code == 200

        req_headers = csrf_headers(client) if is_mutating else {}
        resp = client.request(
            spec.method,
            resolved_path,
            **payload_kwargs,
            headers=req_headers,
        )
        if role in spec.allowed_roles:
            assert resp.status_code not in {401, 403, 404}, (
                f"Allowed role {role!r} on {spec.method} {spec.path} got {resp.status_code}"
            )
            assert resp.status_code < 500, (
                f"Allowed role {role!r} on {spec.method} {spec.path} got {resp.status_code}"
            )
        else:
            assert resp.status_code == 404, (
                f"Disallowed role {role!r} on {spec.method} {spec.path} got {resp.status_code}"
            )
            assert resp.json()["error"]["code"] == "not_found"
