"""Unsubscribe without sign-in: GET shows a confirmation page and changes nothing (mail
scanners open links), POST (the page's button or a mail client's RFC 8058 one-click)
turns the digest off. The app is built with create_app plus include_router here, so
these tests don't depend on app.py mounting the router."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from extract_fakes import Conn, scalar
from feedback_fixtures import SYNTHETIC_PROFILE
from jobradar.api.app import create_app
from jobradar.api.deps import Settings, get_conn
from jobradar.api.digest_routes import get_digest_secret
from jobradar.api.digest_routes import router as digest_router
from jobradar.digest import SECRET_ENV, unsubscribe_token
from jobradar.profiles import MatchFilters, create_profile

SECRET = b"s" * 32
# auth_mode "none": every signed-in route is 401, so these routes prove they need no session.
SETTINGS = Settings(env="test")


@pytest.fixture
def profile(db: Conn, empty_tables: None) -> int:
    pid = create_profile(db, "alice", SYNTHETIC_PROFILE, MatchFilters(), resume_text=None)
    db.execute("UPDATE profiles SET email = 'alice@example.com' WHERE id = %s", (pid,))
    return pid


@pytest.fixture
def client(db: Conn) -> Iterator[TestClient]:
    app = create_app(SETTINGS)
    app.include_router(digest_router)
    app.dependency_overrides[get_conn] = lambda: db
    app.dependency_overrides[get_digest_secret] = lambda: SECRET
    with TestClient(app) as c:
        yield c


def enabled(db: Conn, pid: int) -> bool:
    value: bool = scalar(db, "SELECT digest_enabled FROM profiles WHERE id = %s", pid)
    return value


def params(pid: int, token: str | None = None) -> dict[str, str]:
    return {"p": str(pid), "t": token if token is not None else unsubscribe_token(SECRET, pid)}


def test_get_shows_a_confirmation_form_and_changes_nothing(
    db: Conn, client: TestClient, profile: int
) -> None:
    r = client.get("/digest/unsubscribe", params=params(profile))
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert 'method="post"' in r.text
    assert unsubscribe_token(SECRET, profile) in r.text  # the form posts the same link back
    assert "alice@example.com" not in r.text
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert enabled(db, profile)


def test_post_from_the_form_unsubscribes(db: Conn, client: TestClient, profile: int) -> None:
    r = client.post("/digest/unsubscribe", params=params(profile))
    assert r.status_code == 200 and "unsubscribed" in r.text.lower()
    assert not enabled(db, profile)
    # Twice is fine: same answer, still off.
    assert client.post("/digest/unsubscribe", params=params(profile)).status_code == 200
    assert not enabled(db, profile)


def test_one_click_post_unsubscribes(db: Conn, client: TestClient, profile: int) -> None:
    # RFC 8058: the client POSTs this body to the List-Unsubscribe URL, as a form.
    r = client.post(
        "/digest/unsubscribe",
        params=params(profile),
        content=b"List-Unsubscribe=One-Click",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert r.status_code == 200
    assert not enabled(db, profile)


@pytest.mark.parametrize("method", ["GET", "POST"])
@pytest.mark.parametrize(
    "query",
    [
        {"t": "0" * 64},  # wrong token
        {"t": ""},
        {"other_profile": "1"},  # a valid token for another profile
        {"p": "abc"},
        {"p": "-1"},
        {"p": "9" * 40},
        {"missing": "p"},
        {"missing": "t"},
    ],
)
def test_bad_links_are_400_and_change_nothing(
    db: Conn, client: TestClient, profile: int, method: str, query: dict[str, str]
) -> None:
    q = params(profile)
    if "other_profile" in query:
        q["t"] = unsubscribe_token(SECRET, profile + 1)
    elif "missing" in query:
        del q[query["missing"]]
    else:
        q.update(query)
    r = client.request(method, "/digest/unsubscribe", params=q)
    assert r.status_code == 400
    assert "alice" not in r.text and str(profile) not in r.text
    assert enabled(db, profile)


def test_valid_link_for_a_deleted_profile_answers_like_success(
    db: Conn, client: TestClient, profile: int
) -> None:
    db.execute("DELETE FROM profiles WHERE id = %s", (profile,))
    assert client.post("/digest/unsubscribe", params=params(profile)).status_code == 200


def test_without_the_secret_the_routes_are_unavailable(
    db: Conn, profile: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(SECRET_ENV, raising=False)
    app = create_app(SETTINGS)
    app.include_router(digest_router)
    app.dependency_overrides[get_conn] = lambda: db
    with TestClient(app) as c:
        assert c.post("/digest/unsubscribe", params=params(profile)).status_code == 503
    assert enabled(db, profile)
