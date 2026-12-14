"""Sending the sign-in email.

`EmailSender` is the seam: the API gets one from a dependency (api/auth_routes.py), so
tests swap in a fake that records links instead of sending anything.

- `ConsoleEmailSender` (dev and test): sends nothing. In dev it prints the link to
  stderr so you can sign in locally without an email provider.
- `ResendEmailSender` (production): one POST to Resend's HTTP API with httpx, no SDK.
  Request shape from https://resend.com/docs/api-reference/emails/send-email
  (checked 2026-12-14): `Authorization: Bearer <key>`, JSON `from`, `to`, `subject`,
  `html`, `text`; the response is `{"id": ...}`.

Personal data (CLAUDE.md): log lines never contain the recipient address or the link
(the link *is* a sign-in), and errors carry only a status code.
"""

import html
import logging
import os
import sys
from typing import Protocol, TextIO
from urllib.parse import urlencode

import httpx

log = logging.getLogger(__name__)

RESEND_URL = "https://api.resend.com/emails"
# Resend answers in well under a second; past this the request thread is better freed
# and the user can ask for another link.
RESEND_TIMEOUT_S = 10.0

SUBJECT = "Your AI Job Radar sign-in link"


def magic_link_url(web_url: str, token: str) -> str:
    """The link in the email: the web app's verify page, which POSTs the token to
    /auth/verify. The web app owns that page; the API never serves HTML."""
    return f"{web_url.rstrip('/')}/auth/verify?{urlencode({'token': token})}"


class EmailSendError(Exception):
    """The provider didn't accept the email. The message never names the recipient."""


class EmailSender(Protocol):
    def send_magic_link(self, to: str, link: str) -> None: ...


class ConsoleEmailSender:
    """Sends nothing. Prints the link to stderr only when `print_links` is set, which
    the API does only in dev: test output and any shared log stay free of sign-ins."""

    def __init__(self, *, print_links: bool, stream: TextIO | None = None) -> None:
        self._print_links = print_links
        self._stream = stream

    def send_magic_link(self, to: str, link: str) -> None:
        log.info("sign-in email not sent (console email sender)")
        if self._print_links:
            print(f"[dev] sign-in link: {link}", file=self._stream or sys.stderr)


def _bodies(link: str) -> tuple[str, str]:
    text = (
        "Sign in to AI Job Radar with this link. It works once and expires in 15 minutes.\n\n"
        f"{link}\n\n"
        "If you didn't ask for it, ignore this email."
    )
    safe = html.escape(link, quote=True)
    body = (
        "<p>Sign in to AI Job Radar with this link. "
        "It works once and expires in 15 minutes.</p>"
        f'<p><a href="{safe}">Sign in</a></p>'
        "<p>If you didn't ask for it, ignore this email.</p>"
    )
    return text, body


class ResendEmailSender:
    def __init__(self, *, api_key: str, from_address: str, client: httpx.Client | None = None):
        self._api_key = api_key
        self._from = from_address
        # Injectable so tests can use httpx.MockTransport: no network in tests.
        self._client = client or httpx.Client(timeout=RESEND_TIMEOUT_S)

    @classmethod
    def from_env(cls) -> "ResendEmailSender":
        api_key = os.environ.get("RESEND_API_KEY", "")
        from_address = os.environ.get("JOBRADAR_EMAIL_FROM", "")
        if not api_key or not from_address:
            raise RuntimeError(
                "the resend email backend needs RESEND_API_KEY and JOBRADAR_EMAIL_FROM"
            )
        return cls(api_key=api_key, from_address=from_address)

    def send_magic_link(self, to: str, link: str) -> None:
        text, body = _bodies(link)
        try:
            r = self._client.post(
                RESEND_URL,
                headers={"Authorization": f"Bearer {self._api_key}"},
                json={
                    "from": self._from,
                    "to": [to],
                    "subject": SUBJECT,
                    "html": body,
                    "text": text,
                },
            )
        except httpx.HTTPError as e:
            # The exception text can include the URL but not the body; still, keep only
            # its type.
            log.warning("sign-in email failed: %s", type(e).__name__)
            raise EmailSendError(type(e).__name__) from None
        if r.is_error:
            log.warning("sign-in email failed: resend returned %d", r.status_code)
            raise EmailSendError(f"resend returned {r.status_code}")
