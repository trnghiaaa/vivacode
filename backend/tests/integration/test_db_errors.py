import logging
from typing import Annotated

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from tests.factories import create_course, create_user, csrf_headers, sign_in

from vivacode.db import get_session


def _assert_secret_absent_from_logs(secret: str, caplog: pytest.LogCaptureFixture) -> None:
    assert secret not in caplog.text
    for record in caplog.records:
        assert secret not in record.getMessage()
        assert secret not in (record.exc_text or "")
        assert secret not in repr(record.exc_info)
        assert secret not in repr(record.args)


def test_duplicate_email_integrity_error_returns_409_and_hides_email(
    client: TestClient,
    db_session: Session,
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret_email = "leak-check-student@example.com"
    db_session.execute(
        text(
            "CREATE TEMP TABLE _test_unique_emails ("
            "  id serial PRIMARY KEY, "
            "  email text NOT NULL, "
            "  CONSTRAINT uq_test_unique_emails_email UNIQUE (email)"
            ") ON COMMIT DROP"
        )
    )
    db_session.execute(
        text("INSERT INTO _test_unique_emails (email) VALUES (:email)"),
        {"email": secret_email},
    )

    app = client.app
    assert isinstance(app, FastAPI)

    @app.post("/_test/duplicate-email")
    def _insert_duplicate(
        session: Annotated[Session, Depends(get_session)],
    ) -> dict[str, bool]:
        session.execute(
            text("INSERT INTO _test_unique_emails (email) VALUES (:email)"),
            {"email": secret_email},
        )
        session.flush()
        return {"ok": True}

    with caplog.at_level(logging.DEBUG):
        response = client.post("/_test/duplicate-email")

    assert response.status_code == 409
    assert response.json() == {
        "error": {
            "code": "conflict",
            "message": "A database conflict occurred.",
        }
    }
    assert response.headers.get("X-Request-ID")
    assert secret_email not in response.text
    _assert_secret_absent_from_logs(secret_email, caplog)
    assert any(
        "UniqueViolation" in record.getMessage()
        and "uq_test_unique_emails_email" in record.getMessage()
        for record in caplog.records
    )


def test_foreign_key_integrity_error_returns_409(
    client: TestClient,
    db_session: Session,
    caplog: pytest.LogCaptureFixture,
) -> None:
    db_session.execute(
        text("CREATE TEMP TABLE _test_fk_parent (  id int PRIMARY KEY) ON COMMIT DROP")
    )
    db_session.execute(
        text(
            "CREATE TEMP TABLE _test_fk_child ("
            "  id serial PRIMARY KEY, "
            "  parent_id int NOT NULL, "
            "  CONSTRAINT fk_test_child_parent FOREIGN KEY (parent_id) "
            "    REFERENCES _test_fk_parent (id)"
            ") ON COMMIT DROP"
        )
    )

    app = client.app
    assert isinstance(app, FastAPI)

    @app.post("/_test/missing-fk")
    def _insert_bad_fk(
        session: Annotated[Session, Depends(get_session)],
    ) -> dict[str, bool]:
        session.execute(text("INSERT INTO _test_fk_child (parent_id) VALUES (999999)"))
        session.flush()
        return {"ok": True}

    with caplog.at_level(logging.DEBUG):
        response = client.post("/_test/missing-fk")

    assert response.status_code == 409
    assert response.json() == {
        "error": {
            "code": "conflict",
            "message": "A database conflict occurred.",
        }
    }
    assert "999999" not in response.text
    _assert_secret_absent_from_logs("999999", caplog)
    assert any(
        "ForeignKeyViolation" in record.getMessage()
        and "fk_test_child_parent" in record.getMessage()
        for record in caplog.records
    )


def test_check_constraint_integrity_error_returns_500_safely(
    client: TestClient,
    db_session: Session,
    caplog: pytest.LogCaptureFixture,
) -> None:
    db_session.execute(
        text(
            "CREATE TEMP TABLE _test_check_tbl ("
            "  id serial PRIMARY KEY, "
            "  score int NOT NULL, "
            "  CONSTRAINT ck_test_score_positive CHECK (score > 0)"
            ") ON COMMIT DROP"
        )
    )

    app = client.app
    assert isinstance(app, FastAPI)

    @app.post("/_test/check-fail")
    def _insert_bad_check(
        session: Annotated[Session, Depends(get_session)],
    ) -> dict[str, bool]:
        session.execute(text("INSERT INTO _test_check_tbl (score) VALUES (-987654321)"))
        session.flush()
        return {"ok": True}

    with caplog.at_level(logging.DEBUG):
        response = client.post("/_test/check-fail")

    assert response.status_code == 500
    assert response.json() == {
        "error": {
            "code": "internal_error",
            "message": "An unexpected error occurred.",
        }
    }
    assert response.headers.get("X-Request-ID")
    assert "-987654321" not in response.text
    _assert_secret_absent_from_logs("-987654321", caplog)
    assert any(
        "CheckViolation" in record.getMessage() and "ck_test_score_positive" in record.getMessage()
        for record in caplog.records
    )


def test_db_engine_sets_session_timezone_to_utc(
    client: TestClient,
    db_session: Session,
) -> None:
    tz = db_session.execute(text("SHOW TIMEZONE")).scalar_one()
    assert tz == "UTC"

    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    sign_in(client, lecturer)

    resp = client.post(
        f"/api/v1/courses/{course.id}/assignments",
        json={
            "title": "Timezone Check",
            "deadline": "2027-03-10T16:59:00+07:00",
            "viva_opens_at": "2027-03-11T00:00:00+07:00",
            "viva_closes_at": "2027-03-18T23:59:00+07:00",
        },
        headers=csrf_headers(client),
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    for field in ("deadline", "viva_opens_at", "viva_closes_at"):
        assert body[field].endswith("Z") or body[field].endswith("+00:00")
