import uuid
from typing import Annotated

import pytest
from fastapi import Depends, FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from tests.factories import create_course
from tests.permissions import (
    ROUTE_PERMISSIONS,
    RoutePermission,
    assert_route_permissions,
    join_course,
)

from vivacode.api.deps import DbSession, require_lecturer, require_staff, require_student
from vivacode.config import Settings
from vivacode.main import create_app
from vivacode.models.users import User
from vivacode.services import courses as courses_service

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
