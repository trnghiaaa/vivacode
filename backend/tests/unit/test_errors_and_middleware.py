import base64
import logging
import os
import subprocess
import sys
import time
import traceback
from typing import Any

import pytest
from fastapi import APIRouter, Request
from fastapi.testclient import TestClient
from pydantic import BaseModel, SecretStr, ValidationError
from sqlalchemy.engine import make_url
from starlette.exceptions import HTTPException as StarletteHTTPException
from tests.conftest import _derive_test_database_url, _ensure_database_exists

from vivacode import db as db_module
from vivacode.api import health as health_api
from vivacode.config import Settings
from vivacode.db import create_db_engine, get_engine, get_session, reset_database
from vivacode.errors import ERROR_STATUS_MAP, AppError, ErrorCode
from vivacode.main import (
    SensitiveDataLogFilter,
    configure_logging,
    create_app,
    redact_sensitive_text,
)
from vivacode.models import NAMING_CONVENTION, Base
from vivacode.services.passwords import get_dummy_password_hash

_DUMMY_FERNET_KEY = base64.urlsafe_b64encode(b"unit-token-encryption-key-32byte").decode("ascii")


def _dummy_settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url="postgresql+psycopg://unit:unit@localhost:5432/unit",
        session_secret=SecretStr("unit-session-secret"),
        token_encryption_key=SecretStr(_DUMMY_FERNET_KEY),
        cron_secret=SecretStr("unit-cron-secret"),
        frontend_url="http://localhost:3000",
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
            token_encryption_key=SecretStr(_DUMMY_FERNET_KEY),
            cron_secret=SecretStr("cron"),
            frontend_url="http://localhost:3000",
        )


def test_settings_empty_smtp_port_coerces_to_none() -> None:
    settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://u:p@localhost:5432/db",
        session_secret=SecretStr("session"),
        token_encryption_key=SecretStr(_DUMMY_FERNET_KEY),
        cron_secret=SecretStr("cron"),
        frontend_url="http://localhost:3000",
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
        token_encryption_key=SecretStr(_DUMMY_FERNET_KEY),
        cron_secret=SecretStr("cron"),
        frontend_url="http://localhost:3000",
        github_client_secret="gh-secret",  # type: ignore[arg-type]
    )

    assert isinstance(settings.github_client_secret, SecretStr)
    assert "gh-secret" not in repr(settings.github_client_secret)


def test_create_db_engine_sets_short_pool_timeout() -> None:
    engine = create_db_engine("postgresql+psycopg://unit:unit@localhost:5432/unit")
    try:
        assert engine.pool._timeout == 5  # type: ignore[attr-defined]
        assert engine.hide_parameters is True
    finally:
        engine.dispose()


def test_create_db_engine_sets_tcp_keepalives_and_user_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def _fake_create_engine(url: str, **kwargs: Any) -> object:
        captured["url"] = url
        captured["kwargs"] = kwargs
        return object()

    monkeypatch.setattr(db_module, "create_engine", _fake_create_engine)
    create_db_engine("postgresql+psycopg://unit:unit@localhost:5432/unit")

    kwargs = captured["kwargs"]
    assert kwargs["hide_parameters"] is True
    assert kwargs["pool_timeout"] == 5
    assert kwargs["connect_args"] == {
        "connect_timeout": 3,
        "keepalives": 1,
        "keepalives_idle": 5,
        "keepalives_interval": 2,
        "keepalives_count": 2,
        "tcp_user_timeout": 5000,
        "options": "-c timezone=UTC",
    }


def test_health_check_default_timeout_constant() -> None:
    assert health_api.HEALTH_CHECK_TIMEOUT_SECONDS == 4.5
    assert health_api.HEALTH_CHECK_TIMEOUT_SECONDS <= 5.0


def test_logging_filter_redacts_child_loggers_in_root_caplog(
    caplog: pytest.LogCaptureFixture,
) -> None:
    configure_logging()
    secret_email = "student-leak@example.com"
    detail_line = f"DETAIL:  Key (email)=({secret_email}) already exists."

    with caplog.at_level(logging.ERROR):
        for logger_name in ("vivacode.errors", "sqlalchemy.engine"):
            child_logger = logging.getLogger(logger_name)
            child_logger.error("Failed for %s\n%s", secret_email, detail_line)
            try:
                raise RuntimeError(f"boom for {secret_email}\n{detail_line}")
            except RuntimeError:
                child_logger.exception("Unhandled error for %s", secret_email)

    assert secret_email not in caplog.text
    assert "Key (email)" not in caplog.text
    assert "[REDACTED_EMAIL]" in caplog.text
    assert "DETAIL: [REDACTED]" in caplog.text
    for record in caplog.records:
        assert secret_email not in record.getMessage()
        assert secret_email not in (record.exc_text or "")
        assert "Key (email)" not in record.getMessage()
        assert "Key (email)" not in (record.exc_text or "")


