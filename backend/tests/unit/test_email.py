"""Email backends, templates and the Mailer (PBI-06)."""

import base64
import json
import smtplib
from datetime import UTC, datetime
from email.message import EmailMessage

import httpx
import pytest
from pydantic import SecretStr

from vivacode.config import Settings
from vivacode.email import (
    EmailSendError,
    Mailer,
    MemoryBackend,
    NotConfiguredBackend,
    OutgoingEmail,
    ResendBackend,
    SmtpBackend,
    build_backend,
    build_mailer,
    templates,
)
from vivacode.email.backends import RESEND_API_URL
from vivacode.models.ops import EMAIL_TEMPLATES

FRONTEND = "https://vivacode.example.test/"
EMAIL = OutgoingEmail(
    sender="VivaCode <noreply@example.test>",
    to="student@example.test",
    subject="Hello",
    text="Plain body",
    html="<p>HTML body</p>",
)


def _settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "database_url": "postgresql+psycopg://u:p@localhost:5432/db",
        "session_secret": SecretStr("s"),
        "token_encryption_key": SecretStr(
            base64.urlsafe_b64encode(b"unit-token-encryption-key-32byte").decode("ascii")
        ),
        "cron_secret": SecretStr("c"),
        # Pinned, so SMTP_HOST and friends set by docker-compose.yml do not leak in.
        "resend_api_key": SecretStr(""),
        "smtp_host": "",
        "smtp_port": None,
        "email_from": "",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


# ---- templates ----


def _ai_usage_warning(name: str = "Dr Ha") -> templates.RenderedEmail:
    return templates.ai_usage_warning(
        frontend_url=FRONTEND,
        recipient_name=name,
        model="whisper-large-v3-turbo",
        provider="Groq",
        percent=86,
        limit="audio",
        amount="6.9 of 8 hours",
        resets_at=datetime(2026, 12, 28, tzinfo=UTC),
    )


def _all_emails() -> list[templates.RenderedEmail]:
    return [
        _ai_usage_warning(),
        templates.password_reset(frontend_url=FRONTEND, display_name="Lan", token="tok"),
        templates.student_invite(
            frontend_url=FRONTEND, token="tok", course_name="ISYS2101", inviter_name="Dr Ha"
        ),
        templates.staff_invite(
            frontend_url=FRONTEND,
            token="tok",
            course_name="ISYS2101",
            inviter_name=None,
            role="tutor",
        ),
        templates.invite_accepted(
            frontend_url=FRONTEND,
            recipient_name="Dr Ha",
            joined_name="Lan",
            course_name="ISYS2101",
            course_id="c1",
        ),
        templates.consent_declined(
            frontend_url=FRONTEND,
            recipient_name="Dr Ha",
            student_name="Lan",
            assignment_title="Group project",
            assignment_id="a1",
            course_name="ISYS2101",
        ),
        _vivas_open(),
        _viva_reopened(),
        _decision_ready(),
        _appeal_sent(),
        _technical_problem(),
    ]


def _decision_ready(student_name: str = "Lan", *, changed: bool = False) -> templates.RenderedEmail:
    return templates.decision_ready(
        frontend_url=FRONTEND,
        student_name=student_name,
        assignment_title="Group project",
        course_name="ISYS2101",
        changed=changed,
    )


def _appeal_sent(student_name: str = "Lan") -> templates.RenderedEmail:
    return templates.appeal_sent(
        frontend_url=FRONTEND,
        recipient_name="Dr Ha",
        student_name=student_name,
        assignment_title="Group project",
        course_name="ISYS2101",
        viva_id="v1",
    )


def _technical_problem(student_name: str = "Lan") -> templates.RenderedEmail:
    return templates.technical_problem(
        frontend_url=FRONTEND,
        recipient_name="Dr Ha",
        student_name=student_name,
        assignment_title="Group project",
        course_name="ISYS2101",
        viva_id="v1",
        question=4,
        act_before=datetime(2026, 12, 27, 10, 30, tzinfo=UTC),
    )


