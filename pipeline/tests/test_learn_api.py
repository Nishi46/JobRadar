"""`POST /me/postings/{id}/learn` through TestClient, with a fake streaming provider.

The learn router isn't in `create_app` until the lead adds the include_router line, so
these tests mount it on the app themselves; once it's there, `_mount` is a no-op check.
"""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from extract_fakes import Conn, scalar
from feedback_fixtures import SYNTHETIC_PROFILE, World, make_world
from jobradar.api.app import create_app
from jobradar.api.deps import DEV_PROFILE_HEADER, Settings, get_conn
from jobradar.api.learn_routes import CACHE_HEADER, get_learn_providers
from jobradar.api.learn_routes import router as learn_router
from jobradar.learn import PROMPT_NAME, LearnStreamError
from jobradar.llm.registry import MissingAPIKeyError
from jobradar.profiles import MatchFilters, create_profile, update_profile
from jobradar.prompts import load_prompt
from test_learn import FakeStreamer

# The route builds whichever provider the current learn prompt names.
PROMPT_PROVIDER = load_prompt(PROMPT_NAME).provider

DEV = Settings(env="test", auth_mode="dev_header")


class Providers:
    """Stands in for the registry lookup; counts how often a provider was asked for."""

    def __init__(self, streamer: FakeStreamer | None = None) -> None:
        self.streamer = streamer or FakeStreamer(
            ["You have Python and RAG [¶2]. ", "Learn evals [¶6]."]
        )
        self.asked: list[str] = []

    def __call__(self, name: str) -> FakeStreamer:
        self.asked.append(name)
        return self.streamer


def _app(db: Conn, providers: Any, settings: Settings = DEV) -> TestClient:
    app = create_app(settings)
    paths = {getattr(r, "path", None) for r in app.routes}
    if "/me/postings/{posting_id}/learn" not in paths:
        app.include_router(learn_router)
    app.dependency_overrides[get_conn] = lambda: db
    app.dependency_overrides[get_learn_providers] = lambda: providers
    return TestClient(app)


@pytest.fixture
def world(db: Conn, empty_tables: None) -> World:
    return make_world(db)


@pytest.fixture
def providers() -> Providers:
    return Providers()


@pytest.fixture
def api(db: Conn, world: World, providers: Providers) -> Iterator[TestClient]:
    with _app(db, providers) as c:
        c.headers[DEV_PROFILE_HEADER] = "alice"
        yield c


def _url(posting_id: int) -> str:
    return f"/me/postings/{posting_id}/learn"


def _notes(db: Conn) -> int:
    return int(scalar(db, "SELECT count(*) FROM learn_notes"))


def _runs(db: Conn) -> list[tuple[Any, ...]]:
    return db.execute(
        "SELECT outcome, posting_id, profile_id, output FROM llm_runs"
        " WHERE purpose = 'learn' ORDER BY id"
    ).fetchall()


def test_signed_out_is_401(db: Conn, world: World, providers: Providers) -> None:
    with _app(db, providers, Settings(env="production")) as c:
        assert c.post(_url(world.posting)).status_code == 401
    assert providers.asked == []


@pytest.mark.parametrize("which", ["missing", "failed_facts"])
def test_no_posting_or_no_facts_is_404(
    api: TestClient, world: World, providers: Providers, which: str
) -> None:
    posting = world.posting + 10_000 if which == "missing" else world.other
    response = api.post(_url(posting))
    assert response.status_code == 404
    assert response.json() == {"detail": "posting not found"}
    assert providers.asked == []


def test_a_profile_without_skills_is_409(
    db: Conn, api: TestClient, world: World, providers: Providers
) -> None:
    create_profile(
        db, "carol", SYNTHETIC_PROFILE.model_copy(update={"skills": []}), MatchFilters(), None
    )
    response = api.post(_url(world.posting), headers={DEV_PROFILE_HEADER: "carol"})
    assert response.status_code == 409
    assert providers.asked == []