@pytest.mark.parametrize(
    "bad_url",
    [
        "postgresql+psycopg://u:p@db.prod.example.com:5432/vivacode",
        "postgresql+psycopg://u:p@10.0.0.5:5432/vivacode",
        "postgresql+psycopg://u:p@/vivacode",
    ],
)
def test_conftest_rejects_disallowed_test_db_hosts(bad_url: str) -> None:
    with pytest.raises(RuntimeError, match="Refusing to use or create test database"):
        _derive_test_database_url(bad_url)

    with pytest.raises(RuntimeError, match="Refusing to use or create test database"):
        _ensure_database_exists(make_url(bad_url))


@pytest.mark.parametrize(
    "allowed_host",
    ["localhost", "127.0.0.1", "[::1]", "db", "postgres"],
)
def test_conftest_allows_safe_test_db_hosts(allowed_host: str) -> None:
    derived = _derive_test_database_url(f"postgresql+psycopg://u:p@{allowed_host}:5432/vivacode")
    assert derived.database == "vivacode_test"


def test_create_app_configures_database_lazily_without_connecting() -> None:
    s1 = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://u1:p1@localhost:5432/db_one",
        session_secret=SecretStr("unit-session-secret"),
        token_encryption_key=SecretStr(_DUMMY_FERNET_KEY),
        cron_secret=SecretStr("unit-cron-secret"),
        frontend_url="http://localhost:3000",
    )
    s2 = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://u2:p2@localhost:5432/db_two",
        session_secret=SecretStr("unit-session-secret"),
        token_encryption_key=SecretStr(_DUMMY_FERNET_KEY),
        cron_secret=SecretStr("unit-cron-secret"),
        frontend_url="http://localhost:3000",
    )
    try:
        create_app(settings=s1)
        assert get_engine().url.database == "db_one"

        create_app(settings=s2)
        engine2 = get_engine()
        assert engine2.url.database == "db_two"

        session_gen = get_session()
        session = next(session_gen)
        try:
            assert session.get_bind() is engine2
        finally:
            session_gen.close()
    finally:
        reset_database()


