import logging
import traceback

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from pydantic import BaseModel, SecretStr, ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from vivacode.config import Settings
from vivacode.db import create_db_engine
from vivacode.errors import ERROR_STATUS_MAP, AppError, ErrorCode
from vivacode.main import create_app
from vivacode.models import NAMING_CONVENTION, Base


def _dummy_settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url="postgresql+psycopg://unit:unit@localhost:5432/unit",
        session_secret=SecretStr("unit-session-secret"),
        token_encryption_key=SecretStr("unit-token-key"),
        cron_secret=SecretStr("unit-cron-secret"),
        llm_provider_override="fake",
    )


class _SamplePayload(BaseModel):
    answer_seconds: int


@pytest.mark.parametrize("code", list(ERROR_STATUS_MAP.keys()))
def test_app_error_all_codes_return_expected_status_and_shape(code: ErrorCode) -> None:
    app = create_app(settings=_dummy_settings())

    @app.get("/_test/error")
    def _raise_error() -> None:
        headers = {"Retry-After": "60"} if code == "rate_limited" else None
        fields = (
            {"answer_seconds": "Must be between 45 and 120"} if code == "validation_error" else None
        )
        raise AppError(code, f"Test message for {code}", fields=fields, headers=headers)

    client = TestClient(app)
    response = client.get("/_test/error")

    assert response.status_code == ERROR_STATUS_MAP[code]
    body = response.json()
    assert body["error"]["code"] == code
    assert body["error"]["message"] == f"Test message for {code}"
    if code == "rate_limited":
        assert response.headers.get("Retry-After") == "60"
    if code == "validation_error":
        assert body["error"]["fields"] == {"answer_seconds": "Must be between 45 and 120"}
    assert response.headers.get("X-Request-ID")


def test_validation_error_replaces_default_422_with_fields() -> None:
    app = create_app(settings=_dummy_settings())

    @app.post("/_test/validate")
    def _validate(payload: _SamplePayload) -> dict[str, int]:
        return {"answer_seconds": payload.answer_seconds}

    client = TestClient(app)
    response = client.post("/_test/validate", json={"answer_seconds": "not-an-int"})

    assert response.status_code == 422
    body = response.json()
    assert body["error"]["code"] == "validation_error"
    assert "answer_seconds" in body["error"]["fields"]
    assert response.headers.get("X-Request-ID")


def test_unhandled_exception_returns_500_internal_error_with_request_id(
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = create_app(settings=_dummy_settings())

    @app.get("/_test/crash")
    def _crash() -> None:
        raise RuntimeError("sensitive internal detail")

    client = TestClient(app, raise_server_exceptions=False)
    with caplog.at_level(logging.ERROR):
        response = client.get("/_test/crash")

    assert response.status_code == 500
    assert response.json() == {
        "error": {
            "code": "internal_error",
            "message": "An unexpected error occurred.",
        }
    }
    request_id = response.headers.get("X-Request-ID")
    assert request_id
    assert "sensitive internal detail" not in response.text
    assert any(getattr(record, "request_id", None) == request_id for record in caplog.records)


def test_settings_missing_required_secrets_raises_validation_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for var in ("DATABASE_URL", "SESSION_SECRET", "TOKEN_ENCRYPTION_KEY", "CRON_SECRET"):
        monkeypatch.delenv(var, raising=False)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            database_url="postgresql+psycopg://u:p@localhost:5432/db",
            session_secret=SecretStr(""),
            token_encryption_key=SecretStr("key"),
            cron_secret=SecretStr("cron"),
        )


def test_settings_empty_smtp_port_coerces_to_none() -> None:
    settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://u:p@localhost:5432/db",
        session_secret=SecretStr("session"),
        token_encryption_key=SecretStr("key"),
        cron_secret=SecretStr("cron"),
        smtp_port="",  # type: ignore[arg-type]
    )
    assert settings.smtp_port is None


