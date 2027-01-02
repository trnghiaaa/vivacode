import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

import pytest
from fastapi import Depends, FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from tests.factories import (
    add_course_member,
    add_team_member,
    create_assignment,
    create_course,
    create_git_alias,
    create_repository,
    create_team,
    create_turn,
    create_user,
    create_viva_session,
    csrf_headers,
    sign_in,
)
from tests.permissions import (
    ROUTE_PERMISSIONS,
    SAFE_METHODS,
    RoutePermission,
    assert_route_permissions,
    join_course,
)

from vivacode.api.deps import DbSession, require_lecturer, require_staff, require_student
from vivacode.config import Settings
from vivacode.main import create_app
from vivacode.models import VivaSession
from vivacode.models.users import User
from vivacode.services import auth as auth_service
from vivacode.services import courses as courses_service
from vivacode.viva.consent import CONSENT_VERSION

_HTTP_METHODS = frozenset({"get", "post", "put", "patch", "delete"})


def _discover_api_v1_routes(app: FastAPI) -> set[tuple[str, str]]:
    """Discover all `(METHOD, path)` pairs under `/api/v1/` using public FastAPI APIs.

    FastAPI 0.165+ lazily wraps included routers rather than expanding `APIRoute`
    objects directly onto `app.routes`, so we query `app.openapi()["paths"]` and
    also include any direct `APIRoute` entries on `app.routes`. Routes marked
    `include_in_schema=False` (such as future internal endpoints) are not in
    OpenAPI and must be tested separately.
    """
    discovered: set[tuple[str, str]] = set()

    for path, operations in app.openapi().get("paths", {}).items():
        if not path.startswith("/api/v1/") or not isinstance(operations, dict):
            continue
        for method in operations:
            if method.lower() in _HTTP_METHODS:
                discovered.add((method.upper(), path))

    for route in app.routes:
        if not isinstance(route, APIRoute) or not route.path.startswith("/api/v1/"):
            continue
        for method in route.methods or ():
            if method.lower() in _HTTP_METHODS:
                discovered.add((method.upper(), route.path))

    return discovered


def test_route_permissions_table_covers_every_api_v1_route(test_settings: Settings) -> None:
    fresh_app = create_app(settings=test_settings)
    discovered_routes = _discover_api_v1_routes(fresh_app)
    assert discovered_routes, (
        "route discovery no longer works with this FastAPI version, update the helper"
    )

    declared_routes = {(spec.method.upper(), spec.path) for spec in ROUTE_PERMISSIONS}
    assert len(declared_routes) == len(ROUTE_PERMISSIONS), (
        "Duplicate entries found in ROUTE_PERMISSIONS"
    )
    missing = sorted(discovered_routes - declared_routes)
    stale = sorted(declared_routes - discovered_routes)
    assert not missing and not stale, (
        f"ROUTE_PERMISSIONS out of sync with /api/v1 routes. Missing={missing}, Stale={stale}"
    )


def test_route_permissions_matrix_enforces_auth_and_roles(
    client: TestClient,
    db_session: Session,
) -> None:
    for spec in ROUTE_PERMISSIONS:
        assert_route_permissions(client, db_session, spec)


def test_assert_route_permissions_enforces_restricted_roles(
    client: TestClient,
    db_session: Session,
) -> None:
    app = client.app
    assert isinstance(app, FastAPI)

    @app.get("/_test/perm/lecturer-only")
    def _lecturer_only(
        user: Annotated[User, Depends(require_lecturer)],
    ) -> dict[str, str]:
        return {"role": user.role}

    @app.get("/_test/perm/staff-only")
    def _staff_only(
        user: Annotated[User, Depends(require_staff)],
    ) -> dict[str, str]:
        return {"role": user.role}

    @app.get("/_test/perm/student-only")
    def _student_only(
        user: Annotated[User, Depends(require_student)],
    ) -> dict[str, str]:
        return {"role": user.role}

    assert_route_permissions(
        client,
        db_session,
        RoutePermission("GET", "/_test/perm/lecturer-only", allowed_roles=frozenset({"lecturer"})),
    )
    assert_route_permissions(
        client,
        db_session,
        RoutePermission(
            "GET",
            "/_test/perm/staff-only",
            allowed_roles=frozenset({"lecturer", "tutor"}),
        ),
    )
    assert_route_permissions(
        client,
        db_session,
        RoutePermission("GET", "/_test/perm/student-only", allowed_roles=frozenset({"student"})),
    )


