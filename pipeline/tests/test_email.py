"""The digest half of the email senders (the sign-in half is tested in test_auth_api.py).
No network: Resend is reached through httpx.MockTransport."""

import io
import json

import httpx
import pytest

from jobradar.email import (
    RESEND_URL,
    ConsoleEmailSender,
    EmailMessage,
    EmailSendError,
    ResendEmailSender,
)

EMAIL = "ada@example.com"
UNSUB = "https://api.example.com/digest/unsubscribe?p=1&t=abc"
MESSAGE = EmailMessage(
    subject="2 new matches",
    html="<p>Why: retrieval work</p>",
    text="Why: retrieval work",
    headers={
        "List-Unsubscribe": f"<{UNSUB}>",
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    },
)


def _resend(handler: httpx.MockTransport) -> ResendEmailSender:
    return ResendEmailSender(
        api_key="re_test",
        from_address="Radar <digest@example.com>",
        client=httpx.Client(transport=handler),
    )


def test_resend_digest_posts_bodies_and_unsubscribe_headers() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "msg_123"})

    message_id = _resend(httpx.MockTransport(handler)).send_digest(EMAIL, MESSAGE)

    assert message_id == "msg_123"
    (req,) = seen
    assert str(req.url) == RESEND_URL and req.method == "POST"
    assert req.headers["Authorization"] == "Bearer re_test"
    body = json.loads(req.content)
    assert body["to"] == [EMAIL]
    assert body["from"] == "Radar <digest@example.com>"
    assert body["subject"] == MESSAGE.subject
    assert body["html"] == MESSAGE.html and body["text"] == MESSAGE.text
    assert body["headers"] == {
        "List-Unsubscribe": f"<{UNSUB}>",
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    }


def test_resend_digest_without_an_id_in_the_answer_still_counts_as_sent() -> None:
    sender = _resend(httpx.MockTransport(lambda r: httpx.Response(200, json={})))
    assert sender.send_digest(EMAIL, MESSAGE) is None


@pytest.mark.parametrize("status", [400, 422, 429, 500])
def test_resend_digest_failure_raises_without_leaking(
    status: int, caplog: pytest.LogCaptureFixture
) -> None:
    sender = _resend(httpx.MockTransport(lambda r: httpx.Response(status)))
    with pytest.raises(EmailSendError) as e:
        sender.send_digest(EMAIL, MESSAGE)
    for secret in (EMAIL, "retrieval", UNSUB):
        assert secret not in str(e.value) and secret not in caplog.text


def test_resend_digest_network_error_raises_email_send_error() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    with pytest.raises(EmailSendError):
        _resend(httpx.MockTransport(boom)).send_digest(EMAIL, MESSAGE)


@pytest.mark.parametrize("dev", [True, False])
def test_console_digest_prints_only_in_dev_and_never_the_address(
    dev: bool, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO")
    out = io.StringIO()
    assert ConsoleEmailSender(print_links=dev, stream=out).send_digest(EMAIL, MESSAGE) is None
    assert ("retrieval work" in out.getvalue()) is dev
    assert EMAIL not in out.getvalue()
    assert EMAIL not in caplog.text and "retrieval" not in caplog.text
