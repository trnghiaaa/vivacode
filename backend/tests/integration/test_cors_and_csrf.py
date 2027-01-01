"""CORS and CSRF security policy tests (PBI-69, design sections 12 and 15)."""

import pytest
from fastapi.testclient import TestClient
from tests.factories import csrf_headers

from vivacode.config import Settings
from vivacode.main import create_app


def test_cors_allows_configured_frontend_origin_and_exposes_required_headers(
    client: TestClient,
) -> None:
    response = client.get("/api/v1/health", headers={"Origin": "http://localhost:3000"})

    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == "http://localhost:3000"
    assert response.headers.get("access-control-allow-credentials") == "true"
    vary = (response.headers.get("vary") or "").lower()
    assert "origin" in vary
    exposed = {
        h.strip().lower()
        for h in (response.headers.get("access-control-expose-headers") or "").split(",")
    }
    assert "x-request-id" in exposed
    assert "retry-after" in exposed


@pytest.mark.parametrize(
    "origin",
    [
        "https://evil.example.com",
        "http://localhost:3001",
        "http://localhost:3000.evil.com",
        "https://localhost:3000",
        "null",
    ],
)
def test_cors_rejects_disallowed_origins_on_simple_requests_and_preflight(
    client: TestClient,
    origin: str,
) -> None:
    simple = client.get("/api/v1/health", headers={"Origin": origin})
    # Starlette emits allow-credentials even when allow-origin is withheld; browsers
    # reject the response whenever access-control-allow-origin is absent.
    assert simple.headers.get("access-control-allow-origin") is None

    preflight = client.options(
        "/api/v1/auth/login",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
        },
    )
    assert preflight.status_code == 400
    assert preflight.headers.get("access-control-allow-origin") is None


@pytest.mark.parametrize("method", ["GET", "POST", "PUT", "PATCH", "DELETE"])
def test_cors_preflight_allows_expected_methods_and_headers_and_rejects_disallowed(
    client: TestClient,
    method: str,
) -> None:
    allowed = client.options(
        "/api/v1/me",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": method,
            "Access-Control-Request-Headers": (
                "Content-Type, X-CSRF-Token, X-Viva-Tab, X-Request-ID"
            ),
        },
    )
    assert allowed.status_code == 200
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:3000"
    assert allowed.headers.get("access-control-allow-credentials") == "true"

    bad_header = client.options(
        "/api/v1/me",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": method,
            "Access-Control-Request-Headers": "X-Custom-Disallowed",
        },
    )
    assert bad_header.status_code == 400

    bad_method = client.options(
        "/api/v1/me",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "TRACE",
        },
    )
    assert bad_method.status_code == 400


def test_cors_and_csrf_with_empty_frontend_url_blocks_cross_origin_and_mutations(
    test_settings: Settings,
) -> None:
    empty_origin_settings = test_settings.model_copy(update={"frontend_url": ""})
    app = create_app(settings=empty_origin_settings)
    with TestClient(app) as isolated_client:
        preflight = isolated_client.options(
            "/api/v1/health",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert preflight.status_code == 400
        assert preflight.headers.get("access-control-allow-origin") is None

        headers = csrf_headers(isolated_client)
        mutation = isolated_client.post(
            "/api/v1/auth/logout",
            headers={**headers, "Origin": "http://localhost:3000"},
        )
        assert mutation.status_code == 403
        assert mutation.json()["error"]["code"] == "csrf_failed"


@pytest.mark.parametrize(
    "bad_origin",
    [
        "http://localhost:3000/",
        "https://localhost:3000",
        "http://localhost:3000.evil.com",
        "HTTP://LOCALHOST:3000",
        "null",
        "",
    ],
)
def test_csrf_rejects_origin_tricks_and_allows_safe_methods(
    client: TestClient,
    bad_origin: str,
) -> None:
    assert client.get("/api/v1/health").status_code == 200
    assert client.options("/api/v1/health").status_code in {200, 405}

    headers = csrf_headers(client)
    resp = client.post(
        "/api/v1/auth/logout",
        headers={"Origin": bad_origin, "X-CSRF-Token": headers["X-CSRF-Token"]},
    )
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "csrf_failed"


def test_internal_tick_bypasses_csrf_and_requires_cron_secret(
    client: TestClient,
    test_settings: Settings,
) -> None:
    secret = test_settings.cron_secret.get_secret_value()
    ok_resp = client.post(
        "/api/v1/internal/tick",
        headers={"X-Cron-Secret": secret},
    )
    assert ok_resp.status_code == 200

    valid_csrf = csrf_headers(client)
    for bad_headers in (
        valid_csrf,
        {**valid_csrf, "X-Cron-Secret": "wrong-secret"},
    ):
        resp = client.post("/api/v1/internal/tick", headers=bad_headers)
        assert resp.status_code == 404
        assert resp.json()["error"]["code"] == "not_found"
