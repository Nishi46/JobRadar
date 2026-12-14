"""Sign-in over HTTP: the /auth routes, session-mode auth on /me routes, Settings guards
and the email senders. No network: the senders are faked or use httpx.MockTransport.

The app is built with create_app plus include_router here, so these tests don't depend
on app.py mounting the router.
"""

import io
import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from extract_fakes import Conn
from jobradar.api.app import create_app
from jobradar.api.auth_routes import get_email_sender
from jobradar.api.auth_routes import router as auth_router
from jobradar.api.deps import DEV_PROFILE_HEADER, Settings, bearer_token, get_conn
from jobradar.auth import MAX_OPEN_LINKS_PER_EMAIL
from jobradar.email import (
    RESEND_URL,
    ConsoleEmailSender,
    EmailSendError,
    ResendEmailSender,
    magic_link_url,
)

SESSION = Settings(env="test", auth_mode="session", web_url="https://app.example.com")
EMAIL = "ada@example.com"


@dataclass
class FakeSender:
    sent: list[tuple[str, str]] = field(default_factory=list)
    fail: bool = False

    def send_magic_link(self, to: str, link: str) -> None:
        if self.fail:
            raise EmailSendError("resend returned 500")
        self.sent.append((to, link))

    def last_token(self) -> str:
        return self.sent[-1][1].split("token=", 1)[1]


def build_app(db: Conn, settings: Settings, sender: FakeSender) -> FastAPI:
    app = create_app(settings)
    app.include_router(auth_router)
    app.dependency_overrides[get_conn] = lambda: db
    app.dependency_overrides[get_email_sender] = lambda: sender
    return app


@pytest.fixture
def sender() -> FakeSender:
    return FakeSender()


@pytest.fixture
def client(db: Conn, empty_tables: None, sender: FakeSender) -> Iterator[TestClient]:
    db.execute("DELETE FROM auth_tokens")
    with TestClient(build_app(db, SESSION, sender)) as c:
        yield c


def sign_in(client: TestClient, sender: FakeSender, email: str = EMAIL) -> str:
    assert client.post("/auth/magic-link", json={"email": email}).status_code == 202
    r = client.post("/auth/verify", json={"token": sender.last_token()})
    assert r.status_code == 200
    token: str = r.json()["session_token"]
    return token


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# --- POST /auth/magic-link -------------------------------------------------------------


def test_magic_link_answers_the_same_for_known_and_unknown_addresses(
    client: TestClient, sender: FakeSender
) -> None:
    sign_in(client, sender)  # ada now has a profile
    known = client.post("/auth/magic-link", json={"email": EMAIL})
    unknown = client.post("/auth/magic-link", json={"email": "nobody@example.com"})
    assert known.status_code == unknown.status_code == 202
    assert known.json() == unknown.json()
    assert EMAIL not in known.text


def test_magic_link_emails_a_normalized_address_a_web_link(
    client: TestClient, sender: FakeSender
) -> None:
    client.post("/auth/magic-link", json={"email": "  Ada@Example.com "})
    to, link = sender.sent[-1]
    assert to == EMAIL
    assert link.startswith("https://app.example.com/auth/verify?token=")


@pytest.mark.parametrize("body", [{"email": "not-an-email"}, {"email": ""}, {}, {"mail": EMAIL}])
def test_magic_link_rejects_malformed_bodies(client: TestClient, body: dict[str, Any]) -> None:
    assert client.post("/auth/magic-link", json=body).status_code == 422


def test_magic_link_is_rate_limited_per_address(client: TestClient, sender: FakeSender) -> None:
    for _ in range(MAX_OPEN_LINKS_PER_EMAIL):
        assert client.post("/auth/magic-link", json={"email": EMAIL}).status_code == 202
    assert client.post("/auth/magic-link", json={"email": EMAIL}).status_code == 429
    assert len(sender.sent) == MAX_OPEN_LINKS_PER_EMAIL


def test_magic_link_reports_a_failed_send(client: TestClient, sender: FakeSender) -> None:
    sender.fail = True
    r = client.post("/auth/magic-link", json={"email": EMAIL})
    assert r.status_code == 503 and EMAIL not in r.text


# --- POST /auth/verify -----------------------------------------------------------------


def test_verify_returns_a_session_once(client: TestClient, sender: FakeSender) -> None:
    client.post("/auth/magic-link", json={"email": EMAIL})
    token = sender.last_token()
    r = client.post("/auth/verify", json={"token": token})
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"session_token", "expires_at"}
    assert len(body["session_token"]) >= 43
    assert client.post("/auth/verify", json={"token": token}).status_code == 401


@pytest.mark.parametrize("token", ["nope", "x" * 129])
def test_verify_rejects_unknown_tokens(client: TestClient, token: str) -> None:
    assert client.post("/auth/verify", json={"token": token}).status_code in (401, 422)


def test_verify_rejects_expired_links(db: Conn, client: TestClient, sender: FakeSender) -> None:
    client.post("/auth/magic-link", json={"email": EMAIL})
    db.execute("UPDATE auth_tokens SET expires_at = now() - interval '1 second'")
    assert client.post("/auth/verify", json={"token": sender.last_token()}).status_code == 401


# --- session auth on /me routes and POST /auth/sign-out --------------------------------