def _vivas_open(student_name: str = "Lan") -> templates.RenderedEmail:
    return templates.vivas_open(
        frontend_url=FRONTEND,
        student_name=student_name,
        assignment_title="Group project",
        course_name="ISYS2101",
        viva_opens_at=datetime(2026, 12, 20, 2, 0, tzinfo=UTC),
        viva_closes_at=datetime(2026, 12, 27, 10, 30, tzinfo=UTC),
    )


def _viva_reopened(student_name: str = "Lan") -> templates.RenderedEmail:
    return templates.viva_reopened(
        frontend_url=FRONTEND,
        student_name=student_name,
        assignment_title="Group project",
        course_name="ISYS2101",
        closes_at=datetime(2026, 12, 29, 16, 59, tzinfo=UTC),
    )


@pytest.mark.parametrize("email", _all_emails(), ids=lambda e: e.template)
def test_template_every_email_links_privacy_notice(email: templates.RenderedEmail) -> None:
    assert email.template in EMAIL_TEMPLATES
    assert "https://vivacode.example.test/privacy" in email.text
    assert 'href="https://vivacode.example.test/privacy"' in email.html
    assert "//privacy" not in email.text


def test_template_consent_declined_links_vivas_list_and_escapes_names() -> None:
    email = templates.consent_declined(
        frontend_url=FRONTEND,
        recipient_name="Dr Ha",
        student_name="<b>Lan</b>",
        assignment_title="Group project",
        assignment_id="a1",
        course_name="ISYS2101",
    )

    assert email.template == "consent_declined"
    assert email.subject == "<b>Lan</b> did not consent to the viva for Group project"
    assert email.text.startswith("Hello Dr Ha,")
    assert "https://vivacode.example.test/assignments/a1/vivas" in email.text
    assert "in-person viva" in email.text
    assert "<b>Lan</b>" not in email.html
    assert "&lt;b&gt;Lan&lt;/b&gt;" in email.html


def test_template_vivas_open_shows_the_window_in_vietnam_time_and_links_home() -> None:
    email = _vivas_open("<b>Lan</b>")

    assert email.template == "vivas_open"
    assert email.subject == "Your viva for Group project is open"
    assert "20 Dec 2026, 09:00 (Vietnam time)" in email.text
    assert "27 Dec 2026, 17:30 (Vietnam time)" in email.text
    assert "https://vivacode.example.test/home" in email.text
    assert "&lt;b&gt;Lan&lt;/b&gt;" in email.html


def test_template_viva_reopened_shows_vietnam_time_links_home_and_escapes_html() -> None:
    email = _viva_reopened("<b>Lan</b>")

    assert email.template == "viva_reopened"
    assert email.subject == "Your viva for Group project has been reopened"
    assert "29 Dec 2026, 23:59 (Vietnam time)" in email.text
    assert "https://vivacode.example.test/home" in email.text
    assert "&lt;b&gt;Lan&lt;/b&gt;" in email.html
    assert "<b>Lan</b>" not in email.html


def test_template_decision_ready_links_home_and_says_when_it_changed() -> None:
    first, changed = _decision_ready("<b>Lan</b>"), _decision_ready(changed=True)

    assert first.subject == "The decision on your viva for Group project is ready"
    assert changed.subject == "The decision on your viva for Group project has changed"
    for email in (first, changed):
        assert "Open VivaCode: https://vivacode.example.test/home" in email.text
        # The student reads the decision after signing in, never in the email.
        for outcome in ("accept", "follow-up", "concern"):
            assert outcome not in (email.subject + email.text + email.html).lower()
    assert "&lt;b&gt;Lan&lt;/b&gt;" in first.html


def test_template_appeal_sent_links_the_review_and_escapes_names() -> None:
    email = _appeal_sent("<b>Lan</b>")

    assert email.subject == "<b>Lan</b> sent an appeal for Group project"
    assert email.text.startswith("Hello Dr Ha,")
    assert "Open viva review: https://vivacode.example.test/vivas/v1/review" in email.text
    assert "<b>Lan</b>" not in email.html


