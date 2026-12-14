import json
from collections.abc import Generator
from typing import Any

import pytest
import sentry_sdk
from fastapi import Request
from fastapi.testclient import TestClient
from sentry_sdk.transport import Transport

from vivacode import monitoring
from vivacode.config import Settings
from vivacode.main import create_app

EMAIL = "an.nguyen@example.edu"
TRANSCRIPT = "my calculate total method loops over the cart"
CODE = "public int calculateTotal() { return 42; }"


class CapturingTransport(Transport):
    """Keeps every event Sentry would send, instead of sending it."""

    def __init__(self, options: dict[str, Any] | None = None) -> None:
        super().__init__(options)
        self.events: list[dict[str, Any]] = []

    def capture_envelope(self, envelope: Any) -> None:
        for item in envelope.items:
            if item.type == "event":
                self.events.append(json.loads(item.payload.get_bytes()))


@pytest.fixture()
def sentry_events(test_settings: Settings) -> Generator[CapturingTransport, None, None]:
    transport = CapturingTransport()
    settings = test_settings.model_copy(update={"sentry_dsn": "https://key@o1.ingest.sentry.io/1"})
    assert monitoring.init_sentry(settings, transport=transport)
    try:
        yield transport
    finally:
        sentry_sdk.init()  # no DSN: Sentry off again for the other tests


def test_sentry_stays_off_without_a_dsn(test_settings: Settings) -> None:
    assert monitoring.init_sentry(test_settings.model_copy(update={"sentry_dsn": ""})) is False


def test_a_crash_report_carries_no_personal_data(
    sentry_events: CapturingTransport, test_settings: Settings
) -> None:
    app = create_app(settings=test_settings)

    @app.post("/api/v1/test-crash")
    async def crash(request: Request) -> None:
        await request.body()
        raise RuntimeError(f"could not score the answer of {EMAIL}")

    with TestClient(app, base_url="https://testserver", raise_server_exceptions=False) as client:
        response = client.post(
            f"/api/v1/test-crash?email={EMAIL}",
            json={"transcript": TRANSCRIPT, "code": CODE, "email": EMAIL},
            headers={"Cookie": "vivacode_session=secret-session", "X-Team-Note": EMAIL},
        )
    sentry_sdk.flush()

    assert response.status_code == 500
    request_id = response.headers["X-Request-ID"]
    assert len(sentry_events.events) == 1
    event = sentry_events.events[0]
    sent = json.dumps(event)
    for private in (EMAIL, TRANSCRIPT, CODE, "secret-session"):
        assert private not in sent
    assert event["tags"]["request_id"] == request_id
    exception = event["exception"]["values"][-1]
    assert exception["type"] == "RuntimeError"
    assert exception["value"] == "could not score the answer of [REDACTED_EMAIL]"
    assert exception["stacktrace"]["frames"], "the report keeps its stack trace"
    assert all("vars" not in frame for frame in exception["stacktrace"]["frames"])
    headers = {k.lower() for k in event["request"].get("headers", {})}
    assert headers <= set(monitoring.SAFE_REQUEST_HEADERS)


def test_scrub_event_removes_people_bodies_and_breadcrumb_data() -> None:
    event: dict[str, Any] = {
        "user": {"email": EMAIL, "ip_address": "10.0.0.1"},
        "extra": {"transcript": TRANSCRIPT},
        "request": {
            "url": f"https://api.example/api/v1/x?email={EMAIL}",
            "data": {"code": CODE},
            "cookies": {"vivacode_session": "s"},
            "query_string": f"email={EMAIL}",
            "env": {"REMOTE_ADDR": "10.0.0.1"},
            "headers": {"User-Agent": "Chrome", "Authorization": "Bearer abc", "X-Name": "An"},
        },
        "exception": {
            "values": [
                {
                    "type": "ValidationError",
                    "value": f"1 validation error\n  input_value='{TRANSCRIPT}', input_type=str]",
                    "stacktrace": {"frames": [{"function": "score", "vars": {"t": TRANSCRIPT}}]},
                }
            ]
        },
        "logentry": {"message": f"sent to {EMAIL}", "params": [EMAIL]},
        "breadcrumbs": {"values": [{"message": f"mail {EMAIL}", "data": {"body": CODE}}]},
    }

    scrubbed = monitoring.scrub_event(event)

    sent = json.dumps(scrubbed)
    for private in (EMAIL, TRANSCRIPT, CODE, "Bearer abc", "10.0.0.1", '"An"'):
        assert private not in sent
    assert scrubbed["request"]["url"] == "https://api.example/api/v1/x"
    assert scrubbed["request"]["headers"] == {"User-Agent": "Chrome"}
    assert "input_value=[REMOVED]" in scrubbed["exception"]["values"][0]["value"]
    assert scrubbed["breadcrumbs"]["values"][0] == {"message": "mail [REDACTED_EMAIL]"}


def test_long_messages_are_cut() -> None:
    cleaned = monitoring.clean_text("x" * 1000)
    assert len(cleaned) == monitoring.MAX_MESSAGE_LENGTH + 1
    assert cleaned.endswith("…")
