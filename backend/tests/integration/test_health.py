import base64
import socket
import threading
import time

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.orm import Session

from vivacode import db
from vivacode.api import health as health_api
from vivacode.config import Settings
from vivacode.main import create_app


def test_health_db_reachable_returns_ok(client: TestClient) -> None:
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}
    assert response.headers.get("X-Request-ID")


def test_health_db_unreachable_returns_503(
    client: TestClient,
    monkeypatch: object,
) -> None:
    monkeypatch.setattr(health_api, "check_database_health", lambda _session: False)  # type: ignore[attr-defined]

    response = client.get("/api/v1/health")

    assert response.status_code == 503
    assert response.json() == {"status": "error", "database": "unreachable"}
    assert response.headers.get("X-Request-ID")


def test_openapi_endpoint_available_under_api_v1(client: TestClient) -> None:
    response = client.get("/api/v1/openapi.json")

    assert response.status_code == 200
    data = response.json()
    assert "/api/v1/health" in data["paths"]


def test_unknown_route_returns_not_found_error_shape(client: TestClient) -> None:
    response = client.get("/api/v1/does-not-exist")

    assert response.status_code == 404
    assert response.json() == {
        "error": {
            "code": "not_found",
            "message": "Not found.",
        }
    }
    assert response.headers.get("X-Request-ID")


def test_health_blocked_db_returns_503_within_deadline_and_recovers_pool(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(health_api, "HEALTH_CHECK_TIMEOUT_SECONDS", 0.3)

    orig_check = health_api.check_database_health
    probe_entered = threading.Event()
    release = threading.Event()
    call_count = 0
    count_lock = threading.Lock()

    def _blocking_first_check(session: Session) -> bool:
        nonlocal call_count
        with count_lock:
            call_count += 1
            current = call_count
        if current == 1:
            session.execute(text("SELECT 1"))
            probe_entered.set()
            release.wait(timeout=10.0)
            return False
        return orig_check(session)

    monkeypatch.setattr(health_api, "check_database_health", _blocking_first_check)

    try:
        start1 = time.monotonic()
        resp1 = client.get("/api/v1/health")
        elapsed1 = time.monotonic() - start1

        assert resp1.status_code == 503
        assert resp1.json() == {"status": "error", "database": "unreachable"}
        assert resp1.headers.get("X-Request-ID")
        assert elapsed1 < 1.5
        assert probe_entered.is_set()
        assert db.get_engine().pool.checkedout() >= 1  # type: ignore[attr-defined]

        start2 = time.monotonic()
        resp2 = client.get("/api/v1/health")
        elapsed2 = time.monotonic() - start2

        assert resp2.status_code == 200
        assert resp2.json() == {"status": "ok", "database": "ok"}
        assert elapsed2 < 1.5
    finally:
        release.set()

    deadline = time.monotonic() + 2.0
    while db.get_engine().pool.checkedout() > 0 and time.monotonic() < deadline:  # type: ignore[attr-defined]
        time.sleep(0.02)
    assert db.get_engine().pool.checkedout() == 0  # type: ignore[attr-defined]


def test_health_closed_local_port_returns_503_within_deadline(
    test_settings: Settings,
) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        closed_port = sock.getsockname()[1]

    bad_settings = Settings(
        _env_file=None,
        database_url=f"postgresql+psycopg://vivacode:vivacode@127.0.0.1:{closed_port}/vivacode",
        session_secret=SecretStr("test-session-secret-not-for-production"),
        token_encryption_key=SecretStr(
            base64.urlsafe_b64encode(b"test-token-encryption-key-32byte").decode("ascii")
        ),
        cron_secret=SecretStr("test-cron-secret-not-for-production"),
        frontend_url="http://localhost:3000",
        llm_provider_override="fake",
    )
    app = create_app(settings=bad_settings)
    try:
        with TestClient(app) as unmocked_client:
            start = time.monotonic()
            response = unmocked_client.get("/api/v1/health")
            elapsed = time.monotonic() - start

        assert response.status_code == 503
        assert response.json() == {"status": "error", "database": "unreachable"}
        assert response.headers.get("X-Request-ID")
        assert elapsed < health_api.HEALTH_CHECK_TIMEOUT_SECONDS + 1.0
    finally:
        db.configure_database(test_settings.database_url)