def test_assert_route_permissions_enforces_cross_course_isolation(
    client: TestClient,
    db_session: Session,
) -> None:
    app = client.app
    assert isinstance(app, FastAPI)

    @app.get("/_test/perm/courses/{course_id}/scoped")
    def _scoped_course_route(
        course_id: uuid.UUID,
        user: Annotated[User, Depends(require_staff)],
        session: DbSession,
    ) -> dict[str, bool]:
        courses_service.get_course(session, user, course_id, "read")
        return {"ok": True}

    @app.get("/_test/perm/courses/{course_id}/leaking")
    def _leaking_course_route(
        course_id: uuid.UUID,
        user: Annotated[User, Depends(require_staff)],
    ) -> dict[str, bool]:
        _ = (course_id, user)
        return {"ok": True}

    assert_route_permissions(
        client,
        db_session,
        RoutePermission(
            "GET",
            "/_test/perm/courses/{course_id}/scoped",
            allowed_roles=frozenset({"lecturer", "tutor"}),
            setup=lambda s: {"course_id": create_course(s).id},
            member_setup=join_course(),
        ),
    )

    with pytest.raises(AssertionError, match="Another course's"):
        assert_route_permissions(
            client,
            db_session,
            RoutePermission(
                "GET",
                "/_test/perm/courses/{course_id}/leaking",
                allowed_roles=frozenset({"lecturer", "tutor"}),
                setup=lambda s: {"course_id": create_course(s).id},
                member_setup=join_course(),
            ),
        )


def _dummy_path(path_template: str) -> str:
    return re.sub(
        r"\{([^}]+)\}",
        lambda match: "dummy-token" if match.group(1) == "token" else str(uuid.uuid4()),
        path_template,
    )


def test_every_mutating_api_v1_route_enforces_csrf_and_origin(client: TestClient) -> None:
    mutating = [spec for spec in ROUTE_PERMISSIONS if spec.method.upper() not in SAFE_METHODS]
    assert mutating

    for spec in mutating:
        path = _dummy_path(spec.path)
        client.cookies.clear()
        valid_headers = csrf_headers(client)
        valid_origin = valid_headers["Origin"]
        valid_token = valid_headers["X-CSRF-Token"]

        cases = (
            ("missing origin", {"X-CSRF-Token": valid_token}, False),
            (
                "wrong origin",
                {"Origin": "https://evil.example.com", "X-CSRF-Token": valid_token},
                False,
            ),
            ("missing token header", {"Origin": valid_origin}, False),
            (
                "mismatched token header",
                {"Origin": valid_origin, "X-CSRF-Token": "wrong-token"},
                False,
            ),
            (
                "missing token cookie",
                {"Origin": valid_origin, "X-CSRF-Token": valid_token},
                True,
            ),
        )
        for label, headers, drop_cookie in cases:
            if drop_cookie:
                client.cookies.delete(auth_service.CSRF_COOKIE_NAME)
            resp = client.request(spec.method, path, json={}, headers=headers)
            assert resp.status_code == 403, (
                f"{label} on {spec.method} {spec.path} got {resp.status_code}"
            )
            assert resp.json()["error"]["code"] == "csrf_failed", (
                f"{label} on {spec.method} {spec.path} returned {resp.json()!r}"
            )