def test_session_token_reaches_the_new_empty_profile(
    client: TestClient, sender: FakeSender
) -> None:
    token = sign_in(client, sender)
    r = client.get("/me/profile", headers=bearer(token))
    assert r.status_code == 200
    body = r.json()
    assert body["name"].startswith("user-")
    assert body["has_resume"] is False
    assert body["facts"] == {
        "skills": [],
        "tracks": [],
        "seniority": "unknown",
        "years_experience": None,
    }
    assert EMAIL not in r.text


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer nope"},
        {"Authorization": "Basic abc"},
        {DEV_PROFILE_HEADER: "alice"},
    ],
)
def test_session_mode_needs_a_live_bearer_token(
    client: TestClient, headers: dict[str, str]
) -> None:
    r = client.get("/me/profile", headers=headers)
    assert r.status_code == 401
    assert r.headers["WWW-Authenticate"] == "Bearer"


def test_sign_out_revokes_the_session(client: TestClient, sender: FakeSender) -> None:
    token = sign_in(client, sender)
    other = sign_in(client, sender)  # a second browser
    assert client.post("/auth/sign-out", headers=bearer(token)).status_code == 204
    assert client.get("/me/profile", headers=bearer(token)).status_code == 401
    assert client.get("/me/profile", headers=bearer(other)).status_code == 200
    # Idempotent, and says nothing about which tokens exist.
    assert client.post("/auth/sign-out", headers=bearer(token)).status_code == 204
    assert client.post("/auth/sign-out", headers=bearer("nope")).status_code == 204
    assert client.post("/auth/sign-out").status_code == 401


def test_auth_routes_are_off_unless_session_mode(db: Conn, empty_tables: None) -> None:
    sender = FakeSender()
    for settings in (Settings(env="test"), Settings(env="test", auth_mode="dev_header")):
        with TestClient(build_app(db, settings, sender)) as c:
            assert c.post("/auth/magic-link", json={"email": EMAIL}).status_code == 404
            assert c.post("/auth/verify", json={"token": "x"}).status_code == 404
    assert sender.sent == []


def test_dev_header_mode_ignores_bearer_tokens(db: Conn, empty_tables: None) -> None:
    with TestClient(build_app(db, Settings(env="test", auth_mode="dev_header"), FakeSender())) as c:
        assert c.get("/me/profile", headers=bearer("anything")).status_code == 401


# --- helpers and settings --------------------------------------------------------------


@pytest.mark.parametrize(
    ("header", "token"),
    [(None, None), ("", None), ("Bearer", None), ("Bearer  ", None), ("Basic x", None),
     ("Bearer abc", "abc"), ("bearer abc", "abc")],
)  # fmt: skip
def test_bearer_token(header: str | None, token: str | None) -> None:
    assert bearer_token(header) == token


def test_session_mode_in_production_needs_resend_and_https() -> None:
    with pytest.raises(ValidationError, match="EMAIL_BACKEND"):
        Settings(env="production", auth_mode="session", web_url="https://app.example.com")
    with pytest.raises(ValidationError, match="https"):
        Settings(
            env="production",
            auth_mode="session",
            email_backend="resend",
            web_url="http://app.example.com",
        )
    Settings(
        env="production",
        auth_mode="session",
        email_backend="resend",
        web_url="https://app.example.com",
    )


def test_settings_read_the_new_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JOBRADAR_ENV", "dev")
    monkeypatch.setenv("JOBRADAR_AUTH_MODE", "session")
    monkeypatch.setenv("JOBRADAR_WEB_URL", "http://localhost:3001")
    monkeypatch.delenv("JOBRADAR_EMAIL_BACKEND", raising=False)
    s = Settings.from_env()
    assert (s.auth_mode, s.web_url, s.email_backend) == (
        "session",
        "http://localhost:3001",
        "console",
    )


# --- email senders ---------------------------------------------------------------------


def test_magic_link_url() -> None:
    assert magic_link_url("https://app.example.com/", "a-b_c") == (
        "https://app.example.com/auth/verify?token=a-b_c"
    )


@pytest.mark.parametrize("print_links", [True, False])
def test_console_sender_prints_the_link_only_when_asked(
    print_links: bool, caplog: pytest.LogCaptureFixture
) -> None:
    out = io.StringIO()
    caplog.set_level("INFO")
    ConsoleEmailSender(print_links=print_links, stream=out).send_magic_link(EMAIL, "L1NK")
    assert ("L1NK" in out.getvalue()) is print_links
    assert EMAIL not in out.getvalue()
    assert EMAIL not in caplog.text and "L1NK" not in caplog.text


def test_resend_sender_posts_the_documented_shape() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "abc"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    ResendEmailSender(
        api_key="re_test", from_address="Radar <signin@example.com>", client=client
    ).send_magic_link(EMAIL, "https://app.example.com/auth/verify?token=t&x=<y>")

    (req,) = seen
    assert str(req.url) == RESEND_URL and req.method == "POST"
    assert req.headers["Authorization"] == "Bearer re_test"
    body = json.loads(req.content)
    assert body["from"] == "Radar <signin@example.com>"
    assert body["to"] == [EMAIL]
    assert body["subject"]
    assert "token=t&x=<y>" in body["text"]
    assert "token=t&amp;x=&lt;y&gt;" in body["html"]  # escaped in HTML


def test_resend_sender_raises_without_leaking_the_address(caplog: pytest.LogCaptureFixture) -> None:
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(422)))
    sender = ResendEmailSender(api_key="re_test", from_address="a@example.com", client=client)
    with pytest.raises(EmailSendError) as e:
        sender.send_magic_link(EMAIL, "https://app.example.com/auth/verify?token=t")
    assert EMAIL not in str(e.value) and EMAIL not in caplog.text
    assert "token=t" not in caplog.text


def test_resend_sender_needs_its_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    monkeypatch.setenv("JOBRADAR_EMAIL_FROM", "signin@example.com")
    with pytest.raises(RuntimeError, match="RESEND_API_KEY"):
        ResendEmailSender.from_env()