def test_a_miss_streams_stores_and_records(
    db: Conn, api: TestClient, world: World, providers: Providers
) -> None:
    response = api.post(_url(world.posting))
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert response.headers[CACHE_HEADER] == "miss"
    assert response.headers["cache-control"] == "private, no-store"
    assert response.text == "You have Python and RAG [¶2]. Learn evals [¶6]."
    assert providers.asked == [PROMPT_PROVIDER]
    assert _notes(db) == 1
    assert _runs(db) == [("ok", world.posting, world.alice, None)]


def test_a_hit_returns_the_stored_note_without_calling_the_model(
    db: Conn, api: TestClient, world: World, providers: Providers
) -> None:
    first = api.post(_url(world.posting)).text
    second = api.post(_url(world.posting))
    assert second.status_code == 200
    assert second.headers[CACHE_HEADER] == "hit"
    assert second.text == first
    assert len(providers.streamer.calls) == 1
    assert providers.asked == [PROMPT_PROVIDER]  # a hit doesn't even build a provider
    assert len(_runs(db)) == 1


def test_notes_are_per_profile(db: Conn, api: TestClient, world: World) -> None:
    api.post(_url(world.posting))
    bob = api.post(_url(world.posting), headers={DEV_PROFILE_HEADER: "bob"})
    assert bob.headers[CACHE_HEADER] == "miss"
    assert _notes(db) == 2


def test_editing_profile_facts_is_a_miss(
    db: Conn, api: TestClient, world: World, providers: Providers
) -> None:
    api.post(_url(world.posting))
    edited = SYNTHETIC_PROFILE.model_copy(update={"skills": ["PY", "RAG", "EVALS"]})
    update_profile(db, "alice", facts=edited)
    response = api.post(_url(world.posting))
    assert response.headers[CACHE_HEADER] == "miss"
    assert len(providers.streamer.calls) == 2
    assert _notes(db) == 2  # the old row stays until a retention job exists


def test_a_cache_hit_works_without_an_api_key(db: Conn, world: World, providers: Providers) -> None:
    with _app(db, providers) as c:
        c.headers[DEV_PROFILE_HEADER] = "alice"
        c.post(_url(world.posting))

    def no_key(name: str) -> FakeStreamer:
        raise MissingAPIKeyError("ANTHROPIC_API_KEY is not set")

    with _app(db, no_key) as c:
        c.headers[DEV_PROFILE_HEADER] = "alice"
        assert c.post(_url(world.posting)).headers[CACHE_HEADER] == "hit"
        bob = c.post(_url(world.posting), headers={DEV_PROFILE_HEADER: "bob"})
        assert bob.status_code == 503


def test_a_failure_before_any_text_is_502_and_stores_nothing(db: Conn, world: World) -> None:
    providers = Providers(FakeStreamer([], "api_error", error="HTTP 529: overloaded"))
    with _app(db, providers) as c:
        response = c.post(_url(world.posting), headers={DEV_PROFILE_HEADER: "alice"})
    assert response.status_code == 502
    assert response.json() == {"detail": "the model call failed, try again"}
    assert _notes(db) == 0
    assert [r[0] for r in _runs(db)] == ["api_error"]


def test_a_failure_mid_stream_breaks_the_response_and_stores_nothing(
    db: Conn, world: World
) -> None:
    providers = Providers(FakeStreamer(["You have Python [¶2]"], "api_error", error="HTTP 500"))
    # In-process, the server-side error surfaces as the exception; over a real socket
    # the client sees the body end without its terminating chunk.
    with _app(db, providers) as c, pytest.raises(LearnStreamError):
        c.post(_url(world.posting), headers={DEV_PROFILE_HEADER: "alice"})
    assert _notes(db) == 0
    assert [r[0] for r in _runs(db)] == ["api_error"]


def test_the_note_text_never_reaches_llm_runs(db: Conn, api: TestClient, world: World) -> None:
    api.post(_url(world.posting))
    row = db.execute("SELECT output, error FROM llm_runs WHERE purpose = 'learn'").fetchone()
    assert row == (None, None)