def _walk_api_v1_routes(routes: list[object], prefix: str = "") -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for route in routes:
        if isinstance(route, APIRoute):
            full_path = f"{prefix}{route.path}"
            if full_path.startswith("/api/v1/"):
                for method in route.methods or ():
                    if method.lower() in _HTTP_METHODS:
                        found.add((method.upper(), full_path))
            continue
        original_router = getattr(route, "original_router", None)
        if original_router is not None:
            ctx = getattr(route, "include_context", None)
            ctx_prefix = getattr(ctx, "prefix", "") or ""
            found.update(
                _walk_api_v1_routes(
                    list(getattr(original_router, "routes", ())),
                    f"{prefix}{ctx_prefix}",
                )
            )
            continue
        sub_routes = getattr(route, "routes", None)
        if isinstance(sub_routes, list):
            found.update(_walk_api_v1_routes(sub_routes, prefix))
    return found


def test_internal_tick_is_the_only_hidden_api_v1_route(test_settings: Settings) -> None:
    fresh_app = create_app(settings=test_settings)
    openapi_routes: set[tuple[str, str]] = set()
    for path, operations in fresh_app.openapi().get("paths", {}).items():
        if not path.startswith("/api/v1/") or not isinstance(operations, dict):
            continue
        for method in operations:
            if method.lower() in _HTTP_METHODS:
                openapi_routes.add((method.upper(), path))

    all_routes = _walk_api_v1_routes(list(fresh_app.routes))
    hidden = all_routes - openapi_routes
    assert hidden == {("POST", "/api/v1/internal/tick")}


def test_removed_student_gets_404_on_all_own_viva_routes(
    client: TestClient,
    db_session: Session,
) -> None:
    now = datetime.now(UTC)
    owner = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=owner)
    add_course_member(db_session, course=course, user=owner, role="lecturer")
    student = create_user(db_session, role="student")
    add_course_member(db_session, course=course, user=student, role="student")
    assignment = create_assignment(
        db_session,
        course=course,
        deadline=now - timedelta(days=2),
        viva_opens_at=now - timedelta(days=1),
        viva_closes_at=now + timedelta(days=5),
    )
    ready_viva = create_viva_session(db_session, assignment=assignment, user=student, state="ready")
    submitted_viva = create_viva_session(
        db_session,
        assignment=assignment,
        user=student,
        attempt=2,
        state="submitted",
    )
    turn = create_turn(db_session, viva_session=submitted_viva, seq=1)

    sign_in(client, owner)
    rm_resp = client.delete(
        f"/api/v1/courses/{course.id}/members/{student.id}",
        headers=csrf_headers(client),
    )
    assert rm_resp.status_code == 204
    db_session.expire_all()
    refreshed_ready = db_session.get(VivaSession, ready_viva.id)
    assert refreshed_ready is not None and refreshed_ready.state == "cancelled"

    sign_in(client, student)
    headers = csrf_headers(client)
    calls = (
        ("GET", f"/api/v1/vivas/current?assignment={assignment.id}", {}),
        ("GET", f"/api/v1/vivas/{ready_viva.id}", {}),
        (
            "POST",
            f"/api/v1/vivas/{ready_viva.id}/consent",
            {"json": {"consent_version": CONSENT_VERSION}, "headers": headers},
        ),
        ("POST", f"/api/v1/vivas/{ready_viva.id}/decline-consent", {"headers": headers}),
        (
            "POST",
            f"/api/v1/vivas/{ready_viva.id}/mic-check",
            {
                "files": {"file": ("mic-check.webm", b"short clip", "audio/webm")},
                "headers": headers,
            },
        ),
        ("POST", f"/api/v1/vivas/{ready_viva.id}/mic-check/confirm", {"headers": headers}),
        ("POST", f"/api/v1/vivas/{ready_viva.id}/attach", {"headers": headers}),
        ("POST", f"/api/v1/vivas/{ready_viva.id}/start", {"headers": headers}),
        ("GET", f"/api/v1/vivas/{ready_viva.id}/queue", {}),
        ("GET", f"/api/v1/vivas/{ready_viva.id}/next", {}),
        (
            "POST",
            f"/api/v1/vivas/{ready_viva.id}/answers",
            {
                "data": {"turn_id": str(turn.id)},
                "files": {"audio": ("answer.webm", b"fake webm audio", "audio/webm")},
                "headers": headers,
            },
        ),
        (
            "POST",
            f"/api/v1/vivas/{ready_viva.id}/events",
            {
                "json": {"events": [{"type": "tab_hidden", "at": now.isoformat()}]},
                "headers": headers,
            },
        ),
        ("POST", f"/api/v1/vivas/{ready_viva.id}/technical-problem", {"headers": headers}),
        ("POST", f"/api/v1/vivas/{ready_viva.id}/finish", {"headers": headers}),
        ("GET", f"/api/v1/vivas/{submitted_viva.id}", {}),
        (
            "POST",
            f"/api/v1/vivas/{submitted_viva.id}/survey",
            {"json": {"answers": {"q1": 5}, "comment": "Fair."}, "headers": headers},
        ),
    )
    for method, url, kwargs in calls:
        resp = client.request(method, url, **kwargs)
        assert resp.status_code == 404, f"Removed student {method} {url} got {resp.status_code}"
        assert resp.json()["error"]["code"] == "not_found"


