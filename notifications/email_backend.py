import re
import smtplib
import sys
import threading

from django.core.mail.backends.base import BaseEmailBackend
from django.utils.html import strip_tags

_SMTP_GUARD_LOCK = threading.Lock()
_SMTP_GUARD_REFCOUNT = 0
_ORIG_SMTP_OPEN = None
_ORIG_SMTP_CONNECT = None
_ORIG_SMTP_SSL_GET_SOCKET = None


def _blocked_smtp_call(*args, **kwargs):
    raise RuntimeError(
        "[TEST_SMTP_BLOCKED] Outbound SMTP network connections are disabled during automated tests."
    )


def install_smtp_network_guard():
    """
    Fail-closed guard preventing real outbound SMTP connections during automated tests
    and standalone verification scripts — even when a test uses
    `@override_settings(EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend')`
    or leaves real credentials in the environment.

    Mocked SMTP tests (`patch('django.core.mail.EmailMultiAlternatives.send', ...)`)
    never invoke `open()`/`connect()` and continue working unchanged.
    Production code never calls this function.
    """
    global _SMTP_GUARD_REFCOUNT, _ORIG_SMTP_OPEN, _ORIG_SMTP_CONNECT, _ORIG_SMTP_SSL_GET_SOCKET
    from django.core.mail.backends.smtp import EmailBackend as DjangoSMTPEmailBackend

    with _SMTP_GUARD_LOCK:
        if _SMTP_GUARD_REFCOUNT == 0:
            _ORIG_SMTP_OPEN = DjangoSMTPEmailBackend.open
            _ORIG_SMTP_CONNECT = smtplib.SMTP.connect
            _ORIG_SMTP_SSL_GET_SOCKET = smtplib.SMTP_SSL._get_socket
            DjangoSMTPEmailBackend.open = _blocked_smtp_call
            smtplib.SMTP.connect = _blocked_smtp_call
            smtplib.SMTP_SSL._get_socket = _blocked_smtp_call
        _SMTP_GUARD_REFCOUNT += 1


def uninstall_smtp_network_guard():
    """Restore original SMTP methods when the outermost guard holder exits."""
    global _SMTP_GUARD_REFCOUNT, _ORIG_SMTP_OPEN, _ORIG_SMTP_CONNECT, _ORIG_SMTP_SSL_GET_SOCKET
    from django.core.mail.backends.smtp import EmailBackend as DjangoSMTPEmailBackend

    with _SMTP_GUARD_LOCK:
        if _SMTP_GUARD_REFCOUNT <= 0:
            return
        _SMTP_GUARD_REFCOUNT -= 1
        if _SMTP_GUARD_REFCOUNT == 0:
            if _ORIG_SMTP_OPEN is not None:
                DjangoSMTPEmailBackend.open = _ORIG_SMTP_OPEN
            if _ORIG_SMTP_CONNECT is not None:
                smtplib.SMTP.connect = _ORIG_SMTP_CONNECT
            if _ORIG_SMTP_SSL_GET_SOCKET is not None:
                smtplib.SMTP_SSL._get_socket = _ORIG_SMTP_SSL_GET_SOCKET
            _ORIG_SMTP_OPEN = None
            _ORIG_SMTP_CONNECT = None
            _ORIG_SMTP_SSL_GET_SOCKET = None


def is_smtp_network_guard_active():
    """Return True when outbound SMTP connections are actively blocked."""
    with _SMTP_GUARD_LOCK:
        return _SMTP_GUARD_REFCOUNT > 0


class CleanConsoleEmailBackend(BaseEmailBackend):
    """
    Clean, human-readable console email backend for development.
    Avoids raw MIME dumps, base64 data, boundary markers, and raw HTML tags
    in the terminal stdout while keeping developers informed of outgoing emails.
    """
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.stream = kwargs.pop('stream', sys.stdout)

    def write_message(self, message):
        recipients = ', '.join(message.to)
        subject = message.subject
        from_email = message.from_email

        # Prefer plain-text body; if body has HTML or styles, clean it up
        body = message.body or ''
        if not body and hasattr(message, 'alternatives'):
            for alt_content, alt_mimetype in message.alternatives:
                if alt_mimetype == 'text/plain':
                    body = alt_content
                    break
                elif alt_mimetype == 'text/html':
                    body = alt_content

        # Safely convert to clean plain text without regex tag filters
        from .email_service import html_to_plain_text
        clean_body = html_to_plain_text(body)

        banner = (
            "\n"
            + "=" * 80 + "\n"
            + f"[AETHERSPACE EMAIL OUTBOX]\n"
            + f"To:      {recipients}\n"
            + f"From:    {from_email}\n"
            + f"Subject: {subject}\n"
            + "-" * 80 + "\n"
            + f"{clean_body}\n"
            + "=" * 80 + "\n"
        )
        self.stream.write(banner)
        self.stream.flush()

    def send_messages(self, email_messages):
        if not email_messages:
            return 0
        count = 0
        for message in email_messages:
            self.write_message(message)
            count += 1
        return count
