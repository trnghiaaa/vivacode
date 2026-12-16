import logging
import re
import uuid
from contextvars import ContextVar
from typing import Literal

import sentry_sdk
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

_EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]{1,254}@(?:[A-Za-z0-9-]{1,63}\.){1,16}[A-Za-z]{2,63}"
)
_DETAIL_RE = re.compile(r"(?im)DETAIL:[^\r\n]{0,4096}")
_URL_CREDS_RE = re.compile(r"([A-Za-z][A-Za-z0-9+.-]{0,31}://)([^\s/@]{1,512})@")
_AUTH_HEADER_RE = re.compile(
    r"(?i)(\bauthorization['\"]?\s{0,8}[:=]\s{0,8}['\"]?)"
    r"(?:(?:bearer|basic|token)\s{1,8})?[^\s,;\"'\r\n]{1,1024}"
)
_BEARER_RE = re.compile(r"(?i)(\bbearer\s{1,8})[^\s,;\"'\r\n]{1,1024}")
_GITHUB_TOKEN_RE = re.compile(
    r"\b(?:gh[pous]_[A-Za-z0-9_]{1,255}|github_pat_[A-Za-z0-9_]{1,255})\b"
)
_SECRET_KV_RE = re.compile(
    r"(?i)(\b[A-Za-z0-9_.-]{0,64}(?:token|secret|password)[A-Za-z0-9_.-]{0,64}"
    r"\s{0,8}[=:]\s{0,8})"
    r"(?:\"[^\r\n\"]{0,1024}\"|'[^\r\n']{0,1024}'|[^\s,;\"'\r\n]{1,1024})"
)


def redact_sensitive_text(text: str) -> str:
    """Mask DB details, URL credentials, tokens, secrets, and emails in log text."""
    text = _DETAIL_RE.sub("DETAIL: [REDACTED]", text)
    text = _URL_CREDS_RE.sub(r"\1[REDACTED]@", text)
    text = _AUTH_HEADER_RE.sub(r"\1[REDACTED]", text)
    text = _BEARER_RE.sub(r"\1[REDACTED]", text)
    text = _GITHUB_TOKEN_RE.sub("[REDACTED_TOKEN]", text)
    text = _SECRET_KV_RE.sub(r"\1[REDACTED]", text)
    return _EMAIL_RE.sub("[REDACTED_EMAIL]", text)


ErrorCode = Literal[
    "validation_error",
    "unauthenticated",
    "not_found",
    "conflict",
    "viva_window_closed",
    "seb_required",
    "csrf_failed",
    "rate_limited",
    "file_too_large",
    "ai_unavailable",
    "internal_error",
]

ERROR_STATUS_MAP: dict[ErrorCode, int] = {
    "validation_error": 422,
    "unauthenticated": 401,
    "not_found": 404,
    "conflict": 409,
    "viva_window_closed": 409,
    "seb_required": 403,
    "csrf_failed": 403,
    "rate_limited": 429,
    "file_too_large": 413,
    "ai_unavailable": 503,
    "internal_error": 500,
}


class ErrorDetail(BaseModel):
    """Inner error payload matching the shared API error contract."""

    code: ErrorCode
    message: str
    fields: dict[str, str] | None = None


class ErrorResponse(BaseModel):
    """Shared JSON error envelope returned by all error responses."""

    error: ErrorDetail


class AppError(Exception):
    """Application error mapped to the shared JSON error envelope."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        fields: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.fields = fields
        self.headers = headers


def error_response(
    code: ErrorCode,
    message: str,
    *,
    status_code: int | None = None,
    fields: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """Build a JSONResponse matching the shared error contract."""
    payload: dict[str, object] = {"code": code, "message": message}
    if fields is not None:
        payload["fields"] = fields
    return JSONResponse(
        status_code=status_code if status_code is not None else ERROR_STATUS_MAP[code],
        content={"error": payload},
        headers=headers,
    )


def _format_validation_fields(exc: RequestValidationError) -> dict[str, str]:
    fields: dict[str, str] = {}
    for err in exc.errors():
        loc = list(err.get("loc", ()))
        if len(loc) > 1 and loc[0] in {"body", "query", "path", "header", "cookie"}:
            loc = loc[1:]
        key = ".".join(str(part) for part in loc) if loc else "body"
        fields.setdefault(key, str(err.get("msg", "Invalid value")))
    return fields


def register_exception_handlers(app: FastAPI) -> None:
    """Register unified exception handlers on the FastAPI application."""

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        return error_response(
            exc.code,
            exc.message,
            fields=exc.fields,
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        return error_response(
            "validation_error",
            "Invalid request.",
            fields=_format_validation_fields(exc),
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(
        request: Request,
        exc: StarletteHTTPException,
    ) -> JSONResponse:
        status_map: dict[int, tuple[ErrorCode, str]] = {
            401: ("unauthenticated", "Authentication required."),
            404: ("not_found", "Not found."),
            409: ("conflict", "Conflict."),
            413: ("file_too_large", "File is too large."),
            429: ("rate_limited", "Too many requests."),
        }
        if exc.status_code in status_map:
            code, message = status_map[exc.status_code]
        elif 400 <= exc.status_code < 500:
            code, message = ("validation_error", "Invalid request.")
        else:
            code, message = ("internal_error", "An unexpected error occurred.")
        return error_response(code, message, status_code=exc.status_code, headers=exc.headers)

    @app.exception_handler(IntegrityError)
    async def handle_integrity_error(request: Request, exc: IntegrityError) -> JSONResponse:
        req_id = (
            request_id_var.get() or getattr(request.state, "request_id", None) or str(uuid.uuid4())
        )
        orig = exc.orig
        sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
        diag = getattr(orig, "diag", None)
        constraint_name = getattr(diag, "constraint_name", None) or "unknown"
        exc_class = type(orig).__name__ if orig is not None else type(exc).__name__

        token = request_id_var.set(req_id)
        try:
            if sqlstate in {"23505", "23503"}:
                logger.warning(
                    "Database integrity conflict: %s (constraint=%s)",
                    exc_class,
                    constraint_name,
                )
                return error_response(
                    "conflict",
                    "A database conflict occurred.",
                    headers={"X-Request-ID": req_id},
                )

            logger.error(
                "Database integrity error: %s (constraint=%s)",
                exc_class,
                constraint_name,
            )
            return error_response(
                "internal_error",
                "An unexpected error occurred.",
                headers={"X-Request-ID": req_id},
            )
        finally:
            request_id_var.reset(token)

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        req_id = (
            request_id_var.get() or getattr(request.state, "request_id", None) or str(uuid.uuid4())
        )
        token = request_id_var.set(req_id)
        try:
            logger.exception("Unhandled server error")
            # Scrubbed and tagged with the request ID in monitoring.py; no-op while Sentry is off.
            sentry_sdk.capture_exception(exc)
        finally:
            request_id_var.reset(token)

        return error_response(
            "internal_error",
            "An unexpected error occurred.",
            headers={"X-Request-ID": req_id},
        )
