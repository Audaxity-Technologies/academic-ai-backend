"""Outgoing email over SMTP.

Any provider that speaks SMTP works (SendGrid, Amazon SES, Postmark, Mailgun,
Google Workspace, a university relay). Nothing is sent while SMTP_HOST is empty:
`email_configured()` says so, and callers fall back to something that needs no
email (for password recovery, a link from an institution administrator).
"""
from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage

from app.core.config import settings

logger = logging.getLogger(__name__)

SMTP_TIMEOUT_SECONDS = 20


def email_configured() -> bool:
    return bool(settings.SMTP_HOST.strip() and settings.SMTP_FROM.strip())


def send_email(to: str, subject: str, text: str) -> None:
    """Send a plain-text email. Raises on failure; callers decide what to log."""
    message = EmailMessage()
    message["From"] = settings.SMTP_FROM
    message["To"] = to
    message["Subject"] = subject
    message.set_content(text)

    host, port = settings.SMTP_HOST.strip(), settings.SMTP_PORT
    if settings.SMTP_SECURITY == "ssl":
        server = smtplib.SMTP_SSL(host, port, timeout=SMTP_TIMEOUT_SECONDS,
                                  context=ssl.create_default_context())
    else:
        server = smtplib.SMTP(host, port, timeout=SMTP_TIMEOUT_SECONDS)
    with server:
        if settings.SMTP_SECURITY == "starttls":
            server.starttls(context=ssl.create_default_context())
        if settings.SMTP_USERNAME:
            server.login(settings.SMTP_USERNAME,
                         settings.SMTP_PASSWORD.get_secret_value())
        server.send_message(message)