def test_base_model_columns_and_naming_convention() -> None:
    assert Base.metadata.naming_convention == NAMING_CONVENTION
    assert hasattr(Base, "id")
    assert hasattr(Base, "created_at")
    assert hasattr(Base, "updated_at")


@pytest.mark.parametrize(
    ("status_code", "expected_code"),
    [
        (400, "validation_error"),
        (401, "unauthenticated"),
        (404, "not_found"),
        (405, "validation_error"),
        (409, "conflict"),
        (413, "file_too_large"),
        (415, "validation_error"),
        (429, "rate_limited"),
        (503, "internal_error"),
    ],
)
def test_http_exception_preserves_status_and_maps_code(
    status_code: int,
    expected_code: ErrorCode,
) -> None:
    app = create_app(settings=_dummy_settings())

    @app.get("/_test/http-exc")
    def _raise_http_exc() -> None:
        raise StarletteHTTPException(
            status_code=status_code,
            detail="internal detail must not leak",
        )

    @app.get("/_test/get-only")
    def _get_only() -> dict[str, bool]:
        return {"ok": True}

    client = TestClient(app)
    response = client.get("/_test/http-exc")

    assert response.status_code == status_code
    body = response.json()
    assert set(body.keys()) == {"error"}
    assert set(body["error"].keys()) == {"code", "message"}
    assert body["error"]["code"] == expected_code
    assert isinstance(body["error"]["message"], str)
    assert body["error"]["message"]
    assert "internal detail must not leak" not in response.text
    assert response.headers.get("X-Request-ID")

    if status_code == 405:
        method_resp = client.post("/_test/get-only")
        assert method_resp.status_code == 405
        method_body = method_resp.json()
        assert set(method_body.keys()) == {"error"}
        assert set(method_body["error"].keys()) == {"code", "message"}
        assert method_body["error"]["code"] == "validation_error"
        assert method_resp.headers.get("Allow") == "GET"
        assert method_resp.headers.get("X-Request-ID")


def test_malformed_multipart_returns_400_validation_error() -> None:
    app = create_app(settings=_dummy_settings())

    @app.post("/_test/upload")
    async def _upload(request: Request) -> dict[str, bool]:
        await request.form()
        return {"ok": True}

    client = TestClient(app)
    response = client.post(
        "/_test/upload",
        headers={"Content-Type": "multipart/form-data; boundary=testboundary"},
        content=b"--testboundary\r\nmalformed-header-without-colon\r\n\r\nbody",
    )

    assert response.status_code == 400
    assert response.json() == {
        "error": {
            "code": "validation_error",
            "message": "Invalid request.",
        }
    }
    assert response.headers.get("X-Request-ID")


def test_settings_missing_required_var_hides_other_secrets_in_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for var in ("DATABASE_URL", "SESSION_SECRET", "TOKEN_ENCRYPTION_KEY", "CRON_SECRET"):
        monkeypatch.delenv(var, raising=False)

    sentinel = "recognisable-" + "session-secret-sentinel"
    monkeypatch.setenv("SESSION_SECRET", sentinel)

    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None)

    formatted_tb = "".join(traceback.format_exception(exc_info.type, exc_info.value, exc_info.tb))
    assert sentinel not in str(exc_info.value)
    assert sentinel not in formatted_tb


def test_settings_github_client_secret_is_secret_str() -> None:
    settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://u:p@localhost:5432/db",
        session_secret=SecretStr("session"),
        token_encryption_key=SecretStr("key"),
        cron_secret=SecretStr("cron"),
        github_client_secret="gh-secret",  # type: ignore[arg-type]
    )

    assert isinstance(settings.github_client_secret, SecretStr)
    assert "gh-secret" not in repr(settings.github_client_secret)


def test_create_db_engine_sets_short_pool_timeout() -> None:
    engine = create_db_engine("postgresql+psycopg://unit:unit@localhost:5432/unit")
    try:
        assert engine.pool._timeout == 5  # type: ignore[attr-defined]
    finally:
        engine.dispose()