def test_template_technical_problem_says_what_to_do_by_when_and_escapes_names() -> None:
    email = _technical_problem("<b>Lan</b>")

    assert email.subject == "<b>Lan</b>'s viva for Group project is paused: technical problem"
    assert email.text.startswith("Hello Dr Ha,")
    assert "a technical problem at question 4 of their viva" in email.text
    assert "does not count against the student" in email.text
    assert "before 27 Dec 2026, 17:30 (Vietnam time)" in email.text
    assert "Open viva review: https://vivacode.example.test/vivas/v1/review" in email.text
    assert "<b>Lan</b>" not in email.html


def test_template_ai_usage_warning_says_what_was_used_and_when_it_resets() -> None:
    email = _ai_usage_warning(name="<b>Ha</b>")

    assert email.subject == "whisper-large-v3-turbo (Groq) has used 86% of today's audio limit"
    assert "today's audio limit: 6.9 of 8 hours." in email.text
    assert (
        "At 100%, Groq can refuse more requests until the limit resets on "
        "28 Dec 2026, 07:00 (Vietnam time)."
    ) in email.text
    assert "Open AI usage: https://vivacode.example.test/usage" in email.text
    assert "at most once a day for each AI model" in email.text
    assert "<b>Ha</b>" not in email.html


def test_template_password_reset_has_link_and_expiry() -> None:
    email = templates.password_reset(frontend_url=FRONTEND, display_name="Lan", token="abc_-1")

    assert "https://vivacode.example.test/reset-password?token=abc_-1" in email.text
    assert "60 minutes" in email.text
    assert email.text.startswith("Hello Lan,")


def test_template_invite_links_accept_page() -> None:
    email = templates.student_invite(
        frontend_url=FRONTEND, token="t0k", course_name="Web Dev", inviter_name=None
    )

    assert "https://vivacode.example.test/invite/t0k" in email.text
    assert email.subject == "Join Web Dev on VivaCode"
    assert "14 days" in email.text


def test_template_staff_invite_uses_right_article() -> None:
    lecturer = templates.staff_invite(
        frontend_url=FRONTEND, token="t", course_name="C", inviter_name="A", role="lecturer"
    )
    assert "as a lecturer" in lecturer.text


def test_template_html_escapes_user_text() -> None:
    email = templates.student_invite(
        frontend_url=FRONTEND,
        token="t",
        course_name="<script>alert(1)</script>",
        inviter_name='Dr "Ha" & co',
    )

    assert "<script>" not in email.html
    assert "&lt;script&gt;" in email.html
    assert "&amp; co" in email.html


# ---- backends ----


def test_resend_backend_posts_payload_with_bearer_key() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "abc"})

    backend = ResendBackend(
        api_key="re_test", client=httpx.Client(transport=httpx.MockTransport(handler))
    )
    backend.send(EMAIL)

    [request] = seen
    assert str(request.url) == RESEND_API_URL
    assert request.headers["Authorization"] == "Bearer re_test"
    assert json.loads(request.content) == {
        "from": EMAIL.sender,
        "to": [EMAIL.to],
        "subject": "Hello",
        "text": "Plain body",
        "html": "<p>HTML body</p>",
    }


def test_resend_backend_error_status_raises_without_address() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"message": "Invalid `to` student@example.test"})

    backend = ResendBackend(
        api_key="re_test", client=httpx.Client(transport=httpx.MockTransport(handler))
    )

    with pytest.raises(EmailSendError) as exc_info:
        backend.send(EMAIL)
    assert str(exc_info.value) == "Resend answered HTTP 422"


def test_resend_backend_network_error_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    backend = ResendBackend(
        api_key="k", client=httpx.Client(transport=httpx.MockTransport(handler))
    )

    with pytest.raises(EmailSendError, match="ConnectError"):
        backend.send(EMAIL)


class _FakeSMTP:
    sent: list[EmailMessage] = []
    connected: list[tuple[str, int]] = []
    fail = False

    def __init__(self, host: str, port: int, timeout: float) -> None:
        if _FakeSMTP.fail:
            raise ConnectionRefusedError("refused")
        _FakeSMTP.connected.append((host, port))

    def __enter__(self) -> "_FakeSMTP":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def send_message(self, message: EmailMessage) -> None:
        _FakeSMTP.sent.append(message)


