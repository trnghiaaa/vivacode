from fastapi.testclient import TestClient

from vivacode.api import health as health_api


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
