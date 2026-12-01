"""Ways to hand an email to a mail service.

- `SmtpBackend`: local development, where Mailpit catches every email.
- `ResendBackend`: production (design section 18, "Email").
- `MemoryBackend`: tests; keeps each email in `outbox`.
- `NotConfiguredBackend`: nothing is set up; every send fails, so `EmailLog`
  shows the problem instead of the email silently disappearing.

Only this package sends email (engineering guide 3.1).
"""

import smtplib
from dataclasses import dataclass, field
from email.message import EmailMessage
from typing import Protocol

import httpx

RESEND_API_URL = "https://api.resend.com/emails"
SEND_TIMEOUT_SECONDS = 10.0


@dataclass(frozen=True)
class OutgoingEmail:
    """One email, ready to send."""

    sender: str
    to: str
    subject: str
    text: str
    html: str


class EmailSendError(Exception):
    """The mail service refused or could not be reached.

    The message is short and never contains the recipient's address, because
    it is stored in `EmailLog.error`.
    """


class EmailBackend(Protocol):
    def send(self, email: OutgoingEmail) -> None:
        """Send one email or raise `EmailSendError`."""


@dataclass
class SmtpBackend:
    host: str
    port: int = 1025

    def send(self, email: OutgoingEmail) -> None:
        message = EmailMessage()
        message["From"] = email.sender
        message["To"] = email.to
        message["Subject"] = email.subject
        message.set_content(email.text)
        message.add_alternative(email.html, subtype="html")
        try:
            with smtplib.SMTP(self.host, self.port, timeout=SEND_TIMEOUT_SECONDS) as smtp:
                smtp.send_message(message)
        except (OSError, smtplib.SMTPException) as exc:
            raise EmailSendError(f"SMTP send failed ({type(exc).__name__})") from exc


@dataclass
class ResendBackend:
    api_key: str
    client: httpx.Client | None = None

    def send(self, email: OutgoingEmail) -> None:
        payload = {
            "from": email.sender,
            "to": [email.to],
            "subject": email.subject,
            "text": email.text,
            "html": email.html,
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            if self.client is not None:
                response = self.client.post(RESEND_API_URL, json=payload, headers=headers)
            else:
                with httpx.Client(timeout=SEND_TIMEOUT_SECONDS) as client:
                    response = client.post(RESEND_API_URL, json=payload, headers=headers)
        except httpx.HTTPError as exc:
            raise EmailSendError(f"Resend request failed ({type(exc).__name__})") from exc
        if response.status_code >= 400:
            # Resend's error body can echo the recipient, so keep only the status.
            raise EmailSendError(f"Resend answered HTTP {response.status_code}")


@dataclass
class MemoryBackend:
    outbox: list[OutgoingEmail] = field(default_factory=list)
    fail_with: str | None = None

    def send(self, email: OutgoingEmail) -> None:
        if self.fail_with is not None:
            raise EmailSendError(self.fail_with)
        self.outbox.append(email)


class NotConfiguredBackend:
    def send(self, email: OutgoingEmail) -> None:
        raise EmailSendError("No email service configured (set RESEND_API_KEY or SMTP_HOST)")