def test_importing_main_and_db_without_env_vars_does_not_connect() -> None:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"DATABASE_URL", "SESSION_SECRET", "TOKEN_ENCRYPTION_KEY", "CRON_SECRET"}
    }
    proc = subprocess.run(
        [sys.executable, "-c", "import vivacode.db, vivacode.main; print('ok')"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout.strip() == "ok"


def test_openapi_schema_uses_error_response_for_422_and_drops_http_validation_error() -> None:
    app = create_app(settings=_dummy_settings())

    @app.post("/_test/input")
    def _with_input(payload: _SamplePayload) -> dict[str, int]:
        return {"answer_seconds": payload.answer_seconds}

    schema = app.openapi()
    schemas = schema["components"]["schemas"]
    assert "ErrorResponse" in schemas
    assert "ErrorDetail" in schemas
    assert "HTTPValidationError" not in schemas
    assert "ValidationError" not in schemas

    resp_422 = schema["paths"]["/_test/input"]["post"]["responses"]["422"]
    assert resp_422["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ErrorResponse"
    }


def test_default_app_openapi_includes_error_response() -> None:
    schema = create_app(settings=_dummy_settings()).openapi()
    schemas = schema["components"]["schemas"]
    assert "ErrorResponse" in schemas
    assert "HTTPValidationError" not in schemas
    assert "ValidationError" not in schemas


def test_uvicorn_access_logger_set_to_warning() -> None:
    create_app(settings=_dummy_settings())
    assert logging.getLogger("uvicorn.access").level == logging.WARNING


def test_access_log_logs_route_template_and_hides_path_params_and_query(
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = create_app(settings=_dummy_settings())
    router = APIRouter(prefix="/api/v1")

    @router.get("/_test/invites/{token}")
    def _invite_preview(token: str) -> dict[str, bool]:
        return {"ok": bool(token)}

    app.include_router(router)
    client = TestClient(app)

    with (
        caplog.at_level(logging.WARNING, logger="httpx"),
        caplog.at_level(logging.INFO, logger="vivacode"),
    ):
        response = client.get("/api/v1/_test/invites/SECRET-TOKEN-123?next=secret-query")

    assert response.status_code == 200
    request_id = response.headers.get("X-Request-ID")
    assert request_id

    access_records = [r for r in caplog.records if r.name == "vivacode.access"]
    assert len(access_records) == 1
    msg = access_records[0].getMessage()
    assert "GET" in msg
    assert "/api/v1/_test/invites/{token}" in msg
    assert "200" in msg
    assert "ms" in msg
    assert f"request_id={request_id}" in msg

    assert "SECRET-TOKEN-123" not in caplog.text
    assert "secret-query" not in caplog.text
    for record in caplog.records:
        assert "SECRET-TOKEN-123" not in record.getMessage()
        assert "secret-query" not in record.getMessage()


def test_access_log_unmatched_route_hides_path(
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = create_app(settings=_dummy_settings())
    client = TestClient(app)

    with (
        caplog.at_level(logging.WARNING, logger="httpx"),
        caplog.at_level(logging.INFO, logger="vivacode"),
    ):
        response = client.get("/api/v1/nonexistent/SECRET-TOKEN-456?foo=bar")

    assert response.status_code == 404
    access_records = [r for r in caplog.records if r.name == "vivacode.access"]
    assert len(access_records) == 1
    msg = access_records[0].getMessage()
    assert "GET unmatched 404" in msg
    assert "SECRET-TOKEN-456" not in caplog.text
    assert "foo=bar" not in caplog.text


def test_uvicorn_error_log_redacts_email_and_detail_with_traceback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    uvicorn_error = logging.getLogger("uvicorn.error")
    captured_records: list[logging.LogRecord] = []

    class _CapturingHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            captured_records.append(record)

    direct_handler = _CapturingHandler()
    uvicorn_error.addHandler(direct_handler)
    try:
        configure_logging()
        secret_email = "uvicorn-leak@example.edu"
        detail_line = f"DETAIL:  Key (email)=({secret_email}) already exists."

        with caplog.at_level(logging.ERROR):
            try:
                raise RuntimeError(f"boom for {secret_email}\n{detail_line}")
            except RuntimeError:
                uvicorn_error.exception("Uvicorn error for %s\n%s", secret_email, detail_line)

        assert secret_email not in caplog.text
        assert "Key (email)" not in caplog.text
        assert "[REDACTED_EMAIL]" in caplog.text
        assert "DETAIL: [REDACTED]" in caplog.text

        uvicorn_records = [r for r in captured_records if r.name == "uvicorn.error"]
        assert len(uvicorn_records) == 1
        rec = uvicorn_records[0]
        assert secret_email not in rec.getMessage()
        assert secret_email not in (rec.exc_text or "")
        assert "Key (email)" not in rec.getMessage()
        assert "Key (email)" not in (rec.exc_text or "")
        assert "[REDACTED_EMAIL]" in (rec.exc_text or "")
        assert "DETAIL: [REDACTED]" in (rec.exc_text or "")
        assert rec.exc_info is None
    finally:
        uvicorn_error.removeHandler(direct_handler)


def test_frontend_url_trailing_slash_works_with_cors_and_csrf() -> None:
    cfg = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://unit:unit@localhost:5432/unit",
        session_secret=SecretStr("unit-session-secret"),
        token_encryption_key=SecretStr(_DUMMY_FERNET_KEY),
        cron_secret=SecretStr("unit-cron-secret"),
        frontend_url="http://localhost:3000/",
        llm_provider_override="fake",
    )
    assert cfg.frontend_url == "http://localhost:3000"

    app = create_app(settings=cfg)
    client = TestClient(app)

    preflight = client.options(
        "/api/v1/health",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers.get("access-control-allow-origin") == "http://localhost:3000"


def test_app_lifespan_warms_dummy_password_hash() -> None:
    get_dummy_password_hash.cache_clear()
    assert get_dummy_password_hash.cache_info().currsize == 0

    app = create_app(settings=_dummy_settings())
    with TestClient(app):
        assert get_dummy_password_hash.cache_info().currsize == 1


def test_sensitive_data_log_filter_handles_malformed_log_calls_without_raising() -> None:
    log_filter = SensitiveDataLogFilter()

    missing_arg_record = logging.LogRecord(
        name="vivacode.test",
        level=logging.ERROR,
        pathname=__file__,
        lineno=1,
        msg="Failed for leaked@example.edu %s %s",
        args=("only-one",),
        exc_info=None,
    )
    assert log_filter.filter(missing_arg_record) is True
    assert missing_arg_record.args is None
    assert "leaked@example.edu" not in str(missing_arg_record.msg)
    assert "[REDACTED_EMAIL]" in str(missing_arg_record.msg)

    bad_type_record = logging.LogRecord(
        name="vivacode.test",
        level=logging.ERROR,
        pathname=__file__,
        lineno=1,
        msg="Count for leaked@example.edu is %d",
        args=("not-a-number",),
        exc_info=None,
    )
    assert log_filter.filter(bad_type_record) is True
    assert bad_type_record.args is None
    assert "leaked@example.edu" not in str(bad_type_record.msg)
    assert "[REDACTED_EMAIL]" in str(bad_type_record.msg)


def test_redact_sensitive_text_handles_100_char_local_part_and_long_non_email() -> None:
    long_local = "a" * 100
    long_email = f"{long_local}@example.edu"
    redacted = redact_sensitive_text(f"prefix {long_email} suffix")
    assert redacted == "prefix [REDACTED_EMAIL] suffix"
    assert "aaaa" not in redacted
    assert "example.edu" not in redacted

    long_non_email = "a" * 100_000
    start = time.perf_counter()
    assert redact_sensitive_text(long_non_email) == long_non_email
    elapsed = time.perf_counter() - start
    assert elapsed < 1.0