@pytest.fixture()
def fake_smtp(monkeypatch: pytest.MonkeyPatch) -> type[_FakeSMTP]:
    _FakeSMTP.sent, _FakeSMTP.connected, _FakeSMTP.fail = [], [], False
    monkeypatch.setattr(smtplib, "SMTP", _FakeSMTP)
    return _FakeSMTP


def test_smtp_backend_sends_text_and_html(fake_smtp: type[_FakeSMTP]) -> None:
    SmtpBackend(host="mailpit", port=1025).send(EMAIL)

    assert fake_smtp.connected == [("mailpit", 1025)]
    [message] = fake_smtp.sent
    assert message["To"] == EMAIL.to
    assert message["Subject"] == "Hello"
    kinds = [part.get_content_type() for part in message.iter_parts()]
    assert kinds == ["text/plain", "text/html"]


def test_smtp_backend_connection_error_raises(fake_smtp: type[_FakeSMTP]) -> None:
    fake_smtp.fail = True

    with pytest.raises(EmailSendError, match="ConnectionRefusedError"):
        SmtpBackend(host="mailpit").send(EMAIL)


def test_not_configured_backend_always_fails() -> None:
    with pytest.raises(EmailSendError, match="No email service configured"):
        NotConfiguredBackend().send(EMAIL)


def test_build_backend_prefers_resend_then_smtp_then_none() -> None:
    both = _settings(resend_api_key=SecretStr("re_x"), smtp_host="mailpit", smtp_port=1025)
    assert isinstance(build_backend(both), ResendBackend)

    smtp = build_backend(_settings(smtp_host="mailpit", smtp_port="1025"))
    assert isinstance(smtp, SmtpBackend)
    assert (smtp.host, smtp.port) == ("mailpit", 1025)

    assert isinstance(build_backend(_settings()), NotConfiguredBackend)


def test_build_mailer_uses_email_from_or_default() -> None:
    assert build_mailer(_settings(email_from="VivaCode <noreply@uni.test>")).sender == (
        "VivaCode <noreply@uni.test>"
    )
    assert build_mailer(_settings()).sender == "VivaCode <noreply@localhost>"


# ---- Mailer ----


class _FakeSession:
    def __init__(self) -> None:
        self.added: list[object] = []

    def add(self, row: object) -> None:
        self.added.append(row)

    def flush(self) -> None:
        return None


def test_mailer_sends_and_records_sent_row() -> None:
    backend = MemoryBackend()
    session = _FakeSession()
    email = templates.password_reset(frontend_url=FRONTEND, display_name="Lan", token="t")

    row = Mailer(backend=backend, sender="S <s@example.test>").send(
        session,  # type: ignore[arg-type]
        to="lan@example.test",
        email=email,
    )

    assert session.added == [row]
    assert (row.to_email, row.template, row.status, row.error) == (
        "lan@example.test",
        "password_reset",
        "sent",
        None,
    )
    assert backend.outbox[0].sender == "S <s@example.test>"


def test_mailer_failure_records_failed_row_with_redacted_error() -> None:
    backend = MemoryBackend(fail_with="rejected lan@example.test")
    email = templates.password_reset(frontend_url=FRONTEND, display_name="Lan", token="t")

    row = Mailer(backend=backend).send(_FakeSession(), to="lan@example.test", email=email)  # type: ignore[arg-type]

    assert row.status == "failed"
    assert row.error == "rejected [email]"


def test_mailer_unexpected_exception_keeps_only_its_type() -> None:
    class Broken:
        def send(self, email: OutgoingEmail) -> None:
            raise RuntimeError("secret detail lan@example.test")

    email = templates.password_reset(frontend_url=FRONTEND, display_name="Lan", token="t")
    row = Mailer(backend=Broken()).send(_FakeSession(), to="x@example.test", email=email)  # type: ignore[arg-type]

    assert row.error == "RuntimeError"
