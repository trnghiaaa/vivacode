import logging
import re
import time
import traceback
import uuid
from typing import Any

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from vivacode.api import health
from vivacode.config import Settings, get_settings
from vivacode.db import configure_database
from vivacode.errors import ErrorResponse, register_exception_handlers, request_id_var

_app_instance: FastAPI | None = None
access_logger = logging.getLogger("vivacode.access")

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_DETAIL_RE = re.compile(r"(?im)DETAIL:[^\r\n]*")


def redact_sensitive_text(text: str) -> str:
    """Mask email-like strings and PostgreSQL DETAIL lines in log text."""
    text = _DETAIL_RE.sub("DETAIL: [REDACTED]", text)
    return _EMAIL_RE.sub("[REDACTED_EMAIL]", text)


class RequestIDLogFilter(logging.Filter):
    """Inject the current request_id into every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get() or "-"
        return True


class SensitiveDataLogFilter(logging.Filter):
    """Mask email-like strings and PostgreSQL DETAIL lines in log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        redacted_msg = redact_sensitive_text(message)
        if record.args or redacted_msg != message:
            record.msg = redacted_msg
            record.args = None

        if record.exc_info and not record.exc_text and isinstance(record.exc_info, tuple):
            record.exc_text = "".join(traceback.format_exception(*record.exc_info)).rstrip("\n")
        if record.exc_text:
            record.exc_text = redact_sensitive_text(record.exc_text)
        if record.exc_info:
            record.exc_info = None

        if isinstance(record.stack_info, str):
            record.stack_info = redact_sensitive_text(record.stack_info)

        return True


class _RedactingHandler(logging.Handler):
    """No-op handler whose filters sanitize records before propagation to root."""

    def emit(self, record: logging.LogRecord) -> None:
        pass


def configure_logging() -> None:
    """Configure standard logging with request_id and PII redaction filters once."""
    root_logger = logging.getLogger()
    if not root_logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s [%(request_id)s] %(name)s: %(message)s")
        )
        root_logger.addHandler(handler)
        root_logger.setLevel(logging.INFO)

    for handler in root_logger.handlers:
        if not any(isinstance(f, RequestIDLogFilter) for f in handler.filters):
            handler.addFilter(RequestIDLogFilter())

    for logger_name in ("vivacode", "sqlalchemy"):
        target = logging.getLogger(logger_name)
        if not any(isinstance(f, SensitiveDataLogFilter) for f in target.filters):
            target.addFilter(SensitiveDataLogFilter())
        if not any(isinstance(h, _RedactingHandler) for h in target.handlers):
            redacting_handler = _RedactingHandler()
            redacting_handler.addFilter(RequestIDLogFilter())
            redacting_handler.addFilter(SensitiveDataLogFilter())
            target.addHandler(redacting_handler)

    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)


class RequestIDMiddleware:
    """ASGI middleware that assigns X-Request-ID and logs matched route access."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        req_id = str(uuid.uuid4())
        scope.setdefault("state", {})["request_id"] = req_id
        token = request_id_var.set(req_id)
        start = time.perf_counter()
        status_code = 500

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                headers = list(message.get("headers", []))
                if not any(name.lower() == b"x-request-id" for name, _ in headers):
                    headers.append((b"x-request-id", req_id.encode("ascii")))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        finally:
            duration_ms = (time.perf_counter() - start) * 1000.0
            method = scope.get("method", "-")
            route = scope.get("route")
            route_template = getattr(route, "path", None) or "unmatched"
            access_logger.info(
                "%s %s %d %.1fms request_id=%s",
                method,
                route_template,
                status_code,
                duration_ms,
                req_id,
            )
            request_id_var.reset(token)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application."""
    configure_logging()
    cfg = settings or get_settings()
    configure_database(cfg.database_url)

    application = FastAPI(
        title="VivaCode API",
        version="0.1.0",
        docs_url="/api/v1/docs",
        openapi_url="/api/v1/openapi.json",
        redoc_url=None,
    )
    application.state.settings = cfg

    allow_origins = [cfg.frontend_url] if cfg.frontend_url else []
    application.add_middleware(
        CORSMiddleware,
        allow_origins=allow_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Content-Type",
            "X-CSRF-Token",
            "X-Viva-Tab",
            "X-Cron-Secret",
            "X-Request-ID",
        ],
        expose_headers=["X-Request-ID", "Retry-After"],
    )
    application.add_middleware(RequestIDMiddleware)

    register_exception_handlers(application)

    api_v1 = APIRouter(prefix="/api/v1")
    api_v1.include_router(health.router)
    application.include_router(api_v1)

    def custom_openapi() -> dict[str, Any]:
        if application.openapi_schema is not None:
            return application.openapi_schema

        schema = get_openapi(
            title=application.title,
            version=application.version,
            openapi_version=application.openapi_version,
            description=application.description,
            routes=application.routes,
        )
        components = schema.setdefault("components", {})
        schemas = components.setdefault("schemas", {})

        error_schema = ErrorResponse.model_json_schema(ref_template="#/components/schemas/{model}")
        defs = error_schema.pop("$defs", {})
        for def_name, def_schema in defs.items():
            schemas[def_name] = def_schema
        schemas["ErrorResponse"] = error_schema

        for path_item in schema.get("paths", {}).values():
            if not isinstance(path_item, dict):
                continue
            for operation in path_item.values():
                if not isinstance(operation, dict):
                    continue
                responses = operation.get("responses")
                if isinstance(responses, dict) and "422" in responses:
                    responses["422"] = {
                        "description": "Validation Error",
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/ErrorResponse"}
                            }
                        },
                    }

        schemas.pop("HTTPValidationError", None)
        schemas.pop("ValidationError", None)

        application.openapi_schema = schema
        return schema

    application.openapi = custom_openapi  # type: ignore[method-assign]

    return application


def __getattr__(name: str) -> FastAPI:
    global _app_instance
    if name == "app":
        if _app_instance is None:
            _app_instance = create_app()
        return _app_instance
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
