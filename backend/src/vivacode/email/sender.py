"""Send an email and record it in `EmailLog`.

Services call `Mailer.send()` inside their own transaction and commit
afterwards. A failed send never raises: it is stored as a `failed` row, because
invite links can be copied by hand and a missing email must never block a viva
(design section 5).
"""

import logging
import re
import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from vivacode.config import Settings
from vivacode.email.backends import (
    EmailBackend,
    EmailSendError,
    NotConfiguredBackend,
    OutgoingEmail,
    ResendBackend,
    SmtpBackend,
)
from vivacode.email.templates import RenderedEmail
from vivacode.models.ops import EmailLog

logger = logging.getLogger(__name__)

DEFAULT_SENDER = "VivaCode <noreply@localhost>"
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_MAX_ERROR_LENGTH = 300


def _safe_error(exc: Exception) -> str:
    message = str(exc) if isinstance(exc, EmailSendError) else type(exc).__name__
    return _EMAIL_RE.sub("[email]", message)[:_MAX_ERROR_LENGTH]


@dataclass
class Mailer:
    backend: EmailBackend
    sender: str = DEFAULT_SENDER
    frontend_url: str = "http://localhost:3000"

    def send(
        self,
        session: Session,
        *,
        to: str,
        email: RenderedEmail,
        related_id: uuid.UUID | None = None,
        course_id: uuid.UUID | None = None,
    ) -> EmailLog:
        """Send `email` to `to`, add its `EmailLog` row to `session` and return it."""
        outgoing = OutgoingEmail(
            sender=self.sender,
            to=to,
            subject=email.subject,
            text=email.text,
            html=email.html,
        )
        status, error = "sent", None
        try:
            self.backend.send(outgoing)
        except Exception as exc:  # any failure becomes a failed EmailLog row
            status, error = "failed", _safe_error(exc)
            # Never log the address (engineering guide 4.1).
            logger.warning("Email %s not sent: %s", email.template, error)

        row = EmailLog(
            to_email=to,
            template=email.template,
            related_id=related_id,
            course_id=course_id,
            status=status,
            error=error,
        )
        session.add(row)
        session.flush()
        return row


def build_backend(settings: Settings) -> EmailBackend:
    """Resend in production, SMTP (Mailpit) locally, otherwise nothing."""
    resend_key = settings.resend_api_key.get_secret_value()
    if resend_key:
        return ResendBackend(api_key=resend_key)
    if settings.smtp_host:
        return SmtpBackend(host=settings.smtp_host, port=settings.smtp_port or 1025)
    return NotConfiguredBackend()


def build_mailer(settings: Settings) -> Mailer:
    return Mailer(
        backend=build_backend(settings),
        sender=settings.email_from or DEFAULT_SENDER,
        frontend_url=settings.frontend_url,
    )
