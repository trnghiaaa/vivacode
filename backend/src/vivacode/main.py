import logging
import secrets
import time
import traceback
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import APIRouter, Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from starlette.requests import cookie_parser
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from vivacode.api import (
    admin,
    assignments,
    auth,
    courses,
    flags,
    health,
    internal,
    invites,
    jobs,
    me,
    questions,
    repositories,
    students,
    teams,
    turns,
    vivas,
)
from vivacode.api.deps import verify_csrf
from vivacode.config import Settings, get_settings
from vivacode.db import configure_database
from vivacode.email import build_mailer
from vivacode.errors import (
    ErrorResponse,
    redact_sensitive_text,
    register_exception_handlers,
    request_id_var,
)
from vivacode.jobs import register_handler
from vivacode.jobs.worker import JobWorker
from vivacode.monitoring import init_sentry
from vivacode.services.auth import CSRF_COOKIE_NAME
from vivacode.services.password_reset import new_reset_limiter
from vivacode.services.passwords import get_dummy_password_hash
from vivacode.services.questions import (
    make_question_generation_job_handler,
    make_top_up_job_handler,
)
from vivacode.services.repositories import make_import_job_handler
from vivacode.services.scoring import make_scoring_job_handler
from vivacode.storage import build_audio_storage

_app_instance: FastAPI | None = None
access_logger = logging.getLogger("vivacode.access")


class RequestIDLogFilter(logging.Filter):
    """Inject the current request_id into every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get() or "-"
        return True


class SensitiveDataLogFilter(logging.Filter):
    """Mask email-like strings and PostgreSQL DETAIL lines in log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            try:
                raw_msg = str(record.msg)
            except Exception:
                raw_msg = "<unformattable log message>"
            record.msg = redact_sensitive_text(raw_msg)
            record.args = None
        else:
            redacted_msg = redact_sensitive_text(message)
            if record.args or redacted_msg != message:
                record.msg = redacted_msg
                record.args = None

        try:
            if record.exc_info and not record.exc_text and isinstance(record.exc_info, tuple):
                record.exc_text = "".join(traceback.format_exception(*record.exc_info)).rstrip("\n")
            if record.exc_text:
                record.exc_text = redact_sensitive_text(str(record.exc_text))
            if record.exc_info:
                record.exc_info = None
        except Exception:
            record.exc_text = "[REDACTED_EXCEPTION]"
            record.exc_info = None

        try:
            if isinstance(record.stack_info, str):
                record.stack_info = redact_sensitive_text(record.stack_info)
        except Exception:
            record.stack_info = None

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
        if not any(isinstance(f, SensitiveDataLogFilter) for f in handler.filters):
            handler.addFilter(SensitiveDataLogFilter())

    for logger_name in (
        "vivacode",
        "sqlalchemy",
        "uvicorn",
        "uvicorn.error",
        "uvicorn.access",
    ):
        target = logging.getLogger(logger_name)
        if not any(isinstance(f, SensitiveDataLogFilter) for f in target.filters):
            target.addFilter(SensitiveDataLogFilter())
        for handler in target.handlers:
            if not any(isinstance(f, RequestIDLogFilter) for f in handler.filters):
                handler.addFilter(RequestIDLogFilter())
            if not any(isinstance(f, SensitiveDataLogFilter) for f in handler.filters):
                handler.addFilter(SensitiveDataLogFilter())
        if not any(isinstance(h, _RedactingHandler) for h in target.handlers):
            redacting_handler = _RedactingHandler()
            redacting_handler.addFilter(RequestIDLogFilter())
            redacting_handler.addFilter(SensitiveDataLogFilter())
            target.handlers.insert(0, redacting_handler)

    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)


class CSRFCookieMiddleware:
    """ASGI middleware that sets a readable csrf_token cookie on any response lacking it."""

    def __init__(self, app: ASGIApp, *, cookie_secure: bool) -> None:
        self.app = app
        self.cookie_secure = cookie_secure

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        cookie_chunks = [
            value.decode("latin-1")
            for name, value in scope.get("headers", [])
            if name.lower() == b"cookie"
        ]
        cookies = cookie_parser("; ".join(cookie_chunks)) if cookie_chunks else {}
        if cookies.get(CSRF_COOKIE_NAME):
            await self.app(scope, receive, send)
            return

        csrf_prefix = f"{CSRF_COOKIE_NAME}=".encode("ascii")

        async def send_with_csrf(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                has_csrf_set = any(
                    name.lower() == b"set-cookie" and value.startswith(csrf_prefix)
                    for name, value in headers
                )
                if not has_csrf_set:
                    token = secrets.token_urlsafe(32)
                    secure_attr = "; Secure" if self.cookie_secure else ""
                    cookie_header = (
                        f"{CSRF_COOKIE_NAME}={token}; Path=/; SameSite=Lax{secure_attr}"
                    ).encode("ascii")
                    headers.append((b"set-cookie", cookie_header))
                    message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_with_csrf)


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


@asynccontextmanager
async def _lifespan(application: FastAPI) -> AsyncIterator[None]:
    """Warm expensive startup caches and optionally run the background job worker."""
    get_dummy_password_hash()
    worker: JobWorker | None = None
    if getattr(application.state, "start_worker", False):
        worker = JobWorker()
        application.state.job_worker = worker
        worker.start()
    try:
        yield
    finally:
        if worker is not None:
            worker.stop(timeout=5.0)
            application.state.job_worker = None


def create_app(settings: Settings | None = None, *, start_worker: bool = False) -> FastAPI:
    """Create and configure the FastAPI application."""
    configure_logging()
    cfg = settings or get_settings()
    init_sentry(cfg)
    configure_database(cfg.database_url)

    application = FastAPI(
        title="VivaCode API",
        version="0.1.0",
        docs_url="/api/v1/docs",
        openapi_url="/api/v1/openapi.json",
        redoc_url=None,
        lifespan=_lifespan,
    )
    application.state.settings = cfg
    application.state.mailer = build_mailer(cfg)
    application.state.audio_storage = build_audio_storage(cfg)
    application.state.password_reset_limiter = new_reset_limiter()
    application.state.start_worker = start_worker
    application.state.job_worker = None
    register_handler("import", make_import_job_handler(cfg))
    register_handler("generate", make_question_generation_job_handler(cfg))
    register_handler("top_up", make_top_up_job_handler(cfg))
    register_handler("score", make_scoring_job_handler(cfg))

    # Added first so it runs inside CORSMiddleware and RequestIDMiddleware.
    application.add_middleware(CSRFCookieMiddleware, cookie_secure=cfg.cookie_secure)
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

    api_v1 = APIRouter(prefix="/api/v1", dependencies=[Depends(verify_csrf)])
    api_v1.include_router(health.router)
    api_v1.include_router(auth.router)
    api_v1.include_router(me.router)
    api_v1.include_router(invites.router)
    api_v1.include_router(courses.router)
    api_v1.include_router(assignments.router)
    api_v1.include_router(teams.router)
    api_v1.include_router(repositories.router)
    api_v1.include_router(jobs.router)
    api_v1.include_router(questions.router)
    api_v1.include_router(students.router)
    api_v1.include_router(vivas.router)
    api_v1.include_router(turns.router)
    api_v1.include_router(flags.router)
    api_v1.include_router(admin.router)
    application.include_router(api_v1)
    # The cron job is not a browser: no CSRF check, X-Cron-Secret instead (api/internal.py).
    application.include_router(internal.router, prefix="/api/v1")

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
            _app_instance = create_app(start_worker=True)
        return _app_instance
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
