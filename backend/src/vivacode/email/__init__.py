"""Email sending (Resend in production, Mailpit locally) and email templates.

Usage from a service::

    from vivacode.email import Mailer, templates

    mailer.send(
        session,
        to=user.email,
        email=templates.password_reset(
            frontend_url=mailer.frontend_url, display_name=user.display_name, token=token
        ),
        related_id=user.id,
    )
    session.commit()

Routers get the app's `Mailer` with `Depends(get_mailer)` from `api/deps.py`.
"""

from vivacode.email import templates
from vivacode.email.backends import (
    EmailBackend,
    EmailSendError,
    MemoryBackend,
    NotConfiguredBackend,
    OutgoingEmail,
    ResendBackend,
    SmtpBackend,
)
from vivacode.email.sender import Mailer, build_backend, build_mailer

__all__ = [
    "EmailBackend",
    "EmailSendError",
    "Mailer",
    "MemoryBackend",
    "NotConfiguredBackend",
    "OutgoingEmail",
    "ResendBackend",
    "SmtpBackend",
    "build_backend",
    "build_mailer",
    "templates",
]
