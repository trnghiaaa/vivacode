"""Error reports to Sentry (design sections 10 and 15; guide 11).

Nothing personal may leave the app: no names, emails, transcripts, student code, tokens
or audio keys. Two layers make sure of that:

1. Sentry never collects the risky data: `data_collection` turns off user info (what
   `send_default_pii=False` was before sentry-sdk 3), cookies, request bodies (where code,
   transcripts and emails travel), query strings, stack-frame variables, database query
   values and AI inputs and outputs, and sends only a short allowlist of request headers.
2. `scrub_event` cleans every report before it is sent: exception and log messages go
   through the same redaction as the logs (emails, tokens, DB details), the input that
   Pydantic echoes in validation errors is removed, long messages are cut, and
   breadcrumbs keep no data.

Every report carries the request's X-Request-ID as the `request_id` tag, so a bug report
can name the exact request. Sentry stays off until SENTRY_DSN is set.
"""

import logging
import os
import re
from typing import Any

from vivacode.config import Settings
from vivacode.errors import redact_sensitive_text, request_id_var

logger = logging.getLogger(__name__)

MAX_MESSAGE_LENGTH = 300
SAFE_REQUEST_HEADERS = ["content-type", "user-agent", "x-request-id"]
# Pydantic repeats the rejected input in its messages ("input_value='...'"), and that
# input can be a transcript or code from an AI reply.
_PYDANTIC_INPUT_RE = re.compile(r"input_value=.*?(?=, input_type=|\]|$)", re.S)

DATA_COLLECTION: dict[str, Any] = {
    "user_info": False,
    "cookies": {"mode": "off"},
    "http_headers": {"request": {"mode": "allowlist", "terms": SAFE_REQUEST_HEADERS}},
    "http_bodies": [],
    "url_query_params": {"mode": "off"},
    "gen_ai": {"inputs": False, "outputs": False},
    "database_query_data": False,
    "stack_frame_variables": False,
}


def clean_text(text: str) -> str:
    """Redact a message the same way the logs are, then cut it short."""
    cleaned = _PYDANTIC_INPUT_RE.sub("input_value=[REMOVED]", redact_sensitive_text(text))
    if len(cleaned) > MAX_MESSAGE_LENGTH:
        return cleaned[:MAX_MESSAGE_LENGTH] + "…"
    return cleaned


def scrub_event(event: dict[str, Any], hint: dict[str, Any] | None = None) -> dict[str, Any]:
    """Sentry's before_send: remove anything personal from a report."""
    event.pop("user", None)
    event.pop("extra", None)

    request = event.get("request")
    if isinstance(request, dict):
        for key in ("data", "cookies", "query_string", "env"):
            request.pop(key, None)
        headers = request.get("headers")
        if isinstance(headers, dict):
            request["headers"] = {
                k: v for k, v in headers.items() if k.lower() in SAFE_REQUEST_HEADERS
            }
        url = request.get("url")
        if isinstance(url, str):
            request["url"] = url.split("?", 1)[0]

    for exception in (event.get("exception") or {}).get("values") or []:
        if isinstance(exception.get("value"), str):
            exception["value"] = clean_text(exception["value"])
        for frame in (exception.get("stacktrace") or {}).get("frames") or []:
            frame.pop("vars", None)

    logentry = event.get("logentry")
    if isinstance(logentry, dict):
        logentry.pop("params", None)
        for key in ("message", "formatted"):
            if isinstance(logentry.get(key), str):
                logentry[key] = clean_text(logentry[key])
    if isinstance(event.get("message"), str):
        event["message"] = clean_text(event["message"])

    breadcrumbs = event.get("breadcrumbs")
    values = breadcrumbs.get("values") if isinstance(breadcrumbs, dict) else breadcrumbs
    for crumb in values or []:
        scrub_breadcrumb(crumb)

    request_id = request_id_var.get()
    if request_id:
        event.setdefault("tags", {})["request_id"] = request_id
    return event


def scrub_breadcrumb(crumb: dict[str, Any], hint: dict[str, Any] | None = None) -> dict[str, Any]:
    """Sentry's before_breadcrumb: keep what happened, never the data it carried."""
    crumb.pop("data", None)
    if isinstance(crumb.get("message"), str):
        crumb["message"] = clean_text(crumb["message"])
    return crumb


def init_sentry(settings: Settings, **overrides: Any) -> bool:
    """Start Sentry when SENTRY_DSN is set; returns whether it started."""
    if not settings.sentry_dsn:
        return False
    import sentry_sdk
    from sentry_sdk.integrations.logging import LoggingIntegration

    options: dict[str, Any] = {
        "dsn": settings.sentry_dsn,
        "data_collection": DATA_COLLECTION,
        "max_request_body_size": "never",
        "before_send": scrub_event,
        "before_breadcrumb": scrub_breadcrumb,
        # Render sets RENDER_GIT_COMMIT, so each report names the deployed commit.
        "release": os.environ.get("RENDER_GIT_COMMIT") or None,
        # Render sets RENDER=true; a DSN tried out on a laptop reports as development.
        "environment": "production" if os.environ.get("RENDER") else "development",
        # Errors only: no performance tracing, which would use up the free quota.
        "traces_sample_rate": 0.0,
        # Unexpected errors are reported where they are caught (errors.py, jobs/worker.py),
        # with their stack trace. Error logs are not turned into reports as well, which
        # would send each one twice and without its trace (the log filter strips it).
        "integrations": [LoggingIntegration(event_level=None)],
    }
    options.update(overrides)
    sentry_sdk.init(**options)
    logger.info("Sentry error reporting is on")
    return True