def test_cross_course_secondary_ids_are_rejected(
    client: TestClient,
    db_session: Session,
) -> None:
    now = datetime.now(UTC)
    lecturer_a = create_user(db_session, role="lecturer")
    tutor_a = create_user(db_session, role="tutor")
    course_a = create_course(db_session, owner=lecturer_a)
    add_course_member(db_session, course=course_a, user=lecturer_a, role="lecturer")
    add_course_member(db_session, course=course_a, user=tutor_a, role="tutor")
    assignment_a = create_assignment(
        db_session,
        course=course_a,
        deadline=now - timedelta(days=2),
        viva_opens_at=now - timedelta(days=1),
        viva_closes_at=now + timedelta(days=5),
    )
    team_a = create_team(db_session, assignment=assignment_a)
    repo_a = create_repository(db_session, team=team_a)
    alias_a = create_git_alias(db_session, team=team_a)
    student_a = create_user(db_session, role="student")
    add_course_member(db_session, course=course_a, user=student_a, role="student")
    add_team_member(db_session, team=team_a, user=student_a)
    viva_a = create_viva_session(
        db_session,
        assignment=assignment_a,
        user=student_a,
        state="question_shown",
        started_at=now,
    )
    turn_a = create_turn(db_session, viva_session=viva_a, seq=1)
    turn_a.shown_at = now
    turn_a.answer_deadline = now + timedelta(minutes=2)
    db_session.commit()

    # Removed student in Course A with leftover viva data must stay hidden from tutors.
    removed_a = create_user(db_session, role="student")
    add_course_member(db_session, course=course_a, user=removed_a, role="student")
    create_viva_session(db_session, assignment=assignment_a, user=removed_a, state="submitted")

    lecturer_b = create_user(db_session, role="lecturer")
    course_b = create_course(db_session, owner=lecturer_b)
    add_course_member(db_session, course=course_b, user=lecturer_b, role="lecturer")
    assignment_b = create_assignment(
        db_session,
        course=course_b,
        deadline=now - timedelta(days=2),
        viva_opens_at=now - timedelta(days=1),
        viva_closes_at=now + timedelta(days=5),
    )
    team_b = create_team(db_session, assignment=assignment_b)
    create_repository(db_session, team=team_b)
    alias_b = create_git_alias(db_session, team=team_b)
    student_b = create_user(db_session, role="student")
    add_course_member(db_session, course=course_b, user=student_b, role="student")
    add_team_member(db_session, team=team_b, user=student_b)
    viva_b = create_viva_session(
        db_session,
        assignment=assignment_b,
        user=student_b,
        state="question_shown",
        started_at=now,
    )
    turn_b = create_turn(db_session, viva_session=viva_b, seq=1)

    sign_in(client, lecturer_a)
    headers_a = csrf_headers(client)
    rm_resp = client.delete(
        f"/api/v1/courses/{course_a.id}/members/{removed_a.id}",
        headers=headers_a,
    )
    assert rm_resp.status_code == 204

    lecturer_checks = (
        (
            "POST",
            f"/api/v1/courses/{course_a.id}/invites",
            {"json": {"student_ids": [str(student_b.id)]}},
            404,
            "not_found",
        ),
        (
            "DELETE",
            f"/api/v1/courses/{course_a.id}/members/{student_b.id}",
            {},
            404,
            "not_found",
        ),
        (
            "DELETE",
            f"/api/v1/courses/{course_a.id}/students/{student_b.id}/data",
            {},
            404,
            "not_found",
        ),
        (
            "POST",
            f"/api/v1/courses/{course_a.id}/transfer-ownership",
            {"json": {"user_id": str(lecturer_b.id)}},
            422,
            "validation_error",
        ),
        (
            "POST",
            f"/api/v1/teams/{team_a.id}/members",
            {"json": {"user_id": str(student_b.id)}},
            404,
            "not_found",
        ),
        (
            "POST",
            f"/api/v1/teams/{team_a.id}/members/{student_a.id}/move",
            {"json": {"team_id": str(team_b.id)}},
            404,
            "not_found",
        ),
        (
            "PUT",
            f"/api/v1/repositories/{repo_a.id}/authors",
            {"json": {"authors": [{"id": str(alias_b.id), "user_id": None, "ignored": False}]}},
            404,
            "not_found",
        ),
        (
            "PUT",
            f"/api/v1/repositories/{repo_a.id}/authors",
            {
                "json": {
                    "authors": [
                        {"id": str(alias_a.id), "user_id": str(student_b.id), "ignored": False}
                    ]
                }
            },
            422,
            "validation_error",
        ),
        (
            "GET",
            f"/api/v1/students/{student_b.id}/questions?assignment={assignment_a.id}",
            {},
            404,
            "not_found",
        ),
        (
            "POST",
            f"/api/v1/assignments/{assignment_a.id}/vivas/open",
            {"json": {"student_ids": [str(student_b.id)]}},
            422,
            "validation_error",
        ),
    )
    for method, url, kwargs, expected_status, expected_code in lecturer_checks:
        req_headers = headers_a if method != "GET" else {}
        resp = client.request(method, url, headers=req_headers, **kwargs)
        assert resp.status_code == expected_status, (
            f"{method} {url} got {resp.status_code}: {resp.text}"
        )
        assert resp.json()["error"]["code"] == expected_code

    sign_in(client, student_a)
    student_headers = csrf_headers(client)
    attach_resp = client.post(f"/api/v1/vivas/{viva_a.id}/attach", headers=student_headers)
    assert attach_resp.status_code == 200
    tab_headers = {**student_headers, "X-Viva-Tab": attach_resp.json()["tab_token"]}

    answer_resp = client.post(
        f"/api/v1/vivas/{viva_a.id}/answers",
        data={"turn_id": str(turn_b.id)},
        files={"audio": ("answer.webm", b"fake webm audio", "audio/webm")},
        headers=tab_headers,
    )
    assert answer_resp.status_code == 404
    assert answer_resp.json()["error"]["code"] == "not_found"

    event_resp = client.post(
        f"/api/v1/vivas/{viva_a.id}/events",
        json={"events": [{"type": "tab_hidden", "at": now.isoformat(), "turn_id": str(turn_b.id)}]},
        headers=tab_headers,
    )
    assert event_resp.status_code == 422
    assert event_resp.json()["error"]["code"] == "validation_error"

    sign_in(client, tutor_a)
    people_resp = client.get(f"/api/v1/courses/{course_a.id}/people")
    assert people_resp.status_code == 200
    assert people_resp.json()["removed_students"] == []
